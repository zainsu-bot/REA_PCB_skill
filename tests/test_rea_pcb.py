#!/usr/bin/env python3
"""Comprehensive unittest suite for REA-PCB thin-router + versioned upstream + evidence architecture."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

from PIL import Image, ImageDraw

# <REPO_ROOT>/tests/test_rea_pcb.py -> parents[1] is <REPO_ROOT>
REPO_ROOT = Path(__file__).resolve().parents[1]
REFS = REPO_ROOT / "references"
SCRIPTS_DIR = REPO_ROOT / "scripts"
CLI_SCRIPT = SCRIPTS_DIR / "rea_pcb.py"
CACHE_DIR = Path(os.environ.get("REA_PCB_UPSTREAM_DIR", REPO_ROOT.parent / ".rea-pcb-upstream"))
UPSTREAM_PARSE_EPRO2 = CACHE_DIR / "hw-review" / "parse_epro2.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import rea_pcb  # noqa: E402


def run_cli_inproc(argv: Sequence[str]) -> Tuple[int, Dict[str, Any]]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = rea_pcb.main(list(argv))
    raw_out = buf.getvalue().strip()
    payload = json.loads(raw_out)
    return code, payload


def run_cli_subproc(argv: Sequence[str]) -> Tuple[int, Dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    out = proc.stdout.strip()
    assert out, f"CLI produced empty stdout; stderr={proc.stderr}"
    return proc.returncode, json.loads(out)


def make_synthetic_4layer_top_png(dest: Path) -> None:
    """Create a deterministic synthetic 4-layer PCB top-side photo with components & silkscreen."""
    img = Image.new("RGB", (400, 300), (18, 92, 54))
    draw = ImageDraw.Draw(img)

    draw.rectangle([4, 4, 395, 295], outline=(210, 185, 90), width=2)
    for hx, hy in ((20, 20), (380, 20), (20, 280), (380, 280)):
        draw.ellipse([hx - 7, hy - 7, hx + 7, hy + 7], fill=(40, 40, 40), outline=(220, 195, 100), width=2)

    draw.rectangle([30, 35, 95, 60], fill=(30, 30, 30), outline=(240, 240, 240), width=1)
    for idx in range(4):
        px = 40 + idx * 15
        draw.rectangle([px - 4, 43, px + 4, 52], fill=(225, 195, 90))
    draw.text((32, 22), "J1 5V TX RX GND", fill=(245, 245, 245))

    draw.rectangle([115, 95, 165, 135], fill=(25, 25, 25), outline=(200, 200, 200), width=1)
    draw.ellipse([120, 100, 125, 105], fill=(255, 255, 255))
    draw.text((112, 82), "U2 1117-??", fill=(245, 245, 245))

    draw.line([(40, 52), (40, 110), (115, 110)], fill=(45, 150, 90), width=3)
    draw.line([(165, 115), (220, 115)], fill=(45, 150, 90), width=3)

    draw.rectangle([220, 90, 290, 160], fill=(20, 20, 20), outline=(210, 210, 210), width=1)
    draw.ellipse([226, 96, 232, 102], fill=(240, 240, 240))
    draw.text((228, 118), "??32F103", fill=(150, 150, 150))
    draw.text((222, 76), "U1", fill=(245, 245, 245))

    draw.rectangle([230, 185, 280, 210], fill=(195, 198, 205), outline=(90, 90, 90), width=1)
    draw.text((233, 192), "8.000M", fill=(30, 30, 30))
    draw.text((230, 172), "Y1", fill=(245, 245, 245))

    draw.text((255, 268), "SYNTH-4L REV 1.2 [L1/L2/L3/L4]", fill=(245, 245, 245))
    img.save(dest, format="PNG")


def make_synthetic_reference_epro2(dest: Path) -> None:
    """Create a minimal valid EasyEDA Pro .epro2 ZIP archive parseable by upstream/hw-review/parse_epro2.py."""
    project_json = {"title": "REF_CTRL_V1", "editorVersion": "3.2.91"}
    epru_lines = [
        '{"type":"DOCHEAD","id":"doc_sch_1"}||{"docType":"SCH_PAGE","uuid":"sch-ref-001","updateTime":1700000100}|',
        '{"type":"COMPONENT","id":"cmp_u1"}||{"partId":"STM32F103C8T6.1"}|',
        '{"type":"ATTR","id":"att_u1"}||{"key":"Designator","value":"U1"}|',
        '{"type":"COMPONENT","id":"cmp_u2"}||{"partId":"AMS1117-3.3.1"}|',
        '{"type":"ATTR","id":"att_u2"}||{"key":"Designator","value":"U2"}|',
        '{"type":"NET","id":"n_3v3"}||{"name":"VCC_3V3"}|',
        '{"type":"NET","id":"n_5v"}||{"name":"VIN_5V"}|',
        '{"type":"NET","id":"n_gnd"}||{"name":"GND"}|',
        '{"type":"NET","id":"n_tx"}||{"name":"UART1_TX"}|',
        '{"type":"PAD_NET","id":"pn_1"}||{"pad":"U2.2","net":"VCC_3V3"}|',
        '{"type":"PAD_NET","id":"pn_2"}||{"pad":"U2.3","net":"VIN_5V"}|',
        '{"type":"PAD_NET","id":"pn_3"}||{"pad":"U1.30","net":"UART1_TX"}|',
    ]
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project2.json", json.dumps(project_json, indent=2))
        zf.writestr("ref_board.epru", "\n".join(epru_lines) + "\n")


class TestUpstreamVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_uplock_"))

    def tearDown(self) -> None:
        def _clear_ro(func: Any, path_str: str, _: Any) -> None:
            os.chmod(path_str, 0o666)
            func(path_str)

        shutil.rmtree(self.tmp_root, onerror=_clear_ro)

    def test_real_upstream_matches_manifest(self) -> None:
        code, res = run_cli_subproc(["verify-upstream"])
        self.assertEqual(code, 0, msg=f"verify-upstream failed: {res}")
        self.assertTrue(res["ok"])
        check = subprocess.run([sys.executable,"-B",str(SCRIPTS_DIR/"sync_upstream.py"),"--check"],
                               capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(check.stdout), res)
        names = {r["name"] for r in res["verified_repos"]}
        self.assertEqual(names, {"hw-review", "pcba-design-skills", "rea", "reverse-skill"}
        )
        upstream = CACHE_DIR / "reverse-skill"
        self.assertEqual({p.name for p in upstream.iterdir()}, {".git", "LICENSE", "skills"})
        self.assertEqual({p.name for p in (upstream / "skills").iterdir()}, {"hardware-security"})

    def test_verify_upstream_detects_tampering_extra_file_missing_file_and_wrong_origin(self) -> None:
        fake_root = self.tmp_root / "sandbox_skill"
        (fake_root / "upstream").mkdir(parents=True)

        src_hw = CACHE_DIR / "hw-review"
        dst_hw = fake_root / "upstream" / "hw-review"
        shutil.copytree(src_hw, dst_hw)
        manifest = json.loads((REPO_ROOT / "upstream.json").read_bytes())
        manifest["repos"] = [r for r in manifest["repos"] if r["name"] == "hw-review"]
        (fake_root / "upstream.json").write_text(json.dumps(manifest), encoding="utf8")

        # Baseline clean sandbox passes
        code, res = run_cli_inproc(["verify-upstream", "--repo-root", str(fake_root), "--upstream-dir", str(fake_root / "upstream")])
        self.assertEqual(code, 0)
        self.assertTrue(res["ok"])

        # 1. Unregistered extra file
        extra_f = dst_hw / "rogue_injected.txt"
        extra_f.write_text("rogue", encoding="utf-8")
        code, res = run_cli_inproc(["verify-upstream", "--repo-root", str(fake_root), "--upstream-dir", str(fake_root / "upstream")])
        self.assertEqual(code, 1)
        issue_codes = {i["code"] for i in res["issues"]}
        self.assertIn("unexpected_extra_file", issue_codes)
        self.assertIn("dirty_worktree", issue_codes)
        extra_f.unlink()

        # 2. Modified tracked file
        readme_f = dst_hw / "README.md"
        orig_bytes = readme_f.read_bytes()
        readme_f.write_bytes(orig_bytes + b"\n# tampered\n")
        code, res = run_cli_inproc(["verify-upstream", "--repo-root", str(fake_root), "--upstream-dir", str(fake_root / "upstream")])
        self.assertEqual(code, 1)
        issue_codes = {i["code"] for i in res["issues"]}
        self.assertIn("sha256_mismatch", issue_codes)
        self.assertIn("dirty_worktree", issue_codes)
        readme_f.write_bytes(orig_bytes)

        # 3. Missing tracked file
        readme_f.unlink()
        code, res = run_cli_inproc(["verify-upstream", "--repo-root", str(fake_root), "--upstream-dir", str(fake_root / "upstream")])
        self.assertEqual(code, 1)
        self.assertIn("missing_tracked_file", {i["code"] for i in res["issues"]})
        readme_f.write_bytes(orig_bytes)

        rea_pcb.upstream_git(dst_hw, "remote", "set-url", "origin", "https://github.com/example/wrong.git")
        code, res = run_cli_inproc(["verify-upstream", "--repo-root", str(fake_root),
                                    "--upstream-dir", str(fake_root / "upstream")])
        self.assertEqual(code, 1)
        self.assertIn("origin_mismatch", {i["code"] for i in res["issues"]})

    def test_unpinned_update_history_and_preflight(self):
        import sync_upstream
        git = rea_pcb.upstream_git
        source = self.tmp_root.resolve() / "source"
        cache = self.tmp_root.resolve() / "cache"
        source.mkdir()
        cache.mkdir()
        git(source, "init", "-q")
        git(source, "config", "user.name", "Test")
        git(source, "config", "user.email", "test@example.invalid")
        spec = dict(name="example", repo_url=source.as_uri(), sparse_paths=["/LICENSE", "/SKILL.md"],
                    skill_entry_rel_path="SKILL.md", license_rel_path="LICENSE", required_files=[])
        repo = cache / spec["name"]
        (source / "LICENSE").write_text("test")
        (source / "SKILL.md").write_text("original")
        git(source, "add", ".")
        git(source, "commit", "-qm", "initial")
        sync_upstream.sync(cache, spec, False)
        first = git(repo, "rev-parse", "HEAD")
        (source / "SKILL.md").write_text("updated")
        git(source, "commit", "-qam", "next")
        sync_upstream.sync(cache, spec, False)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), first)
        sync_upstream.sync(cache, spec, True)
        second = git(source, "rev-parse", "HEAD")
        self.assertEqual(git(repo, "rev-parse", "HEAD"), second)
        history = (repo / ".git/rea-versions.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(line)["commit_sha"] for line in history], [first, second])
        (source / "SKILL.md").unlink()
        git(source, "commit", "-qam", "missing required entry")
        with self.assertRaisesRegex(ValueError, "missing_required_file"):
            sync_upstream.sync(cache, spec, True)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), second)
        (repo / "SKILL.md").write_text("local changes")
        with self.assertRaisesRegex(ValueError, "dirty_worktree"):
            sync_upstream.sync(cache, spec, True)
        self.assertEqual((repo / "SKILL.md").read_text(), "local changes")


class TestPathSecurityAndPortability(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_sec_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "cases" / "board_alpha"
        self._junctions: list[Path] = []

    def tearDown(self) -> None:
        for junc in reversed(self._junctions):
            if junc.exists():
                try:
                    os.rmdir(junc)
                except OSError:
                    pass
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def _make_junction(self, link_path: Path, target_path: Path) -> None:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        self._junctions.append(link_path)

    def test_reject_skill_repo_and_global_skills_as_case_dir(self) -> None:
        for forbidden_dir in (
            REPO_ROOT,
            REFS, SCRIPTS_DIR, REPO_ROOT / "agents",
            *(Path.home()/sub/"rogue-case" for sub in (".codex/skills",".gemini/config",".claude/skills")),
            CACHE_DIR / "hw-review",
            Path.home() / ".agents" / "skills" / "rea-pcb",
            Path.home() / ".agents" / "skills" / "rogue-case",
        ):
            code, res = run_cli_inproc(["intake", "--case-dir", str(forbidden_dir), "--board-name", "BAD"])
            self.assertEqual(code, 1)
            self.assertEqual(res["error_code"], "path_security_violation")

    def test_reject_escaping_case_dir_via_traversal_absolute_or_junction(self) -> None:
        img_p = self.incoming / "top.png"
        Image.new("RGB", (64, 64), (10, 80, 30)).save(img_p)

        code, _ = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--board-name", "ALPHA", "--file", str(img_p), "--side", "top"]
        )
        self.assertEqual(code, 0)

        outside_dir = self.tmp_root / "outside_sink"
        outside_dir.mkdir()

        code, res = run_cli_inproc(
            ["report", "--case-dir", str(self.case_dir), "--out", "../outside_sink/HARDWARE.md"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "path_security_violation")
        self.assertFalse((outside_dir / "HARDWARE.md").exists())

        abs_out = outside_dir / "ABS_HARDWARE.md"
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--out", str(abs_out)])
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "path_security_violation")
        self.assertFalse(abs_out.exists())

        escape_junc = self.case_dir / "junc_out"
        self._make_junction(escape_junc, outside_dir)
        code, res = run_cli_inproc(
            ["report", "--case-dir", str(self.case_dir), "--out", "junc_out/ESCAPED.md"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "path_security_violation")
        self.assertFalse((outside_dir / "ESCAPED.md").exists())

    def test_reject_overwriting_originals_and_support_directory_migration(self) -> None:
        img_v1 = self.incoming / "photo.png"
        img_v2 = self.incoming / "photo_tampered.png"
        Image.new("RGB", (80, 60), (20, 100, 40)).save(img_v1)
        Image.new("RGB", (80, 60), (200, 10, 10)).save(img_v2)

        code, r1 = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--board-name", "MIGRATE-1", "--file", str(img_v1), "--side", "top"]
        )
        self.assertEqual(code, 0)
        orig_locked = self.case_dir / "originals" / "photo.png"
        sha_before = r1["sha256"]

        code, r_same = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--file", str(img_v1), "--side", "top"]
        )
        self.assertEqual(code, 0)
        self.assertTrue(r_same["reused"])

        code, r_bad = run_cli_inproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(img_v2),
                "--dest-name",
                "photo.png",
                "--side",
                "top",
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(r_bad["error_code"], "original_immutability_violation")
        self.assertEqual(rea_pcb.sha256_file(orig_locked), sha_before)

        code, r_rep_bad = run_cli_inproc(
            ["report", "--case-dir", str(self.case_dir), "--out", "originals/HARDWARE.md"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(r_rep_bad["error_code"], "original_immutability_violation")

        code, _ = run_cli_inproc(
            ["view", "--case-dir", str(self.case_dir), "--evidence-id", "EV-001", "--grid", "2x2"]
        )
        self.assertEqual(code, 0)

        dossier_raw = (self.case_dir / "hardware-dossier.json").read_text(encoding="utf-8")
        self.assertNotIn(str(self.case_dir), dossier_raw)
        self.assertNotIn(":\\", dossier_raw)

        relocated_dir = self.tmp_root / "migrated_drive_sim" / "board_alpha_moved"
        relocated_dir.parent.mkdir(parents=True)
        shutil.move(str(self.case_dir), str(relocated_dir))

        code, rep_moved = run_cli_inproc(["report", "--case-dir", str(relocated_dir), "--gate", "analysis_only"])
        self.assertEqual(code, 0)
        self.assertTrue(rep_moved["gate_passed"])


class TestViewAndMeasurements(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_view_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "case_view"

    def tearDown(self) -> None:
        def _clear_ro(func: Any, path_str: str, _: Any) -> None:
            os.chmod(path_str, 0o666)
            func(path_str)

        shutil.rmtree(self.tmp_root, onerror=_clear_ro)

    def test_crop_rotate_mirror_grid_mapping_and_mm_calibration_guard(self) -> None:
        bot_img = Image.new("RGB", (120, 80), (0, 0, 0))
        bot_img.putpixel((45, 48), (255, 0, 0))
        bot_img.putpixel((62, 58), (0, 255, 0))
        bot_path = self.incoming / "bottom_uncal.png"
        bot_img.save(bot_path)

        code, ev1 = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--file", str(bot_path), "--side", "bottom"]
        )
        self.assertEqual(code, 0)
        self.assertIsNone(ev1["scale_mm_per_px"])

        code, bad_mm = run_cli_inproc(
            ["view", "--case-dir", str(self.case_dir), "--evidence-id", "EV-001", "--annotate-mm"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(bad_mm["error_code"], "uncalibrated_scale_mm")

        # 1) Unannotated view: verify exact pixel transform without grid text overlap
        code, vw_plain = run_cli_inproc(
            [
                "view",
                "--case-dir",
                str(self.case_dir),
                "--evidence-id",
                "EV-001",
                "--crop",
                "20,20,60,40",
                "--rotate",
                "90",
                "--mirror-h",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(vw_plain["output_size_px"], [40, 60])
        dossier = rea_pcb.load_dossier(self.case_dir)
        plain_rec = dossier["derived_views"][0]
        with Image.open(self.case_dir / plain_rec["rel_path"]) as rendered_plain:
            self.assertEqual(rendered_plain.getpixel((28, 25)), (255, 0, 0))
            self.assertEqual(rendered_plain.getpixel((38, 42)), (0, 255, 0))
            self.assertEqual(rendered_plain.getpixel((28, 24)), (0, 0, 0))

        # 2) Grid-annotated view: verify coordinate mapping, grid lines, and unoccluded marker
        code, vw = run_cli_inproc(
            [
                "view",
                "--case-dir",
                str(self.case_dir),
                "--evidence-id",
                "EV-001",
                "--crop",
                "20,20,60,40",
                "--rotate",
                "90",
                "--mirror-h",
                "--grid",
                "4x4",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(vw["output_size_px"], [40, 60])

        dossier = rea_pcb.load_dossier(self.case_dir)
        vw_rec = dossier["derived_views"][1]
        cmap = vw_rec["coord_mapping"]
        vx, vy = rea_pcb.map_original_px_to_view(45, 48, cmap)
        self.assertEqual((vx, vy), (28, 25))
        ox, oy = rea_pcb.map_view_px_to_original(28, 25, cmap)
        self.assertEqual((ox, oy), (45, 48))

        with Image.open(self.case_dir / vw_rec["rel_path"]) as rendered:
            self.assertEqual(rendered.getpixel((20, 0)), (255, 220, 0))
            self.assertEqual(rendered.getpixel((0, 15)), (255, 220, 0))
            self.assertEqual(rendered.getpixel((38, 42)), (0, 255, 0))

        cal_path = self.incoming / "top_cal.png"
        Image.new("RGB", (200, 100), (15, 70, 35)).save(cal_path)
        code, ev2 = run_cli_inproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(cal_path),
                "--side",
                "top",
                "--scale-mm-per-px",
                "0.05",
                "--calibration-note",
                "Steel ruler 10mm = 200px",
            ]
        )
        self.assertEqual(code, 0)
        code, vw_cal = run_cli_inproc(
            [
                "view",
                "--case-dir",
                str(self.case_dir),
                "--evidence-id",
                ev2["evidence_id"],
                "--annotate-mm",
                "--measure-mm",
                "0,0,100,0",
            ]
        )
        self.assertEqual(code, 0)
        self.assertAlmostEqual(vw_cal["dimensions_mm"]["view_width_mm"], 10.0)
        self.assertAlmostEqual(vw_cal["dimensions_mm"]["span_mm"]["distance_mm"], 5.0)

    def test_import_csv_preserves_unknown_and_flags_continuity(self) -> None:
        csv_path = self.incoming / "bench.csv"
        csv_path.write_text(
            "row_id,mode,probe_a,probe_b,value,unit,condition,note\n"
            "R1,voltage,J1.1,J1.4,5.01,V,powered,5V input\n"
            "R2,voltage,TP3,J1.4,,V,powered,Unprobed test point\n"
            "R3,continuity,J1.4,U1.23,0.3,ohm,power_off,Buzzer beeped\n"
            "R4,continuity,TP1,TP2,beep,,power_off,Audible continuity\n"
            "R5,resistance,U1.44,J1.4,OL,ohm,power_off,Open path\n",
            encoding="utf-8-sig",
        )
        code, res = run_cli_inproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_path)])
        self.assertEqual(code, 0)
        self.assertEqual(res["rows_parsed"], 5)
        self.assertEqual(res["unknown_value_rows"], 1)
        self.assertEqual(res["continuity_flagged_rows"], 2)

        dossier = rea_pcb.load_dossier(self.case_dir)
        by_row = {m["row_id"]: m for m in dossier["measurements"]}
        self.assertEqual(by_row["R2"]["value"], "unknown")
        self.assertEqual(by_row["R5"]["value"], "OL")
        self.assertIn("parallel_or_low_ohm_check_required", by_row["R3"]["flags"])
        self.assertFalse(by_row["R3"]["net_merge_allowed_alone"])


class TestTwoDimensionalEvidenceSubjectIsolationAndGates(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_ev_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "case_rules"

        top_p = self.incoming / "top.png"
        Image.new("RGB", (100, 100), (20, 80, 40)).save(top_p)
        ds_p = self.incoming / "mcu_datasheet.pdf"
        ds_p.write_bytes(b"%PDF-1.4 synthetic datasheet stub")
        csv_p = self.incoming / "cont.csv"
        csv_p.write_text(
            "row_id,mode,probe_a,probe_b,value,unit,condition,note\n"
            "C1,continuity,U1.1,J1.4,0.2,ohm,power_off,Buzzer\n",
            encoding="utf-8",
        )

        run_cli_inproc(["intake", "--case-dir", str(self.case_dir), "--board-name", "RULE-BOARD", "--file", str(top_p), "--side", "top"])
        run_cli_inproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(ds_p),
                "--kind",
                "datasheet",
                "--source-type",
                "datasheet",
                "--subject",
                "datasheet_generic:STM32F103",
            ]
        )
        run_cli_inproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_p)])

    def tearDown(self) -> None:
        def _clear_ro(func: Any, path_str: str, _: Any) -> None:
            os.chmod(path_str, 0o666)
            func(path_str)

        shutil.rmtree(self.tmp_root, onerror=_clear_ro)

    def test_physical_evidence_and_domain_gates(self):
        dossier = rea_pcb.load_dossier(self.case_dir)
        claim = dict(claim_id="C", claim_type="ic_pinout_def", domain="core_ics", subject="target_board",
                     status="verified", topic="pinout", statement="datasheet pin", evidence_ids=["EV-002"])
        dossier["claims"] = [claim]
        dossier["coverage"] = {d: dict(summary=d, claim_ids=["C"]) for d in rea_pcb.MANDATORY_FUNCTIONAL_DOMAINS}
        dossier["measurements"] = []
        dossier["evidence"] = [ev for ev in dossier["evidence"] if ev["source_type"]=="datasheet"]
        for gate in ("functional_reproduction","board_recovery"):
            rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
            code, result = run_cli_inproc(["report","--case-dir",str(self.case_dir),"--gate",gate])
            self.assertEqual(code,1)
            self.assertFalse(result["gate_passed"])
            self.assertFalse(result["handoff_ready_for_forward_design"])
            self.assertIn("missing_target_board_physical_evidence",{v["code"] for v in result["gate_blockers"]})
            if gate=="functional_reproduction":
                for dom in rea_pcb.MANDATORY_FUNCTIONAL_DOMAINS:
                    self.assertIn("missing_mandatory_coverage:"+dom,{v["code"] for v in result["gate_blockers"]})

    def test_coverage_checks_each_claim_even_with_target_photos(self):
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["claims"] = [dict(claim_id="C", claim_type="module_role", domain="core_ics",
                                  subject="target_board", status="verified", statement="processor", evidence_ids=["EV-001"])]
        dossier["coverage"] = {dom: dict(summary=dom, claim_ids=["C"]) for dom in rea_pcb.MANDATORY_FUNCTIONAL_DOMAINS}
        def domains():
            result = rea_pcb.validate_and_evaluate(self.case_dir,dossier,"functional_reproduction","functional_reproduction")
            return {k for k,v in result["functional_domain_status"].items() if v["satisfied"]}
        self.assertEqual(domains(), {"core_ics"})
        dossier["claims"][0]["claim_type"] = "ic_pinout_def"
        self.assertEqual(domains(), set())
        dossier["claims"][0].update(claim_type="module_role", evidence_ids=["EV-002"])
        self.assertEqual(domains(), set())
        # Substitutions alone across all 5 domains with 0 verified physical claims must be blocked
        dossier["substitutions"] = [dict(sub_id="S1", target_ref="U1", replacement_part="U1_ALT",
                                         rationale="alt", verification_plan="bench", approved_by_user=True)]
        dossier["coverage"] = {dom: dict(summary=dom, claim_ids=[], substitution_ids=["S1"])
                               for dom in rea_pcb.MANDATORY_FUNCTIONAL_DOMAINS}
        res_sub_only = rea_pcb.validate_and_evaluate(self.case_dir, dossier, "functional_reproduction", "functional_reproduction")
        self.assertFalse(res_sub_only["gate_passed"])
        self.assertIn("missing_verified_board_claims", {b["code"] for b in res_sub_only["gate_blockers"]})
        dossier["substitutions"][0].update(evidence_ids=["EV-001"])
        dossier["components"] = [dict(comp_id="U1", substitution_id="S1")]
        self.assertEqual(domains(), {"core_ics"})
        dossier["substitutions"][0]["domain"] = "power_tree"
        self.assertEqual(domains(), {"power_tree"})
        # board_recovery scope coverage must also reject ic_pinout_def or wrong domain
        dossier["board_meta"].update(layers=1, revision_silkscreen="V1", orientation_verified=True, recovery_scope=["netlist"])
        dossier["claims"] = [dict(claim_id="C_PIN", claim_type="ic_pinout_def", domain="netlist",
                                  subject="target_board", status="verified", statement="pinout", evidence_ids=["EV-001"])]
        dossier["coverage"] = {"netlist": dict(summary="net", claim_ids=["C_PIN"], substitution_ids=[])}
        dossier["substitutions"] = []
        res_rec = rea_pcb.validate_and_evaluate(self.case_dir, dossier, "board_recovery", "board_recovery")
        self.assertFalse(res_rec["gate_passed"])
        self.assertIn("missing_recovery_coverage:netlist", {b["code"] for b in res_rec["gate_blockers"]})

    def test_measurement_subject_must_match_original_for_export(self):
        dossier = rea_pcb.load_dossier(self.case_dir)
        row = dossier["measurements"][0]
        row.update(subject="target_board", mode="resistance", value=0.2, unit="ohm", flags=[])
        source = next(e for e in dossier["evidence"] if e["evidence_id"] == row["evidence_id"])
        source["subject"] = "reference_project:comparison"
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, result = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
        self.assertEqual(code, 1)
        self.assertFalse(result["integrity_ok"])
        self.assertFalse((self.case_dir / "derived/reconstructed-netlist.json").exists())

    def test_continuity_cannot_identify_part_or_orientation(self):
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [dict(comp_id="U1", part_number="Demo", status="verified",
                                      pin1_status="verified", identity_evidence_ids=["MS-001"],
                                      pin1_evidence_ids=["MS-001"])]
        result = rea_pcb.validate_and_evaluate(self.case_dir, dossier, "board_recovery", "board_recovery")
        self.assertTrue({"missing_target_board_component_evidence", "missing_target_board_pin1_evidence"}
                        <= {e["code"] for e in result["integrity_errors"]})

    def test_reference_only_verified_identity_and_pin1(self):
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["evidence"][0]["subject"] = "reference_project:comparison"
        dossier["components"] = [dict(comp_id="U1",part_number="Candidate",status="verified",pin1_status="verified",
                                      identity_evidence_ids=["EV-001"],pin1_evidence_ids=["EV-001"])]
        res = rea_pcb.validate_and_evaluate(self.case_dir,dossier,"board_recovery","board_recovery")
        self.assertFalse(res["gate_passed"])
        self.assertTrue({"missing_target_board_component_evidence","missing_target_board_pin1_evidence"}
                        <= {v["code"] for v in res["integrity_errors"]})

    def test_dangling_evidence_id_and_datasheet_only_board_claim_rejected(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["claims"] = [
            {
                "claim_id": "CLM-BAD-REF",
                "subject": "target_board",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "topic": "3V3 rail",
                "statement": "3.3V present",
                "status": "candidate",
                "evidence_ids": ["EV-999"],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("dangling_reference", {e["code"] for e in res["integrity_errors"]})

        dossier["claims"] = [
            {
                "claim_id": "CLM-DS-OK",
                "subject": "target_board",
                "claim_type": "ic_pinout_def",
                "domain": "core_ics",
                "topic": "SOIC-8 generic pinout",
                "statement": "Datasheet defines pin 8 as VDD",
                "status": "verified",
                "evidence_ids": ["EV-002"],
            },
            {
                "claim_id": "CLM-DS-ILLEGAL",
                "subject": "target_board",
                "claim_type": "rail_value",
                "domain": "power_tree",
                "topic": "Board U1 pin 8 connected to 3.3V",
                "statement": "Assumed from datasheet without board check",
                "status": "verified",
                "evidence_ids": ["EV-002"],
            },
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        err_codes = {e["code"] for e in res["integrity_errors"]}
        self.assertIn("datasheet_only_board_claim", err_codes)
        self.assertIn("missing_target_board_physical_evidence", err_codes)

    def test_pin_net_verified_requires_identity_pin1_and_non_ambiguous_board_proof(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [
            {
                "comp_id": "U1",
                "category": "MCU",
                "package": "LQFP-48",
                "marking": "STM32F103C8",
                "part_number": "STM32F103C8T6",
                "candidates": [],
                "side": "top",
                "grid_loc": "A1",
                "pin1_status": "unknown",
                "pin1_evidence_ids": [],
                "identity_evidence_ids": ["EV-001", "EV-002"],
                "status": "verified",
                "substitution_id": None,
            }
        ]
        dossier["claims"] = [
            {
                "claim_id": "CLM-PIN-1",
                "subject": "target_board",
                "claim_type": "pin_net",
                "domain": "power_tree",
                "component_id": "U1",
                "pin": "1",
                "net": "GND",
                "topic": "U1.1 -> GND",
                "statement": "Pin 1 tied to GND",
                "status": "verified",
                "evidence_ids": ["EV-001", "EV-002"],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("unverified_pin_net_prerequisite", {e["code"] for e in res["integrity_errors"]})

        dossier["components"][0]["pin1_status"] = "verified"
        dossier["components"][0]["pin1_evidence_ids"] = ["EV-001"]
        dossier["claims"][0]["evidence_ids"] = ["EV-002", "MS-001"]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("continuity_only_parallel_check_unresolved", {e["code"] for e in res["integrity_errors"]})

        dossier["claims"][0]["evidence_ids"] = ["EV-002", dossier["measurements"][0]["evidence_id"]]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
        self.assertEqual(code, 1)
        self.assertFalse((self.case_dir / "derived/reconstructed-netlist.json").exists())

    def import_rows(self, records, filename="extra.csv"):
        csv_file = self.incoming / filename
        csv_file.write_text("row_id,mode,probe_a,probe_b,value,unit,condition,note\n" + records, encoding="utf8")
        code, result = run_cli_inproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_file)])
        self.assertEqual(code, 0, result)

    def export_fixture(self):
        self.import_rows("R1,resistance,U1.1,GND,200,mohm,bare_board,trace\n"
                         "R2,resistance,J1.1,GND,0.4,ohm,bare_board,trace\n"
                         "R3,resistance,R1.1,R1.2,0.22,ohm,power_off,populated board\n")
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [dict(comp_id="U1", part_number="Demo", status="verified",
            identity_evidence_ids=["EV-001"], pin1_status="verified", pin1_evidence_ids=["EV-001"])]
        dossier["claims"] = [dict(claim_id="C1", claim_type="pin_net", subject="target_board",
            status="verified", component_id="U1", pin="1", net="GND", evidence_ids=["MS-002"])]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, result = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
        self.assertEqual(code, 0, result)
        return self.case_dir / "derived/reconstructed-netlist.json"

    def test_export_netlist_with_quarantine(self):
        exported = json.loads(self.export_fixture().read_bytes())
        self.assertEqual(exported["nets"], {"GND":["J1.1","U1.1"]})
        self.assertEqual(exported["parts"]["U1"]["Manufacturer Part"], "Demo")
        self.assertEqual([r["meas_id"] for r in exported["unconfirmed_resistance_pairs"]], ["MS-004"])
        self.assertEqual(exported["quarantined_continuity_pairs"],
                         [dict(meas_id="MS-001", probe_a="U1.1", probe_b="J1.4")])

    def test_unreferenced_open_conflicts_with_export(self):
        self.export_fixture()
        for endpoints, expected in (("J2.2,J2.3", 0), ("GND,U1.1", 1)):
            self.import_rows(f"OPEN,resistance,{endpoints},OL,ohm,bare_board,test open", f"open-{expected}.csv")
            code, result = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
            self.assertEqual(code, expected, result)
            if expected:
                self.assertIn("bare_board_open_conflict", {e["code"] for e in result["integrity_errors"]})

    def test_forward_netlist_cli_handoff(self):
        script = Path(os.environ.get("FORWARD_NETLIST_VERIFIER",
                      REPO_ROOT.parent/"PCB_Plus_skill"/"scripts/verify_pcb_plus.py"))
        if not script.is_file():
            if "FORWARD_NETLIST_VERIFIER" in os.environ:
                self.fail(f"Configured verifier missing: {script}")
            self.skipTest("Install the forward verifier or set FORWARD_NETLIST_VERIFIER")
        exported = self.export_fixture()
        dossier_path = self.case_dir / "hardware-dossier.json"
        valid_dossier = dossier_path.read_bytes()
        archived = self.incoming / "old-export.json"
        archived.write_bytes(exported.read_bytes())
        ordinary = self.incoming / "ordinary.json"
        graph = json.loads(archived.read_bytes())
        ordinary.write_text(json.dumps({k: graph[k] for k in ("parts", "nets")}), encoding="utf8")

        def handoff(netlist, expected, reference=None):
            args = [sys.executable, "-B", str(script), "check-netlist", "--netlist", str(netlist)]
            if reference:
                args.extend(["--reference-netlist", str(reference)])
            run = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
            self.assertEqual(json.loads(run.stdout)["ok"], expected == 0)

        report = ["report", "--case-dir", str(self.case_dir), "--export-netlist"]
        handoff(ordinary, 0, exported)
        handoff(exported, 0)
        self.import_rows("OPEN,resistance,GND,U1.1,OL,ohm,bare_board,test open", "open.csv")
        code, result = run_cli_subproc(report)
        self.assertEqual(code, 1, result)
        self.assertIn("bare_board_open_conflict", {e["code"] for e in result["integrity_errors"]})
        self.assertFalse(exported.exists())
        handoff(exported, 1)
        handoff(ordinary, 1, archived)
        exported.write_bytes(archived.read_bytes())
        handoff(exported, 1)
        handoff(ordinary, 0)
        dossier_path.write_bytes(valid_dossier)
        code, result = run_cli_subproc(report)
        self.assertEqual(code, 0, result)
        handoff(ordinary, 0, exported)
        handoff(exported, 0)

    def test_verified_pin_requires_matching_electrical_proof(self):
        self.import_rows("R1,resistance,J2.2,J2.3,OL,ohm,bare_board,unrelated\n"
                         "R2,resistance,GND,U1.1,OL,ohm,bare_board,open\n"
                         "R3,resistance,U1.1,GND,0.22,ohm,power_off,loaded\n")
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [dict(comp_id="U1", part_number="Demo", status="verified",
            identity_evidence_ids=["EV-001"], pin1_status="verified", pin1_evidence_ids=["EV-001"])]
        for eid, issue in (("MS-002","unsupported_pin_net_measurement"), ("MS-003","pin_net_open_circuit"),
                           ("MS-004","unsupported_pin_net_measurement")):
            dossier["claims"] = [dict(claim_id="C1", claim_type="pin_net", subject="target_board",
                status="verified", component_id="U1", pin="1", net="GND", evidence_ids=[eid])]
            rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
            code, result = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
            self.assertEqual(code, 1)
            self.assertIn(issue,{e["code"] for e in result["integrity_errors"]})
            self.assertFalse((self.case_dir / "derived/reconstructed-netlist.json").exists())

    def test_power_ground_short(self):
        self.import_rows("R1,resistance,VCC_3V3,GND,0.1,ohm,power_off,short candidate\n")
        code, result = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--export-netlist"])
        self.assertEqual(code, 1)
        self.assertIn("power_ground_net_short_conflict", {e["code"] for e in result["integrity_errors"]})
        self.assertFalse((self.case_dir / "derived/reconstructed-netlist.json").exists())

    def test_empty_unknowns_cannot_bypass_mandatory_coverage_or_conflicts(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["board_meta"]["high_voltage_hazard"] = True
        dossier["unknowns"] = []
        dossier["coverage"] = {}
        dossier["claims"] = [
            {
                "claim_id": "CLM-CONFLICT",
                "subject": "target_board",
                "claim_type": "rail_value",
                "domain": "power_tree",
                "topic": "U2 output voltage",
                "statement": "Silkscreen says 3.3V but bench note says 5.0V",
                "status": "conflicted",
                "evidence_ids": ["EV-001"],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--gate", "functional_reproduction"])
        self.assertEqual(code, 1)
        self.assertFalse(res["gate_passed"])
        blocker_codes = {b["code"] for b in res["gate_blockers"]}
        self.assertIn("unresolved_conflicts", blocker_codes)
        for dom in rea_pcb.MANDATORY_FUNCTIONAL_DOMAINS:
            self.assertIn(f"missing_mandatory_coverage:{dom}", blocker_codes)

        md_text = (self.case_dir / "HARDWARE.md").read_text(encoding="utf-8")
        self.assertIn("GATE BLOCKED", md_text)
        self.assertIn("HIGH VOLTAGE HAZARD", md_text)
        self.assertIn("严禁盲目上电点测", md_text)

    def test_uncalibrated_mm_claim_and_pixel_1_to_1_pseudo_scope_rejected(self) -> None:
        code, res = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--recovery-scope", "像素级 1:1"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "invalid_recovery_scope")

        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["board_meta"]["dimensions_mm"] = {
            "width_mm": 50.0,
            "height_mm": 30.0,
            "thickness_mm": 1.6,
            "evidence_ids": ["EV-001"],
        }
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, rep = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("uncalibrated_mm_dimension", {e["code"] for e in rep["integrity_errors"]})


class TestEndToEndFunctionalReproductionOnMultilayer(unittest.TestCase):
    """4-layer single-photo functional reproduction lifecycle (stage report -> CSV + substitution -> functional gate pass)."""

    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_func_4l_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "F_REA_targets_sim" / "synth_4l_func"

    def tearDown(self) -> None:
        def _clear_ro(func: Any, path_str: str, _: Any) -> None:
            os.chmod(path_str, 0o666)
            func(path_str)

        shutil.rmtree(self.tmp_root, onerror=_clear_ro)

    def test_functional_reproduction_gate_lifecycle(self) -> None:
        top_photo = self.incoming / "synth_4l_top.png"
        make_synthetic_4layer_top_png(top_photo)

        code, _ = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--board-name",
                "SYNTH-4L-FUNC",
                "--revision",
                "REV 1.2",
                "--layers",
                "4",
                "--recovery-scope",
                "netlist",
                "--file",
                str(top_photo),
                "--side",
                "top",
            ]
        )
        self.assertEqual(code, 0)

        code, _ = run_cli_subproc(
            ["view", "--case-dir", str(self.case_dir), "--evidence-id", "EV-001", "--contrast", "1.15", "--grid", "4x4"]
        )
        self.assertEqual(code, 0)

        csv_file = self.incoming / "synth_4l_bench.csv"
        csv_file.write_text(
            "row_id,mode,probe_a,probe_b,value,unit,condition,note\n"
            "M01,voltage,J1.1,J1.4,5.01,V,powered_5v0_idle,5V input rail verified\n"
            "M02,voltage,U2.2,J1.4,3.30,V,powered_5v0_idle,AMS1117-3.3 regulated rail\n"
            "M03,voltage,J1.2,J1.4,3.30,V,powered_5v0_idle,UART TX 3.3V CMOS idle high\n"
            "M04,resistance,U1.44,J1.4,10.01,kohm,power_off_discharged,BOOT0 10k pulldown to GND\n",
            encoding="utf-8",
        )
        code, _ = run_cli_subproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_file)])
        self.assertEqual(code, 0)

        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [
            {
                "comp_id": "U1",
                "category": "MCU",
                "package": "LQFP-48",
                "marking": "??32F103",
                "part_number": "unknown",
                "candidates": ["STM32F103C8T6", "GD32F103C8T6"],
                "side": "top",
                "grid_loc": "VW-001:B3",
                "pin1_status": "verified",
                "pin1_evidence_ids": ["EV-001"],
                "identity_evidence_ids": ["EV-001"],
                "status": "candidate",
                "substitution_id": "SUB-001",
            }
        ]
        dossier["substitutions"] = [
            {
                "sub_id": "SUB-001",
                "target_ref": "U1",
                "original_observation": "LQFP-48 ??32F103 MCU",
                "replacement_part": "STM32F103C8T6",
                "rationale": "Pin-compatible 3.3V LQFP-48 Cortex-M3 matching HSE & UART1.",
                "verification_plan": "Verify 3.3V rail draw and 115200 8N1 UART frame.",
                "approved_by_user": True,
                "evidence_ids": ["EV-001", "MS-002", "MS-003", "MS-004"],
            }
        ]
        dossier["claims"] = [
            {
                "claim_id": "CLM-001",
                "subject": "target_board",
                "claim_type": "rail_value",
                "domain": "power_tree",
                "topic": "5V -> 3.3V LDO rail",
                "statement": "J1.1 5.01V regulated to 3.30V at U2.2.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-001", "MS-002"],
            },
            {
                "claim_id": "CLM-002",
                "subject": "target_board",
                "claim_type": "interface_pinout",
                "domain": "external_interfaces",
                "topic": "J1 4-pin UART & 5V",
                "statement": "J1 verified as 5V/TX_3V3/RX_3V3/GND.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-001", "MS-003"],
            },
            {
                "claim_id": "CLM-003",
                "subject": "target_board",
                "claim_type": "clock_boot",
                "domain": "clock_and_boot",
                "topic": "8MHz HSE + 10k BOOT0 pulldown",
                "statement": "8.000MHz crystal and 10.01k BOOT0 pulldown verified.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-004"],
            },
            {
                "claim_id": "CLM-004",
                "subject": "target_board",
                "claim_type": "acceptance_criterion",
                "domain": "acceptance_criteria",
                "topic": "Bench power & UART boot frame",
                "statement": "5.0V input regulates to 3.30V and outputs 115200 8N1 status frame.",
                "status": "verified",
                "evidence_ids": ["MS-001", "MS-002", "MS-003"],
            },
        ]
        dossier["coverage"] = {
            "power_tree": {"summary": "5V -> 3.3V LDO verified.", "claim_ids": ["CLM-001"], "substitution_ids": []},
            "core_ics": {"summary": "U1 approved STM32F103C8T6 substitution.", "claim_ids": [], "substitution_ids": ["SUB-001"]},
            "external_interfaces": {"summary": "J1 4-pin 5V + 3.3V UART.", "claim_ids": ["CLM-002"], "substitution_ids": []},
            "clock_and_boot": {"summary": "8MHz HSE + BOOT0 10k pulldown.", "claim_ids": ["CLM-003"], "substitution_ids": []},
            "acceptance_criteria": {"summary": "3.30V rail + 115200 UART frame.", "claim_ids": ["CLM-004"], "substitution_ids": []},
        }
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        code, r_func = run_cli_subproc(["report", "--case-dir", str(self.case_dir), "--gate", "functional_reproduction"])
        self.assertEqual(code, 0)
        self.assertTrue(r_func["handoff_ready_for_forward_design"])


class TestCrossUpstreamReferenceEpro2AndRecoveryGranularity(unittest.TestCase):
    """Architect-specified cross-upstream acceptance scenario:
    1. Real execution of upstream/hw-review/parse_epro2.py on a synthetic reference .epro2 locked with subject='reference_project:ref_v1';
    2. Subject-isolation blocks marking target_board pin_net as 'verified' from reference .epro2 + datasheet alone;
    3. Honest inferred/candidate claims allow analysis_only (exit 0) with reference comparison + back/U2 capture plan, while blocking board_recovery (netlist & layer_copper);
    4. Adding calibrated bottom photo + full endpoint continuity measurements unlocks 4-layer 'netlist' recovery while STILL blocking 'layer_copper' without inner-layer geometry imagery!
    """

    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_xup_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.epro2_parse_out = self.tmp_root / "epro2_parsed"
        self.case_dir = self.tmp_root / "F_REA_targets_sim" / "cross_upstream_4l"

    def tearDown(self) -> None:
        def _clear_ro(func: Any, path_str: str, _: Any) -> None:
            os.chmod(path_str, 0o666)
            func(path_str)

        shutil.rmtree(self.tmp_root, onerror=_clear_ro)

    def test_cross_upstream_epro2_subject_isolation_and_netlist_vs_copper_gates(self) -> None:
        # Prepare 3 artifacts: synthetic 4L top photo, synthetic reference .epro2, candidate datasheet note
        top_png = self.incoming / "target_4l_top.png"
        make_synthetic_4layer_top_png(top_png)

        ref_epro2 = self.incoming / "ref_v1.epro2"
        make_synthetic_reference_epro2(ref_epro2)

        ds_doc = self.incoming / "ams1117_spec_note.pdf"
        ds_doc.write_bytes(b"%PDF-1.4 AMS1117 SOT-223 Pin1=GND Pin2=VOUT Pin3=VIN")

        # 1. Invoke real upstream/hw-review/parse_epro2.py without modifying upstream
        proc = subprocess.run(
            [sys.executable, str(UPSTREAM_PARSE_EPRO2), str(ref_epro2), str(self.epro2_parse_out)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"parse_epro2.py failed: {proc.stderr}\n{proc.stdout}")
        parsed_json_path = self.epro2_parse_out / "parsed_data.json"
        self.assertTrue(parsed_json_path.is_file())
        parsed_ref = json.loads(parsed_json_path.read_text())
        self.assertIn("AMS1117-3.3", parsed_ref["unique_parts"])
        self.assertIn("STM32F103C8T6", parsed_ref["unique_parts"])
        self.assertIn("U2", parsed_ref["designators"])

        # Lock target photo (subject=target_board), reference .epro2 & parsed JSON (subject=reference_project:ref_v1), and datasheet
        c1, ev_top = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--board-name",
                "TARGET-4L-XUP",
                "--revision",
                "REV 1.2",
                "--layers",
                "4",
                "--recovery-scope",
                "netlist,layer_copper",
                "--file",
                str(top_png),
                "--side",
                "top",
                "--scale-mm-per-px",
                "0.1",
                "--calibration-note",
                "Fiducial pitch calibrated 0.1 mm/px",
            ]
        )
        self.assertEqual(c1, 0)
        self.assertEqual(ev_top["subject"], "target_board")

        c2, ev_ref_raw = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(ref_epro2),
                "--kind",
                "document",
                "--source-type",
                "user_statement",
                "--subject",
                "reference_project:ref_v1",
                "--note",
                "Similar open-source reference board .epro2",
            ]
        )
        self.assertEqual(c2, 0)

        c3, ev_ref_parsed = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(parsed_json_path),
                "--dest-name",
                "ref_v1_parsed_data.json",
                "--kind",
                "document",
                "--source-type",
                "user_statement",
                "--subject",
                "reference_project:ref_v1",
                "--note",
                "Extracted by upstream/hw-review/parse_epro2.py",
            ]
        )
        self.assertEqual(c3, 0)

        c4, ev_ds = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(ds_doc),
                "--kind",
                "datasheet",
                "--source-type",
                "datasheet",
                "--subject",
                "datasheet_generic:AMS1117",
            ]
        )
        self.assertEqual(c4, 0)

        # Verify native schematic (.SchDoc) & reference project (.epro2) auto-inference
        ref_sch = self.incoming / "evb_ref.SchDoc"
        ref_sch.write_text("HEADER=Protel for Windows - Schematic Capture", encoding="utf-8")
        c_sch, ev_sch = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(ref_sch),
                "--subject",
                "reference_project:ref_v1",
            ]
        )
        self.assertEqual(c_sch, 0)
        self.assertEqual(ev_sch["kind"], "schematic")
        self.assertEqual(ev_sch["source_type"], "schematic")
        self.assertEqual(ev_sch["subject"], "reference_project:ref_v1")
        self.assertEqual(rea_pcb.infer_kind_and_source(Path("demo.epro2"), None, None), ("document", "reference_project"))

        run_cli_subproc(["view", "--case-dir", str(self.case_dir), "--evidence-id", ev_top["evidence_id"], "--grid", "4x4"])

        # 2. Attempt to illegally promote target_board pin_net to 'verified' using ONLY reference_project:ref_v1 + datasheet
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [
            {
                "comp_id": "U2",
                "category": "Regulator",
                "package": "SOT-223",
                "marking": "1117-??",
                "part_number": "AMS1117-3.3",
                "candidates": ["AMS1117-3.3", "AMS1117-ADJ"],
                "side": "top",
                "grid_loc": "VW-001:B2",
                "pin1_status": "verified",
                "pin1_evidence_ids": [ev_top["evidence_id"]],
                "identity_evidence_ids": [ev_top["evidence_id"], ev_ref_parsed["evidence_id"]],
                "status": "verified",
                "substitution_id": None,
            },
            {
                "comp_id": "U1",
                "category": "MCU",
                "package": "LQFP-48",
                "marking": "??32F103",
                "part_number": "unknown",
                "candidates": ["STM32F103C8T6"],
                "side": "top",
                "grid_loc": "VW-001:B3",
                "pin1_status": "verified",
                "pin1_evidence_ids": [ev_top["evidence_id"]],
                "identity_evidence_ids": [ev_top["evidence_id"]],
                "status": "candidate",
                "substitution_id": None,
            },
        ]
        dossier["claims"] = [
            {
                "claim_id": "CLM-SNEAK-REF",
                "subject": "target_board",
                "claim_type": "pin_net",
                "domain": "power_tree",
                "component_id": "U2",
                "pin": "2",
                "net": "VCC_3V3",
                "topic": "U2.2 -> VCC_3V3",
                "statement": "Claimed verified on target_board solely because ref_v1.epro2 connects U2.2 to VCC_3V3.",
                "status": "verified",
                "evidence_ids": [ev_ref_raw["evidence_id"], ev_ref_parsed["evidence_id"], ev_sch["evidence_id"], ev_ds["evidence_id"]],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        code_bad, rep_bad = run_cli_subproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code_bad, 1)
        bad_err_codes = {e["code"] for e in rep_bad["integrity_errors"]}
        self.assertIn("missing_target_board_physical_evidence", bad_err_codes)

        # 3. Downgrade to honest candidate/inferred + record unknowns for back-side photo and U2 suffix
        dossier["components"][0]["part_number"] = "unknown"
        dossier["components"][0]["status"] = "candidate"
        dossier["claims"] = [
            {
                "claim_id": "CLM-REF-CMP",
                "subject": "target_board",
                "claim_type": "pin_net",
                "domain": "power_tree",
                "component_id": "U2",
                "pin": "2",
                "net": "VCC_3V3",
                "topic": "U2.2 -> VCC_3V3 (inferred from ref_v1.epro2)",
                "statement": "Reference project ref_v1 uses AMS1117-3.3 on U2 feeding VCC_3V3; target U2 suffix smudged.",
                "status": "inferred",
                "evidence_ids": [ev_top["evidence_id"], ev_ref_parsed["evidence_id"], ev_ds["evidence_id"]],
            }
        ]
        dossier["unknowns"] = [
            {
                "unknown_id": "UNK-U2",
                "title": "U2 output voltage suffix smudged at VW-001:B2",
                "detail": "Silkscreen shows 1117-??; need macro photo at VW-001:B2 and bench rail measurement.",
                "grid_loc": "VW-001:B2",
                "next_action": "Shoot macro photo of U2 at VW-001:B2 and measure U2.2 voltage.",
                "status": "open",
                "blocking_for": ["functional_reproduction", "board_recovery"],
                "evidence_ids": [ev_top["evidence_id"]],
            },
            {
                "unknown_id": "UNK-BACK",
                "title": "Bottom side photo and 4-layer routing missing",
                "detail": "Back side uncaptured and L2/L3 inner planes unobserved.",
                "grid_loc": "VW-001:D4",
                "next_action": "Capture calibrated bottom-side photo and perform full pin-to-pin continuity sweep.",
                "status": "open",
                "blocking_for": ["board_recovery"],
                "evidence_ids": [ev_top["evidence_id"]],
            },
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        # Default analysis_only succeeds (exit 0) with reference comparison + back/U2 action plan
        code_ok, rep_ok = run_cli_subproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code_ok, 0)
        self.assertTrue(rep_ok["ok"])
        md_stage = (self.case_dir / "HARDWARE.md").read_text(encoding="utf-8")
        self.assertIn("reference_project:ref_v1", md_stage)
        self.assertIn("VW-001:B2", md_stage)

        # --gate board_recovery blocks BOTH netlist and layer_copper (exit 1)
        code_rec1, rep_rec1 = run_cli_subproc(["report", "--case-dir", str(self.case_dir), "--gate", "board_recovery"])
        self.assertEqual(code_rec1, 1)
        rec1_codes = {b["code"] for b in rep_rec1["gate_blockers"]}
        self.assertIn("multilayer_netlist_coverage_missing", rec1_codes)
        self.assertIn("multilayer_inner_geometry_missing", rec1_codes)
        self.assertIn("missing_top_or_bottom_photo", rec1_codes)

        # 4. Supplement calibrated bottom photo + full endpoint resistance/continuity measurements (NO X-ray/delayering!)
        bot_png = self.incoming / "target_4l_bottom.png"
        Image.new("RGB", (400, 300), (18, 92, 54)).save(bot_png)
        c_bot, ev_bot = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--file",
                str(bot_png),
                "--side",
                "bottom",
                "--scale-mm-per-px",
                "0.1",
            ]
        )
        self.assertEqual(c_bot, 0)

        full_net_csv = self.incoming / "full_endpoint_matrix.csv"
        full_net_csv.write_text(
            "row_id,mode,probe_a,probe_b,value,unit,condition,note\n"
            "E01,resistance,J1.1,U2.3,0.05,ohm,power_off_kelvin,Direct 5V copper link\n"
            "E02,resistance,U2.2,U1.24,0.06,ohm,power_off_kelvin,Direct 3V3 inner plane link\n"
            "E03,resistance,J1.4,U2.1,0.04,ohm,power_off_kelvin,Direct GND inner plane link\n"
            "E04,voltage,U2.2,J1.4,3.30,V,powered_5v0,Confirmed 3.3V fixed AMS1117-3.3\n",
            encoding="utf-8",
        )
        c_csv, r_csv = run_cli_subproc(["import", "--case-dir", str(self.case_dir), "--csv", str(full_net_csv)])
        self.assertEqual(c_csv, 0)

        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["board_meta"]["orientation_verified"] = True
        for comp in dossier["components"]:
            if comp["comp_id"] == "U2":
                comp["part_number"] = "AMS1117-3.3"
                comp["status"] = "verified"
            elif comp["comp_id"] == "U1":
                comp["part_number"] = "STM32F103C8T6"
                comp["status"] = "verified"
        for unk in dossier["unknowns"]:
            unk["status"] = "resolved"

        dossier["claims"] = [
            {
                "claim_id": "CLM-FULL-NET",
                "subject": "target_board",
                "claim_type": "netlist",
                "domain": "netlist",
                "topic": "Complete 4-layer endpoint netlist via full pin-to-pin Kelvin sweep",
                "statement": "100% of component pins swept and disambiguated on target_board.",
                "status": "verified",
                "evidence_ids": [ev_top["evidence_id"], ev_bot["evidence_id"], r_csv["evidence_id"]],
            },
            {
                "claim_id": "CLM-OUTER-COPPER-ONLY",
                "subject": "target_board",
                "claim_type": "layer_copper",
                "domain": "layer_copper",
                "topic": "Outer L1/L4 copper only",
                "statement": "Top and bottom copper captured; L2/L3 inner copper shapes unseen.",
                "status": "verified",
                "evidence_ids": [ev_top["evidence_id"], ev_bot["evidence_id"]],
            },
        ]
        dossier["coverage"] = {
            "netlist": {
                "summary": "All endpoint nets verified by full Kelvin resistance matrix on target_board.",
                "full_continuity_coverage": True,
                "continuity_evidence_ids": [r_csv["evidence_id"]],
                "claim_ids": ["CLM-FULL-NET"],
                "substitution_ids": [],
            },
            "layer_copper": {
                "summary": "Only L1/L4 outer copper photographed; L2/L3 geometry absent.",
                "inner_layer_geometry_covered": False,
                "claim_ids": ["CLM-OUTER-COPPER-ONLY"],
                "substitution_ids": [],
            },
        }

        # 4A. Scope = ["netlist"] ALONE -> PASSES (exit 0) thanks to full_continuity_coverage bound to target_board measurements!
        dossier["board_meta"]["recovery_scope"] = ["netlist"]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        c_net_ok, rep_net_ok = run_cli_subproc(["report", "--case-dir", str(self.case_dir), "--gate", "board_recovery"])
        self.assertEqual(c_net_ok, 0, msg=f"Expected netlist recovery pass, got: {rep_net_ok}")
        self.assertTrue(rep_net_ok["gate_passed"])

        # 4B. Scope = ["netlist", "layer_copper"] -> BLOCKED (exit 1) by multilayer_inner_geometry_missing!
        dossier["board_meta"]["recovery_scope"] = ["netlist", "layer_copper"]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        c_cop_blk, rep_cop_blk = run_cli_subproc(["report", "--case-dir", str(self.case_dir), "--gate", "board_recovery"])
        self.assertEqual(c_cop_blk, 1)
        self.assertFalse(rep_cop_blk["gate_passed"])
        cop_blk_codes = {b["code"] for b in rep_cop_blk["gate_blockers"]}
        self.assertIn("multilayer_inner_geometry_missing", cop_blk_codes)
        self.assertNotIn("multilayer_netlist_coverage_missing", cop_blk_codes)


class TestRepositoryCleanlinessAndIsolation(unittest.TestCase):
    def test_clean_root_layout_valid_links_and_zero_external_coupling(self) -> None:
        # Development tree excludes dependency checkouts and release artifacts.
        actual_root_entries = {p.name for p in REPO_ROOT.iterdir()}
        expected_root_entries = {".git", ".gitignore", "SKILL.md", "README.md", "references", "agents", "scripts", "tests", "upstream.json"}
        self.assertEqual(actual_root_entries, expected_root_entries)

        self.assertEqual(list(REPO_ROOT.rglob("SKILL.md")), [REPO_ROOT/"SKILL.md"])
        for doc in ("README.md","SKILL.md"):
            self.assertNotRegex((REPO_ROOT/doc).read_text(encoding="utf8"), r"[A-Za-z]:[\\/]")
        required_files = [
            REPO_ROOT / "SKILL.md",
            REPO_ROOT / "README.md",
            REPO_ROOT / "upstream.json",
            REFS / "evidence.md",
            REFS / "reconstruction.md",
            REFS / "handoff.md",
            REPO_ROOT / "agents/research.md",
            SCRIPTS_DIR / "sync_upstream.py",
            REFS / "measurement.md",
            REFS / "tools.md",
            REFS / "identification.md",
            REPO_ROOT / "scripts" / "rea_pcb.py",
            CACHE_DIR / "hw-review" / "SKILL.md",
            CACHE_DIR / "hw-review" / "parse_epro2.py",
            CACHE_DIR / "pcba-design-skills" / ".agents" / "skills" / "design-and-review-circuit" / "SKILL.md",
            CACHE_DIR / "rea" / ".agents" / "skills" / "reverse-engineer-anything" / "SKILL.md",
        ]
        for req in required_files:
            self.assertTrue(req.is_file(), f"Missing required file: {req}")

        skill_md = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        re_tools_md = (REFS / "tools.md").read_text(encoding="utf-8")
        self.assertTrue(skill_md.startswith("---\nname: rea-pcb\n"))

        # 2. Check relative markdown links in SKILL.md, README.md, and all runtime guides resolve on disk
        link_pat = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for md_file in [REPO_ROOT / "SKILL.md", REPO_ROOT / "README.md", *REFS.glob("*.md"), *(REPO_ROOT / "agents").glob("*.md")]:
            content = md_file.read_text(encoding="utf-8")
            for line in content.splitlines():
                self.assertLessEqual(len(line), 350, str(md_file))
            for target in link_pat.findall(content):
                if target.startswith(("http://", "https://", "#")):
                    continue
                clean_target = target.split("#", 1)[0]
                resolved = (md_file.parent / clean_target).resolve()
                self.assertTrue(resolved.exists(), f"Broken link '{target}' in {md_file}")

        expected_urls = (
            "https://ext.lceda.cn/item/pigpiggo/schematic-assistant",
            "https://github.com/easyeda/eext-datasheet-helper",
            "https://github.com/jifengshandian/easyeda-ai-assistant",
            "https://ext.lceda.cn/item/darksteel/eext-gerber-import",
            "https://ext.lceda.cn/item/darksteel/eext-pcbtosch-tool",
            "https://github.com/easyeda/eext-generate-schematic-from-netlist",
            "https://github.com/yuanzihao/SchemCP",
        )
        for url in expected_urls:
            self.assertIn(url, re_tools_md)

        # 3. Zero coupling to local external PCB repos/venvs or private test boards in authored files
        forbidden_substrings = (
            "PCB_Plus_skill",
            "E:\\PCB_skill",
            "E:/PCB_skill",
            ".venv",
            "SM64",
            "SM_car_v2",
        )
        authored_files = [
            REPO_ROOT / ".gitignore",
            REPO_ROOT / "SKILL.md",
            REPO_ROOT / "README.md",
            REPO_ROOT / "upstream.json",
            *(p for folder in (REFS, SCRIPTS_DIR, REPO_ROOT / "agents", REPO_ROOT / "tests") for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.resolve() != Path(__file__).resolve()),
        ]
        for path in authored_files:
            text = path.read_text(encoding="utf-8")
            for bad in forbidden_substrings:
                self.assertNotIn(bad, text, f"Forbidden coupling token '{bad}' found in {path}")


if __name__ == "__main__":
    unittest.main()
