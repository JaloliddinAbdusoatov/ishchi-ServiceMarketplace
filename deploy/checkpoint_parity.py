"""Deterministic database and media comparisons for checkpoint validation."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

ARRAY_CAST_EXPR_RE = re.compile(
    r"(?:"
    r"\(ARRAY\[((?:'[^']*'::character varying(?:,\s*)?)+)\]\)::text\[\]"
    r"|"
    r"ARRAY\[((?:\('[^']*'::character varying\)::text(?:,\s*)?)+)\]"
    r")"
)
ARRAY_LITERAL_RE = re.compile(r"'([^']*)'::character varying")

RAW_FINGERPRINT_SQL = r"""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT format('SELECT %L, count(*), md5(coalesce(string_agg(md5(to_jsonb(t)::text),%L ORDER BY md5(to_jsonb(t)::text)),%L)) FROM public.%I t',
 tablename,'','',tablename) FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\gexec
SELECT tgname,pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1,2;
SELECT conrelid::regclass,conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1::text,2,3;
COMMIT;
"""

STRUCTURED_SNAPSHOT_SQL = r"""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT 'TABLE|' || tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1;
SELECT format('SELECT ''DATA|%I|'' || count(*) || ''|'' || coalesce(md5(string_agg(md5(to_jsonb(t)::text),'''' ORDER BY md5(to_jsonb(t)::text))),'''') FROM public.%I t', tablename, tablename) FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\gexec
SELECT 'COL|' || c.relname || '|' || a.attname || '|' || format_type(a.atttypid, a.atttypmod) || '|' || a.attnotnull || '|' || coalesce(pg_get_expr(d.adbin, d.adrelid), '')
FROM pg_attribute a
JOIN pg_class c ON c.oid=a.attrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY 1;
SELECT 'CON|' || conrelid::regclass::text || '|' || conname || '|' || contype::text || '|' || convalidated || '|' || condeferrable || '|' || condeferred || '|' || pg_get_constraintdef(oid)
FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1;
SELECT 'IDX|' || tablename || '|' || indexname || '|' || indexdef
FROM pg_indexes WHERE schemaname='public' ORDER BY 1;
SELECT 'TRG|' || cl.relname || '|' || t.tgname || '|' || t.tgenabled::text || '|' || t.tgdeferrable || '|' || t.tginitdeferred || '|' || pg_get_triggerdef(t.oid)
FROM pg_trigger t JOIN pg_class cl ON cl.oid=t.tgrelid JOIN pg_namespace n ON n.oid=cl.relnamespace
WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1;
SELECT 'FN|' || p.proname || '|' || pg_get_function_identity_arguments(p.oid) || '|' || p.prosecdef || '|' || coalesce(array_to_string(p.proconfig, ','), '') || '|' || md5(p.prosrc)
FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE n.nspname='public' ORDER BY 1;
SELECT 'SEQ|' || s.sequencename || '|' ||
  (xpath('/row/last_value/text()', query_to_xml(format('SELECT last_value, is_called FROM %I.%I', s.schemaname, s.sequencename), false, true, '')))[1]::text || '|' ||
  (xpath('/row/is_called/text()', query_to_xml(format('SELECT last_value, is_called FROM %I.%I', s.schemaname, s.sequencename), false, true, '')))[1]::text
FROM pg_sequences s WHERE s.schemaname='public' ORDER BY 1;
COMMIT;
"""


def canonicalize_constraint_definition(definition):
    """Narrow canonicalization solely for PostgreSQL AST-equivalent ARRAY[...] varchar/text literal checks."""
    text = str(definition).strip()
    def _repl(match):
        branch_src, branch_rst = match.groups()
        raw_items = branch_src if branch_src is not None else branch_rst
        literals = ARRAY_LITERAL_RE.findall(raw_items)
        canonical_array = ", ".join(f"'{lit}'::text" for lit in literals)
        return f"ARRAY[{canonical_array}]"
    return ARRAY_CAST_EXPR_RE.sub(_repl, text)


def compute_raw_fingerprint(lines):
    normalized = sorted(str(line).rstrip("\r\n") for line in lines if str(line).strip())
    if len(normalized) < 54:
        raise RuntimeError("Incomplete database fingerprint")
    return hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()


def parse_structured_snapshot(lines):
    sections = {key: [] for key in ("TABLE", "DATA", "COL", "CON", "IDX", "TRG", "FN", "SEQ")}
    for raw in lines:
        line = str(raw).rstrip("\r\n")
        if not line or line in ("BEGIN", "COMMIT") or "|" not in line:
            continue
        tag, rest = line.split("|", 1)
        if tag in sections:
            sections[tag].append(rest)
    for key in sections:
        sections[key].sort()
    return sections


def media_inventory(root):
    if root is None:
        return []
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"Missing media directory: {base}")
    items = []
    for path in sorted(base.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Symlink or junction refused in media inventory: {path}")
        if path.is_file():
            items.append(f"{path.relative_to(base).as_posix()}|{path.stat().st_size}|{hashlib.sha256(path.read_bytes()).hexdigest()}")
    return sorted(items)


def inventory_hash(items):
    return hashlib.sha256(json.dumps(sorted(items), separators=(",", ":")).encode()).hexdigest()


def database_hashes(command):
    result = subprocess.run(command, input=STRUCTURED_SNAPSHOT_SQL.encode(), capture_output=True, check=True, timeout=600)
    snapshot = parse_structured_snapshot(result.stdout.decode().splitlines())
    if not all(snapshot.values()):
        raise ValueError("Incomplete database parity inventory")
    for section, count in (("CON", 6), ("IDX", 2)):
        entries = []
        for item in snapshot[section]:
            fields = item.split("|", count)
            fields[-1] = canonicalize_constraint_definition(fields[-1])
            entries.append("|".join(fields))
        snapshot[section] = entries
    return {section: inventory_hash(items) for section, items in snapshot.items()}


def archived_media_hash(command):
    items = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as child:
        try:
            with tarfile.open(fileobj=child.stdout, mode="r|") as archive:
                for member in archive:
                    if member.isdir():
                        continue
                    if not member.isfile():
                        raise ValueError("Unexpected media entry")
                    data = hashlib.file_digest(archive.extractfile(member), "sha256")
                    items.append(f"{PurePosixPath(member.name).as_posix()}|{member.size}|{data.hexdigest()}")
            child.stdout.close()
            if child.wait(timeout=30):
                raise ValueError("Media inventory failed")
        except BaseException:
            child.kill()
            raise
    return inventory_hash(items)


def compare_snapshots(source_snapshot, restored_snapshot, *, source_media=None, restored_media=None):
    """Compare all structural, data, sequence, and media dimensions; return detailed parity report."""
    report = {"raw_differences": {}, "canonical_differences": {}, "matched": True}
    for key in ("TABLE", "DATA", "COL", "TRG", "FN", "SEQ"):
        src_set = sorted(source_snapshot.get(key, []))
        rst_set = sorted(restored_snapshot.get(key, []))
        if src_set != rst_set:
            report["raw_differences"][key] = {
                "only_source": sorted(set(src_set) - set(rst_set)),
                "only_restored": sorted(set(rst_set) - set(src_set)),
            }
            report["canonical_differences"][key] = report["raw_differences"][key]
            report["matched"] = False

    for key, split_count in (("CON", 6), ("IDX", 2)):
        src_items = sorted(source_snapshot.get(key, []))
        rst_items = sorted(restored_snapshot.get(key, []))
        if src_items != rst_items:
            report["raw_differences"][key] = {
                "only_source": sorted(set(src_items) - set(rst_items)),
                "only_restored": sorted(set(rst_items) - set(src_items)),
            }

        def canon_entry(entry, sc=split_count):
            parts = entry.split("|", sc)
            if len(parts) != sc + 1:
                return entry
            parts[sc] = canonicalize_constraint_definition(parts[sc])
            return "|".join(parts)

        src_canon = sorted(canon_entry(item) for item in src_items)
        rst_canon = sorted(canon_entry(item) for item in rst_items)
        if src_canon != rst_canon:
            report["canonical_differences"][key] = {
                "only_source": sorted(set(src_canon) - set(rst_canon)),
                "only_restored": sorted(set(rst_canon) - set(src_canon)),
            }
            report["matched"] = False

    if source_media is not None or restored_media is not None:
        src_m = sorted(source_media or [])
        rst_m = sorted(restored_media or [])
        if src_m != rst_m:
            report["raw_differences"]["MEDIA"] = {
                "only_source": sorted(set(src_m) - set(rst_m)),
                "only_restored": sorted(set(rst_m) - set(src_m)),
            }
            report["canonical_differences"]["MEDIA"] = report["raw_differences"]["MEDIA"]
            report["matched"] = False
    return report


