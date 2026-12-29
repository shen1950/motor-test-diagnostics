#!/usr/bin/env python3
"""Synthetic tests for scripts/three_phase_analyze.py (three-phase sequence components)."""
from __future__ import annotations

import cmath
import csv
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import three_phase_analyze as tp  # noqa: E402


def run_cli(args, timeout: float = 120.0):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "three_phase_analyze.py")] + [str(a) for a in args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


def write_three_phase_csv(path: Path, fs: float = 2000.0, duration: float = 2.0,
                          columns=None):
    """columns: dict name -> callable(t)->value, in CSV order."""
    n = int(round(fs * duration))
    names = list(columns.keys())
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["time"] + names)
        for i in range(n):
            t = i / fs
            w.writerow([t] + [columns[name](t) for name in names])
    return path


def balanced_columns(f1=50.0, amps=(5.0, 5.0, 5.0), phases_deg=(0.0, -120.0, 120.0)):
    w = 2.0 * math.pi * f1
    return {
        "ia": lambda t: amps[0] * math.cos(w * t + math.radians(phases_deg[0])),
        "ib": lambda t: amps[1] * math.cos(w * t + math.radians(phases_deg[1])),
        "ic": lambda t: amps[2] * math.cos(w * t + math.radians(phases_deg[2])),
    }


def run_json(csv_path: Path, extra=()):
    proc = run_cli(["--input", csv_path] + list(extra))
    if proc.returncode != 0:
        raise AssertionError(f"CLI failed rc={proc.returncode}: {proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout)


class ThreePhaseAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_phasor_recovers_amplitude_and_phase(self):
        fs, n, f1 = 2000.0, 4000, 50.0
        x = [3.0 * math.cos(2 * math.pi * f1 * i / fs + 0.4) for i in range(n)]
        z = tp.phasor_at(x, fs, f1)
        self.assertAlmostEqual(abs(z), 3.0, places=6)
        self.assertAlmostEqual(math.degrees(cmath.phase(z)), math.degrees(0.4), places=4)

    def test_balanced_three_phase(self):
        p = write_three_phase_csv(self.dir / "balanced.csv", columns=balanced_columns())
        data = run_json(p, ["--f1-hz", "50"])
        seq = data["sequence_components"]
        ab = data["alpha_beta"]
        dq = data["park_dq"]
        self.assertLess(abs(seq["negative_sequence_pct"]), 1e-3)
        self.assertLess(abs(seq["zero_sequence_pct"]), 1e-3)
        self.assertAlmostEqual(seq["positive"]["amplitude"], 5.0, places=3)
        self.assertAlmostEqual(ab["ellipticity"], 1.0, places=4)
        self.assertAlmostEqual(ab["ellipticity_from_sequence"], 1.0, places=4)
        self.assertLess(dq["dq_2f1_amplitude"], 1e-3)
        self.assertAlmostEqual(dq["mean_magnitude"], 5.0, places=3)
        degs = [ph["fundamental_phase_deg"] for ph in data["phases"]]
        self.assertAlmostEqual(degs[0], 0.0, delta=0.05)
        self.assertAlmostEqual(degs[1], -120.0, delta=0.05)
        self.assertAlmostEqual(degs[2], 120.0, delta=0.05)

    def test_unbalanced_amplitudes_match_sequence_and_ellipse(self):
        cols = balanced_columns(amps=(5.0, 4.0, 4.5))
        p = write_three_phase_csv(self.dir / "unbalanced.csv", columns=cols)
        data = run_json(p, ["--f1-hz", "50"])
        a = cmath.exp(1j * 2 * math.pi / 3)
        pa, pb, pc = 5.0, 4.0 * cmath.exp(-1j * 2 * math.pi / 3), 4.5 * cmath.exp(1j * 2 * math.pi / 3)
        i1 = (pa + a * pb + a * a * pc) / 3
        i2 = (pa + a * a * pb + a * pc) / 3
        i0 = (pa + pb + pc) / 3
        exp_neg = abs(i2) / abs(i1) * 100.0
        exp_zero = abs(i0) / abs(i1) * 100.0
        exp_ell = (abs(i1) - abs(i2)) / (abs(i1) + abs(i2))
        seq = data["sequence_components"]
        ab = data["alpha_beta"]
        dq = data["park_dq"]
        self.assertAlmostEqual(seq["negative_sequence_pct"], exp_neg, places=3)
        self.assertAlmostEqual(seq["zero_sequence_pct"], exp_zero, places=3)
        self.assertAlmostEqual(ab["ellipticity"], exp_ell, places=3)
        self.assertAlmostEqual(ab["ellipticity_from_sequence"], exp_ell, places=3)
        self.assertAlmostEqual(dq["dq_2f1_amplitude"], abs(i2), places=3)
        self.assertAlmostEqual(dq["negative_sequence_pct_from_dq"], exp_neg, places=3)

    def test_zero_sequence_injection(self):
        base = balanced_columns()
        zero = lambda t: 1.0 * math.cos(2 * math.pi * 50.0 * t + 0.7)
        cols = {k: (lambda t, f=base[k]: f(t) + zero(t)) for k in base}
        p = write_three_phase_csv(self.dir / "zeroseq.csv", columns=cols)
        data = run_json(p, ["--f1-hz", "50"])
        seq = data["sequence_components"]
        self.assertAlmostEqual(seq["zero_sequence_pct"], 20.0, places=3)
        self.assertLess(abs(seq["negative_sequence_pct"]), 1e-3)
        # 零序不进入 αβ / dq：轨迹仍为圆
        self.assertAlmostEqual(data["alpha_beta"]["ellipticity"], 1.0, places=4)
        self.assertLess(data["park_dq"]["dq_2f1_amplitude"], 1e-3)

    def test_positive_plus_negative_sequence(self):
        w = 2.0 * math.pi * 50.0
        r120 = math.radians(120.0)
        cols = {
            "ia": lambda t: 5.0 * math.cos(w * t) + 1.0 * math.cos(w * t),
            "ib": lambda t: 5.0 * math.cos(w * t - r120) + 1.0 * math.cos(w * t + r120),
            "ic": lambda t: 5.0 * math.cos(w * t + r120) + 1.0 * math.cos(w * t - r120),
        }
        p = write_three_phase_csv(self.dir / "posneg.csv", columns=cols)
        data = run_json(p, ["--f1-hz", "50"])
        seq = data["sequence_components"]
        ab = data["alpha_beta"]
        self.assertAlmostEqual(seq["negative_sequence_pct"], 20.0, places=3)
        self.assertAlmostEqual(ab["ellipticity"], 4.0 / 6.0, places=3)
        self.assertAlmostEqual(data["park_dq"]["dq_2f1_amplitude"], 1.0, places=3)

    def test_f1_estimated_from_spectrum(self):
        p = write_three_phase_csv(self.dir / "est.csv", columns=balanced_columns())
        data = run_json(p, [])
        self.assertEqual(data["f1"]["source"], "estimated_from_phase_spectrum")
        self.assertAlmostEqual(data["f1"]["value_hz"], 50.0, delta=0.1)
        self.assertTrue(any("估计基频" in w for w in data["warnings"]))

    def test_f1_from_motor_json(self):
        p = write_three_phase_csv(self.dir / "motor.csv", columns=balanced_columns())
        data = run_json(p, ["--motor-json", str(FIXTURES / "current_broken_bar_motor.json")])
        self.assertEqual(data["f1"]["source"], "motor_json")
        self.assertAlmostEqual(data["f1"]["value_hz"], 50.0, places=6)

    def test_swapped_phase_order_reports_near_zero_positive_sequence(self):
        base = balanced_columns()
        cols = {"ia": base["ia"], "ic": base["ic"], "ib": base["ib"]}
        p = write_three_phase_csv(self.dir / "swapped.csv", columns=cols)
        data = run_json(p, ["--f1-hz", "50"])
        seq = data["sequence_components"]
        self.assertLess(seq["positive"]["amplitude"], 1e-3)
        self.assertAlmostEqual(seq["negative"]["amplitude"], 5.0, places=3)
        self.assertIsNone(seq["negative_sequence_pct"])
        self.assertTrue(any("正序分量接近零" in w for w in data["warnings"]))

    def test_channel_count_and_columns(self):
        base = balanced_columns()
        cols = {"ch1": base["ia"], "ch2": base["ib"], "ch3": base["ic"], "ch4": base["ia"]}
        p = write_three_phase_csv(self.dir / "four.csv", columns=cols)
        proc = run_cli(["--input", p, "--f1-hz", "50"])
        self.assertEqual(proc.returncode, 2)
        err = json.loads(proc.stdout)
        self.assertIn("--columns", err["missing_inputs"])
        # 指定三列后可正常分析
        data = run_json(p, ["--f1-hz", "50", "--columns", "ch1,ch2,ch3"])
        self.assertEqual(data["phase_names"], ["ch1", "ch2", "ch3"])
        self.assertFalse(data["phase_order_assumed_abc"])
        self.assertLess(abs(data["sequence_components"]["negative_sequence_pct"]), 1e-3)

    def test_report_md_and_evidence_paths(self):
        p = write_three_phase_csv(self.dir / "rep.csv", columns=balanced_columns())
        out_json = self.dir / "out.json"
        out_md = self.dir / "out.md"
        proc = run_cli(["--input", p, "--f1-hz", "50", "--out-json", out_json, "--out-md", out_md])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("[证据:", md)
        self.assertIn("对称分量", md)
        self.assertIn("Clarke", md)
        self.assertIn("免责声明", md)
        tp.validate_evidence(data, md)  # 不抛异常即全部路径可解析

    def test_missing_f1_for_flat_signal_errors(self):
        flat = lambda t: 0.0
        p = write_three_phase_csv(self.dir / "flat.csv", columns={"ia": flat, "ib": flat, "ic": flat})
        proc = run_cli(["--input", p])
        self.assertEqual(proc.returncode, 2)
        err = json.loads(proc.stdout)
        self.assertIn("--f1-hz", err["missing_inputs"])

    def test_help(self):
        proc = run_cli(["--help"])
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
