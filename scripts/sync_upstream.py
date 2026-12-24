"""Install missing upstream skills, verify offline, or explicitly fast-forward."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rea_pcb import (SKILL_ROOT, ReaPcbError, cache_path, cmd_verify_upstream,
                     inspect_checkout, skill_paths, upstream_git, upstream_specs, _paths_overlap)


def checked(folder, spec):
    record, errors = inspect_checkout(folder, spec)
    if errors:
        raise ValueError(errors)
    return record


def record_version(folder, record):
    log = folder / ".git" / "rea-versions.jsonl"
    if log.resolve() != log:
        raise ValueError("redirected version history")
    if log.exists():
        last = json.loads(log.read_text(encoding="utf8").splitlines()[-1])
        if all(last.get(k) == v for k, v in record.items()):
            return
    with log.open("a", encoding="utf8") as stream:
        entry = dict(record, recorded_at=datetime.now(timezone.utc).isoformat())
        stream.write(json.dumps(entry) + "\n")


def sync(cache, spec, update):
    target = cache / spec["name"]
    if target.exists():
        before = checked(target, spec)
        record_version(target, before)
        if not update:
            return
        upstream_git(target, "fetch", "--no-tags", "origin", "HEAD")
        new = upstream_git(target, "rev-parse", "FETCH_HEAD")
        if new == before["commit_sha"]:
            return
        upstream_git(target, "merge-base", "--is-ancestor", before["commit_sha"], new)
        with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
            # Check incoming files before changing the active checkout.
            candidate = Path(tmp).resolve() / spec["name"]
            upstream_git(tmp, "clone", "--quiet", "--no-checkout", "--no-local", str(target), str(candidate))
            upstream_git(candidate, "fetch", "--quiet", "origin", new)
            upstream_git(candidate, "remote", "set-url", "origin", spec["repo_url"])
            checkout(candidate, spec, new)
            checked(candidate, spec)
        if checked(target, spec) != before:
            raise ValueError("checkout changed during update")
        upstream_git(target, "merge", "--ff-only", new)
        record_version(target, checked(target, spec))
        return
    with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        folder = Path(tmp).resolve() / spec["name"]
        folder.mkdir()
        upstream_git(folder, "init", "--quiet")
        upstream_git(folder, "remote", "add", "origin", spec["repo_url"])
        upstream_git(folder, "fetch", "--quiet", "--depth", "1", "origin", "HEAD")
        checkout(folder, spec, "FETCH_HEAD")
        record_version(folder, checked(folder, spec))
        folder.rename(target)


def checkout(folder, spec, revision):
    if spec["sparse_paths"]:
        upstream_git(folder, "sparse-checkout", "set", "--no-cone", "--", *spec["sparse_paths"])
    upstream_git(folder, "checkout", "--quiet", "--detach", revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-dir")
    mode = parser.add_mutually_exclusive_group()
    for flag in ("check", "status", "update"):
        mode.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    args.repo_root = args.manifest = None
    cache = cache_path(args.upstream_dir).resolve()
    specs = upstream_specs(SKILL_ROOT / "upstream.json")
    if not args.check and not args.status:
        if any(_paths_overlap(cache, p.resolve()) for p in skill_paths()):
            raise ValueError("cache overlaps a skill directory")
        cache.mkdir(parents=True, exist_ok=True)
        for spec in specs:
            sync(cache, spec, args.update)
    code, report = cmd_verify_upstream(args)
    if args.status:
        report["action"] = "status"
        for row in report["verified_repos"]:
            remote = upstream_git(cache / row["name"], "ls-remote", "--exit-code", "origin", "HEAD").split()[0]
            row.update(remote_head=remote, differs_from_remote=remote != row["commit_sha"])
    print(json.dumps(report, ensure_ascii=False))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, ReaPcbError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        sys.exit(1)
