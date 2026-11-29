"""Build an inert rehearsal source bundle. Default checks use a temporary directory only."""
import argparse
import ast
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
from ishchi_paths import REHEARSAL_V3_SECRETS, REHEARSAL_V3_TRUST, rehearsal_v3_config_dir
IDENTITIES = {
    'INFRA_ROOT / "production"': 'INFRA_ROOT / "rehearsal-v3"',
    "ishchi-production": "ishchi-rehearsal-v3",
    "Ishchi-production": "Ishchi-rehearsal-v3",
    "ishchi_marketplace_production": "ishchi_marketplace_rehearsal_v3",
    "postgres-production": "postgres-rehearsal-v3",
    "redis-production": "redis-rehearsal-v3",
    "ishchi_prod_": "ishchi_rh3_",
    "ishchi:production": "ishchi:rehearsal-v3",
    "emotionflow.uz": "rehearsal-v3.invalid",
    "compose.production.yml": "compose.rehearsal.yml",
    "/run/ishchi-trust": "/run/ishchi-rehearsal-v3-trust",
    "/run/ishchi-approval": "/run/ishchi-rehearsal-v3-approval",
    "/run/ishchi-interlock": "/run/ishchi-rehearsal-v3-interlock",
}
APP_DIRS = {"apps", "config", "static", "templates", "local_tools", "tests", "pgtests", "redistests"}
APP_FILES = {"manage.py", "requirements-production.lock", "requirements.txt", "pytest.ini", "Dockerfile", ".dockerignore"}
WEB_FILES = {"package.json", "package-lock.json", "index.html", "vite.config.ts", "tailwind.config.ts",
             "postcss.config.js", "Dockerfile", ".dockerignore"}


def adapt(source):
    for old, new in IDENTITIES.items():
        source = source.replace(old, new)
    return source


def put(root, name, data):
    path = root / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def build(root):
    names = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    for name in sorted(set(names.decode().split("\0")) - {""}):
        path = Path(name)
        parts = path.parts
        if len(parts) < 2:
            continue
        if parts[0] == "backend":
            if parts[1] not in APP_DIRS | APP_FILES:
                continue
        elif parts[0] == "frontend":
            if parts[1] not in WEB_FILES | {"src", "public"} and not re.fullmatch(r"tsconfig(?:\.\w+)?\.json", parts[1]):
                continue
        else:
            continue
        if any(x.startswith(".env") for x in parts) or path.suffix.lower() in {".key", ".pfx", ".sqlite3"}:
            raise ValueError("Unexpected sensitive file within the source allowlist")
        src = ROOT / path
        if src.is_symlink():
            raise ValueError("Source link requires separate review")
        data = src.read_bytes()
        if name in {"backend/config/settings/production.py", "backend/apps/common/production_authorization.py"}:
            data = adapt(data.decode()).encode()
        put(root, name, data)
    # Production Dockerfile keeps test dependencies out. The suite has a separate context allowlist.
    df = (root / "backend/Dockerfile").read_text().splitlines()[0]
    put(root, "backend/Suite.Dockerfile", df + """
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd -g 10001 suite && useradd -u 10001 -g suite suite && mkdir -p /app/.local
COPY . .
USER 10001:10001
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
""")
    put(root, "backend/Suite.Dockerfile.dockerignore", "**\n!*.txt\n!*.py\n!pytest.ini\n" +
        "".join(f"!{d}/\n!{d}/**\n" for d in sorted(APP_DIRS)) + "**/__pycache__/\n**/.env*\n")
    put(root, "backend/suite.py", (HERE / "suite.py").read_bytes())
    put(root, "deploy/probe.py", (HERE / "probe.py").read_bytes())
    put(root, "deploy/gateway.sh", (HERE / "gateway.sh").read_text())
    put(root, "deploy/fixtures.py", (HERE / "fixtures.py").read_bytes())
    for name in ("mounts.py", "fingerprints.py"):
        put(root, "deploy/" + name, (HERE / name).read_bytes())
    put(root, "deploy/sql/roles.sql", (HERE / "roles.sql").read_bytes())
    for file in (ROOT / "deploy/production").iterdir():
        if file.is_file():
            put(root, "deploy/sql/" + file.name, adapt(file.read_text(encoding="utf-8")))
    for folder in ("suite-sql", "restore-sql"):
        put(root, "deploy/" + folder + "/postgres-start.sh", (root / "deploy/sql/postgres-start.sh").read_bytes())
    put(root, "deploy/suite-sql/pg_hba.conf", "local all postgres peer\nhostssl ishchi_marketplace_sprint1_rehearsal_v3 ishchi_rh3_suite all scram-sha-256\nhost all all all reject\n")
    put(root, "deploy/restore-sql/pg_hba.conf", "local all postgres peer\nhost all all all reject\n")
    for name in ("ishchi_paths.py", "production_backup.py", "production_secrets.py", "restore_engine.py", "checkpoint_parity.py", "erasure_ledger.py", "nginx.conf.example",
                 "redis/redis.conf.example", "redis/users.acl.example"):
        put(root, "deploy/" + name, adapt((ROOT / "deploy" / name).read_text(encoding="utf-8")))
    for name in ("local_backup.py", "local_recovery.py", "ops.py"):
        put(root, "deploy/" + name, (ROOT / "deploy" / name).read_bytes())
    put(root, "deploy/production_preflight.py", (HERE / "release_inputs.py").read_bytes())
    put(root, "deploy/restore_drill.py", (HERE / "restore_drill.py").read_bytes())
    put(root, "deploy/compose.rehearsal.yml", (HERE / "compose.rehearsal.yml").read_bytes())
    for path in root.rglob("*.py"):
        ast.parse(path.read_bytes())
    config = yaml.safe_load((root / "deploy/compose.rehearsal.yml").read_text())
    compose_raw = (root / "deploy/compose.rehearsal.yml").read_text(encoding="utf-8")
    for stale in ("rehearsal-v2", "rehearsal_v2", "ishchi_rh2_", "8445"):
        assert stale not in compose_raw, f"Stale V2 identity {stale!r} in compose.rehearsal.yml"
    assert config["name"] == "ishchi-rehearsal-v3"
    assert [(k, s["ports"]) for k, s in config["services"].items() if s.get("ports")] == [("backend", ["127.0.0.1:8446:8443"])]
    assert all(not vol for vol in config["volumes"].values())
    assert set(config["networks"]) == {"default", "ingress", "suite", "restore"}
    assert all(config["networks"][n]["internal"] is True for n in ("default", "suite", "restore"))
    assert not config["networks"]["ingress"].get("internal")
    assert config["services"]["backend"]["networks"] == ["ingress", "default"]
    for name, service in config["services"].items():
        assert service["pull_policy"] == "never" and service["read_only"] is True
        assert service["cap_drop"] == ["ALL"] and not service.get("privileged")
        if name.endswith("-suite-v3") or name.endswith("-tests"):
            assert service["networks"] == ["suite"] and service["profiles"] == ["suite"]
        if name == "postgres-restore-v3":
            assert service["networks"] == ["restore"] and service["profiles"] == ["restore"]
        if name in ("migrate", "backend"):
            assert f"{REHEARSAL_V3_TRUST.as_posix()}:/run/ishchi-rehearsal-v3-trust:ro" in service["volumes"]
            assert f"{REHEARSAL_V3_SECRETS.as_posix()}/interlock:/run/ishchi-rehearsal-v3-interlock:ro" in service["volumes"]
    for entry in config["secrets"].values():
        assert entry["file"].startswith(REHEARSAL_V3_SECRETS.as_posix() + "/")
    _verify_rendered_modules(root)
    digest = hashlib.sha256()
    for path in sorted(f for f in root.rglob("*") if f.is_file()):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _verify_rendered_modules(bundle_root: Path):
    """Fail closed if any rendered module resolves outside D:/ISHCHI/rehearsal-v3 or leaks source imports."""
    deploy_dir = bundle_root.resolve() / "deploy"
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    }
    probe = """import sys
from pathlib import Path
deploy_dir = Path(sys.argv[1]).resolve()
import ishchi_paths, production_secrets, production_backup, production_preflight, fixtures, mounts, restore_drill, erasure_ledger
for mod in (ishchi_paths, production_secrets, production_backup, production_preflight, fixtures, mounts, restore_drill, erasure_ledger):
    mod_file = Path(mod.__file__).resolve()
    assert deploy_dir in mod_file.parents, f"Source import leakage: {mod.__name__} -> {mod_file}"
v3 = Path("D:/ISHCHI/rehearsal-v3")
assert ishchi_paths.PROD_ROOT == v3, ishchi_paths.PROD_ROOT
assert production_secrets.ROOT == fixtures.ROOT == production_preflight.SECRETS_ROOT == v3 / "secrets"
assert production_secrets.TRUST == fixtures.TRUST == production_preflight.TRUST_ROOT == v3 / "trust"
assert production_backup.ROOT == v3 / "backups"
assert production_backup.INTERLOCK_FILE == v3 / "secrets/interlock/backup.lock"
assert restore_drill.MEDIA == v3 / "restore"
assert fixtures.AUTH == v3 / "authority"
assert mounts.ALLOWED_SECRETS_PREFIX == (v3 / "secrets").as_posix() + "/"
"""
    subprocess.run([sys.executable, "-B", "-c", probe, str(deploy_dir)], cwd=deploy_dir, env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--materialize", metavar="APPROVED_SHA256")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify and args.materialize:
        parser.error("Run verification and materialization separately")
    with tempfile.TemporaryDirectory(prefix="ishchi-rh-preflight-") as directory:
        preview = Path(directory)
        digest = build(preview)
        print("bundle SHA256", digest)
        if args.verify:
            env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "config.settings.testing",
                   "PYTHON_DOTENV_DISABLED": "1", "PYTHONDONTWRITEBYTECODE": "1",
                   "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "TEMP": directory, "TMP": directory}
            code = """import django, socket
def denied(*args, **kwargs): raise AssertionError("Offline verification attempted network I/O")
socket.socket.connect = denied
django.setup()
from django.db.migrations.loader import MigrationLoader
from apps.common import production_authorization as a
from django.core.exceptions import ImproperlyConfigured
assert len(MigrationLoader(None).graph.nodes) == 56
assert a.DEPLOYMENT == 'ishchi-rehearsal-v3/rehearsal-v3.invalid'
assert a.DB['dbname'] == 'ishchi_marketplace_rehearsal_v3' and a.REDIS['host'] == 'redis-rehearsal-v3'
assert str(a.TRUST).replace(chr(92), '/') == '/run/ishchi-rehearsal-v3-trust'
for host in ('postgres-production', 'postgres-work', 'postgres-suite', 'postgres-rehearsal'):
    try: a.authorize('database', {**a.DB, 'host':host, 'user':a.ROLES['runtime']}, 'connect', 'runtime')
    except ImproperlyConfigured: pass
    else: raise AssertionError('wrong target accepted')
import pytest
raise SystemExit(pytest.main(['pgtests','redistests','--collect-only','-q','-o','addopts=']))
"""
            subprocess.run([sys.executable, "-c", code], cwd=preview / "backend", env=env, check=True)
        if args.materialize:
            destination = rehearsal_v3_config_dir(digest)
            if args.materialize != digest or destination.exists():
                raise SystemExit("Scope fingerprint mismatch or destination exists")
            import shutil
            shutil.copytree(preview, destination)
