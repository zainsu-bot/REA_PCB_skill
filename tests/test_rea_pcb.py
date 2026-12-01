#!/usr/bin/env python3
"""Comprehensive unittest suite for REA-PCB skill CLI, security boundaries, evidence model, and gates."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
CLI_SCRIPT = SCRIPTS_DIR / "rea_pcb.py"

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
    img = Image.new("RGB", (400, 300), (18, 92, 54))  # Dark green soldermask
    draw = ImageDraw.Draw(img)

    # Board outline & mounting holes
    draw.rectangle([4, 4, 395, 295], outline=(210, 185, 90), width=2)
    for hx, hy in ((20, 20), (380, 20), (20, 280), (380, 280)):
        draw.ellipse([hx - 7, hy - 7, hx + 7, hy + 7], fill=(40, 40, 40), outline=(220, 195, 100), width=2)

    # J1: 4-pin external header in cell A1 (top-left)
    draw.rectangle([30, 35, 95, 60], fill=(30, 30, 30), outline=(240, 240, 240), width=1)
    for idx in range(4):
        px = 40 + idx * 15
        draw.rectangle([px - 4, 43, px + 4, 52], fill=(225, 195, 90))
    draw.text((32, 22), "J1 5V TX RX GND", fill=(245, 245, 245))

    # U2: 3.3V LDO in cell B2
    draw.rectangle([115, 95, 165, 135], fill=(25, 25, 25), outline=(200, 200, 200), width=1)
    draw.ellipse([120, 100, 125, 105], fill=(255, 255, 255))  # Pin-1 dot
    draw.text((112, 82), "U2 1117-33", fill=(245, 245, 245))

    # Visible top trace from J1.1 -> U2.3 and U2.2 -> U1 rail
    draw.line([(40, 52), (40, 110), (115, 110)], fill=(45, 150, 90), width=3)
    draw.line([(165, 115), (220, 115)], fill=(45, 150, 90), width=3)

    # U1: Main LQFP MCU in cell B3 with partially abraded marking
    draw.rectangle([220, 90, 290, 160], fill=(20, 20, 20), outline=(210, 210, 210), width=1)
    draw.ellipse([226, 96, 232, 102], fill=(240, 240, 240))  # Pin-1 dimple
    draw.text((228, 118), "??32F103", fill=(150, 150, 150))
    draw.text((222, 76), "U1", fill=(245, 245, 245))

    # Y1: 8.000MHz crystal in cell C3
    draw.rectangle([230, 185, 280, 210], fill=(195, 198, 205), outline=(90, 90, 90), width=1)
    draw.text((233, 192), "8.000M", fill=(30, 30, 30))
    draw.text((230, 172), "Y1", fill=(245, 245, 245))

    # Layer stackup & revision silkscreen window
    draw.text((255, 268), "SYNTH-4L REV 1.2 [L1/L2/L3/L4]", fill=(245, 245, 245))
    img.save(dest, format="PNG")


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
            REPO_ROOT / "sub_case",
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

        # 1. Traversal via --out ..
        code, res = run_cli_inproc(
            ["report", "--case-dir", str(self.case_dir), "--out", "../outside_sink/HARDWARE.md"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "path_security_violation")
        self.assertFalse((outside_dir / "HARDWARE.md").exists())

        # 2. Absolute --out outside case_dir
        abs_out = outside_dir / "ABS_HARDWARE.md"
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir), "--out", str(abs_out)])
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "path_security_violation")
        self.assertFalse(abs_out.exists())

        # 3. Windows junction inside case_dir pointing to outside_dir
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

        # Re-intaking exact same file bytes is idempotent and does not corrupt originals/
        code, r_same = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--file", str(img_v1), "--side", "top"]
        )
        self.assertEqual(code, 0)
        self.assertTrue(r_same["reused"])
        self.assertEqual(r_same["evidence_id"], r1["evidence_id"])

        # Attempting to overwrite photo.png with different bytes MUST fail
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

        # Attempting to write report into originals/ MUST fail
        code, r_rep_bad = run_cli_inproc(
            ["report", "--case-dir", str(self.case_dir), "--out", "originals/HARDWARE.md"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(r_rep_bad["error_code"], "original_immutability_violation")

        # Create a derived view, then move the entire case directory and re-verify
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
        self.assertTrue((relocated_dir / "HARDWARE.md").exists())


class TestViewAndMeasurements(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_view_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "case_view"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_crop_rotate_mirror_grid_mapping_and_mm_calibration_guard(self) -> None:
        # Create 120x80 bottom image with unique red marker at (45, 48)
        bot_img = Image.new("RGB", (120, 80), (0, 0, 0))
        bot_img.putpixel((45, 48), (255, 0, 0))
        bot_path = self.incoming / "bottom_uncal.png"
        bot_img.save(bot_path)

        code, ev1 = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--file", str(bot_path), "--side", "bottom"]
        )
        self.assertEqual(code, 0)
        self.assertIsNone(ev1["scale_mm_per_px"])

        # Uncalibrated image MUST reject --annotate-mm and --measure-mm
        code, bad_mm = run_cli_inproc(
            ["view", "--case-dir", str(self.case_dir), "--evidence-id", "EV-001", "--annotate-mm"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(bad_mm["error_code"], "uncalibrated_scale_mm")

        # Crop (20, 20, 60, 40) -> marker is at crop (25, 28) in 60x40
        # Rotate 90 CW -> size becomes 40x60, marker at (40 - 1 - 28, 25) = (11, 25)
        # Mirror-H -> size stays 40x60, marker at (40 - 1 - 11, 25) = (28, 25) inside cell B3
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
        vw_rec = dossier["derived_views"][0]
        cmap = vw_rec["coord_mapping"]
        self.assertIn("A1", cmap["grid_cells"])
        self.assertIn("D4", cmap["grid_cells"])

        # Verify forward & inverse mapping hits exact marker pixel (45, 48) <-> (28, 25)
        vx, vy = rea_pcb.map_original_px_to_view(45, 48, cmap)
        self.assertEqual((vx, vy), (28, 25))
        ox, oy = rea_pcb.map_view_px_to_original(28, 25, cmap)
        self.assertEqual((ox, oy), (45, 48))

        b3_orig = cmap["grid_cells"]["B3"]["orig_bbox_px"]
        self.assertTrue(b3_orig[0] <= 45 <= b3_orig[2])
        self.assertTrue(b3_orig[1] <= 48 <= b3_orig[3])

        # Verify actual rendered PNG has the red marker at (28, 25)
        with Image.open(self.case_dir / vw_rec["rel_path"]) as rendered:
            self.assertEqual(rendered.getpixel((28, 25)), (255, 0, 0))

        # Intake calibrated photo (0.05 mm/px) and verify --measure-mm works accurately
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
        self.assertIn("parallel_or_low_ohm_check_required", by_row["R4"]["flags"])
        self.assertEqual(len(dossier["claims"]), 0)  # Never auto-fabricates net merge claims


class TestTwoDimensionalEvidenceAndGates(unittest.TestCase):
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
        run_cli_inproc(["intake", "--case-dir", str(self.case_dir), "--file", str(ds_p), "--kind", "datasheet", "--source-type", "datasheet"])
        run_cli_inproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_p)])

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_dangling_evidence_id_and_datasheet_only_board_claim_rejected(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        # 1. Dangling EV-999
        dossier["claims"] = [
            {
                "claim_id": "CLM-BAD-REF",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "subject": "3V3 rail",
                "statement": "3.3V present",
                "status": "candidate",
                "evidence_ids": ["EV-999"],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        err_codes = {e["code"] for e in res["integrity_errors"]}
        self.assertIn("dangling_reference", err_codes)

        # 2. Datasheet alone CAN verify ic_pinout_def, CANNOT verify board-level power_rail
        dossier["claims"] = [
            {
                "claim_id": "CLM-DS-OK",
                "claim_type": "ic_pinout_def",
                "domain": "core_ics",
                "subject": "SOIC-8 generic pinout",
                "statement": "Datasheet defines pin 8 as VDD",
                "status": "verified",
                "evidence_ids": ["EV-002"],
            },
            {
                "claim_id": "CLM-DS-ILLEGAL",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "subject": "Board U1 pin 8 connected to 3.3V",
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

    def test_pin_net_verified_requires_identity_pin1_and_non_ambiguous_board_proof(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        # U1 has pin1_status='unknown' -> pin_net verified must fail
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
                "claim_type": "pin_net",
                "domain": "power_tree",
                "component_id": "U1",
                "pin": "1",
                "net": "GND",
                "subject": "U1.1 -> GND",
                "statement": "Pin 1 tied to GND",
                "status": "verified",
                "evidence_ids": ["EV-001", "EV-002"],
            }
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("unverified_pin_net_prerequisite", {e["code"] for e in res["integrity_errors"]})

        # Fix pin1_status='verified', but rely solely on flagged continuity MS-001 (no photo trace) -> must fail
        dossier["components"][0]["pin1_status"] = "verified"
        dossier["components"][0]["pin1_evidence_ids"] = ["EV-001"]
        dossier["claims"][0]["evidence_ids"] = ["EV-002", "MS-001"]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)
        code, res = run_cli_inproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 1)
        self.assertIn("continuity_only_parallel_check_unresolved", {e["code"] for e in res["integrity_errors"]})

    def test_empty_unknowns_cannot_bypass_mandatory_coverage_or_conflicts(self) -> None:
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["board_meta"]["high_voltage_hazard"] = True
        dossier["unknowns"] = []  # Deliberately empty unknowns array!
        dossier["coverage"] = {}  # Deliberately empty mandatory coverage!
        dossier["claims"] = [
            {
                "claim_id": "CLM-CONFLICT",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "subject": "U2 output voltage",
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
        # 1. CLI --recovery-scope rejects '像素级 1:1'
        code, res = run_cli_inproc(
            ["intake", "--case-dir", str(self.case_dir), "--recovery-scope", "像素级 1:1"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(res["error_code"], "invalid_recovery_scope")

        # 2. Uncalibrated EV-001 cannot support board_meta.dimensions_mm or dimension_mm claim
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

    def test_two_layer_calibrated_board_recovery_passes_when_complete(self) -> None:
        case_2l = self.tmp_root / "case_2l_recovery"
        top_cal = self.incoming / "2l_top.png"
        bot_cal = self.incoming / "2l_bot.png"
        Image.new("RGB", (200, 120), (15, 85, 45)).save(top_cal)
        Image.new("RGB", (200, 120), (15, 85, 45)).save(bot_cal)

        run_cli_inproc(
            [
                "intake",
                "--case-dir",
                str(case_2l),
                "--board-name",
                "BREAKOUT-2L",
                "--revision",
                "REV-A",
                "--layers",
                "2",
                "--recovery-scope",
                "dimensions,netlist",
                "--file",
                str(top_cal),
                "--side",
                "top",
                "--scale-mm-per-px",
                "0.1",
                "--calibration-note",
                "Calibrated flatbed scan 20.0x12.0 mm",
            ]
        )
        run_cli_inproc(
            [
                "intake",
                "--case-dir",
                str(case_2l),
                "--file",
                str(bot_cal),
                "--side",
                "bottom",
                "--scale-mm-per-px",
                "0.1",
            ]
        )

        dossier = rea_pcb.load_dossier(case_2l)
        dossier["board_meta"]["orientation_verified"] = True
        dossier["board_meta"]["dimensions_mm"] = {
            "width_mm": 20.0,
            "height_mm": 12.0,
            "thickness_mm": None,
            "evidence_ids": ["EV-001"],
        }
        dossier["components"] = [
            {
                "comp_id": "R1",
                "category": "Resistor",
                "package": "0603",
                "marking": "103",
                "part_number": "RES-10K-0603",
                "candidates": [],
                "side": "top",
                "grid_loc": "A1",
                "pin1_status": "verified",
                "pin1_evidence_ids": ["EV-001"],
                "identity_evidence_ids": ["EV-001"],
                "status": "verified",
                "substitution_id": None,
            }
        ]
        dossier["claims"] = [
            {
                "claim_id": "CLM-DIM",
                "claim_type": "dimension_mm",
                "domain": "dimensions",
                "subject": "Board outline 20.0 x 12.0 mm",
                "statement": "Measured from calibrated 0.1 mm/px scan EV-001.",
                "status": "verified",
                "evidence_ids": ["EV-001"],
            },
            {
                "claim_id": "CLM-NET",
                "claim_type": "netlist",
                "domain": "netlist",
                "subject": "Complete 2-layer 2-node netlist",
                "statement": "All top and bottom copper tracks fully visible and traced across EV-001 and EV-002.",
                "status": "verified",
                "evidence_ids": ["EV-001", "EV-002"],
            },
        ]
        dossier["coverage"] = {
            "dimensions": {"summary": "20.0 x 12.0 mm outline verified.", "claim_ids": ["CLM-DIM"], "substitution_ids": []},
            "netlist": {"summary": "Full 2-layer endpoint netlist verified.", "claim_ids": ["CLM-NET"], "substitution_ids": []},
        }
        rea_pcb.atomic_write_json(case_2l, "hardware-dossier.json", dossier)

        code, rep = run_cli_inproc(["report", "--case-dir", str(case_2l), "--gate", "board_recovery"])
        self.assertEqual(code, 0)
        self.assertTrue(rep["gate_passed"])


class TestEndToEndSyntheticMultilayerBoard(unittest.TestCase):
    """End-to-end acceptance fixture: 4-layer board with single top photo -> stage report -> bench CSV + substitution -> gated sign-off."""

    def setUp(self) -> None:
        self.tmp_root = Path(tempfile.mkdtemp(prefix="rea_pcb_e2e_4l_"))
        self.incoming = self.tmp_root / "incoming"
        self.incoming.mkdir()
        self.case_dir = self.tmp_root / "F_REA_targets_sim" / "synth_4l_ctrl"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_synthetic_4layer_board_lifecycle(self) -> None:
        top_photo = self.incoming / "synth_4l_top.png"
        make_synthetic_4layer_top_png(top_photo)

        # Step 1: Subprocess intake of single top photo (4-layer board, uncalibrated)
        code, r_in = run_cli_subproc(
            [
                "intake",
                "--case-dir",
                str(self.case_dir),
                "--board-name",
                "SYNTH-4L-CTRL",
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
                "--note",
                "Initial top-only overview photo of 4-layer controller board",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(r_in["evidence_id"], "EV-001")
        self.assertEqual((r_in["width_px"], r_in["height_px"]), (400, 300))

        # Step 2: Subprocess view with 4x4 grid & contrast boost
        code, r_vw = run_cli_subproc(
            [
                "view",
                "--case-dir",
                str(self.case_dir),
                "--evidence-id",
                "EV-001",
                "--contrast",
                "1.15",
                "--grid",
                "4x4",
                "--note",
                "4x4 grid localization overlay",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(r_vw["view_id"], "VW-001")

        # Step 3: Populate honest initial single-photo dossier (inferred/candidate claims + grid-anchored unknowns)
        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["components"] = [
            {
                "comp_id": "J1",
                "category": "Connector",
                "package": "HDR-1x4-2.54",
                "marking": "J1 5V TX RX GND",
                "part_number": "HDR-1X4",
                "candidates": [],
                "side": "top",
                "grid_loc": "VW-001:A1",
                "pin1_status": "verified",
                "pin1_evidence_ids": ["EV-001"],
                "identity_evidence_ids": ["EV-001"],
                "status": "verified",
                "substitution_id": None,
            },
            {
                "comp_id": "U2",
                "category": "Regulator",
                "package": "SOT-223",
                "marking": "1117-33",
                "part_number": "AMS1117-3.3",
                "candidates": [],
                "side": "top",
                "grid_loc": "VW-001:B2",
                "pin1_status": "verified",
                "pin1_evidence_ids": ["EV-001"],
                "identity_evidence_ids": ["EV-001"],
                "status": "verified",
                "substitution_id": None,
            },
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
                "substitution_id": None,
            },
            {
                "comp_id": "Y1",
                "category": "Crystal",
                "package": "HC-49S",
                "marking": "8.000M",
                "part_number": "CRYSTAL-8MHZ",
                "candidates": [],
                "side": "top",
                "grid_loc": "VW-001:C3",
                "pin1_status": "verified",
                "pin1_evidence_ids": ["EV-001"],
                "identity_evidence_ids": ["EV-001"],
                "status": "verified",
                "substitution_id": None,
            },
        ]
        dossier["claims"] = [
            {
                "claim_id": "CLM-001",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "subject": "5V -> 3.3V LDO topology",
                "statement": "Top copper suggests J1.1 feeds U2 input and U2 outputs 3.3V rail, pending voltage check.",
                "status": "inferred",
                "evidence_ids": ["EV-001"],
            },
            {
                "claim_id": "CLM-002",
                "claim_type": "interface_pinout",
                "domain": "external_interfaces",
                "subject": "J1 4-pin UART & 5V header",
                "statement": "Silkscreen marks J1 as 5V/TX/RX/GND, logic level pending verification.",
                "status": "candidate",
                "evidence_ids": ["EV-001"],
            },
        ]
        dossier["unknowns"] = [
            {
                "unknown_id": "UNK-001",
                "title": "U1 abraded vendor prefix",
                "detail": "Silkscreen shows ??32F103 in LQFP-48; exact vendor/flash size unconfirmed.",
                "grid_loc": "VW-001:B3",
                "next_action": "Capture oblique macro photo at VW-001:B3 or confirm forward design_substitution.",
                "status": "open",
                "blocking_for": ["functional_reproduction", "board_recovery"],
                "evidence_ids": ["EV-001"],
            },
            {
                "unknown_id": "UNK-002",
                "title": "Power rails, BOOT0 strap, and J1 UART levels unmeasured",
                "detail": "No bench measurements yet for 5V/3.3V rails, BOOT0 resistor, or UART idle voltage.",
                "grid_loc": "VW-001:A1",
                "next_action": "Measure J1.1/U2.2 voltages, J1.2/J1.3 UART level, and U1 BOOT0 pulldown at VW-001:A1 / VW-001:B3.",
                "status": "open",
                "blocking_for": ["functional_reproduction", "board_recovery"],
                "evidence_ids": ["EV-001"],
            },
            {
                "unknown_id": "UNK-003",
                "title": "4-layer inner planes/tracks and bottom side unseen",
                "detail": "Only top photo available; L2/L3 inner layers and bottom side are unobserved.",
                "grid_loc": "VW-001:D4",
                "next_action": "Provide bottom photo and inner-layer evidence if original netlist recovery is desired.",
                "status": "open",
                "blocking_for": ["board_recovery"],
                "evidence_ids": ["EV-001"],
            },
        ]
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        # Step 4A: Default report (analysis_only) MUST succeed (exit 0) with grid localization & next actions
        code, r_stage = run_cli_subproc(["report", "--case-dir", str(self.case_dir)])
        self.assertEqual(code, 0)
        self.assertTrue(r_stage["ok"])
        self.assertEqual(r_stage["goal"], "analysis_only")
        self.assertFalse(r_stage["handoff_ready_for_forward_design"])
        stage_md = (self.case_dir / "HARDWARE.md").read_text(encoding="utf-8")
        self.assertIn("VW-001:B3", stage_md)
        self.assertIn("VW-001:A1", stage_md)
        self.assertIn("下一步定点补拍 / 补测验证步骤", stage_md)

        # Step 4B: Same dossier MUST fail --gate functional_reproduction (exit 1)
        code, r_gate_func_1 = run_cli_subproc(
            ["report", "--case-dir", str(self.case_dir), "--gate", "functional_reproduction"]
        )
        self.assertEqual(code, 1)
        self.assertFalse(r_gate_func_1["gate_passed"])
        func_blockers_1 = {b["code"] for b in r_gate_func_1["gate_blockers"]}
        self.assertIn("open_blocking_unknowns", func_blockers_1)
        self.assertIn("missing_mandatory_coverage:power_tree", func_blockers_1)
        self.assertIn("missing_mandatory_coverage:core_ics", func_blockers_1)

        # Step 4C: Same dossier MUST fail --gate board_recovery (exit 1)
        code, r_gate_rec_1 = run_cli_subproc(
            ["report", "--case-dir", str(self.case_dir), "--gate", "board_recovery"]
        )
        self.assertEqual(code, 1)
        self.assertFalse(r_gate_rec_1["gate_passed"])
        rec_blockers_1 = {b["code"] for b in r_gate_rec_1["gate_blockers"]}
        self.assertIn("multilayer_inner_coverage_missing", rec_blockers_1)
        self.assertIn("missing_top_or_bottom_photo", rec_blockers_1)

        # Step 5: Supplement bench measurement CSV + explicit user-approved design_substitution
        csv_file = self.incoming / "synth_4l_bench.csv"
        csv_file.write_text(
            "row_id,mode,probe_a,probe_b,value,unit,condition,note\n"
            "M01,voltage,J1.1,J1.4,5.01,V,powered_5v0_idle,5V input rail verified\n"
            "M02,voltage,U2.2,J1.4,3.30,V,powered_5v0_idle,AMS1117-3.3 regulated rail\n"
            "M03,voltage,J1.2,J1.4,3.30,V,powered_5v0_idle,UART TX 3.3V CMOS idle high, emits 115200 8N1 heartbeat\n"
            "M04,resistance,U1.44,J1.4,10.01,kohm,power_off_discharged,BOOT0 10k pulldown to GND\n"
            "M05,continuity,J1.4,U2.1,0.15,ohm,power_off_discharged,GND return check\n",
            encoding="utf-8",
        )
        code, r_imp = run_cli_subproc(["import", "--case-dir", str(self.case_dir), "--csv", str(csv_file)])
        self.assertEqual(code, 0)
        self.assertEqual(r_imp["continuity_flagged_rows"], 1)

        dossier = rea_pcb.load_dossier(self.case_dir)
        dossier["substitutions"] = [
            {
                "sub_id": "SUB-001",
                "target_ref": "U1",
                "original_observation": "LQFP-48 ??32F103 MCU running 8MHz HSE & 3.3V UART1 on J1",
                "replacement_part": "STM32F103C8T6",
                "rationale": "Pin-compatible LQFP-48 3.3V Cortex-M3 matching 8MHz crystal pins, BOOT0 strap, and UART1 pinout.",
                "verification_plan": "Verify 3.3V current draw < 35mA and 115200 bps UART1 frame compatibility on bench.",
                "approved_by_user": True,
                "evidence_ids": ["EV-001", "MS-002", "MS-003", "MS-004"],
            }
        ]
        for comp in dossier["components"]:
            if comp["comp_id"] == "U1":
                comp["substitution_id"] = "SUB-001"

        dossier["claims"] = [
            {
                "claim_id": "CLM-001",
                "claim_type": "power_rail",
                "domain": "power_tree",
                "subject": "5V input -> AMS1117-3.3 -> 3.30V rail",
                "statement": "J1.1 5.01V feeds U2 AMS1117-3.3 producing 3.30V rail referenced to J1.4 GND.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-001", "MS-002"],
            },
            {
                "claim_id": "CLM-002",
                "claim_type": "interface_pinout",
                "domain": "external_interfaces",
                "subject": "J1 4-pin interface (1:5V, 2:TX_3V3, 3:RX_3V3, 4:GND)",
                "statement": "Verified 5V power input and 3.3V CMOS UART 115200 8N1 interface on J1.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-001", "MS-003"],
            },
            {
                "claim_id": "CLM-003",
                "claim_type": "clock_boot",
                "domain": "clock_and_boot",
                "subject": "8.000 MHz HSE crystal Y1 & 10k BOOT0 pulldown",
                "statement": "Y1 provides 8.000 MHz HSE clock and U1.44 BOOT0 has verified 10.01k pulldown to boot from Flash.",
                "status": "verified",
                "evidence_ids": ["EV-001", "MS-004"],
            },
            {
                "claim_id": "CLM-004",
                "claim_type": "acceptance_criterion",
                "domain": "acceptance_criteria",
                "subject": "Bench functional acceptance criteria",
                "statement": "5.0V+-5% input regulates to 3.30V+-2% and outputs 115200 8N1 status frame on J1.2 within 200ms of boot.",
                "status": "verified",
                "evidence_ids": ["MS-001", "MS-002", "MS-003"],
            },
        ]
        for unk in dossier["unknowns"]:
            if unk["unknown_id"] in ("UNK-001", "UNK-002"):
                unk["status"] = "resolved"
        dossier["coverage"] = {
            "power_tree": {
                "summary": "5V input via J1.1 to U2 AMS1117-3.3 generating main 3.3V rail.",
                "claim_ids": ["CLM-001"],
                "substitution_ids": [],
            },
            "core_ics": {
                "summary": "U1 replaced via user-approved STM32F103C8T6 forward substitution; U2 confirmed AMS1117-3.3.",
                "claim_ids": ["CLM-001"],
                "substitution_ids": ["SUB-001"],
            },
            "external_interfaces": {
                "summary": "J1 1x4 2.54mm header: Pin1=5V, Pin2=UART_TX(3.3V), Pin3=UART_RX(3.3V), Pin4=GND.",
                "claim_ids": ["CLM-002"],
                "substitution_ids": [],
            },
            "clock_and_boot": {
                "summary": "8.000 MHz crystal Y1 on HSE + 10kohm BOOT0 pulldown to GND.",
                "claim_ids": ["CLM-003"],
                "substitution_ids": [],
            },
            "acceptance_criteria": {
                "summary": "Regulates 5V to 3.30V and transmits 115200 8N1 boot frame on J1.2.",
                "claim_ids": ["CLM-004"],
                "substitution_ids": [],
            },
        }
        rea_pcb.atomic_write_json(self.case_dir, "hardware-dossier.json", dossier)

        # Step 6A: --gate functional_reproduction NOW PASSES (exit 0)!
        code, r_gate_func_2 = run_cli_subproc(
            ["report", "--case-dir", str(self.case_dir), "--gate", "functional_reproduction"]
        )
        self.assertEqual(code, 0)
        self.assertTrue(r_gate_func_2["gate_passed"])
        self.assertTrue(r_gate_func_2["handoff_ready_for_forward_design"])
        passed_md = (self.case_dir / "HARDWARE.md").read_text(encoding="utf-8")
        self.assertIn("GATE PASSED: `functional_reproduction`", passed_md)

        # Step 6B: --gate board_recovery (netlist) STILL BLOCKED (exit 1) due to 4-layer inner layers uncovered!
        code, r_gate_rec_2 = run_cli_subproc(
            ["report", "--case-dir", str(self.case_dir), "--gate", "board_recovery"]
        )
        self.assertEqual(code, 1)
        self.assertFalse(r_gate_rec_2["gate_passed"])
        rec_blockers_2 = {b["code"] for b in r_gate_rec_2["gate_blockers"]}
        self.assertIn("multilayer_inner_coverage_missing", rec_blockers_2)
        self.assertIn("substitution_disallowed_in_netlist_recovery", rec_blockers_2)
        blocked_md = (self.case_dir / "HARDWARE.md").read_text(encoding="utf-8")
        self.assertIn("GATE BLOCKED: `board_recovery`", blocked_md)


class TestRepositoryCleanlinessAndIsolation(unittest.TestCase):
    def test_zero_external_pcb_repo_or_private_board_coupling(self) -> None:
        required_files = [
            REPO_ROOT / "SKILL.md",
            REPO_ROOT / "README.md",
            REPO_ROOT / "references" / "evidence-and-gates.md",
            REPO_ROOT / "references" / "measurement-csv.md",
            REPO_ROOT / "references" / "re-tools.md",
            REPO_ROOT / "scripts" / "rea_pcb.py",
        ]
        for req in required_files:
            self.assertTrue(req.is_file(), f"Missing required repository file: {req}")

        skill_md = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        readme_md = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        re_tools_md = (REPO_ROOT / "references" / "re-tools.md").read_text(encoding="utf-8")
        self.assertTrue(skill_md.startswith("---\nname: rea-pcb\n"))
        self.assertIn("references/re-tools.md", skill_md)
        self.assertIn("references/re-tools.md", readme_md)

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

        # Check all non-test repository files for zero dependency on external repos/venvs or private boards
        forbidden_substrings = (
            "PCB_Plus_skill",
            "E:\\PCB_skill",
            "E:/PCB_skill",
            ".venv",
            "SM64",
            "SM_car_v2",
        )
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if ".git" in path.parts or "__pycache__" in path.parts:
                continue
            if path.resolve() == Path(__file__).resolve():
                continue
            text = path.read_text(encoding="utf-8")
            for bad in forbidden_substrings:
                self.assertNotIn(bad, text, f"Forbidden coupling token '{bad}' found in {path}")


if __name__ == "__main__":
    unittest.main()
