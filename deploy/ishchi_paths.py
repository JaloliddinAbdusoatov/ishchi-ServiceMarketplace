"""Centralized, fail-closed infrastructure path definitions and canonical validators for ISHCHI."""
import os
from pathlib import Path, PureWindowsPath
import stat

INFRA_ROOT = Path("D:/ISHCHI")

# Target post-migration local & shared tool paths (migration requires separate approval)
LOCAL_BACKUPS_TARGET = INFRA_ROOT / "backups"
LOCAL_RESTORE_SANDBOX_TARGET = INFRA_ROOT / "restore-sandbox"
TOOLS_TARGET = INFRA_ROOT / "tools"

# Future production online infrastructure root (NO offline signing/recovery keys here)
PROD_ROOT = INFRA_ROOT / "production"
PROD_SECRETS = PROD_ROOT / "secrets"
PROD_TRUST = PROD_ROOT / "trust"
PROD_BACKUPS = PROD_ROOT / "backups"
PROD_INTERLOCK = PROD_SECRETS / "interlock"
PROD_LEDGER = PROD_ROOT / "ledger"

# Future V3 synthetic rehearsal infrastructure root
REHEARSAL_V3_ROOT = INFRA_ROOT / "rehearsal-v3"
REHEARSAL_V3_AUTHORITY = REHEARSAL_V3_ROOT / "authority"
REHEARSAL_V3_SECRETS = REHEARSAL_V3_ROOT / "secrets"
REHEARSAL_V3_TRUST = REHEARSAL_V3_ROOT / "trust"
REHEARSAL_V3_BACKUPS = REHEARSAL_V3_ROOT / "backups"
REHEARSAL_V3_RESTORE = REHEARSAL_V3_ROOT / "restore"
REHEARSAL_V3_INTERLOCK = REHEARSAL_V3_ROOT / "interlock"
REHEARSAL_V3_LEDGER = REHEARSAL_V3_ROOT / "ledger"
REHEARSAL_V3_EVIDENCE = REHEARSAL_V3_ROOT / "evidence"


def rehearsal_v3_config_dir(digest_hex: str) -> Path:
    """Return the exact immutable V3 bundle directory for a 64-hex SHA-256 digest."""
    if not isinstance(digest_hex, str) or len(digest_hex) < 12 or any(c not in "0123456789abcdef" for c in digest_hex.lower()):
        raise ValueError(f"Invalid bundle digest: {digest_hex!r}")
    return REHEARSAL_V3_ROOT / f"config-{digest_hex[:12].lower()}"


def assert_no_reparse_point(path: Path) -> None:
    """Reject symlinks, junctions, and Windows NTFS reparse points at path and existing parents."""
    cur = Path(path)
    for candidate in (cur, *cur.parents):
        if candidate == candidate.parent:
            break
        if candidate.is_symlink() or candidate.is_junction():
            raise ValueError(f"Symlink or junction refused: {candidate}")
        if os.name == "nt" and candidate.exists():
            attrs = getattr(os.lstat(candidate), "st_file_attributes", 0)
            if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise ValueError(f"Windows reparse point refused: {candidate}")


def canonical_windows_path(raw_path: str | Path, *, require_forward_slashes: bool = False) -> Path:
    """Validate canonical Windows path syntax, reject traversal/UNC/reparse points."""
    text = str(raw_path)
    if not text or "\x00" in text:
        raise ValueError(f"Empty or null-byte path rejected: {raw_path!r}")
    if text.startswith(("\\\\", "//")):
        raise ValueError(f"UNC or device path rejected: {raw_path!r}")
    if require_forward_slashes and "\\" in text:
        raise ValueError(f"Backslash separator rejected: {raw_path!r}")
    parts = text.replace("\\", "/").split("/")
    if any(p in ("..", ".") for p in parts):
        raise ValueError(f"Relative traversal segment rejected: {raw_path!r}")
    win = PureWindowsPath(text)
    if not win.is_absolute() or not win.drive:
        raise ValueError(f"Absolute drive-qualified path required: {raw_path!r}")
    resolved = Path(win)
    assert_no_reparse_point(resolved)
    return resolved


def ensure_under_root(raw_path: str | Path, expected_root: Path, *, allow_exact: bool = False) -> Path:
    """Ensure raw_path is canonical and strictly bounded within expected_root."""
    candidate = canonical_windows_path(raw_path)
    root = canonical_windows_path(expected_root)
    if os.path.normcase(str(candidate)) == os.path.normcase(str(root)):
        if allow_exact:
            return candidate
        raise ValueError(f"Path must be a strict child of {root}: {candidate}")
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path {candidate} escapes approved root {root}") from exc
    return candidate


def validate_exact_directory(raw_path: str | Path, expected_dir: Path, *, require_forward_slashes: bool = True) -> Path:
    """Enforce exact canonical directory match (no wildcards, no parent/child substitution)."""
    candidate = canonical_windows_path(raw_path, require_forward_slashes=require_forward_slashes)
    expected = canonical_windows_path(expected_dir)
    if os.path.normcase(str(candidate)) != os.path.normcase(str(expected)):
        raise ValueError(f"Directory {raw_path!r} does not match approved path {expected.as_posix()!r}")
    return candidate
