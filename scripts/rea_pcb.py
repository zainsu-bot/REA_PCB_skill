#!/usr/bin/env python3
"""REA-PCB deterministic patch CLI: verify-upstream, intake, view, import, and gated HARDWARE.md report."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from contextvars import ContextVar

SCHEMA_VERSION = "1.0"

# <SKILL_ROOT>/scripts/rea_pcb.py -> parents[1] is <SKILL_ROOT>
SKILL_ROOT = Path(__file__).resolve().parents[1]
LEXICAL_SKILL_ROOT = Path(os.path.abspath(__file__)).parents[1]
_cache_override = ContextVar("upstream_dir", default=None)


def cache_path(explicit=None, root=SKILL_ROOT):
    value = explicit or _cache_override.get() or os.environ.get("REA_PCB_UPSTREAM_DIR")
    if value:
        return Path(value).expanduser().absolute()
    parent = root.parent
    if any(parent.is_relative_to(p) for p in skill_paths()):
        parent = Path.home() / ".cache"
    return parent / ".rea-pcb-upstream"


def skill_paths():
    return [LEXICAL_SKILL_ROOT, SKILL_ROOT, Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve() / "skills", *(Path.home() / p for p in
            (".agents/skills", ".codex/skills", ".gemini/config", ".claude/skills"))]


def protected_paths():
    return [*skill_paths(), cache_path(), SKILL_ROOT.parent / ".rea-pcb-upstream"]


VALID_GOALS = ("analysis_only", "functional_reproduction", "board_recovery")
VALID_RECOVERY_SCOPES = ("dimensions", "netlist", "layer_copper")
FORBIDDEN_SCOPE_TOKENS = {"1:1", "pixel_1_to_1", "像素级1:1", "像素级 1:1", "exact_1_to_1"}

VALID_SOURCE_TYPES = (
    "photo",
    "measurement",
    "datasheet",
    "firmware",
    "schematic",
    "reference_project",
    "user_statement",
)
VALID_STATUSES = ("verified", "candidate", "inferred", "conflicted")
VALID_PIN1_STATUSES = ("verified", "candidate", "inferred", "unknown")
VALID_SIDES = ("top", "bottom", "edge", "oblique", "n/a", "unknown")
VALID_EVIDENCE_KINDS = ("image", "firmware", "measurement_csv", "datasheet", "schematic", "document", "statement")
VALID_MEAS_MODES = ("voltage", "resistance", "diode", "continuity")
VALID_CLAIM_TYPES = (
    "pin_net",
    "power_rail",
    "rail_value",
    "module_role",
    "interface_pinout",
    "clock_boot",
    "acceptance_criterion",
    "dimension_mm",
    "board_dimension",
    "netlist",
    "layer_copper",
    "ic_pinout_def",
    "general",
)
VALID_DOMAINS = (
    "power_tree",
    "core_ics",
    "external_interfaces",
    "clock_and_boot",
    "acceptance_criteria",
    "dimensions",
    "netlist",
    "layer_copper",
    "general",
)
MANDATORY_FUNCTIONAL_DOMAINS = (
    "power_tree",
    "core_ics",
    "external_interfaces",
    "clock_and_boot",
    "acceptance_criteria",
)

REQUIRED_CSV_COLUMNS = (
    "row_id",
    "mode",
    "probe_a",
    "probe_b",
    "value",
    "unit",
    "condition",
    "note",
)

SUBJECT_PATTERN = re.compile(r"^(target_board|[a-z][a-z0-9_]*:[^\s]+)$")

CONTINUITY_POSITIVE_TOKENS = {"beep", "buzz", "short", "pass", "closed", "true", "yes", "on"}
EMPTY_VALUE_TOKENS = {"", "unknown", "n/a", "na", "null", "none", "-"}
OPEN_LOOP_TOKENS = {"ol", "open", "inf", "infinity", "over_range"}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
FIRMWARE_EXTENSIONS = {".bin", ".hex", ".elf", ".uf2", ".rom", ".img"}
DATASHEET_EXTENSIONS = {".pdf"}
SCHEMATIC_EXTENSIONS = {".schdoc", ".esch2", ".esch", ".sch", ".kicad_sch", ".dsn"}
REFERENCE_PROJECT_EXTENSIONS = {".epro2", ".eprj2", ".eprj3", ".prjpcb", ".kicad_pro", ".pcbdoc", ".epcb2", ".kicad_pcb"}


class ReaPcbError(Exception):
    """Base error with deterministic machine-readable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PathSecurityError(ReaPcbError):
    """Raised when a path escapes --case-dir, hits protected skill dirs, or mutates originals/."""

    def __init__(self, message: str, code: str = "path_security_violation") -> None:
        super().__init__(code, message)


class OriginalImmutabilityError(PathSecurityError):
    """Raised when attempting to overwrite or alter a registered file in originals/."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="original_immutability_violation")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def validate_subject_tag(raw_subject: Any, *, field_name: str = "subject") -> str:
    if not isinstance(raw_subject, str) or not raw_subject.strip():
        raise ReaPcbError("invalid_subject", f"{field_name} must be a non-empty string.")
    cleaned = raw_subject.strip()
    if not SUBJECT_PATTERN.match(cleaned):
        raise ReaPcbError(
            "invalid_subject",
            f"{field_name} '{cleaned}' must be 'target_board' or '<namespace>:<id>' (e.g. 'reference_project:ref_v1').",
        )
    return cleaned


def _norm_parts(path: Path) -> Tuple[str, ...]:
    return tuple(os.path.normcase(p) for p in path.parts)


def _is_subpath_or_equal(child: Path, parent: Path) -> bool:
    cp = _norm_parts(child)
    pp = _norm_parts(parent)
    return len(cp) >= len(pp) and cp[: len(pp)] == pp


def _is_strict_subpath(child: Path, parent: Path) -> bool:
    cp = _norm_parts(child)
    pp = _norm_parts(parent)
    return len(cp) > len(pp) and cp[: len(pp)] == pp


def _paths_overlap(a: Path, b: Path) -> bool:
    return _is_subpath_or_equal(a, b) or _is_subpath_or_equal(b, a)


def resolve_case_dir(raw_case_dir: str) -> Path:
    """Resolve and validate --case-dir against skill repo, global skill mounts, and filesystem roots."""
    if not raw_case_dir or not raw_case_dir.strip():
        raise PathSecurityError("--case-dir must be a non-empty directory path.")

    lex_case = Path(os.path.abspath(raw_case_dir))
    res_case = Path(raw_case_dir).resolve(strict=False)

    if res_case.parent == res_case or lex_case.parent == lex_case:
        raise PathSecurityError(f"Refusing to use filesystem root as --case-dir: '{raw_case_dir}'.")

    for path in protected_paths():
        if _paths_overlap(res_case, path.resolve()) or _paths_overlap(lex_case, path):
            raise PathSecurityError(f"Case directory overlaps protected path '{path}'.")

    if res_case.exists() and not res_case.is_dir():
        raise PathSecurityError(f"--case-dir exists and is not a directory: '{raw_case_dir}'.")

    return res_case


def resolve_safe_write_path(
    case_dir: Path | str,
    target: Path | str,
    *,
    allow_in_originals: bool = False,
) -> Path:
    """Resolve a write path and verify it stays strictly inside case_dir and respects originals/ lock."""
    case_dir = resolve_case_dir(str(case_dir))
    raw_target = Path(target)
    if raw_target.is_absolute():
        candidate = raw_target
    else:
        lex_base = Path(os.path.abspath(str(case_dir)))
        lex_target = Path(os.path.abspath(str(case_dir / raw_target)))
        if not _is_strict_subpath(lex_target, lex_base):
            raise PathSecurityError(f"Relative write path escapes --case-dir: '{target}'.")
        candidate = case_dir / raw_target

    res_target = candidate.resolve(strict=False)
    if not _is_strict_subpath(res_target, case_dir):
        raise PathSecurityError(f"Write target '{target}' resolves outside --case-dir ('{res_target}').")

    if any(_is_subpath_or_equal(res_target, path.resolve()) for path in protected_paths()):
        raise PathSecurityError(f"Write target '{target}' resolves into protected skill directory.")

    originals_dir = (case_dir / "originals").resolve(strict=False)
    if not _is_strict_subpath(originals_dir, case_dir):
        raise PathSecurityError("originals/ inside --case-dir escapes case root via symlink or junction.")

    if not allow_in_originals and _is_subpath_or_equal(res_target, originals_dir):
        raise OriginalImmutabilityError(f"Write target '{target}' cannot point inside protected originals/.")

    return res_target


def sanitize_flat_filename(name: str) -> str:
    cleaned = name.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or ":" in cleaned
        or Path(cleaned).name != cleaned
    ):
        raise PathSecurityError(f"Invalid flat filename: '{name}'.")
    return cleaned


def validate_case_rel_posix(case_dir: Path | str, rel_path: Any, *, field_name: str = "rel_path") -> Path:
    """Validate that a stored path is a clean case-relative POSIX path and resolves inside case_dir."""
    case_dir = resolve_case_dir(str(case_dir))
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ReaPcbError("invalid_rel_path", f"{field_name} must be a non-empty relative POSIX path string.")
    if "\\" in rel_path or ":" in rel_path or rel_path.startswith("/"):
        raise ReaPcbError("invalid_rel_path", f"{field_name} must be a relative POSIX path without drive/backslash: '{rel_path}'.")
    pure = PurePosixPath(rel_path)
    if any(part in {"", ".", ".."} for part in pure.parts):
        raise ReaPcbError("invalid_rel_path", f"{field_name} contains traversal segment: '{rel_path}'.")
    resolved = (case_dir / Path(*pure.parts)).resolve(strict=False)
    if not _is_strict_subpath(resolved, case_dir):
        raise PathSecurityError(f"{field_name} '{rel_path}' escapes --case-dir when resolved.")
    return resolved


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_bytes(case_dir: Path | str, rel_or_path: Path | str, data: bytes) -> Path:
    case_dir = resolve_case_dir(str(case_dir))
    dest = resolve_safe_write_path(case_dir, rel_or_path, allow_in_originals=False)
    parent = dest.parent.resolve(strict=False)
    if parent != case_dir and not _is_strict_subpath(parent, case_dir):
        raise PathSecurityError(f"Parent directory of '{rel_or_path}' escapes --case-dir.")
    dest.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_path_str = tempfile.mkstemp(prefix=".rea_tmp_", dir=str(dest.parent))
    tmp_path = Path(tmp_path_str)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(str(tmp_path), str(dest))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return dest


def atomic_write_json(case_dir: Path | str, rel_or_path: Path | str, payload: Dict[str, Any]) -> Path:
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return atomic_write_bytes(case_dir, rel_or_path, encoded)


def default_dossier(board_name: str) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "board_meta": {
            "board_name": board_name,
            "revision_silkscreen": "unknown",
            "layers": "unknown",
            "orientation_verified": False,
            "high_voltage_hazard": False,
            "safety_notes": "",
            "default_goal": "analysis_only",
            "recovery_scope": [],
            "inner_layer_evidence_ids": [],
            "calibration": {
                "calibrated": False,
                "evidence_ids": [],
                "note": "",
            },
            "dimensions_mm": {
                "width_mm": None,
                "height_mm": None,
                "thickness_mm": None,
                "evidence_ids": [],
            },
        },
        "evidence": [],
        "derived_views": [],
        "measurements": [],
        "components": [],
        "claims": [],
        "unknowns": [],
        "coverage": {},
        "substitutions": [],
    }


def ensure_case_scaffold(case_dir: Path, board_name: Optional[str] = None) -> Tuple[Path, Dict[str, Any]]:
    case_dir.mkdir(parents=True, exist_ok=True)
    orig_dir = resolve_safe_write_path(case_dir, "originals", allow_in_originals=True)
    deriv_dir = resolve_safe_write_path(case_dir, "derived", allow_in_originals=False)
    orig_dir.mkdir(parents=True, exist_ok=True)
    deriv_dir.mkdir(parents=True, exist_ok=True)

    dossier_path = resolve_safe_write_path(case_dir, "hardware-dossier.json", allow_in_originals=False)
    if dossier_path.exists():
        dossier = load_dossier(case_dir)
        if board_name:
            dossier.setdefault("board_meta", {})["board_name"] = board_name
    else:
        dossier = default_dossier(board_name or case_dir.name)
        atomic_write_json(case_dir, "hardware-dossier.json", dossier)
    return dossier_path, dossier


def load_dossier(case_dir: Path | str) -> Dict[str, Any]:
    dossier_path = resolve_safe_write_path(case_dir, "hardware-dossier.json", allow_in_originals=False)
    if not dossier_path.exists():
        raise ReaPcbError("missing_dossier", f"hardware-dossier.json not found in '{case_dir}'.")
    try:
        raw = json.loads(dossier_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReaPcbError("invalid_dossier_json", f"Invalid JSON in hardware-dossier.json: {exc}") from exc
    if not isinstance(raw, dict):
        raise ReaPcbError("invalid_dossier_json", "hardware-dossier.json root must be a JSON object.")
    return raw


def next_prefixed_id(existing_items: Sequence[Dict[str, Any]], key: str, prefix: str) -> str:
    max_num = 0
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    for item in existing_items:
        val = str(item.get(key, ""))
        match = pattern.match(val)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"{prefix}-{max_num + 1:03d}"


def infer_kind_and_source(src_path: Path, kind_arg: Optional[str], source_arg: Optional[str]) -> Tuple[str, str]:
    ext = src_path.suffix.lower()
    if kind_arg:
        kind = kind_arg
    elif ext in IMAGE_EXTENSIONS:
        kind = "image"
    elif ext == ".csv":
        kind = "measurement_csv"
    elif ext in FIRMWARE_EXTENSIONS:
        kind = "firmware"
    elif ext in DATASHEET_EXTENSIONS:
        kind = "datasheet"
    elif ext in SCHEMATIC_EXTENSIONS:
        kind = "schematic"
    else:
        kind = "document"

    if kind not in VALID_EVIDENCE_KINDS:
        raise ReaPcbError("invalid_kind", f"Unsupported evidence kind: '{kind}'.")

    default_source_map = {
        "image": "photo",
        "measurement_csv": "measurement",
        "firmware": "firmware",
        "datasheet": "datasheet",
        "schematic": "schematic",
        "document": "reference_project" if ext in REFERENCE_PROJECT_EXTENSIONS and not kind_arg else "user_statement",
        "statement": "user_statement",
    }
    source_type = source_arg or default_source_map[kind]
    if source_type not in VALID_SOURCE_TYPES:
        raise ReaPcbError("invalid_source_type", f"Unsupported source_type: '{source_type}'.")
    return kind, source_type


def lock_file_into_originals(
    case_dir: Path,
    dossier: Dict[str, Any],
    src_file_raw: str,
    dest_name: Optional[str] = None,
) -> Tuple[str, str, int, bool]:
    """Copy a file into originals/ via exclusive creation, or verify identical hash without overwriting."""
    src_path = Path(src_file_raw).resolve(strict=False)
    if not src_path.exists() or not src_path.is_file():
        raise ReaPcbError("missing_input_file", f"Source file does not exist: '{src_file_raw}'.")

    fname = sanitize_flat_filename(dest_name or src_path.name)
    originals_dir = resolve_safe_write_path(case_dir, "originals", allow_in_originals=True)
    dest_path = resolve_safe_write_path(case_dir, Path("originals") / fname, allow_in_originals=True)
    if dest_path.parent != originals_dir:
        raise PathSecurityError("Destination in originals/ must be flat inside originals/.")

    src_bytes = src_path.read_bytes()
    src_sha = sha256_bytes(src_bytes)
    size_bytes = len(src_bytes)
    rel_posix = f"originals/{fname}"

    for entry in dossier.get("evidence", []):
        if entry.get("rel_path") == rel_posix:
            if entry.get("sha256") != src_sha:
                raise OriginalImmutabilityError(
                    f"Refusing to overwrite registered original '{rel_posix}' with different SHA-256."
                )

    if dest_path.exists():
        disk_sha = sha256_file(dest_path)
        if disk_sha != src_sha:
            raise OriginalImmutabilityError(
                f"Refusing to overwrite existing '{rel_posix}' in originals/ (disk SHA-256 differs)."
            )
        return rel_posix, src_sha, size_bytes, True

    originals_dir.mkdir(parents=True, exist_ok=True)
    with open(dest_path, "xb") as fh:
        fh.write(src_bytes)
    return rel_posix, src_sha, size_bytes, False


def parse_layers_arg(raw_layers: str) -> int | str:
    val = raw_layers.strip().lower()
    if val == "unknown":
        return "unknown"
    try:
        parsed = int(val)
    except ValueError as exc:
        raise ReaPcbError("invalid_layers", f"--layers must be a positive integer or 'unknown', got '{raw_layers}'.") from exc
    if parsed < 1:
        raise ReaPcbError("invalid_layers", f"--layers must be >= 1, got {parsed}.")
    return parsed


def parse_recovery_scope_arg(raw_scope: str) -> List[str]:
    items = [tok.strip() for tok in raw_scope.split(",") if tok.strip()]
    for tok in items:
        if tok.lower() in FORBIDDEN_SCOPE_TOKENS or "1:1" in tok:
            raise ReaPcbError(
                "invalid_recovery_scope",
                f"Pseudo-concept '{tok}' is forbidden in recovery_scope; use dimensions, netlist, or layer_copper.",
            )
        if tok not in VALID_RECOVERY_SCOPES:
            raise ReaPcbError(
                "invalid_recovery_scope",
                f"Unsupported recovery_scope '{tok}'. Allowed: {', '.join(VALID_RECOVERY_SCOPES)}.",
            )
    deduped: List[str] = []
    for tok in items:
        if tok not in deduped:
            deduped.append(tok)
    return deduped


# ---------------------------------------------------------------------------
# Subcommand 0: verify-upstream
# ---------------------------------------------------------------------------


def upstream_specs(path):
    try:
        specs = json.loads(path.read_bytes())["repos"]
        if not isinstance(specs, list) or not specs:
            raise ValueError("empty dependency list")
        names = set()
        for spec in specs:
            name = spec["name"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name.casefold() in names:
                raise ValueError(f"invalid or duplicate dependency {name}")
            names.add(name.casefold())
            if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+\.git", spec["repo_url"]):
                raise ValueError(f"invalid repository URL for {name}")
            for key in ("required_files", "sparse_paths"):
                if not isinstance(spec[key], list):
                    raise ValueError(key)
            for rel in [spec["license_rel_path"], spec["skill_entry_rel_path"], *spec["required_files"],
                        *(f.removeprefix("/") for f in spec["sparse_paths"])]:
                if not rel or any(part in ("", ".", "..", ".git") for part in rel.split("/")) or re.search(r"[:\\*?]", rel):
                    raise ValueError(f"invalid dependency path: {rel}")
        return specs
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReaPcbError("invalid_upstream_manifest", f"{path}: {exc}") from exc


def upstream_git(folder, *args):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(folder), *args],
                                   stderr=subprocess.PIPE, text=True, encoding="utf8", timeout=120).strip()


def inspect_checkout(folder, spec):
    """Verify selected files against the current commit, never a bundled version pin."""
    issues = []
    def issue(code, message):
        issues.append(dict(repo=spec["name"], code=code, message=message))

    if (not (folder / ".git").is_dir() or folder.resolve() != folder
            or (folder / ".git").resolve() != folder / ".git"):
        issue("missing_upstream_repo", str(folder))
        return None, issues
    head = upstream_git(folder, "rev-parse", "--verify", "HEAD^{commit}")
    if upstream_git(folder, "remote", "get-url", "origin") != spec["repo_url"]:
        issue("origin_mismatch", str(folder))
    status = upstream_git(folder, "status", "--porcelain", "--untracked-files=all")
    if status:
        issue("dirty_worktree", status)
    paths = [f.lstrip("/") for f in spec["sparse_paths"]]
    tree = upstream_git(folder, "ls-tree", "-rz", head, "--", *paths)
    expected = {}
    for row in tree.split("\0"):
        if not row:
            continue
        meta, rel = row.split("\t", 1)
        mode, kind, oid = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            issue("unsupported_upstream_entry", rel)
        expected[rel] = oid
    for rel in [spec["license_rel_path"], spec["skill_entry_rel_path"], *spec["required_files"]]:
        f = folder / rel
        if rel not in expected or f.resolve() != f or not f.is_file() or not f.stat().st_size:
            issue("missing_required_file", rel)
    actual = set()
    for root, dirs, files in os.walk(folder):
        for d in dirs.copy():
            child = Path(root) / d
            if child == folder / ".git":
                dirs.remove(d)
            elif child.resolve() != child:
                dirs.remove(d)
                issue("unexpected_extra_file", str(child))
        for name in files:
            f = Path(root) / name
            rel = f.relative_to(folder).as_posix()
            if f.resolve() != f or rel not in expected:
                issue("unexpected_extra_file", rel)
            else:
                actual.add(rel)
    for rel in sorted(set(expected) - actual):
        issue("missing_tracked_file", rel)
    # Read all selected Git blobs in one process, including files hidden by skip-worktree.
    blobs = subprocess.run(["git", "-C", str(folder), "cat-file", "--batch"],
                           input="".join(f"{oid}\n" for oid in expected.values()).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120).stdout
    offset = 0
    hashes = {}
    for rel, oid in expected.items():
        end = blobs.index(b"\n", offset)
        size = int(blobs[offset:end].split()[2])
        original = blobs[end+1:end+1+size]
        offset = end + size + 2
        if rel in actual:
            content = (folder / rel).read_bytes()
            if content != original and (b"\x00" in original or content != original.replace(b"\n", b"\r\n")):
                issue("sha256_mismatch", rel)
            hashes[rel] = hashlib.sha256(content).hexdigest()
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    record = dict(name=spec["name"], repo_url=spec["repo_url"], commit_sha=head,
                  checked_files=len(hashes), files_sha256=digest)
    return record, issues


def cmd_verify_upstream(args):
    root = Path(args.repo_root).resolve() if args.repo_root else SKILL_ROOT
    manifest = Path(args.manifest).resolve() if args.manifest else root / "upstream.json"
    specs = upstream_specs(manifest)
    cache = cache_path(args.upstream_dir, root).resolve()
    issues, verified = [], []
    if not cache.is_dir():
        issues.append(dict(repo="upstream", code="missing_upstream_dir", message=str(cache)))
    else:
        names = {spec["name"] for spec in specs}
        for path in cache.iterdir():
            if path.name not in names:
                issues.append(dict(repo=path.name, code="unexpected_upstream_entry", message=str(path)))
        for spec in specs:
            try:
                record, errors = inspect_checkout(cache / spec["name"], spec)
                issues.extend(errors)
                if not errors:
                    verified.append(record)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                issues.append(dict(repo=spec["name"], code="checkout_error", message=str(exc)))
    return int(bool(issues)), dict(ok=not issues, action="verify-upstream", manifest=str(manifest),
                                  verified_repos=verified, issues=issues)


# ---------------------------------------------------------------------------
# Subcommand 1: intake
# ---------------------------------------------------------------------------


def cmd_intake(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    case_dir = resolve_case_dir(args.case_dir)
    _, dossier = ensure_case_scaffold(case_dir, board_name=args.board_name)
    meta = dossier.setdefault("board_meta", {})

    if args.board_name:
        meta["board_name"] = args.board_name
    if args.revision is not None:
        meta["revision_silkscreen"] = args.revision.strip() or "unknown"
    if args.layers is not None:
        meta["layers"] = parse_layers_arg(args.layers)
    if args.goal is not None:
        if args.goal not in VALID_GOALS:
            raise ReaPcbError("invalid_goal", f"Unsupported --goal '{args.goal}'.")
        meta["default_goal"] = args.goal
    if args.recovery_scope is not None:
        meta["recovery_scope"] = parse_recovery_scope_arg(args.recovery_scope)
    if args.high_voltage_hazard:
        meta["high_voltage_hazard"] = True

    scale_val: Optional[float] = None
    if args.scale_mm_per_px is not None:
        if not math.isfinite(args.scale_mm_per_px) or args.scale_mm_per_px <= 0.0:
            raise ReaPcbError("invalid_scale", "--scale-mm-per-px must be a finite positive number.")
        scale_val = float(args.scale_mm_per_px)

    subject_tag = validate_subject_tag(args.subject or "target_board", field_name="--subject")

    if not args.file:
        atomic_write_json(case_dir, "hardware-dossier.json", dossier)
        return 0, {
            "ok": True,
            "action": "intake_init",
            "case_dir": str(case_dir),
            "board_name": meta.get("board_name"),
            "evidence_count": len(dossier.get("evidence", [])),
        }

    src_path = Path(args.file)
    kind, source_type = infer_kind_and_source(src_path, args.kind, args.source_type)
    side = args.side if args.side is not None else ("unknown" if kind == "image" else "n/a")
    if side not in VALID_SIDES:
        raise ReaPcbError("invalid_side", f"Unsupported --side '{side}'.")

    width_px: Optional[int] = None
    height_px: Optional[int] = None
    image_format: Optional[str] = None
    if kind == "image":
        if not src_path.exists() or not src_path.is_file():
            raise ReaPcbError("missing_input_file", f"Source image does not exist: '{args.file}'.")
        from PIL import Image
        try:
            with Image.open(src_path) as img_verify:
                img_verify.verify()
            with Image.open(src_path) as img:
                width_px, height_px = img.size
                image_format = img.format
        except Exception as exc:
            raise ReaPcbError("invalid_image", f"Failed to decode image '{args.file}': {exc}") from exc

    rel_posix, file_sha, size_bytes, disk_reused = lock_file_into_originals(
        case_dir, dossier, args.file, dest_name=args.dest_name
    )

    existing_entry: Optional[Dict[str, Any]] = None
    for entry in dossier.get("evidence", []):
        if entry.get("rel_path") == rel_posix and entry.get("sha256") == file_sha:
            existing_entry = entry
            break

    if existing_entry is not None:
        ev_id = existing_entry["evidence_id"]
        reused_entry = True
    else:
        ev_id = next_prefixed_id(dossier.setdefault("evidence", []), "evidence_id", "EV")
        record: Dict[str, Any] = {
            "evidence_id": ev_id,
            "kind": kind,
            "source_type": source_type,
            "subject": subject_tag,
            "rel_path": rel_posix,
            "sha256": file_sha,
            "size_bytes": size_bytes,
            "side": side,
            "width_px": width_px,
            "height_px": height_px,
            "image_format": image_format,
            "scale_mm_per_px": scale_val,
            "calibration_note": args.calibration_note or "",
            "recorded_at": utc_now_iso(),
            "note": args.note or "",
        }
        dossier["evidence"].append(record)
        reused_entry = False

    if scale_val is not None and subject_tag == "target_board":
        cal = meta.setdefault("calibration", {"calibrated": False, "evidence_ids": [], "note": ""})
        cal["calibrated"] = True
        if ev_id not in cal.setdefault("evidence_ids", []):
            cal["evidence_ids"].append(ev_id)
        if args.calibration_note:
            cal["note"] = args.calibration_note

    atomic_write_json(case_dir, "hardware-dossier.json", dossier)
    return 0, {
        "ok": True,
        "action": "intake",
        "case_dir": str(case_dir),
        "evidence_id": ev_id,
        "subject": existing_entry.get("subject", subject_tag) if existing_entry else subject_tag,
        "rel_path": rel_posix,
        "sha256": file_sha,
        "size_bytes": size_bytes,
        "kind": kind,
        "source_type": source_type,
        "side": side,
        "width_px": width_px,
        "height_px": height_px,
        "scale_mm_per_px": scale_val,
        "reused": bool(disk_reused and reused_entry),
    }


# ---------------------------------------------------------------------------
# Subcommand 2: view & coordinate mapping
# ---------------------------------------------------------------------------


def map_view_px_to_original(
    vx: float,
    vy: float,
    coord_mapping: Dict[str, Any],
) -> Tuple[float, float]:
    """Invert (crop -> clockwise rotate -> horizontal mirror) from derived view pixel back to original EV pixel."""
    crop = coord_mapping["crop_xywh"]
    cx, cy, cw, ch = int(crop[0]), int(crop[1]), int(crop[2]), int(crop[3])
    rot = int(coord_mapping["rotate_cw_deg"])
    mirror_h = bool(coord_mapping["mirror_h"])
    out_w = int(coord_mapping["output_size_px"][0])

    u2 = (out_w - 1 - vx) if mirror_h else vx
    v2 = vy

    if rot == 0:
        u1, v1 = u2, v2
    elif rot == 90:
        u1, v1 = v2, (ch - 1 - u2)
    elif rot == 180:
        u1, v1 = (cw - 1 - u2), (ch - 1 - v2)
    elif rot == 270:
        u1, v1 = (cw - 1 - v2), u2
    else:
        raise ReaPcbError("invalid_rotation", f"Unsupported rotation angle: {rot}")

    return (cx + u1, cy + v1)


def map_original_px_to_view(
    ox: float,
    oy: float,
    coord_mapping: Dict[str, Any],
) -> Tuple[float, float]:
    """Forward map original EV pixel into derived view pixel."""
    crop = coord_mapping["crop_xywh"]
    cx, cy, cw, ch = int(crop[0]), int(crop[1]), int(crop[2]), int(crop[3])
    rot = int(coord_mapping["rotate_cw_deg"])
    mirror_h = bool(coord_mapping["mirror_h"])
    out_w = int(coord_mapping["output_size_px"][0])

    u1 = ox - cx
    v1 = oy - cy
    if rot == 0:
        u2, v2 = u1, v1
    elif rot == 90:
        u2, v2 = (ch - 1 - v1), u1
    elif rot == 180:
        u2, v2 = (cw - 1 - u1), (ch - 1 - v1)
    elif rot == 270:
        u2, v2 = v1, (cw - 1 - u1)
    else:
        raise ReaPcbError("invalid_rotation", f"Unsupported rotation angle: {rot}")

    u3 = (out_w - 1 - u2) if mirror_h else u2
    return (u3, v2)


def parse_crop_arg(raw_crop: str, orig_w: int, orig_h: int) -> List[int]:
    parts = [p.strip() for p in raw_crop.split(",")]
    if len(parts) != 4:
        raise ReaPcbError("invalid_crop", "--crop expects 'x,y,w,h' integers.")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError as exc:
        raise ReaPcbError("invalid_crop", "--crop values must be integers.") from exc
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > orig_w or y + h > orig_h:
        raise ReaPcbError(
            "crop_out_of_bounds",
            f"Crop ({x},{y},{w},{h}) exceeds original image bounds ({orig_w}x{orig_h}).",
        )
    return [x, y, w, h]


def parse_grid_arg(raw_grid: str) -> Tuple[int, int]:
    match = re.match(r"^(\d+)x(\d+)$", raw_grid.strip().lower())
    if not match:
        raise ReaPcbError("invalid_grid", "--grid expects '<rows>x<cols>', e.g. '8x8'.")
    rows, cols = int(match.group(1)), int(match.group(2))
    if not (1 <= rows <= 26 and 1 <= cols <= 99):
        raise ReaPcbError("invalid_grid", "--grid rows must be 1..26 (A..Z) and cols 1..99.")
    return rows, cols


def parse_measure_span(raw_span: str, out_w: int, out_h: int) -> Tuple[int, int, int, int]:
    parts = [p.strip() for p in raw_span.split(",")]
    if len(parts) != 4:
        raise ReaPcbError("invalid_measure_mm", "--measure-mm expects 'x1,y1,x2,y2' in derived view pixels.")
    try:
        x1, y1, x2, y2 = (int(p) for p in parts)
    except ValueError as exc:
        raise ReaPcbError("invalid_measure_mm", "--measure-mm coordinates must be integers.") from exc
    if not (0 <= x1 < out_w and 0 <= x2 < out_w and 0 <= y1 < out_h and 0 <= y2 < out_h):
        raise ReaPcbError(
            "measure_out_of_bounds",
            f"--measure-mm ({x1},{y1})->({x2},{y2}) outside view bounds ({out_w}x{out_h}).",
        )
    return x1, y1, x2, y2


def cmd_view(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    case_dir = resolve_case_dir(args.case_dir)
    dossier = load_dossier(case_dir)

    ev_entry: Optional[Dict[str, Any]] = None
    for item in dossier.get("evidence", []):
        if item.get("evidence_id") == args.evidence_id:
            ev_entry = item
            break
    if ev_entry is None:
        raise ReaPcbError("unknown_evidence_id", f"Evidence ID '{args.evidence_id}' not found in dossier.")
    if ev_entry.get("kind") != "image":
        raise ReaPcbError("not_an_image", f"Evidence '{args.evidence_id}' has kind='{ev_entry.get('kind')}', expected 'image'.")

    img_path = validate_case_rel_posix(case_dir, ev_entry.get("rel_path"), field_name="evidence.rel_path")
    if not img_path.exists():
        raise ReaPcbError("missing_original_file", f"Registered image missing on disk: '{ev_entry.get('rel_path')}'.")
    if sha256_file(img_path) != ev_entry.get("sha256"):
        raise ReaPcbError("tampered_original", f"SHA-256 mismatch on registered original '{ev_entry.get('rel_path')}'.")

    scale_mm = ev_entry.get("scale_mm_per_px")
    wants_mm = bool(args.annotate_mm or args.measure_mm)
    if wants_mm and (scale_mm is None or not isinstance(scale_mm, (int, float)) or scale_mm <= 0):
        raise ReaPcbError(
            "uncalibrated_scale_mm",
            f"Evidence '{args.evidence_id}' has no calibrated scale_mm_per_px; refusing to output millimeter annotations.",
        )

    if args.rotate not in (0, 90, 180, 270):
        raise ReaPcbError("invalid_rotation", "--rotate must be one of 0, 90, 180, 270.")
    if not math.isfinite(args.contrast) or args.contrast <= 0:
        raise ReaPcbError("invalid_contrast", "--contrast must be a finite positive number.")

    from PIL import Image, ImageDraw, ImageEnhance, ImageFont
    with Image.open(img_path) as raw_img:
        img = raw_img.convert("RGB")
        orig_w, orig_h = img.size

    crop_xywh = parse_crop_arg(args.crop, orig_w, orig_h) if args.crop else [0, 0, orig_w, orig_h]
    cx, cy, cw, ch = crop_xywh
    if crop_xywh != [0, 0, orig_w, orig_h]:
        img = img.crop((cx, cy, cx + cw, cy + ch))

    if args.rotate == 90:
        img = img.transpose(Image.Transpose.ROTATE_270)
    elif args.rotate == 180:
        img = img.transpose(Image.Transpose.ROTATE_180)
    elif args.rotate == 270:
        img = img.transpose(Image.Transpose.ROTATE_90)

    if args.mirror_h:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    if abs(args.contrast - 1.0) > 1e-6:
        img = ImageEnhance.Contrast(img).enhance(args.contrast)

    out_w, out_h = img.size
    coord_mapping: Dict[str, Any] = {
        "original_size_px": [orig_w, orig_h],
        "crop_xywh": crop_xywh,
        "rotate_cw_deg": args.rotate,
        "mirror_h": bool(args.mirror_h),
        "output_size_px": [out_w, out_h],
        "grid": None,
        "grid_cells": {},
    }

    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    if args.grid:
        rows, cols = parse_grid_arg(args.grid)
        coord_mapping["grid"] = f"{rows}x{cols}"
        for r in range(rows):
            vy0 = int(round(r * out_h / rows))
            vy1 = max(vy0, int(round((r + 1) * out_h / rows)) - 1)
            if r > 0:
                draw.line([(0, vy0), (out_w - 1, vy0)], fill=(255, 220, 0), width=1)
            for c in range(cols):
                vx0 = int(round(c * out_w / cols))
                vx1 = max(vx0, int(round((c + 1) * out_w / cols)) - 1)
                if r == 0 and c > 0:
                    draw.line([(vx0, 0), (vx0, out_h - 1)], fill=(255, 220, 0), width=1)

                cell_label = f"{chr(65 + r)}{c + 1}"
                draw.text((vx0 + 3, vy0 + 2), cell_label, fill=(255, 255, 0), font=font)

                corners_orig = [
                    map_view_px_to_original(vx0, vy0, coord_mapping),
                    map_view_px_to_original(vx1, vy0, coord_mapping),
                    map_view_px_to_original(vx0, vy1, coord_mapping),
                    map_view_px_to_original(vx1, vy1, coord_mapping),
                ]
                xs = [int(round(pt[0])) for pt in corners_orig]
                ys = [int(round(pt[1])) for pt in corners_orig]
                center_orig = map_view_px_to_original((vx0 + vx1) / 2.0, (vy0 + vy1) / 2.0, coord_mapping)
                coord_mapping["grid_cells"][cell_label] = {
                    "view_bbox_px": [vx0, vy0, vx1, vy1],
                    "orig_bbox_px": [min(xs), min(ys), max(xs), max(ys)],
                    "orig_center_px": [round(center_orig[0], 2), round(center_orig[1], 2)],
                }

    mm_info: Optional[Dict[str, Any]] = None
    if wants_mm and scale_mm is not None:
        scale_f = float(scale_mm)
        mm_info = {
            "scale_mm_per_px": scale_f,
            "view_width_mm": round(out_w * scale_f, 4),
            "view_height_mm": round(out_h * scale_f, 4),
            "span_mm": None,
        }
        draw.text(
            (4, max(0, out_h - 14)),
            f"{mm_info['view_width_mm']:.2f}x{mm_info['view_height_mm']:.2f} mm",
            fill=(0, 255, 255),
            font=font,
        )
        if args.measure_mm:
            x1, y1, x2, y2 = parse_measure_span(args.measure_mm, out_w, out_h)
            dist_px = math.hypot(x2 - x1, y2 - y1)
            dist_mm = round(dist_px * scale_f, 4)
            mm_info["span_mm"] = {
                "view_points_px": [x1, y1, x2, y2],
                "distance_px": round(dist_px, 4),
                "distance_mm": dist_mm,
            }
            draw.line([(x1, y1), (x2, y2)], fill=(0, 255, 255), width=2)
            draw.text(((x1 + x2) // 2 + 3, (y1 + y2) // 2 + 2), f"{dist_mm:.2f} mm", fill=(0, 255, 255), font=font)

    view_id = next_prefixed_id(dossier.setdefault("derived_views", []), "view_id", "VW")
    out_fname = sanitize_flat_filename(args.out_name) if args.out_name else f"{view_id}_{args.evidence_id}.png"
    rel_out = f"derived/{out_fname}"
    dest_path = resolve_safe_write_path(case_dir, rel_out, allow_in_originals=False)
    derived_dir = resolve_safe_write_path(case_dir, "derived", allow_in_originals=False)
    if dest_path.parent != derived_dir:
        raise PathSecurityError("Derived view output must stay directly under derived/.")
    derived_dir.mkdir(parents=True, exist_ok=True)

    fd, tmp_str = tempfile.mkstemp(prefix=".rea_view_", suffix=".png", dir=str(derived_dir))
    os.close(fd)
    tmp_path = Path(tmp_str)
    try:
        img.save(tmp_path, format="PNG")
        os.replace(str(tmp_path), str(dest_path))
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    out_sha = sha256_file(dest_path)
    view_record: Dict[str, Any] = {
        "view_id": view_id,
        "parent_evidence_id": args.evidence_id,
        "rel_path": rel_out,
        "sha256": out_sha,
        "operations": {
            "crop_xywh": crop_xywh,
            "rotate_cw_deg": args.rotate,
            "mirror_h": bool(args.mirror_h),
            "contrast": float(args.contrast),
            "grid": coord_mapping["grid"],
            "annotate_mm": bool(args.annotate_mm),
            "measure_mm": args.measure_mm,
        },
        "output_size_px": [out_w, out_h],
        "scale_mm_per_px": float(scale_mm) if scale_mm is not None else None,
        "dimensions_mm": mm_info,
        "coord_mapping": coord_mapping,
        "created_at": utc_now_iso(),
        "note": args.note or "",
    }
    dossier["derived_views"].append(view_record)
    atomic_write_json(case_dir, "hardware-dossier.json", dossier)

    return 0, {
        "ok": True,
        "action": "view",
        "case_dir": str(case_dir),
        "view_id": view_id,
        "parent_evidence_id": args.evidence_id,
        "rel_path": rel_out,
        "sha256": out_sha,
        "output_size_px": [out_w, out_h],
        "grid": coord_mapping["grid"],
        "dimensions_mm": mm_info,
    }


# ---------------------------------------------------------------------------
# Subcommand 3: import (standard measurement CSV)
# ---------------------------------------------------------------------------


def parse_measurement_value(raw_val: str, mode: str) -> Tuple[float | str, List[str]]:
    trimmed = raw_val.strip()
    lower = trimmed.lower()
    flags: List[str] = []

    if lower in EMPTY_VALUE_TOKENS:
        return "unknown", flags

    if lower in OPEN_LOOP_TOKENS:
        return "OL", flags

    if mode == "continuity" and lower in CONTINUITY_POSITIVE_TOKENS:
        flags.append("parallel_or_low_ohm_check_required")
        return lower, flags

    try:
        numeric = float(trimmed)
    except ValueError as exc:
        raise ReaPcbError(
            "invalid_measurement_value",
            f"Cannot parse measurement value '{raw_val}' for mode='{mode}'.",
        ) from exc

    if not math.isfinite(numeric):
        raise ReaPcbError("invalid_measurement_value", f"Non-finite measurement value '{raw_val}'.")

    if mode == "continuity" and numeric <= 50.0:
        flags.append("parallel_or_low_ohm_check_required")

    return numeric, flags


def low_resistance(row: Dict[str, Any]) -> bool:
    value = row.get("value")
    if row.get("mode") != "resistance" or type(value) not in (int, float):
        return False
    unit = str(row.get("unit", "")).strip()
    if unit.startswith("m") and unit[1:].casefold() in {"ω", "ohm", "ohms"}:
        value /= 1000
    elif unit.casefold() not in {"ω", "ohm", "ohms"}:
        return False
    return 0 <= value <= 1


def bare_board_link(row: Dict[str, Any]) -> bool:
    return str(row.get("condition", "")).strip().lower() == "bare_board" and low_resistance(row)


def read_measurement_rows(src_csv: Path) -> List[Dict[str, Any]]:
    csv_text = src_csv.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(csv_text.splitlines())
    if reader.fieldnames is None:
        raise ReaPcbError("empty_csv", "Measurement CSV has no header row.")

    actual_cols = [c.strip() for c in reader.fieldnames]
    missing_cols = [col for col in REQUIRED_CSV_COLUMNS if col not in actual_cols]
    if missing_cols:
        raise ReaPcbError(
            "invalid_csv_columns",
            f"Measurement CSV missing required columns: {', '.join(missing_cols)}.",
        )

    parsed_rows: List[Dict[str, Any]] = []
    seen_row_ids: Set[str] = set()
    for line_idx, raw_row in enumerate(reader, start=2):
        row = {(k.strip() if k else ""): (v.strip() if isinstance(v, str) else "") for k, v in raw_row.items()}
        if not any(row.values()):
            continue
        row_id = row.get("row_id", "")
        mode = row.get("mode", "").lower()
        probe_a = row.get("probe_a", "")
        probe_b = row.get("probe_b", "")
        if not row_id or not probe_a or not probe_b:
            raise ReaPcbError(
                "invalid_csv_row",
                f"CSV line {line_idx}: row_id, probe_a, and probe_b must all be non-empty.",
            )
        if row_id in seen_row_ids:
            raise ReaPcbError("duplicate_csv_row_id", f"CSV line {line_idx}: duplicate row_id '{row_id}'.")
        seen_row_ids.add(row_id)

        if mode not in VALID_MEAS_MODES:
            raise ReaPcbError(
                "invalid_measurement_mode",
                f"CSV line {line_idx}: unsupported mode '{mode}' (expected {', '.join(VALID_MEAS_MODES)}).",
            )

        val_parsed, flags = parse_measurement_value(row.get("value", ""), mode)
        parsed_rows.append(
            {
                "row_id": row_id,
                "mode": mode,
                "probe_a": probe_a,
                "probe_b": probe_b,
                "value": val_parsed,
                "raw_value": row.get("value", ""),
                "unit": row.get("unit", ""),
                "condition": row.get("condition", ""),
                "note": row.get("note", ""),
                "flags": flags,
            }
        )

    if not parsed_rows:
        raise ReaPcbError("empty_csv", "Measurement CSV contains zero measurement rows.")
    return parsed_rows


def cmd_import(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    case_dir = resolve_case_dir(args.case_dir)
    _, dossier = ensure_case_scaffold(case_dir)
    subject_tag = validate_subject_tag(args.subject or "target_board", field_name="--subject")
    src_csv = Path(args.csv).resolve(strict=False)
    if not src_csv.is_file():
        raise ReaPcbError("missing_input_file", f"Measurement CSV does not exist: '{args.csv}'.")
    parsed_rows = read_measurement_rows(src_csv)

    rel_posix, csv_sha, size_bytes, _ = lock_file_into_originals(
        case_dir, dossier, args.csv, dest_name=args.dest_name
    )

    ev_entry: Optional[Dict[str, Any]] = None
    for entry in dossier.get("evidence", []):
        if entry.get("rel_path") == rel_posix and entry.get("sha256") == csv_sha:
            ev_entry = entry
            break

    if ev_entry is None:
        ev_id = next_prefixed_id(dossier.setdefault("evidence", []), "evidence_id", "EV")
        ev_entry = {
            "evidence_id": ev_id,
            "kind": "measurement_csv",
            "source_type": "measurement",
            "subject": subject_tag,
            "rel_path": rel_posix,
            "sha256": csv_sha,
            "size_bytes": size_bytes,
            "side": "n/a",
            "width_px": None,
            "height_px": None,
            "image_format": None,
            "scale_mm_per_px": None,
            "calibration_note": "",
            "recorded_at": utc_now_iso(),
            "note": args.note or "",
        }
        dossier["evidence"].append(ev_entry)
    else:
        ev_id = ev_entry["evidence_id"]
        subject_tag = str(ev_entry.get("subject", subject_tag))

    existing_keys = {(m.get("evidence_id"), m.get("row_id")) for m in dossier.get("measurements", [])}
    added_ids: List[str] = []
    flagged_count = 0
    unknown_count = 0

    for item in parsed_rows:
        if "parallel_or_low_ohm_check_required" in item["flags"]:
            flagged_count += 1
        if item["value"] == "unknown":
            unknown_count += 1
        if (ev_id, item["row_id"]) in existing_keys:
            continue
        meas_id = next_prefixed_id(dossier.setdefault("measurements", []), "meas_id", "MS")
        record = {"meas_id": meas_id, "evidence_id": ev_id, "subject": subject_tag, **item}
        record["net_merge_allowed_alone"] = bare_board_link(item)
        dossier["measurements"].append(record)
        added_ids.append(meas_id)

    atomic_write_json(case_dir, "hardware-dossier.json", dossier)
    return 0, {
        "ok": True,
        "action": "import",
        "case_dir": str(case_dir),
        "evidence_id": ev_id,
        "subject": subject_tag,
        "rel_path": rel_posix,
        "sha256": csv_sha,
        "rows_parsed": len(parsed_rows),
        "measurements_added": added_ids,
        "unknown_value_rows": unknown_count,
        "continuity_flagged_rows": flagged_count,
    }


# ---------------------------------------------------------------------------
# Subcommand 4: report (dossier validation, subject isolation & gate rendering)
# ---------------------------------------------------------------------------


def reconstruct_netlist(claims, measurements, components=()):
    parent = {}
    quarantine = []
    pending_resistance = []

    def root(node):
        parent.setdefault(node, node)
        while node != parent[node]:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def join(left, right):
        if left and right:
            a, b = sorted((root(left), root(right)))
            parent[b] = a

    named = set()
    claim_pins = set()
    for c in claims:
        if (c.get("subject"), c.get("claim_type"), c.get("status")) == ("target_board", "pin_net", "verified"):
            if c.get("component_id") and c.get("pin") is not None:
                pin = f"{c['component_id']}.{c['pin']}"
                if c.get("net"):
                    named.add(c["net"])
                    claim_pins.add(pin)
                    join(pin, c["net"])

    for m in measurements:
        if m.get("subject") != "target_board":
            continue
        a, b = m.get("probe_a"), m.get("probe_b")
        if m.get("mode") == "continuity" and "parallel_or_low_ohm_check_required" in m.get("flags", []):
            quarantine.append({k: m.get(k) for k in ("meas_id", "probe_a", "probe_b")})
        if bare_board_link(m):
            join(a, b)
        elif low_resistance(m):
            pending_resistance.append({k: m.get(k) for k in ("meas_id", "probe_a", "probe_b", "value", "unit")})

    groups = {}
    for node in sorted(parent):
        groups.setdefault(root(node), []).append(node)
    net_groups = sorted(groups.values())
    nets = {}
    auto_id = 1
    reserved = set(parent)
    for group in net_groups:
        pins = [n for n in group if n in claim_pins or
                (n not in named and re.fullmatch(r"[A-Za-z]+[0-9]+[A-Za-z]*\.[A-Za-z0-9_-]+", n))]
        if not pins:
            continue
        labels = sorted(named.intersection(group)) or sorted(set(group) - set(pins))
        if labels:
            name = labels[0]
        else:
            while f"AUTO_NET_{auto_id}" in reserved:
                auto_id += 1
            name = f"AUTO_NET_{auto_id}"
            auto_id += 1
        nets[name] = pins
    parts = {c["comp_id"]: {"Value": c.get("Value", c.get("value", "")),
                            "Manufacturer Part": c.get("part_number", ""), "part_number": c.get("part_number", ""),
                            "package": c.get("package", ""), "status": c.get("status", "")}
             for c in components if c.get("comp_id")}
    return {"parts": parts, "nets": nets, "net_groups": net_groups,
            "quarantined_continuity_pairs": sorted(quarantine, key=lambda pair: str(pair["meas_id"])),
            "unconfirmed_resistance_pairs": pending_resistance}


def validate_and_evaluate(
    case_dir: Path,
    dossier: Dict[str, Any],
    goal: str,
    gate: Optional[str],
) -> Dict[str, Any]:
    integrity_errors: List[Dict[str, str]] = []
    gate_blockers: List[Dict[str, str]] = []
    warnings: List[str] = []

    def add_err(code: str, msg: str) -> None:
        integrity_errors.append({"code": code, "message": msg})

    def add_blocker(code: str, msg: str) -> None:
        gate_blockers.append({"code": code, "message": msg})

    required_top = (
        "board_meta",
        "evidence",
        "derived_views",
        "measurements",
        "components",
        "claims",
        "unknowns",
        "coverage",
        "substitutions",
    )
    for k in required_top:
        if k not in dossier:
            add_err("missing_top_level_key", f"hardware-dossier.json missing required top-level key '{k}'.")

    meta = dossier.get("board_meta") if isinstance(dossier.get("board_meta"), dict) else {}
    evidence_list = dossier.get("evidence") if isinstance(dossier.get("evidence"), list) else []
    views_list = dossier.get("derived_views") if isinstance(dossier.get("derived_views"), list) else []
    meas_list = dossier.get("measurements") if isinstance(dossier.get("measurements"), list) else []
    comp_list = dossier.get("components") if isinstance(dossier.get("components"), list) else []
    claim_list = dossier.get("claims") if isinstance(dossier.get("claims"), list) else []
    unknown_list = dossier.get("unknowns") if isinstance(dossier.get("unknowns"), list) else []
    coverage_map = dossier.get("coverage") if isinstance(dossier.get("coverage"), dict) else {}
    sub_list = dossier.get("substitutions") if isinstance(dossier.get("substitutions"), list) else []

    # 1. Index evidence, derived_views, measurements
    ev_by_id: Dict[str, Dict[str, Any]] = {}
    measurement_files = {}
    for ev in evidence_list:
        eid = str(ev.get("evidence_id", "")).strip()
        if not eid:
            add_err("empty_evidence_id", "Evidence entry has empty evidence_id.")
            continue
        if eid in ev_by_id:
            add_err("duplicate_evidence_id", f"Duplicate evidence_id '{eid}'.")
            continue
        stype = ev.get("source_type")
        if stype not in VALID_SOURCE_TYPES:
            add_err("invalid_source_type", f"Evidence '{eid}' has invalid source_type '{stype}'.")
        kind = ev.get("kind")
        if kind not in VALID_EVIDENCE_KINDS:
            add_err("invalid_evidence_kind", f"Evidence '{eid}' has invalid kind '{kind}'.")
        side = ev.get("side", "unknown")
        if side not in VALID_SIDES:
            add_err("invalid_side", f"Evidence '{eid}' has invalid side '{side}'.")
        try:
            ev_subj = validate_subject_tag(ev.get("subject", "target_board"), field_name=f"{eid}.subject")
            ev["subject"] = ev_subj
        except ReaPcbError as exc:
            add_err(exc.code, exc.message)

        rel_p = ev.get("rel_path")
        if rel_p is None:
            if not (stype == "user_statement" and kind == "statement"):
                add_err("missing_rel_path", f"Evidence '{eid}' must specify rel_path under originals/.")
        else:
            try:
                disk_p = validate_case_rel_posix(case_dir, rel_p, field_name=f"{eid}.rel_path")
                if not str(rel_p).startswith("originals/"):
                    add_err("invalid_original_location", f"Evidence '{eid}' rel_path must be under originals/: '{rel_p}'.")
                elif not disk_p.exists():
                    add_err("missing_original_file", f"Evidence '{eid}' file not found: '{rel_p}'.")
                elif sha256_file(disk_p) != ev.get("sha256"):
                    add_err("tampered_original", f"Evidence '{eid}' SHA-256 mismatch on '{rel_p}'.")
                elif (stype, kind) == ("measurement", "measurement_csv"):
                    measurement_files[eid] = disk_p
            except ReaPcbError as exc:
                add_err(exc.code, exc.message)

        scale = ev.get("scale_mm_per_px")
        if scale is not None and (not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0):
            add_err("invalid_scale", f"Evidence '{eid}' scale_mm_per_px must be positive float or null.")

        ev_by_id[eid] = ev

    vw_by_id: Dict[str, Dict[str, Any]] = {}
    for vw in views_list:
        vid = str(vw.get("view_id", "")).strip()
        if not vid:
            add_err("empty_view_id", "Derived view has empty view_id.")
            continue
        if vid in vw_by_id:
            add_err("duplicate_view_id", f"Duplicate view_id '{vid}'.")
            continue
        peid = str(vw.get("parent_evidence_id", ""))
        if peid not in ev_by_id:
            add_err("dangling_reference", f"Derived view '{vid}' references missing parent_evidence_id '{peid}'.")
        try:
            vp = validate_case_rel_posix(case_dir, vw.get("rel_path"), field_name=f"{vid}.rel_path")
            if not str(vw.get("rel_path", "")).startswith("derived/"):
                add_err("invalid_derived_location", f"Derived view '{vid}' must be under derived/.")
            elif not vp.exists():
                add_err("missing_derived_file", f"Derived view '{vid}' file missing: '{vw.get('rel_path')}'.")
        except ReaPcbError as exc:
            add_err(exc.code, exc.message)
        vw_by_id[vid] = vw

    ms_by_id: Dict[str, Dict[str, Any]] = {}
    original_rows = {}
    for ms in meas_list:
        mid = str(ms.get("meas_id", "")).strip()
        if not mid:
            add_err("empty_meas_id", "Measurement entry has empty meas_id.")
            continue
        if mid in ms_by_id:
            add_err("duplicate_meas_id", f"Duplicate meas_id '{mid}'.")
            continue
        meid = str(ms.get("evidence_id", ""))
        if meid not in ev_by_id:
            add_err("dangling_reference", f"Measurement '{mid}' references missing evidence_id '{meid}'.")
            default_ms_subj = "target_board"
        else:
            default_ms_subj = str(ev_by_id[meid].get("subject", "target_board"))
        try:
            ms["subject"] = validate_subject_tag(ms.get("subject", default_ms_subj), field_name=f"{mid}.subject")
        except ReaPcbError as exc:
            add_err(exc.code, exc.message)
        if meid in ev_by_id:
            source = ev_by_id[meid]
            if (source.get("source_type"), source.get("kind")) != ("measurement", "measurement_csv"):
                add_err("invalid_measurement_source", f"Measurement '{mid}' must reference an imported measurement file.")
            if ms.get("subject") != default_ms_subj:
                add_err("measurement_subject_mismatch", f"Measurement '{mid}' and its source identify different subjects.")
            if meid in measurement_files:
                if meid not in original_rows:
                    try:
                        original_rows[meid] = {r["row_id"]: r for r in read_measurement_rows(measurement_files[meid])}
                    except (ReaPcbError, UnicodeError, csv.Error) as exc:
                        original_rows[meid] = {}
                        add_err("invalid_measurement_source", f"Cannot read registered measurement CSV '{meid}': {exc}")
                original = original_rows[meid].get(str(ms.get("row_id", "")))
                fields = ("mode", "probe_a", "probe_b", "value", "unit", "condition")
                if original is None or any(ms.get(k) != original[k] for k in fields):
                    add_err("measurement_row_mismatch", f"Measurement '{mid}' does not match its locked CSV row.")
        if ms.get("mode") not in VALID_MEAS_MODES:
            add_err("invalid_measurement_mode", f"Measurement '{mid}' has invalid mode '{ms.get('mode')}'.")
        ms_by_id[mid] = ms

    physical = {eid for eid, ev in ev_by_id.items() if ev.get("subject") == "target_board"
                and (ev.get("source_type"), ev.get("kind")) in {("photo", "image"), ("measurement", "measurement_csv")}}
    identity_photos = {eid for eid in physical if ev_by_id[eid]["kind"] == "image"}
    physical.update(mid for mid, ms in ms_by_id.items() if ms.get("subject") == "target_board"
                    and ms.get("evidence_id") in physical
                    and ev_by_id.get(ms.get("evidence_id"), {}).get("source_type") == "measurement")

    def resolve_ref_meta(ref_id: str, owner: str) -> Optional[Tuple[str, str]]:
        if ref_id in ev_by_id:
            ev = ev_by_id[ref_id]
            return str(ev.get("source_type")), str(ev.get("subject", "target_board"))
        if ref_id in ms_by_id:
            ms = ms_by_id[ref_id]
            return "measurement", str(ms.get("subject", "target_board"))
        add_err("dangling_reference", f"{owner} references unknown evidence/measurement ID '{ref_id}'.")
        return None

    def ref_has_calibrated_target_mm(ref_id: str) -> bool:
        if ref_id in ms_by_id:
            return ms_by_id[ref_id].get("subject", "target_board") == "target_board"
        ev = ev_by_id.get(ref_id)
        if not ev or ev.get("subject", "target_board") != "target_board":
            return False
        if ev.get("source_type") == "measurement":
            return True
        sc = ev.get("scale_mm_per_px")
        return isinstance(sc, (int, float)) and sc > 0

    # 2. Board metadata checks
    layers = meta.get("layers", "unknown")
    if layers != "unknown" and (not isinstance(layers, int) or isinstance(layers, bool) or layers < 1):
        add_err("invalid_layers", f"board_meta.layers must be positive integer or 'unknown', got '{layers}'.")

    rec_scope = meta.get("recovery_scope", [])
    if not isinstance(rec_scope, list):
        add_err("invalid_recovery_scope", "board_meta.recovery_scope must be a list.")
        rec_scope = []
    for tok in rec_scope:
        s_tok = str(tok)
        if s_tok.lower() in FORBIDDEN_SCOPE_TOKENS or "1:1" in s_tok:
            add_err("invalid_recovery_scope", f"Forbidden pseudo-concept '{s_tok}' in board_meta.recovery_scope.")
        elif s_tok not in VALID_RECOVERY_SCOPES:
            add_err("invalid_recovery_scope", f"Unsupported recovery_scope '{s_tok}'.")

    for eid in meta.get("inner_layer_evidence_ids", []):
        resolve_ref_meta(str(eid), "board_meta.inner_layer_evidence_ids")

    cal_obj = meta.get("calibration") if isinstance(meta.get("calibration"), dict) else {}
    for eid in cal_obj.get("evidence_ids", []):
        resolve_ref_meta(str(eid), "board_meta.calibration.evidence_ids")

    dim_obj = meta.get("dimensions_mm") if isinstance(meta.get("dimensions_mm"), dict) else {}
    dim_eids = [str(x) for x in dim_obj.get("evidence_ids", [])]
    for eid in dim_eids:
        resolve_ref_meta(eid, "board_meta.dimensions_mm.evidence_ids")
    has_numeric_board_dim = any(
        dim_obj.get(field) is not None for field in ("width_mm", "height_mm", "thickness_mm")
    )
    if has_numeric_board_dim:
        for field in ("width_mm", "height_mm", "thickness_mm"):
            v = dim_obj.get(field)
            if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0):
                add_err("invalid_dimension_mm", f"board_meta.dimensions_mm.{field} must be positive float or null.")
        if not dim_eids or not any(ref_has_calibrated_target_mm(eid) for eid in dim_eids):
            add_err(
                "uncalibrated_mm_dimension",
                "board_meta.dimensions_mm declares millimeter values without target_board calibrated scale_mm_per_px or physical measurement evidence.",
            )

    # 3. Substitutions
    sub_by_id: Dict[str, Dict[str, Any]] = {}
    for sub in sub_list:
        sid = str(sub.get("sub_id", "")).strip()
        if not sid:
            add_err("empty_sub_id", "Substitution entry has empty sub_id.")
            continue
        if sid in sub_by_id:
            add_err("duplicate_sub_id", f"Duplicate sub_id '{sid}'.")
            continue
        for eid in sub.get("evidence_ids", []):
            resolve_ref_meta(str(eid), f"substitution '{sid}'")
        if not str(sub.get("target_ref", "")).strip() or not str(sub.get("replacement_part", "")).strip():
            add_err("incomplete_substitution", f"Substitution '{sid}' requires target_ref and replacement_part.")
        if not str(sub.get("rationale", "")).strip() or not str(sub.get("verification_plan", "")).strip():
            add_err("incomplete_substitution", f"Substitution '{sid}' requires rationale and verification_plan.")
        sub_by_id[sid] = sub

    # 4. Components
    comp_by_id: Dict[str, Dict[str, Any]] = {}
    for comp in comp_list:
        cid = str(comp.get("comp_id", "")).strip()
        if not cid:
            add_err("empty_comp_id", "Component entry has empty comp_id.")
            continue
        if cid in comp_by_id:
            add_err("duplicate_comp_id", f"Duplicate comp_id '{cid}'.")
            continue
        c_status = comp.get("status", "candidate")
        if c_status not in VALID_STATUSES:
            add_err("invalid_status", f"Component '{cid}' has invalid status '{c_status}'.")
        p1_status = comp.get("pin1_status", "unknown")
        if p1_status not in VALID_PIN1_STATUSES:
            add_err("invalid_pin1_status", f"Component '{cid}' has invalid pin1_status '{p1_status}'.")

        id_eids = [str(x) for x in comp.get("identity_evidence_ids", [])]
        p1_eids = [str(x) for x in comp.get("pin1_evidence_ids", [])]
        for eid in id_eids:
            resolve_ref_meta(eid, f"component '{cid}'.identity_evidence_ids")
        for eid in p1_eids:
            resolve_ref_meta(eid, f"component '{cid}'.pin1_evidence_ids")

        if c_status == "verified":
            pn = str(comp.get("part_number", "unknown")).strip()
            if not pn or pn.lower() == "unknown":
                add_err("unverified_component_identity", f"Component '{cid}' marked verified but part_number is unknown.")
            if identity_photos.isdisjoint(id_eids):
                add_err("missing_target_board_component_evidence", f"Component '{cid}' marked verified without target-board physical identity evidence.")
        if p1_status == "verified" and identity_photos.isdisjoint(p1_eids):
            add_err("missing_target_board_pin1_evidence", f"Component '{cid}' lacks target-board physical pin1 evidence.")

        sub_ref = comp.get("substitution_id")
        if sub_ref is not None and str(sub_ref) not in sub_by_id:
            add_err("dangling_reference", f"Component '{cid}' references unknown substitution_id '{sub_ref}'.")

        comp_by_id[cid] = comp

    # 5. Claims & Two-dimensional + Subject-isolation evidence rules
    claim_by_id: Dict[str, Dict[str, Any]] = {}
    resolved_claim_sources: Dict[str, List[str]] = {}
    resolved_claim_subjects: Dict[str, List[str]] = {}
    for clm in claim_list:
        clid = str(clm.get("claim_id", "")).strip()
        if not clid:
            add_err("empty_claim_id", "Claim entry has empty claim_id.")
            continue
        if clid in claim_by_id:
            add_err("duplicate_claim_id", f"Duplicate claim_id '{clid}'.")
            continue
        ctype = str(clm.get("claim_type", "general"))
        if ctype not in VALID_CLAIM_TYPES:
            add_err("invalid_claim_type", f"Claim '{clid}' has invalid claim_type '{ctype}'.")
        dom = str(clm.get("domain", "general"))
        if dom not in VALID_DOMAINS:
            add_err("invalid_domain", f"Claim '{clid}' has invalid domain '{dom}'.")
        cstatus = clm.get("status")
        if cstatus not in VALID_STATUSES:
            add_err("invalid_status", f"Claim '{clid}' has invalid status '{cstatus}'.")

        raw_csubj = clm.get("subject", "target_board")
        try:
            claim_subject = validate_subject_tag(raw_csubj, field_name=f"claim '{clid}'.subject")
            clm["subject"] = claim_subject
        except ReaPcbError as exc:
            add_err(exc.code, exc.message)
            claim_subject = "target_board"

        stmt_text = f"{clm.get('topic', '')} {clm.get('statement', '')}"
        if "像素级 1:1" in stmt_text or "像素级1:1" in stmt_text or "pixel_1_to_1" in stmt_text.lower():
            add_err("forbidden_pseudo_concept", f"Claim '{clid}' uses forbidden '像素级 1:1' pseudo-concept.")

        eids = [str(x) for x in clm.get("evidence_ids", [])]
        stypes: List[str] = []
        esubjects: List[str] = []
        ref_pairs: List[Tuple[str, str, str]] = []
        for eid in eids:
            rmeta = resolve_ref_meta(eid, f"claim '{clid}'")
            if rmeta is not None:
                st, rsubj = rmeta
                ref_pairs.append((eid, st, rsubj))
                if st not in stypes:
                    stypes.append(st)
                if rsubj not in esubjects:
                    esubjects.append(rsubj)
        resolved_claim_sources[clid] = stypes
        resolved_claim_subjects[clid] = esubjects

        if ctype in ("dimension_mm", "board_dimension") and claim_subject == "target_board":
            if not eids or not any(ref_has_calibrated_target_mm(eid) for eid in eids):
                add_err(
                    "uncalibrated_mm_dimension",
                    f"Claim '{clid}' ({ctype}) lacks target_board calibrated photo scale_mm_per_px or physical measurement evidence.",
                )

        if cstatus == "verified":
            if not eids:
                add_err("unsubstantiated_verified_claim", f"Verified claim '{clid}' has empty evidence_ids.")
            elif claim_subject == "target_board" and ctype != "ic_pinout_def":
                if set(stypes) == {"user_statement"} and ctype != "acceptance_criterion":
                    add_err(
                        "user_statement_only_verified_claim",
                        f"Verified board claim '{clid}' cannot rely solely on user_statement.",
                    )
                if stypes and set(stypes).issubset({"datasheet", "user_statement"}) and ctype != "acceptance_criterion":
                    add_err(
                        "datasheet_only_board_claim",
                        f"Claim '{clid}' ({ctype}) cannot be marked verified using datasheet/user_statement alone.",
                    )

                # Hard subject-scope isolation: upgrading target_board board-level facts to 'verified'
                # requires at least one physical photo/measurement with subject == 'target_board'.
                target_physical_refs = [
                    eid
                    for (eid, st, rsubj) in ref_pairs
                    if rsubj == "target_board" and st in {"photo", "measurement"}
                ]
                if not target_physical_refs:
                    add_err(
                        "missing_target_board_physical_evidence",
                        f"Target-board verified claim '{clid}' ({ctype}) requires at least one subject='target_board' photo or measurement; reference_project/datasheet/external evidence alone can at most be 'candidate' or 'inferred'.",
                    )

            if ctype == "pin_net" and claim_subject == "target_board":
                comp_ref = str(clm.get("component_id", "")).strip()
                pin_ref = str(clm.get("pin", "")).strip()
                net_ref = str(clm.get("net", "")).strip()
                if not comp_ref or not pin_ref or not net_ref:
                    add_err(
                        "unverified_pin_net_prerequisite",
                        f"Verified pin_net claim '{clid}' must specify component_id, pin, and net.",
                    )
                elif comp_ref not in comp_by_id:
                    add_err("dangling_reference", f"Claim '{clid}' references unknown component_id '{comp_ref}'.")
                else:
                    target_comp = comp_by_id[comp_ref]
                    if target_comp.get("status") != "verified":
                        add_err(
                            "unverified_pin_net_prerequisite",
                            f"Pin-net claim '{clid}' cannot be verified while component '{comp_ref}' status='{target_comp.get('status')}'.",
                        )
                    if target_comp.get("pin1_status") != "verified":
                        add_err(
                            "unverified_pin_net_prerequisite",
                            f"Pin-net claim '{clid}' cannot be verified while component '{comp_ref}' pin1_status='{target_comp.get('pin1_status')}'.",
                        )
                    board_refs = [
                        eid
                        for (eid, st, rsubj) in ref_pairs
                        if rsubj == "target_board" and st in {"photo", "measurement"}
                    ]
                    if not board_refs:
                        add_err(
                            "unverified_pin_net_prerequisite",
                            f"Pin-net claim '{clid}' requires target_board photo trace or bench measurement evidence.",
                        )
                    else:
                        endpoints = {f"{comp_ref}.{pin_ref}", net_ref}
                        rows = [ms_by_id[eid] for eid in board_refs if eid in ms_by_id]
                        matched = [row for row in rows if {row.get("probe_a"), row.get("probe_b")} == endpoints]
                        if any(row.get("mode") == "resistance" and row.get("value") == "OL" for row in matched):
                            add_err("pin_net_open_circuit", f"Claim '{clid}' cites an open circuit across its endpoints.")
                        elif identity_photos.isdisjoint(board_refs) and not any(bare_board_link(row) for row in matched):
                            code = ("continuity_only_parallel_check_unresolved" if not rows or
                                    all(row.get("mode") == "continuity" for row in rows) else "unsupported_pin_net_measurement")
                            add_err(
                                code, f"Claim '{clid}' requires a target-board trace photo or a bare-board low-resistance "
                                f"reading between {comp_ref}.{pin_ref} and {net_ref}.",
                            )

        elif ctype == "pin_net" and clm.get("component_id"):
            cref = str(clm.get("component_id"))
            if cref not in comp_by_id:
                add_err("dangling_reference", f"Claim '{clid}' references unknown component_id '{cref}'.")

        claim_by_id[clid] = clm

    # 6. Unknowns
    unk_by_id: Dict[str, Dict[str, Any]] = {}
    for unk in unknown_list:
        uid = str(unk.get("unknown_id", "")).strip()
        if not uid:
            add_err("empty_unknown_id", "Unknown entry has empty unknown_id.")
            continue
        if uid in unk_by_id:
            add_err("duplicate_unknown_id", f"Duplicate unknown_id '{uid}'.")
            continue
        ustatus = unk.get("status", "open")
        if ustatus not in ("open", "resolved"):
            add_err("invalid_unknown_status", f"Unknown '{uid}' status must be 'open' or 'resolved'.")
        b_for = unk.get("blocking_for", ["functional_reproduction", "board_recovery"])
        if not isinstance(b_for, list) or any(g not in VALID_GOALS for g in b_for):
            add_err("invalid_blocking_for", f"Unknown '{uid}' blocking_for must be a list of valid goals.")
        for eid in unk.get("evidence_ids", []):
            resolve_ref_meta(str(eid), f"unknown '{uid}'")
        unk_by_id[uid] = unk

    # 7. Coverage references integrity check
    for dom_name, dom_entry in coverage_map.items():
        if dom_name not in VALID_DOMAINS:
            add_err("invalid_coverage_domain", f"Unknown coverage domain '{dom_name}'.")
            continue
        if not isinstance(dom_entry, dict):
            add_err("invalid_coverage_entry", f"coverage.{dom_name} must be an object.")
            continue
        for clid in dom_entry.get("claim_ids", []):
            if str(clid) not in claim_by_id:
                add_err("dangling_reference", f"coverage.{dom_name} references unknown claim_id '{clid}'.")
        for sid in dom_entry.get("substitution_ids", []):
            if str(sid) not in sub_by_id:
                add_err("dangling_reference", f"coverage.{dom_name} references unknown substitution_id '{sid}'.")
        for ceid in dom_entry.get("continuity_evidence_ids", []):
            resolve_ref_meta(str(ceid), f"coverage.{dom_name}.continuity_evidence_ids")

    # Evaluate coverage matrix for target_board functional_reproduction
    functional_domain_status: Dict[str, Dict[str, Any]] = {}
    for dom_name in MANDATORY_FUNCTIONAL_DOMAINS:
        entry = coverage_map.get(dom_name)
        if not isinstance(entry, dict) or not str(entry.get("summary", "")).strip():
            functional_domain_status[dom_name] = {"satisfied": False, "reason": "missing_or_empty_summary"}
            continue
        c_ids = [str(x) for x in entry.get("claim_ids", [])]
        s_ids = [str(x) for x in entry.get("substitution_ids", [])]
        if not c_ids and not s_ids:
            functional_domain_status[dom_name] = {"satisfied": False, "reason": "no_supporting_claims_or_substitutions"}
            continue
        bad_claims = [
            cid
            for cid in c_ids
            if cid not in claim_by_id
            or claim_by_id[cid].get("status") != "verified"
            or claim_by_id[cid].get("subject", "target_board") != "target_board"
            or claim_by_id[cid].get("domain") != dom_name
            or claim_by_id[cid].get("claim_type") == "ic_pinout_def"
            or physical.isdisjoint(claim_by_id[cid].get("evidence_ids", []))
        ]
        bad_subs = [
            sid
            for sid in s_ids
            if sid not in sub_by_id or sub_by_id[sid].get("approved_by_user") is not True
            or sub_by_id[sid].get("domain", "core_ics") != dom_name
            or sub_by_id[sid].get("target_ref") not in comp_by_id
            or physical.isdisjoint(sub_by_id[sid].get("evidence_ids", []))
        ]
        if bad_claims:
            functional_domain_status[dom_name] = {
                "satisfied": False,
                "reason": f"non_verified_or_non_target_claims:{','.join(bad_claims)}",
            }
        elif bad_subs:
            functional_domain_status[dom_name] = {
                "satisfied": False,
                "reason": f"unsupported_substitutions:{','.join(bad_subs)}",
            }
        else:
            functional_domain_status[dom_name] = {"satisfied": True, "reason": "ok"}

    conflicted_claims = [c["claim_id"] for c in claim_list if c.get("status") == "conflicted" and "claim_id" in c]
    conflicted_comps = [c["comp_id"] for c in comp_list if c.get("status") == "conflicted" and "comp_id" in c]

    # Gate checks
    target_tier = gate or goal
    if gate in ("functional_reproduction", "board_recovery") and not physical:
        add_blocker("missing_target_board_physical_evidence", "Target-board photos or measurements required.")
    if gate is not None:
        if gate == "analysis_only":
            if len(ev_by_id) == 0:
                add_blocker("no_evidence_registered", "At least 1 evidence item is required for analysis_only gate.")

        elif gate == "functional_reproduction":
            if not str(meta.get("board_name", "")).strip() or str(meta.get("board_name")).lower() == "unknown":
                add_blocker("unknown_board_identity", "board_meta.board_name must be identified.")
            if conflicted_comps or conflicted_claims:
                add_blocker(
                    "unresolved_conflicts",
                    f"Conflicted items block sign-off: components={conflicted_comps}, claims={conflicted_claims}.",
                )
            open_blocking = [
                u["unknown_id"]
                for u in unknown_list
                if u.get("status", "open") == "open"
                and "functional_reproduction" in u.get("blocking_for", ["functional_reproduction", "board_recovery"])
            ]
            if open_blocking:
                add_blocker(
                    "open_blocking_unknowns",
                    f"Unresolved blocking unknowns for functional_reproduction: {', '.join(open_blocking)}.",
                )
            for dom_name, st_info in functional_domain_status.items():
                if not st_info["satisfied"]:
                    add_blocker(
                        f"missing_mandatory_coverage:{dom_name}",
                        f"Mandatory domain '{dom_name}' is not satisfied ({st_info['reason']}).",
                    )
            has_verified_physical_claim = any(
                cid in claim_by_id
                and claim_by_id[cid].get("status") == "verified"
                and claim_by_id[cid].get("subject", "target_board") == "target_board"
                and claim_by_id[cid].get("claim_type") != "ic_pinout_def"
                and not physical.isdisjoint(claim_by_id[cid].get("evidence_ids", []))
                for dom_name in MANDATORY_FUNCTIONAL_DOMAINS
                for cid in (coverage_map.get(dom_name, {}) or {}).get("claim_ids", [])
            )
            if not has_verified_physical_claim:
                add_blocker(
                    "missing_verified_board_claims",
                    "functional_reproduction requires at least one verified target_board physical claim across mandatory domains.",
                )

        elif gate == "board_recovery":
            if conflicted_comps or conflicted_claims:
                add_blocker(
                    "unresolved_conflicts",
                    f"Conflicted items block board_recovery: components={conflicted_comps}, claims={conflicted_claims}.",
                )
            open_blocking = [
                u["unknown_id"]
                for u in unknown_list
                if u.get("status", "open") == "open"
                and "board_recovery" in u.get("blocking_for", ["functional_reproduction", "board_recovery"])
            ]
            if open_blocking:
                add_blocker(
                    "open_blocking_unknowns",
                    f"Unresolved blocking unknowns for board_recovery: {', '.join(open_blocking)}.",
                )
            rev = str(meta.get("revision_silkscreen", "unknown")).strip()
            if not rev or rev.lower() == "unknown":
                add_blocker("unknown_board_revision", "board_meta.revision_silkscreen must be verified for board_recovery.")
            if meta.get("orientation_verified") is not True:
                add_blocker("unverified_orientation", "board_meta.orientation_verified must be true for board_recovery.")

            target_images = [
                ev
                for ev in evidence_list
                if ev.get("kind") == "image" and ev.get("subject", "target_board") == "target_board"
            ]
            sides_present = {ev.get("side") for ev in target_images}
            if (layers == "unknown" or (isinstance(layers, int) and layers >= 2)) and not (
                "top" in sides_present and "bottom" in sides_present
            ):
                add_blocker(
                    "missing_top_or_bottom_photo",
                    "Multi-sided board_recovery requires registered target_board 'top' and 'bottom' photos.",
                )

            valid_scopes = [s for s in rec_scope if s in VALID_RECOVERY_SCOPES]
            if not valid_scopes:
                add_blocker(
                    "empty_recovery_scope",
                    "board_recovery requires non-empty board_meta.recovery_scope (dimensions, netlist, layer_copper).",
                )

            has_calibrated_scale = any(
                isinstance(ev.get("scale_mm_per_px"), (int, float)) and ev.get("scale_mm_per_px") > 0
                for ev in target_images
            )
            has_dim_meas = any(
                ev.get("source_type") == "measurement" and ev.get("subject", "target_board") == "target_board"
                for ev in evidence_list
            )
            inner_geom_image_eids = [
                str(x)
                for x in meta.get("inner_layer_evidence_ids", [])
                if str(x) in ev_by_id
                and ev_by_id[str(x)].get("subject", "target_board") == "target_board"
                and ev_by_id[str(x)].get("kind") == "image"
            ]

            for sc in valid_scopes:
                dom_entry = coverage_map.get(sc)
                dom_cids = [str(x) for x in dom_entry.get("claim_ids", [])] if isinstance(dom_entry, dict) else []
                dom_verified = bool(
                    isinstance(dom_entry, dict)
                    and str(dom_entry.get("summary", "")).strip()
                    and dom_cids
                    and all(
                        cid in claim_by_id
                        and claim_by_id[cid].get("status") == "verified"
                        and claim_by_id[cid].get("subject", "target_board") == "target_board"
                        and claim_by_id[cid].get("domain") == sc
                        and claim_by_id[cid].get("claim_type") != "ic_pinout_def"
                        and not physical.isdisjoint(claim_by_id[cid].get("evidence_ids", []))
                        for cid in dom_cids
                    )
                )
                if not dom_verified:
                    add_blocker(
                        f"missing_recovery_coverage:{sc}",
                        f"board_recovery scope '{sc}' lacks verified target_board claims in coverage.{sc}.",
                    )

                if sc == "dimensions":
                    if not (has_calibrated_scale or has_dim_meas):
                        add_blocker(
                            "uncalibrated_recovery_dimensions",
                            "Scope 'dimensions' requires target_board scale calibration or physical measurement.",
                        )
                    if dim_obj.get("width_mm") is None or dim_obj.get("height_mm") is None:
                        add_blocker(
                            "incomplete_dimensions_mm",
                            "Scope 'dimensions' requires board_meta.dimensions_mm width_mm and height_mm.",
                        )

                elif sc == "netlist":
                    if layers == "unknown":
                        add_blocker("unknown_layer_count", "Scope 'netlist' is blocked when board_meta.layers is 'unknown'.")
                    elif isinstance(layers, int) and layers >= 4:
                        full_cont_flag = bool(
                            isinstance(dom_entry, dict) and dom_entry.get("full_continuity_coverage") is True
                        )
                        cont_refs: List[str] = []
                        if isinstance(dom_entry, dict):
                            cont_refs.extend(str(x) for x in dom_entry.get("continuity_evidence_ids", []))
                            for cid in dom_cids:
                                if cid in claim_by_id:
                                    cont_refs.extend(str(x) for x in claim_by_id[cid].get("evidence_ids", []))
                        has_target_meas_binding = any(
                            (rid in ms_by_id and ms_by_id[rid].get("subject", "target_board") == "target_board")
                            or (
                                rid in ev_by_id
                                and ev_by_id[rid].get("source_type") == "measurement"
                                and ev_by_id[rid].get("subject", "target_board") == "target_board"
                            )
                            for rid in cont_refs
                        )
                        has_inner_geom = bool(
                            inner_geom_image_eids
                            and isinstance(dom_entry, dict)
                            and dom_entry.get("inner_layer_geometry_covered") is True
                        )
                        if not ((full_cont_flag and has_target_meas_binding) or has_inner_geom):
                            add_blocker(
                                "multilayer_netlist_coverage_missing",
                                f"{layers}-layer netlist recovery requires full_continuity_coverage=true bound to target_board measurements (or verified inner-layer geometry).",
                            )

                    unverified_comps = [c.get("comp_id") for c in comp_list if c.get("status") != "verified"]
                    substituted_comps = [c.get("comp_id") for c in comp_list if c.get("substitution_id")]
                    if unverified_comps:
                        add_blocker(
                            "unverified_components_in_netlist_recovery",
                            f"Original netlist recovery requires all components verified; pending: {unverified_comps}.",
                        )
                    if substituted_comps or sub_list:
                        add_blocker(
                            "substitution_disallowed_in_netlist_recovery",
                            "Design substitutions belong to functional_reproduction and cannot sign off original board netlist recovery.",
                        )

                elif sc == "layer_copper":
                    if not has_calibrated_scale:
                        add_blocker(
                            "uncalibrated_layer_copper",
                            "Scope 'layer_copper' requires target_board calibrated scale_mm_per_px > 0.",
                        )
                    if layers == "unknown":
                        add_blocker(
                            "unknown_layer_count",
                            "Scope 'layer_copper' is blocked when board_meta.layers is 'unknown'.",
                        )
                    elif isinstance(layers, int) and layers >= 4:
                        geom_covered = bool(
                            isinstance(dom_entry, dict) and dom_entry.get("inner_layer_geometry_covered") is True
                        )
                        if not (geom_covered and inner_geom_image_eids):
                            add_blocker(
                                "multilayer_inner_geometry_missing",
                                f"{layers}-layer layer_copper recovery requires inner_layer_geometry_covered=true and target_board inner-layer image evidence (delayering/X-Ray CT); continuity measurements alone never unlock layer_copper.",
                            )

    if meta.get("high_voltage_hazard") is True:
        warnings.append(
            "HIGH_VOLTAGE_HAZARD: Mains AC / high-voltage energy storage present. Do NOT perform blind live probing; restrict to discharged static measurements or qualified isolated records."
        )

    netlist = reconstruct_netlist(claim_list, meas_list, comp_list)
    # A registered bare-board open contradicts even an indirectly reconstructed connection.
    group_by_node = {node: idx for idx, group in enumerate(netlist["net_groups"]) for node in group}
    for row in meas_list:
        if (row.get("subject") == "target_board" and row.get("mode") == "resistance"
                and row.get("value") == "OL" and str(row.get("condition", "")).strip().lower() == "bare_board"):
            a, b = row.get("probe_a"), row.get("probe_b")
            if a in group_by_node and group_by_node[a] == group_by_node.get(b):
                add_err("bare_board_open_conflict", f"{row.get('meas_id')}: open circuit between connected endpoints {a} and {b}.")

    inspected_groups = [*netlist["net_groups"]]
    for pair in netlist["unconfirmed_resistance_pairs"]:
        inspected_groups.append([pair["probe_a"], pair["probe_b"]])
    for nodes in inspected_groups:
        labels = {node.upper() for node in nodes}
        grounds = labels & {"GND", "AGND", "PGND", "DGND"}
        rails = {n for n in labels if re.fullmatch(r"(?:VCC|VDD|VDDA|VIN|VBAT)(?:_[A-Z0-9.]+)?|[0-9]+(?:[.][0-9]+)?V[0-9]*", n)}
        if len(rails) > 1 or (grounds and rails):
            add_err("power_ground_net_short_conflict", ", ".join(sorted(rails | grounds)))

    gate_passed: Optional[bool] = None
    if gate is not None:
        gate_passed = (len(integrity_errors) == 0) and (len(gate_blockers) == 0)

    return {
        "target_tier": target_tier,
        "netlist": netlist,
        "goal": goal,
        "gate": gate,
        "integrity_ok": len(integrity_errors) == 0,
        "integrity_errors": integrity_errors,
        "gate_passed": gate_passed,
        "gate_blockers": gate_blockers,
        "warnings": warnings,
        "functional_domain_status": functional_domain_status,
        "resolved_claim_sources": resolved_claim_sources,
        "resolved_claim_subjects": resolved_claim_subjects,
    }


def _esc_md(val: Any) -> str:
    if val is None:
        return "-"
    text = str(val).replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
    return text if text else "-"


def render_hardware_md(dossier: Dict[str, Any], eval_res: Dict[str, Any]) -> str:
    meta = dossier.get("board_meta", {}) if isinstance(dossier.get("board_meta"), dict) else {}
    ev_list = dossier.get("evidence", []) if isinstance(dossier.get("evidence"), list) else []
    vw_list = dossier.get("derived_views", []) if isinstance(dossier.get("derived_views"), list) else []
    ms_list = dossier.get("measurements", []) if isinstance(dossier.get("measurements"), list) else []
    comp_list = dossier.get("components", []) if isinstance(dossier.get("components"), list) else []
    claim_list = dossier.get("claims", []) if isinstance(dossier.get("claims"), list) else []
    unk_list = dossier.get("unknowns", []) if isinstance(dossier.get("unknowns"), list) else []
    sub_list = dossier.get("substitutions", []) if isinstance(dossier.get("substitutions"), list) else []
    cov_map = dossier.get("coverage", {}) if isinstance(dossier.get("coverage"), dict) else {}

    goal = eval_res["goal"]
    gate = eval_res["gate"]
    gate_passed = eval_res["gate_passed"]
    integrity_errors = eval_res["integrity_errors"]
    gate_blockers = eval_res["gate_blockers"]
    claim_sources = eval_res["resolved_claim_sources"]
    claim_subjects = eval_res["resolved_claim_subjects"]

    lines: List[str] = []
    board_name = meta.get("board_name", "UNKNOWN-BOARD")
    lines.append(f"# HARDWARE DOSSIER REPORT · `{board_name}`")
    lines.append("")

    if not eval_res["integrity_ok"]:
        lines.append("> [!CAUTION]")
        lines.append(f"> **台账结构、二维证据或 `subject` 作用域隔离校验未通过（共 {len(integrity_errors)} 项错误）—— 严禁用于下游设计交接。**")
    elif gate is not None and gate_passed is False:
        lines.append("> [!WARNING]")
        lines.append(
            f"> **未获签发 / 门禁阻断（GATE BLOCKED: `{gate}`，共 {len(gate_blockers)} 项阻塞）—— 本报告仅作阶段缺口诊断，禁止启动下游建板。**"
        )
    elif gate == "functional_reproduction" and gate_passed is True:
        lines.append("> [!IMPORTANT]")
        lines.append(
            "> **门禁签发通过（GATE PASSED: `functional_reproduction`）—— 允许提取已核实接口、BOM 与批准替代项作为正向硬件设计定案输入（生成本报告本身不自动触发建板）。**"
        )
    elif gate is not None and gate_passed is True:
        lines.append("> [!IMPORTANT]")
        lines.append(f"> **门禁签发通过（GATE PASSED: `{gate}`）—— 生成本报告不自动触发正向建板。**")
    else:
        lines.append("> [!NOTE]")
        lines.append(
            f"> **阶段分析报告（目标档位：`{goal}`，未申请门禁签发）—— 仅供结构研判与下一步补拍/补测调度，禁止直接作为建板输入。**"
        )
    lines.append("")

    if meta.get("high_voltage_hazard") is True:
        lines.append("> [!CAUTION]")
        lines.append(
            "> **高压与市电安全红线（HIGH VOLTAGE HAZARD）**：样板涉及或疑似涉及市电（AC 220V/110V）或高压储能电容。**严禁盲目上电点测**；仅允许在完全断电并确认电容放电完毕后执行静态测量，或引用具备隔离防护条件的既有记录。"
        )
        lines.append("")

    # Section 1: Sample & Calibration Summary
    dims = meta.get("dimensions_mm") if isinstance(meta.get("dimensions_mm"), dict) else {}
    cal = meta.get("calibration") if isinstance(meta.get("calibration"), dict) else {}
    w_mm = dims.get("width_mm")
    h_mm = dims.get("height_mm")
    t_mm = dims.get("thickness_mm")
    dim_str = (
        f"{w_mm} x {h_mm}" + (f" x {t_mm} mm" if t_mm is not None else " mm")
        if (w_mm is not None and h_mm is not None)
        else "未标定 / 禁报毫米尺寸"
    )
    rec_scope_str = ", ".join(meta.get("recovery_scope", [])) or "-"

    lines.append("## 1. 样本与标定概况")
    lines.append("")
    lines.append("| 字段 | 当前值 |")
    lines.append("|---|---|")
    lines.append(f"| 板名 (`board_name`) | `{_esc_md(board_name)}` |")
    lines.append(f"| 版本丝印 (`revision_silkscreen`) | `{_esc_md(meta.get('revision_silkscreen', 'unknown'))}` |")
    lines.append(f"| 层数状态 (`layers`) | `{_esc_md(meta.get('layers', 'unknown'))}` |")
    lines.append(f"| 正反朝向已核 (`orientation_verified`) | `{bool(meta.get('orientation_verified', False))}` |")
    lines.append(f"| 比例尺标定 (`calibrated`) | `{bool(cal.get('calibrated', False))}` ({_esc_md(cal.get('note') or '无标定基准')}) |")
    lines.append(f"| 外形尺寸 (`dimensions_mm`) | {_esc_md(dim_str)} |")
    lines.append(f"| 评估档位 / 申请门禁 | `goal={goal}` / `gate={gate or 'none'}` |")
    lines.append(f"| 原板恢复范围 (`recovery_scope`) | `{_esc_md(rec_scope_str)}` |")
    lines.append(f"| 高压危险标识 (`high_voltage_hazard`) | `{bool(meta.get('high_voltage_hazard', False))}` |")
    lines.append("")

    # Section 2: Evidence, Views & Measurements Index
    lines.append("## 2. 原始证据、派生视图与实测索引")
    lines.append("")
    lines.append("### 2.1 原始证据 (`originals/`)")
    lines.append("")
    if not ev_list:
        lines.append("- 暂无已登记原始证据。")
    else:
        lines.append("| ID | 所属对象 (`subject`) | 来源类型 | 类别 | 面别 | 相对路径 | 像素尺寸 | 标定 (`mm/px`) | SHA-256 前缀 | 备注 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for ev in ev_list:
            px_str = f"{ev.get('width_px')}x{ev.get('height_px')}" if ev.get("width_px") else "-"
            sc_str = f"{ev.get('scale_mm_per_px')}" if ev.get("scale_mm_per_px") is not None else "null (未标定)"
            sha_short = str(ev.get("sha256", ""))[:12] or "-"
            lines.append(
                f"| `{_esc_md(ev.get('evidence_id'))}` | `{_esc_md(ev.get('subject', 'target_board'))}` | `{_esc_md(ev.get('source_type'))}` | "
                f"`{_esc_md(ev.get('kind'))}` | `{_esc_md(ev.get('side'))}` | `{_esc_md(ev.get('rel_path'))}` | {_esc_md(px_str)} | "
                f"`{_esc_md(sc_str)}` | `{sha_short}` | {_esc_md(ev.get('note'))} |"
            )
    lines.append("")

    if vw_list:
        lines.append("### 2.2 派生定位视图 (`derived/`)")
        lines.append("")
        lines.append("| 视图 ID | 原图 ID | 相对路径 | 输出像素 | 旋转 / 背面镜像 / 对比度 | 网格 | 毫米标注 |")
        lines.append("|---|---|---|---|---|---|---|")
        for vw in vw_list:
            ops = vw.get("operations", {})
            sz = vw.get("output_size_px", ["-", "-"])
            op_str = f"rot={ops.get('rotate_cw_deg', 0)}°, mirror_h={ops.get('mirror_h', False)}, contrast={ops.get('contrast', 1.0)}"
            mm_str = "未标定(禁报mm)" if vw.get("dimensions_mm") is None else f"{vw['dimensions_mm'].get('view_width_mm')}x{vw['dimensions_mm'].get('view_height_mm')} mm"
            lines.append(
                f"| `{_esc_md(vw.get('view_id'))}` | `{_esc_md(vw.get('parent_evidence_id'))}` | `{_esc_md(vw.get('rel_path'))}` | "
                f"{sz[0]}x{sz[1]} | {_esc_md(op_str)} | `{_esc_md(ops.get('grid') or '-')}` | {_esc_md(mm_str)} |"
            )
        lines.append("")

    if ms_list:
        lines.append("### 2.3 结构化测量记录 (`measurements`)")
        lines.append("")
        lines.append("| 测量 ID | 所属对象 | 来源证据 | 行号 | 档位 | 表笔 A | 表笔 B | 读数 | 单位 | 工况条件 | 防误判标记 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for ms in ms_list:
            flg = ", ".join(ms.get("flags", [])) or "-"
            lines.append(
                f"| `{_esc_md(ms.get('meas_id'))}` | `{_esc_md(ms.get('subject', 'target_board'))}` | `{_esc_md(ms.get('evidence_id'))}` | "
                f"`{_esc_md(ms.get('row_id'))}` | `{_esc_md(ms.get('mode'))}` | `{_esc_md(ms.get('probe_a'))}` | `{_esc_md(ms.get('probe_b'))}` | "
                f"`{_esc_md(ms.get('value'))}` | {_esc_md(ms.get('unit'))} | {_esc_md(ms.get('condition'))} | `{_esc_md(flg)}` |"
            )
        lines.append("")

    # Section 3: Components
    lines.append("## 3. 元件清单与 1 脚 / 身份核验状态")
    lines.append("")
    if not comp_list:
        lines.append("- 暂无已录入元件。")
    else:
        lines.append("| 位号/ID | 类别 | 封装 | 丝印 | 确认型号 / 候选 | 面别 / 网格位置 | 1 脚状态 | 断言状态 | 替代项 | 证据 ID |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for c in comp_list:
            pn = c.get("part_number", "unknown")
            cands = c.get("candidates", [])
            pn_disp = f"{pn}" + (f" (候选: {', '.join(str(x) for x in cands)})" if cands else "")
            eids = list(dict.fromkeys([*(c.get("identity_evidence_ids", [])), *(c.get("pin1_evidence_ids", []))]))
            lines.append(
                f"| `{_esc_md(c.get('comp_id'))}` | {_esc_md(c.get('category'))} | {_esc_md(c.get('package'))} | "
                f"`{_esc_md(c.get('marking'))}` | {_esc_md(pn_disp)} | `{_esc_md(c.get('side', 'unknown'))}` @ `{_esc_md(c.get('grid_loc'))}` | "
                f"`{_esc_md(c.get('pin1_status', 'unknown'))}` | `{_esc_md(c.get('status'))}` | `{_esc_md(c.get('substitution_id'))}` | "
                f"`{_esc_md(', '.join(str(x) for x in eids) or '-')}` |"
            )
    lines.append("")

    # Section 4: Claims
    lines.append("## 4. 模块与电路连接断言表（二维证据 + `subject` 隔离矩阵）")
    lines.append("")
    if not claim_list:
        lines.append("- 暂无电路断言。")
    else:
        lines.append("| 断言 ID | 断言归属 (`subject`) | 类型 | 覆盖域 | 主题 (`topic`) | 结论摘录 | 状态 | 证据来源类型 / 对象 | 证据引用 |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for clm in claim_list:
            cid = str(clm.get("claim_id", ""))
            stypes = ", ".join(claim_sources.get(cid, [])) or "-"
            esubjs = ", ".join(claim_subjects.get(cid, [])) or "-"
            eids = ", ".join(str(x) for x in clm.get("evidence_ids", [])) or "-"
            topic_disp = clm.get("topic") or clm.get("component_id") or "-"
            lines.append(
                f"| `{_esc_md(cid)}` | `{_esc_md(clm.get('subject', 'target_board'))}` | `{_esc_md(clm.get('claim_type'))}` | "
                f"`{_esc_md(clm.get('domain'))}` | {_esc_md(topic_disp)} | {_esc_md(clm.get('statement'))} | `{_esc_md(clm.get('status'))}` | "
                f"`{_esc_md(stypes)}` (`{_esc_md(esubjs)}`) | `{_esc_md(eids)}` |"
            )
    lines.append("")

    # Section 5: Substitutions
    lines.append("## 5. 正向替代选型记录 (`substitutions`)")
    lines.append("")
    if not sub_list:
        lines.append("- 无正向替代选型记录。")
    else:
        lines.append("| 替代 ID | 目标对象 | 原板观测特征 | 正向替代型号/方案 | 替代理由与兼容依据 | 验证计划 | 用户已批准 |")
        lines.append("|---|---|---|---|---|---|---|")
        for sub in sub_list:
            lines.append(
                f"| `{_esc_md(sub.get('sub_id'))}` | `{_esc_md(sub.get('target_ref'))}` | {_esc_md(sub.get('original_observation'))} | "
                f"`{_esc_md(sub.get('replacement_part'))}` | {_esc_md(sub.get('rationale'))} | {_esc_md(sub.get('verification_plan'))} | "
                f"`{bool(sub.get('approved_by_user', False))}` |"
            )
    lines.append("")

    # Section 6: Unknowns, Conflicts & Blockers
    lines.append("## 6. 未知项、冲突与门禁阻断清单")
    lines.append("")
    if integrity_errors:
        lines.append("### 6.1 台账结构、二维证据与 `subject` 隔离违规（必须先修复）")
        lines.append("")
        for err in integrity_errors:
            lines.append(f"- ❌ **`{err['code']}`**：{_esc_md(err['message'])}")
        lines.append("")

    if gate_blockers:
        lines.append(f"### 6.2 未获签发阻塞项清单（`--gate {gate}`）")
        lines.append("")
        for blk in gate_blockers:
            lines.append(f"- ⛔ **`{blk['code']}`**：{_esc_md(blk['message'])}")
        lines.append("")

    if not unk_list:
        lines.append("- 台账登记未知项列表为空（注：必答覆盖度仍由第 8 节独立强核）。")
    else:
        lines.append("| 未知项 ID | 状态 | 网格定位 | 阻塞档位 | 问题描述 | 定点补证动作 |")
        lines.append("|---|---|---|---|---|---|")
        for u in unk_list:
            b_for = ", ".join(u.get("blocking_for", ["functional_reproduction", "board_recovery"])) or "none"
            lines.append(
                f"| `{_esc_md(u.get('unknown_id'))}` | `{_esc_md(u.get('status', 'open'))}` | `{_esc_md(u.get('grid_loc'))}` | "
                f"`{_esc_md(b_for)}` | {_esc_md(u.get('title'))}: {_esc_md(u.get('detail'))} | {_esc_md(u.get('next_action'))} |"
            )
    lines.append("")

    # Section 7: Deterministic Actionable Next Steps
    lines.append("## 7. 下一步定点补拍 / 补测验证步骤")
    lines.append("")
    action_steps: List[str] = []
    if meta.get("high_voltage_hazard") is True:
        action_steps.append(
            "**[安全前置]** 操作前断开全部市电/外部电源，实测确认高压储能母线电容已安全泄放至 `< 5V` DC 后，仅开展静态电阻/二极管测量；严禁盲目带电点测。"
        )
    for u in unk_list:
        if u.get("status", "open") == "open":
            loc = f"（定位：`{u.get('grid_loc')}`）" if u.get("grid_loc") else ""
            act = u.get("next_action") or f"围绕 {u.get('title')} 补拍微距或补测静态阻抗"
            action_steps.append(f"**[{u.get('unknown_id')}]** {loc}{act}")
    for c in comp_list:
        if c.get("status") == "conflicted":
            action_steps.append(
                f"**[元件冲突 `{c.get('comp_id')}` @ `{c.get('grid_loc', '-')}`]** 核实丝印候选与外围脚位冲突，补拍斜光微距照并断电复测关键电源/地脚。"
            )
        elif c.get("status") != "verified" and not c.get("substitution_id"):
            action_steps.append(
                f"**[待定元件 `{c.get('comp_id')}` @ `{c.get('grid_loc', '-')}`]** 确认精确丝印型号及 1 脚标识（或由用户拍板 `design_substitution` 替代型号）。"
            )
    for clm in claim_list:
        if clm.get("status") == "conflicted":
            action_steps.append(f"**[断言冲突 `{clm.get('claim_id')}`]** 复核 `{clm.get('topic') or clm.get('claim_id')}` 的照片与实测矛盾记录。")
    flagged_ms = [m for m in ms_list if "parallel_or_low_ohm_check_required" in m.get("flags", [])]
    if flagged_ms:
        m_ids = ", ".join(f"`{m['meas_id']}({m['probe_a']}<->{m['probe_b']})`" for m in flagged_ms)
        action_steps.append(
            f"**[蜂鸣低阻消歧]** 对 {m_ids} 使用毫欧/最小电阻档（扣除表笔线阻）结合微距照片排查跨接 `0Ω`、采样电阻或电感绕组，未消歧前不直接并网。"
        )
    if not action_steps:
        action_steps.append("当前目标档位下无待执行的阻塞补拍或补测步骤。")

    for idx, step in enumerate(action_steps, start=1):
        lines.append(f"{idx}. {step}")
    lines.append("")

    # Section 8: Mandatory Coverage & Handoff Verdict
    lines.append("## 8. 必答覆盖度矩阵与复现门禁结论")
    lines.append("")
    lines.append("| 必答覆盖域 (`functional_reproduction`) | 达标状态 | 覆盖摘要 | 支撑断言 / 替代 ID | 诊断说明 |")
    lines.append("|---|---|---|---|---|")
    for dom_name in MANDATORY_FUNCTIONAL_DOMAINS:
        st_info = eval_res["functional_domain_status"][dom_name]
        entry = cov_map.get(dom_name) if isinstance(cov_map.get(dom_name), dict) else {}
        refs = [*(str(x) for x in entry.get("claim_ids", [])), *(str(x) for x in entry.get("substitution_ids", []))]
        badge = "✅ 已满足" if st_info["satisfied"] else "❌ 未满足"
        lines.append(
            f"| `{dom_name}` | {badge} | {_esc_md(entry.get('summary'))} | `{_esc_md(', '.join(refs) or '-')}` | `{_esc_md(st_info['reason'])}` |"
        )
    lines.append("")

    if meta.get("recovery_scope"):
        lines.append("### 原板恢复子范围 (`board_recovery`)")
        lines.append("")
        lines.append("| 恢复子项 | 覆盖摘要 | 全端点导通已测 (`full_continuity_coverage`) | 内层几何已覆 (`inner_layer_geometry_covered`) | 支撑断言 ID |")
        lines.append("|---|---|---|---|---|")
        for sc in meta.get("recovery_scope", []):
            entry = cov_map.get(sc) if isinstance(cov_map.get(sc), dict) else {}
            refs = ", ".join(str(x) for x in entry.get("claim_ids", [])) or "-"
            lines.append(
                f"| `{_esc_md(sc)}` | {_esc_md(entry.get('summary'))} | `{bool(entry.get('full_continuity_coverage', False))}` | "
                f"`{bool(entry.get('inner_layer_geometry_covered', False))}` | `{_esc_md(refs)}` |"
            )
        lines.append("")

    lines.extend(["## 9. 正向重画交接摘要", ""])
    for title, domain in (("供电树", "power_tree"), ("对外接口", "external_interfaces")):
        facts = [str(c.get("statement")) for c in claim_list if c.get("subject") == "target_board"
                 and c.get("domain") == domain and c.get("status") == "verified"]
        lines.append(f"- {title}：{'；'.join(facts) or '待核实'}")
    for c in comp_list:
        lines.append(f"- 器件 {c.get('comp_id')}：{c.get('part_number')}（{c.get('status')}）")
    for sub in sub_list:
        if sub.get("approved_by_user") is True:
            lines.append(f"- 已批准平替 {sub.get('target_ref')} → {sub.get('replacement_part')}")
    for nodes in eval_res["netlist"]["net_groups"]:
        lines.append("- 已归并网络：" + " ↔ ".join(nodes))
    lines.append("- quarantined_continuity_pairs（蜂鸣待消歧）")
    for pair in eval_res["netlist"]["quarantined_continuity_pairs"]:
        lines.append(f"  - {pair['meas_id']}：{pair['probe_a']} / {pair['probe_b']}")
    for pair in eval_res["netlist"]["unconfirmed_resistance_pairs"]:
        lines.append(f"- 待核实的低阻路径 {pair['meas_id']}：{pair['probe_a']} / {pair['probe_b']}，{pair['value']} {pair['unit']}")

    return "\n".join(lines).rstrip() + "\n"


NETLIST_OUTPUT = "derived/reconstructed-netlist.json"
HANDOFF_RECEIPT = "derived/netlist-handoff.json"


def run_case_command(command, args):
    """Serialize publishers and retire the previous handoff before processing new input."""
    case_dir = resolve_case_dir(args.case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    lock_path = resolve_safe_write_path(case_dir, ".rea-case.lock")
    if lock_path != case_dir / ".rea-case.lock":
        raise PathSecurityError("Case lock must not be redirected.")
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ReaPcbError("case_busy", "Another case operation is active.") from exc
        for name in (HANDOFF_RECEIPT, NETLIST_OUTPUT):
            path = resolve_safe_write_path(case_dir, name)
            if path != case_dir / name:
                raise PathSecurityError("Netlist handoff path must not be redirected.")
            path.unlink(missing_ok=True)
        return command(args)


def cmd_report(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    case_dir = resolve_case_dir(args.case_dir)
    dossier = load_dossier(case_dir)
    meta = dossier.get("board_meta") if isinstance(dossier.get("board_meta"), dict) else {}

    gate = args.gate
    if gate is not None and gate not in VALID_GOALS:
        raise ReaPcbError("invalid_gate", f"Unsupported --gate '{gate}'.")

    default_goal = str(meta.get("default_goal", "analysis_only"))
    if default_goal not in VALID_GOALS:
        default_goal = "analysis_only"
    goal = args.goal or gate or default_goal
    if goal not in VALID_GOALS:
        raise ReaPcbError("invalid_goal", f"Unsupported --goal '{goal}'.")

    out_rel = args.out or "HARDWARE.md"
    out_path = resolve_safe_write_path(case_dir, out_rel, allow_in_originals=False)

    eval_res = validate_and_evaluate(case_dir, dossier, goal=goal, gate=gate)
    export = resolve_safe_write_path(case_dir, NETLIST_OUTPUT)
    if out_path in (export, case_dir / HANDOFF_RECEIPT, case_dir / ".rea-case.lock",
                    case_dir / "hardware-dossier.json"):
        raise ReaPcbError("output_collision", "Report requires a distinct output path.")
    md_text = render_hardware_md(dossier, eval_res)
    atomic_write_bytes(case_dir, out_rel, md_text.encode("utf-8"))

    ok = eval_res["integrity_ok"] and (eval_res["gate_passed"] is not False)
    exit_code = 0 if ok else 1

    summary = {
        "ok": ok,
        "action": "report",
        "case_dir": str(case_dir),
        "report_path": str(out_path),
        "goal": goal,
        "gate": gate,
        "integrity_ok": eval_res["integrity_ok"],
        "integrity_errors": eval_res["integrity_errors"],
        "gate_passed": eval_res["gate_passed"],
        "gate_blockers": eval_res["gate_blockers"],
        "warnings": eval_res["warnings"],
        "handoff_ready_for_forward_design": bool(gate == "functional_reproduction" and ok),
    }
    if ok and args.export_netlist:
        if not eval_res["netlist"]["nets"]:
            raise ReaPcbError("empty_netlist", "Export requires at least one connected component pin.")
        atomic_write_json(case_dir, export, dict(eval_res["netlist"], rea_handoff_version=1))
        atomic_write_json(case_dir, HANDOFF_RECEIPT, {
            "netlist_sha256": sha256_file(export),
            "dossier_sha256": sha256_file(case_dir / "hardware-dossier.json"),
        })
    return exit_code, summary


# ---------------------------------------------------------------------------
# Argument parser & CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rea_pcb.py",
        description="REA-PCB deterministic patch CLI: verify-upstream, intake, view, import, report.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_ver_up = sub.add_parser("verify-upstream", help="Verify upstream/ repos against the current checkout and upstream.json.")
    p_ver_up.add_argument("--repo-root", help="Optional skill repository root (default: auto-detected).")
    p_ver_up.add_argument("--manifest", help="Optional path to the dependency manifest.")

    p_intake = sub.add_parser("intake", help="Initialize case directory and/or lock original artifact into originals/.")
    p_intake.add_argument("--case-dir", required=True, help="Case root directory outside protected paths.")
    p_intake.add_argument("--board-name", help="Board identifier stored in board_meta.board_name.")
    p_intake.add_argument("--revision", help="Revision silkscreen string (or 'unknown').")
    p_intake.add_argument("--layers", help="Positive integer copper layer count or 'unknown'.")
    p_intake.add_argument("--goal", choices=VALID_GOALS, help="Default target goal (default: analysis_only).")
    p_intake.add_argument("--recovery-scope", help="Comma-separated subset of dimensions,netlist,layer_copper.")
    p_intake.add_argument("--high-voltage-hazard", action="store_true", help="Flag mains AC / high-voltage capacitor hazard.")
    p_intake.add_argument("--file", help="Path to original photo, epro2, firmware, datasheet, or CSV to lock in originals/.")
    p_intake.add_argument("--dest-name", help="Optional flat filename inside originals/.")
    p_intake.add_argument("--kind", choices=VALID_EVIDENCE_KINDS, help="Artifact kind (auto-detected if omitted).")
    p_intake.add_argument("--source-type", choices=VALID_SOURCE_TYPES, help="Evidence source_type.")
    p_intake.add_argument(
        "--subject",
        default="target_board",
        help="Entity scope tag (default: 'target_board'; or e.g. 'reference_project:ref_v1', 'datasheet_generic:STM32F103').",
    )
    p_intake.add_argument("--side", choices=VALID_SIDES, help="Board side for photos (top|bottom|edge|oblique|n/a|unknown).")
    p_intake.add_argument("--scale-mm-per-px", type=float, help="Calibrated mm/pixel ratio; omit (null) when uncalibrated.")
    p_intake.add_argument("--calibration-note", help="Calibration reference description.")
    p_intake.add_argument("--note", help="Optional evidence note.")

    p_view = sub.add_parser("view", help="Generate cropped/rotated/mirrored/grid derived view with inverse pixel mapping.")
    p_view.add_argument("--case-dir", required=True, help="Case root directory.")
    p_view.add_argument("--evidence-id", required=True, help="Registered image evidence_id (e.g. EV-001).")
    p_view.add_argument("--crop", help="Crop box in original image pixels: 'x,y,w,h'.")
    p_view.add_argument("--rotate", type=int, default=0, choices=(0, 90, 180, 270), help="Clockwise rotation degrees.")
    p_view.add_argument("--mirror-h", action="store_true", help="Horizontal flip to align bottom-side photo with top vias.")
    p_view.add_argument("--contrast", type=float, default=1.0, help="Contrast multiplier (> 0).")
    p_view.add_argument("--grid", help="Overlay coordinate grid '<rows>x<cols>' (e.g. 8x8 -> A1..H8).")
    p_view.add_argument("--annotate-mm", action="store_true", help="Annotate calibrated millimeter dimensions (requires scale_mm_per_px).")
    p_view.add_argument("--measure-mm", help="Measure span 'x1,y1,x2,y2' in derived pixels and convert to mm (requires scale_mm_per_px).")
    p_view.add_argument("--out-name", help="Optional flat output PNG filename inside derived/.")
    p_view.add_argument("--note", help="Optional derived view note.")

    p_import = sub.add_parser("import", help="Import standard bench measurement CSV into dossier.")
    p_import.add_argument("--case-dir", required=True, help="Case root directory.")
    p_import.add_argument("--csv", required=True, help="Path to standard measurement CSV file.")
    p_import.add_argument("--dest-name", help="Optional flat filename inside originals/.")
    p_import.add_argument("--subject", default="target_board", help="Entity scope tag (default: 'target_board').")
    p_import.add_argument("--note", help="Optional measurement batch note.")

    p_report = sub.add_parser("report", help="Validate hardware-dossier.json, evaluate gates, and deterministically render HARDWARE.md.")
    p_report.add_argument("--case-dir", required=True, help="Case root directory.")
    p_report.add_argument("--goal", choices=VALID_GOALS, help="Evaluation goal (default: analysis_only).")
    p_report.add_argument("--gate", choices=VALID_GOALS, help="Enforce sign-off gate (exits 1 with diagnostic report if blocked).")
    p_report.add_argument("--export-netlist", action="store_true", help="Export grouped target-board endpoints to derived/reconstructed-netlist.json.")
    p_report.add_argument("--out", help="Output Markdown relative path inside --case-dir (default: HARDWARE.md).")

    for command in sub.choices.values():
        command.add_argument("--upstream-dir", help="External upstream cache directory.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "verify-upstream": cmd_verify_upstream,
        "intake": cmd_intake,
        "view": cmd_view,
        "import": cmd_import,
        "report": cmd_report,
    }
    token = _cache_override.set(args.upstream_dir)
    try:
        command = dispatch[args.subcommand]
        code, payload = command(args) if args.subcommand == "verify-upstream" else run_case_command(command, args)
        print(json.dumps(payload, ensure_ascii=False))
        return code
    except ReaPcbError as exc:
        err_payload = {
            "ok": False,
            "error_code": exc.code,
            "message": exc.message,
        }
        print(json.dumps(err_payload, ensure_ascii=False))
        return 1
    finally:
        _cache_override.reset(token)


if __name__ == "__main__":
    sys.exit(main())
