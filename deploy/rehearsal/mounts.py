"""After approval, verify mounted secret names and kernel VFS read-only mounts as each service UID."""
import json
from pathlib import Path, PurePosixPath
import subprocess

from ishchi_paths import assert_no_reparse_point
from production_preflight import SECRETS_ROOT, release_inputs

DISALLOWED_MOUNT_PARTS = ("authority", "docker.sock", "signer.key", "age.identity", "-ca.key")
ALLOWED_SECRETS_PREFIX = SECRETS_ROOT.as_posix().rstrip("/") + "/"


def normalize_secret_target(raw_target):
    """Normalize a Compose secret target to an unambiguous /run/secrets/<name> path."""
    if not isinstance(raw_target, str) or not raw_target or "\x00" in raw_target or "\\" in raw_target:
        raise ValueError(f"Unsafe secret target: {raw_target!r}")
    if any(part == ".." for part in raw_target.split("/")):
        raise ValueError(f"Path traversal in secret target: {raw_target!r}")
    posix = PurePosixPath(raw_target)
    if posix.is_absolute():
        if len(posix.parts) != 4 or posix.parts[:3] != ("/", "run", "secrets"):
            raise ValueError(f"Unexpected absolute secret target outside /run/secrets: {raw_target!r}")
        name = posix.parts[3]
    else:
        if len(posix.parts) != 1 or posix.parts[0] in ("", ".", ".."):
            raise ValueError(f"Relative secret target must be a single filename: {raw_target!r}")
        name = posix.parts[0]
    if any(bad in name for bad in ("/", "\\", "..", "\x00")):
        raise ValueError(f"Invalid secret filename: {name!r}")
    return f"/run/secrets/{name}"


def validate_secret_source(source_name, secret_def):
    """Ensure host secret file comes strictly from the approved secrets root with no escapes."""
    src_file = (secret_def or {}).get("file", "")
    normalized = str(src_file).replace("\\", "/")
    if not normalized.startswith(ALLOWED_SECRETS_PREFIX):
        raise ValueError(f"Secret {source_name!r} uses unauthorized source directory: {src_file!r}")
    rel = normalized[len(ALLOWED_SECRETS_PREFIX):]
    if not rel or "/" in rel or ".." in rel or rel.startswith("."):
        raise ValueError(f"Unsafe secret source filename for {source_name!r}: {src_file!r}")
    lowered = normalized.lower()
    if any(bad in lowered for bad in DISALLOWED_MOUNT_PARTS):
        raise ValueError(f"Disallowed key or authority artifact referenced as secret {source_name!r}")
    assert_no_reparse_point(Path(normalized))
    return normalized


def validate_service_definition(name, service, compose_secrets):
    """Validate Compose secret/volume/user posture and return unique sorted secret paths."""
    user_spec = str(service.get("user", ""))
    if not user_spec or user_spec.split(":")[0] in ("0", "root"):
        raise ValueError(f"Service {name!r} must specify a non-root user")
    if service.get("read_only") is not True:
        raise ValueError(f"Service {name!r} must mount rootfs read_only: true")
    if service.get("cap_drop") != ["ALL"]:
        raise ValueError(f"Service {name!r} must drop ALL Linux capabilities")
    for vol in service.get("volumes", []):
        src = str(vol.get("source", "") if isinstance(vol, dict) else str(vol).split(":", 1)[0]).lower()
        tgt = str(vol.get("target", "") if isinstance(vol, dict) else "").lower()
        for text in (src, tgt):
            if any(bad in text for bad in DISALLOWED_MOUNT_PARTS):
                raise ValueError(f"Disallowed volume/socket mount in {name!r}: {src!r} -> {tgt!r}")
    resolved = []
    seen = set()
    for secret in service.get("secrets", []):
        if isinstance(secret, str):
            source_name, raw_target = secret, secret
        else:
            source_name = secret["source"]
            raw_target = secret.get("target") or source_name
        if source_name not in compose_secrets:
            raise ValueError(f"Service {name!r} references undeclared secret {source_name!r}")
        validate_secret_source(source_name, compose_secrets[source_name])
        path = normalize_secret_target(raw_target)
        if path in seen:
            raise ValueError(f"Duplicate secret mount target {path!r} in service {name!r}")
        seen.add(path)
        resolved.append(path)
    return resolved


def parse_mountinfo(text):
    """Parse Linux /proc/self/mountinfo into mountpoint -> {mount_opts, super_opts}."""
    mounts = {}
    for line in str(text).splitlines():
        if not line.strip():
            continue
        if " - " not in line:
            raise ValueError(f"Malformed mountinfo line (missing ' - '): {line!r}")
        left, right = line.split(" - ", 1)
        left_fields = left.split(" ")
        right_fields = right.split(" ")
        if len(left_fields) < 6 or len(right_fields) < 3:
            raise ValueError(f"Malformed mountinfo field count: {line!r}")
        mount_point = left_fields[4]
        mount_opts = set(left_fields[5].split(","))
        super_opts = set(right_fields[2].split(","))
        mounts[mount_point] = {"mount_opts": mount_opts, "super_opts": super_opts}
    if not mounts:
        raise ValueError("Empty /proc/self/mountinfo output")
    return mounts


def verify_mountinfo_read_only(mountinfo_text, expected_paths):
    """Require kernel VFS read-only mount flags ('ro' and not 'rw') for every expected path."""
    mounts = parse_mountinfo(mountinfo_text)
    for path in expected_paths:
        norm = normalize_secret_target(path)
        entry = mounts.get(norm)
        if entry is None:
            raise ValueError(f"Missing kernel mountinfo entry for secret path {norm!r}")
        opts = entry["mount_opts"]
        if "ro" not in opts or "rw" in opts:
            raise ValueError(f"Secret mount {norm!r} is not mounted read-only in kernel VFS: {sorted(opts)}")
    return True


def build_probe_script():
    """Minimal POSIX sh probe relying on kernel /proc/self/mountinfo rather than BusyBox test -w."""
    return """set -eu
test "$(id -u)" -ne 0
for p do
  test ! -L "$p"
  test -f "$p"
  test -r "$p"
done
cnt=$(find /run/secrets -maxdepth 1 -type f | wc -l)
test "$cnt" -eq "$#"
links=$(find /run/secrets -maxdepth 1 -type l | wc -l)
test "$links" -eq 0
test ! -S /var/run/docker.sock
test ! -e /run/ishchi-rehearsal-v3-authority
cat /proc/self/mountinfo
"""


def build_probe_command(dc, service_name, expected_paths, *, override_file=None):
    """Build an isolated container mount probe overriding normal service entrypoints and publishing no ports."""
    if override_file is not None:
        cmd = [*dc, "-f", str(override_file), "run", "--rm", "--no-deps", "-T", "--entrypoint", "sh"]
    else:
        cmd = [*dc, "run", "--rm", "--no-deps", "-T", "--entrypoint", "sh"]
    return [
        *cmd,
        service_name, "-ec", build_probe_script(), "mount-check", *expected_paths,
    ]


def main():
    env = release_inputs()
    dc = [
        "docker", "--context", "desktop-linux", "compose",
        "-p", "ishchi-rehearsal-v3", "--env-file", str(env),
        "-f", str(Path(__file__).with_name("compose.rehearsal.yml")), "--profile", "*",
    ]
    config = json.loads(subprocess.check_output(dc + ["config", "--format", "json"], text=True))
    compose_secrets = config.get("secrets", {})
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(prefix="ishchi-mount-override-") as tmp_dir:
        for name, service in config["services"].items():
            expected_paths = validate_service_definition(name, service, compose_secrets)
            override_file = None
            if str(service.get("network_mode", "")).startswith("service:"):
                override_file = Path(tmp_dir) / f"{name}-net.yml"
                override_file.write_text(f"services:\n  {name}:\n    network_mode: none\n", encoding="ascii")
            cmd = build_probe_command(dc, name, expected_paths, override_file=override_file)
            mountinfo_out = subprocess.check_output(cmd, text=True)
            verify_mountinfo_read_only(mountinfo_out, expected_paths)
            print("PASS mounts", name, f"({len(expected_paths)} read-only secrets)")


if __name__ == "__main__":
    main()
