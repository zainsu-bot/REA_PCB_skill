"""Materialize missing locked Git checkouts outside the skill discovery tree."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from rea_pcb import SKILL_ROOT, cache_path, cmd_verify_upstream, skill_paths, _paths_overlap


def install(cache, repo):
    name = repo["name"]
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("invalid repository name")
    target = cache / name
    if target.exists():
        return  # Existing checkouts are read-only and verified below.
    with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        checkout = Path(tmp) / name
        checkout.mkdir()
        def git(*args):
            subprocess.run(["git", "-C", str(checkout), *args], check=True, stdout=sys.stderr)
        git("init", "--quiet")
        # The lock records hashes of working-tree bytes, including CRLF.
        git("config", "core.autocrlf", "true")
        git("remote", "add", "origin", repo["repo_url"])
        git("fetch", "--depth", "1", "origin", repo["commit_sha"])
        if repo["checkout_mode"] == "sparse":
            git("sparse-checkout", "set", "--no-cone", "--", *repo["sparse_paths"])
        git("checkout", "--quiet", "--detach", repo["commit_sha"])
        checkout.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-dir")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    args.repo_root = args.lock_file = None
    cache = cache_path(args.upstream_dir).resolve()
    if not args.check:
        if any(_paths_overlap(cache, p.resolve()) for p in skill_paths()):
            raise ValueError("cache overlaps a skill directory")
        cache.mkdir(parents=True, exist_ok=True)
        lock = json.loads((SKILL_ROOT / "ours/upstream.lock").read_bytes())
        for repo in lock["repos"]:
            install(cache, repo)
    code, report = cmd_verify_upstream(args)
    print(json.dumps(report, ensure_ascii=False))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        sys.exit(1)
