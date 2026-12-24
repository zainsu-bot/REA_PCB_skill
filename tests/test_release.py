"""Smoke-test only the runtime files in an extracted distribution."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from build_release import ROOT, build


class Release(unittest.TestCase):
    def test_extracted_skill(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            with ZipFile(build(dest / "release.zip")) as archive:
                archive.extractall(dest)
            skill = dest / "rea-pcb"
            self.assertEqual({p.name for p in skill.iterdir()},
                             {"SKILL.md", "README.md", "upstream.json", "agents", "references", "scripts"})
            for path in skill.rglob("*"):
                self.assertFalse(set(path.relative_to(skill).parts) & {".git", "__pycache__", "tests", "ours"})
            env = dict(os.environ)
            env.setdefault("REA_PCB_UPSTREAM_DIR", str(ROOT.parent / ".rea-pcb-upstream"))

            def run(script, *args, expected=0):
                result = subprocess.run([sys.executable, "-B", skill / "scripts" / script, *args],
                                        cwd=dest, env=env, capture_output=True)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                return json.loads(result.stdout)

            manifest = run("rea_pcb.py", "verify-upstream")
            self.assertEqual(len(manifest["verified_repos"]), 4)
            self.assertEqual(run("sync_upstream.py", "--check"), manifest)
            failure = run("rea_pcb.py", "intake", "--case-dir", skill / "case", "--board-name", "invalid", expected=1)
            self.assertEqual(failure["error_code"], "path_security_violation")
            run("rea_pcb.py", "intake", "--case-dir", dest / "case", "--board-name", "example")
            report = run("rea_pcb.py", "report", "--case-dir", dest / "case")
            self.assertFalse(report["handoff_ready_for_forward_design"])
