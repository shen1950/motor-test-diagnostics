#!/usr/bin/env python3
"""Repeatable synthetic tests for motor-test-diagnostics."""
from __future__ import annotations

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

import dsp_core as dsp  # noqa: E402
import fault_frequencies as ff  # noqa: E402
import report_render  # noqa: E402
import spectrum_analyze  # noqa: E402


def run_cli(script_name: str, args, timeout: float = 120.0):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script_name)] + [str(a) for a in args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


class TestDspCore(unittest.TestCase):
    def test_stdlib_fft_matches_numpy(self):
        if dsp._np is None:  # type: ignore[attr-defined]
            self.skipTest("numpy not installed; stdlib FFT is still exercised by the CLI tests")
        values = [complex(math.sin(i * 0.3) + 0.2 * math.cos(i * 1.1), 0.3 * math.sin(i * 0.7)) for i in range(64)]
        ref = dsp.fft_complex(values, backend="numpy")
        got = dsp.fft_complex(values, backend="stdlib")
        self.assertEqual(len(ref), len(got))
        self.assertLess(max(abs(a - b) for a, b in zip(ref, got)), 1e-9)

    def test_amplitude_spectrum_recovers_tone(self):
        fs, n = 1000.0, 2000
        t = [i / fs for i in range(n)]
        x = [2.0 * math.sin(2 * math.pi * 50.0 * ti) for ti in t]
        det = dsp.remove_linear_trend(x)
        spec = dsp.amplitude_spectrum(det, fs, backend="stdlib")
        floor = dsp.noise_floor_from_spectrum(spec["freqs"], spec["amplitudes"])
        peak = dsp.find_peak_within(spec["freqs"], spec["amplitudes"], 50.0, 1.0, floor)
        self.assertIsNotNone(peak)
        assert peak is not None
        self.assertAlmostEqual(float(peak["frequency_hz"]), 50.0, delta=0.2)
        self.assertAlmostEqual(float(peak["amplitude"]), 2.0, delta=0.05)

    def test_hilbert_envelope_recovers_amplitude_modulation(self):
        fs, n = 4000.0, 4000
        t = [i / fs for i in range(n)]
        carrier = 500.0
        x = [(0.5 + 0.5 * (1.0 - math.cos(2 * math.pi * 20.0 * ti))) * math.sin(2 * math.pi * carrier * ti) for ti in t]
        env = dsp.hilbert_envelope(x, fs, backend="stdlib")
        mid = env[200:-200]
        # envelope approximates 0.5 + 0.5*(1-cos(2*pi*20*t)); mean ~1.0
        self.assertAlmostEqual(sum(mid) / len(mid), 1.0, delta=0.02)
        self.assertAlmostEqual(min(mid), 0.5, delta=0.03)
        self.assertAlmostEqual(max(mid), 1.5, delta=0.03)


class TestFaultFrequencies(unittest.TestCase):
    def test_induction_full_formulas(self):
        params = {
            "motor_type": "induction",
            "pole_pairs": 2,
            "speed_rpm": 1440,
            "f1_hz": 50,
            "slip": 0.04,
            "rotor_bars": 28,
            "stator_slots": 36,
            "gear_teeth": 40,
            "bearing": {"n": 9, "D": 39.04, "d": 7.94, "contact_angle_deg": 0},
        }
        res = ff.compute_fault_frequencies(params)
        op = res["operating_point"]
        self.assertEqual(op["motor_type"], "induction")
        self.assertAlmostEqual(op["f1_hz"], 50.0)
        self.assertAlmostEqual(op["rotor_mechanical_frequency_hz"], 24.0)
        self.assertAlmostEqual(op["slip"], 0.04)
        by = res["by_id"]
        expected = {
            "electrical_fundamental_hz": 50.0,
            "rotor_mechanical_frequency_hz": 24.0,
            "mechanical_2x_hz": 48.0,
            "slip_frequency_hz": 2.0,
            "broken_bar_lower_sideband_hz": 46.0,
            "broken_bar_upper_sideband_hz": 54.0,
            "eccentricity_sideband_k1_lower_hz": 26.0,
            "eccentricity_sideband_k1_upper_hz": 74.0,
            "unbalanced_magnetic_pull_hz": 100.0,
            "rotor_bar_pass_hz": 672.0,
            "stator_slot_passing_hz": 864.0,
            "gear_mesh_hz": 960.0,
            "torque_ripple_6x_electrical_hz": 300.0,
            "torque_ripple_12x_electrical_hz": 600.0,
        }
        for key, value in expected.items():
            self.assertAlmostEqual(by[key]["value_hz"], value, places=5, msg=key)
        ratio = 7.94 / 39.04
        bpfo = 0.5 * 9 * 24.0 * (1 - ratio)
        bpfi = 0.5 * 9 * 24.0 * (1 + ratio)
        bsf = (39.04 / (2 * 7.94)) * 24.0 * (1 - ratio * ratio)
        ftf = 0.5 * 24.0 * (1 - ratio)
        self.assertAlmostEqual(by["bearing_bpfo_hz"]["value_hz"], bpfo, places=4)
        self.assertAlmostEqual(by["bearing_bpfi_hz"]["value_hz"], bpfi, places=4)
        self.assertAlmostEqual(by["bearing_bsf_hz"]["value_hz"], bsf, places=4)
        self.assertAlmostEqual(by["bearing_bsf_2x_hz"]["value_hz"], 2 * bsf, places=4)
        self.assertAlmostEqual(by["bearing_ftf_hz"]["value_hz"], ftf, places=4)
        for entry in res["characteristic_frequencies"]:
            self.assertEqual(entry["unit"], "Hz")
            self.assertTrue(entry["formula"])
            self.assertGreater(entry["value_hz"], 0)
        self.assertNotIn("cogging_torque_frequency_hz", by)

    def test_pmsm_cogging_and_no_broken_bar(self):
        res = ff.compute_fault_frequencies({
            "motor_type": "pmsm",
            "pole_pairs": 4,
            "speed_rpm": 1500,
            "stator_slots": 48,
        })
        op = res["operating_point"]
        self.assertAlmostEqual(op["f1_hz"], 100.0)
        self.assertAlmostEqual(op["rotor_mechanical_frequency_hz"], 25.0)
        self.assertEqual(op["slip"], 0.0)
        cog = res["by_id"]["cogging_torque_frequency_hz"]
        # LCM(48, 2*4=8) = 48; 48 * 25 Hz = 1200 Hz
        self.assertAlmostEqual(cog["value_hz"], 1200.0)
        self.assertEqual(cog["mechanical_order"], 48)
        self.assertNotIn("broken_bar_lower_sideband_hz", res["by_id"])
        first_ec = res["by_id"]["eccentricity_sideband_k1_lower_hz"]
        self.assertAlmostEqual(first_ec["value_hz"], 75.0)

    def test_induction_derives_slip_from_speed_and_f1(self):
        res = ff.compute_fault_frequencies({
            "motor_type": "induction", "pole_pairs": 2, "speed_rpm": 1440, "f1_hz": 50,
        })
        self.assertAlmostEqual(res["operating_point"]["slip"], 0.04)
        self.assertAlmostEqual(res["by_id"]["broken_bar_lower_sideband_hz"]["value_hz"], 46.0)

    def test_missing_parameters_raise_with_missing_list(self):
        with self.assertRaises(ff.InputError) as ctx:
            ff.compute_fault_frequencies({"motor_type": "induction", "pole_pairs": 2, "speed_rpm": 1440})
        self.assertTrue(any(("slip" in item or "f1_hz" in item) for item in ctx.exception.missing_inputs))

    def test_conflicting_parameters_raise(self):
        with self.assertRaises(ff.InputError):
            ff.compute_fault_frequencies({
                "motor_type": "induction", "pole_pairs": 2, "speed_rpm": 1440, "f1_hz": 50, "slip": 0.2,
            })
        with self.assertRaises(ff.InputError):
            ff.compute_fault_frequencies({"motor_type": "pmsm", "pole_pairs": 2, "speed_rpm": 1500, "f1_hz": 60})

    def test_cli_missing_params_nonzero(self):
        proc = run_cli("fault_frequencies.py", ["--motor-type", "induction", "--pole-pairs", "2", "--speed-rpm", "1440"])
        self.assertEqual(proc.returncode, 2, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "error")
        self.assertTrue(payload["missing_inputs"])

    def test_cli_writes_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "f.json"
            out_md = Path(td) / "f.md"
            proc = run_cli("fault_frequencies.py", [
                "--motor-type", "induction", "--pole-pairs", "2", "--speed-rpm", "1440", "--f1-hz", "50",
                "--bearing-n", "9", "--bearing-D", "39.04", "--bearing-d", "7.94", "--contact-angle-deg", "0",
                "--out-json", out_json, "--out-md", out_md,
            ])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "ok")
            self.assertIn("特征频率", out_md.read_text(encoding="utf-8"))


class TestSpectrumFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "current_broken_bar.csv"),
            signal_type="current",
            motor_json_path=str(FIXTURES / "current_broken_bar_motor.json"),
            symptom="合成测试：50 Hz 基频 + 断条边频",
        )
        cls.vibration = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "vibration_bpfo.csv"),
            signal_type="vibration",
            motor_json_path=str(FIXTURES / "vibration_bpfo_motor.json"),
            symptom="合成测试：BPFO 周期冲击",
        )
        cls.torque = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "torque_6x.csv"),
            signal_type="torque",
            motor_json_path=str(FIXTURES / "torque_6x_motor.json"),
            symptom="合成测试：6× 电频率转矩波动",
        )

    def test_current_detects_broken_bar_sidebands(self):
        res = self.current
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["missing_inputs"], [])
        ch = res["channels"][0]
        self.assertEqual(ch["sampling"]["fs_hz"], 4000.0)
        self.assertEqual(ch["sampling"]["n_samples"], 8000)
        cand_ids = [c["fault_id"] for c in ch["candidates"]]
        self.assertEqual(cand_ids[0], "broken_rotor_bar")
        self.assertNotIn("airgap_eccentricity", cand_ids)
        cand = ch["candidates"][0]
        self.assertGreaterEqual(cand["score"], 0.75)
        self.assertEqual(cand["level"], "强提示")
        ev = {e["feature_id"]: e for e in cand["evidence"]}
        lower = ev["broken_bar_lower_sideband"]
        upper = ev["broken_bar_upper_sideband"]
        self.assertTrue(lower["hit"])
        self.assertTrue(upper["hit"])
        self.assertAlmostEqual(lower["expected_hz"], 46.0, places=4)
        self.assertAlmostEqual(upper["expected_hz"], 54.0, places=4)
        self.assertLess(abs(lower["peak_freq_hz"] - 46.0), 0.5)
        self.assertLess(abs(upper["peak_freq_hz"] - 54.0), 0.5)
        self.assertGreater(lower["ratio"], 0.10)
        self.assertGreater(upper["ratio"], 0.05)
        self.assertGreater(lower["ratio"], upper["ratio"])
        self.assertGreater(lower["snr"], 100.0)
        self.assertFalse(ch["analysis"]["zero_offset_check"]["flagged"])
        self.assertAlmostEqual(ch["raw_stats"]["mean"], 0.05, delta=0.02)
        self.assertEqual(ch["analysis"]["fundamental"]["amplitude"], 9.999382399)

    def test_vibration_detects_bpfo_envelope(self):
        res = self.vibration
        ch = res["channels"][0]
        cand_ids = [c["fault_id"] for c in ch["candidates"]]
        self.assertEqual(cand_ids[0], "bearing_outer_race")
        self.assertNotIn("bearing_inner_race", cand_ids)
        self.assertNotIn("bearing_ball", cand_ids)
        cand = ch["candidates"][0]
        self.assertGreaterEqual(cand["score"], 0.65)
        ev = {e["feature_id"]: e for e in cand["evidence"]}
        bpfo_ev = ev["bearing_bpfo"]
        expected = ff.compute_fault_frequencies({
            "motor_type": "induction", "pole_pairs": 2, "speed_rpm": 1440, "f1_hz": 50,
            "bearing": {"n": 9, "D": 39.04, "d": 7.94, "contact_angle_deg": 0},
        })["by_id"]["bearing_bpfo_hz"]["value_hz"]
        self.assertTrue(bpfo_ev["hit"])
        self.assertLess(abs(bpfo_ev["peak_freq_hz"] - expected), 0.5)
        self.assertGreater(bpfo_ev["ratio"], 0.9)
        self.assertGreater(bpfo_ev["snr"], 50.0)
        top_env = ch["analysis"]["envelope_analysis"]["top_peaks"][0]
        self.assertLess(abs(top_env["frequency_hz"] - expected), 0.5)
        self.assertEqual(top_env["amplitude"], bpfo_ev["amplitude"])

    def test_torque_detects_6x_and_12x_orders(self):
        res = self.torque
        ch = res["channels"][0]
        cand_ids = [c["fault_id"] for c in ch["candidates"]]
        self.assertEqual(cand_ids[0], "torque_ripple_6x_electrical")
        self.assertIn("torque_ripple_12x_electrical", cand_ids)
        self.assertNotIn("cogging_torque", cand_ids)
        cand = ch["candidates"][0]
        self.assertGreaterEqual(cand["score"], 0.65)
        elec = ch["analysis"]["electrical_orders"]
        mech = ch["analysis"]["mechanical_orders"]
        self.assertAlmostEqual(elec["base_frequency_hz"], 50.0)
        self.assertAlmostEqual(mech["base_frequency_hz"], 25.0)
        elec_rows = {r["order"]: r for r in elec["orders"]}
        mech_rows = {r["order"]: r for r in mech["orders"]}
        self.assertAlmostEqual(elec_rows[6]["amplitude"], 1.0, delta=0.05)
        self.assertAlmostEqual(elec_rows[6]["ratio"], 0.10, delta=0.01)
        self.assertAlmostEqual(elec_rows[12]["amplitude"], 0.3, delta=0.03)
        self.assertTrue(elec_rows[6]["hit"])
        self.assertTrue(elec_rows[12]["hit"])
        self.assertFalse(elec_rows[18]["hit"])
        self.assertIsNone(elec["thd_pct"])
        self.assertIsNotNone(mech["thd_pct"])
        self.assertGreater(mech["thd_pct"], 100.0)
        self.assertAlmostEqual(mech_rows[1]["amplitude"], 0.2, delta=0.02)
        self.assertAlmostEqual(mech_rows[12]["amplitude"], 1.0, delta=0.05)
        self.assertAlmostEqual(mech_rows[24]["amplitude"], 0.3, delta=0.03)
        ts = ch["analysis"]["torque_stats"]
        self.assertAlmostEqual(ts["raw_mean"], 10.0, delta=0.02)
        self.assertAlmostEqual(ts["ripple_rate_pct"], 7.5, delta=0.3)
        self.assertAlmostEqual(ch["top_peaks"][0]["frequency_hz"], 300.0, delta=0.5)
        self.assertAlmostEqual(ch["top_peaks"][0]["amplitude"], 1.0, delta=0.05)

    def test_no_motor_json_does_not_force_candidates(self):
        res = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "current_broken_bar.csv"),
            signal_type="current",
            motor_json_path=None,
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["missing_inputs"])
        self.assertTrue(any("motor-json" in item for item in res["missing_inputs"]))
        self.assertEqual(res["channels"][0]["candidates"], [])
        self.assertTrue(res["channels"][0]["analysis"]["fundamental"]["reliable"])

    def test_motor_json_missing_params_cli_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "should_not_exist.json"
            proc = run_cli("spectrum_analyze.py", [
                "--input", FIXTURES / "current_broken_bar.csv",
                "--signal-type", "current",
                "--motor-json", FIXTURES / "missing_params_induction.json",
                "--out-json", out_json,
            ])
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "error")
            self.assertTrue(any(("slip" in x or "f1_hz" in x) for x in payload["missing_inputs"]))
            self.assertFalse(out_json.exists())

    def test_stdlib_backend_vibration_detection(self):
        res = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "vibration_bpfo.csv"),
            signal_type="vibration",
            motor_json_path=str(FIXTURES / "vibration_bpfo_motor.json"),
            fft_backend="stdlib",
        )
        ch = res["channels"][0]
        self.assertEqual(ch["spectrum"]["fft_backend"], "stdlib")
        self.assertEqual(ch["candidates"][0]["fault_id"], "bearing_outer_race")
        self.assertLess(abs(ch["candidates"][0]["evidence"][0]["peak_freq_hz"] - 86.034836), 0.5)

    def test_current_zero_offset_detection(self):
        fs, duration = 2000.0, 2.0
        n = int(fs * duration)
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "offset.csv"
            with open(csv_path, "w", encoding="utf-8", newline="") as fh:
                fh.write("time,signal\n")
                for i in range(n):
                    ti = i / fs
                    v = 0.8 + 10.0 * math.sin(2 * math.pi * 50.0 * ti)
                    fh.write(f"{ti:.6f},{v:.8f}\n")
            res = spectrum_analyze.analyze_file(
                input_path=str(csv_path),
                signal_type="current",
                motor_json_path=str(FIXTURES / "current_broken_bar_motor.json"),
            )
            ch = res["channels"][0]
            self.assertTrue(ch["analysis"]["zero_offset_check"]["flagged"])
            cand = ch["candidates"][0]
            self.assertEqual(cand["fault_id"], "current_sensor_zero_offset")
            self.assertAlmostEqual(ch["analysis"]["zero_offset_check"]["offset_ratio"], 0.08, delta=0.005)

    def test_multichannel_wide_and_long_csv(self):
        fs, n = 1000.0, 1024
        with tempfile.TemporaryDirectory() as td:
            wide = Path(td) / "wide.csv"
            long = Path(td) / "long.csv"
            with open(wide, "w", encoding="utf-8", newline="") as fw, open(long, "w", encoding="utf-8", newline="") as fl:
                fw.write("time,ch_a,ch_b\n")
                fl.write("time,signal,channel\n")
                for i in range(n):
                    ti = i / fs
                    a = 2.0 * math.sin(2 * math.pi * 50.0 * ti)
                    b = 1.0 * math.sin(2 * math.pi * 80.0 * ti)
                    fw.write(f"{ti:.6f},{a:.8f},{b:.8f}\n")
                    fl.write(f"{ti:.6f},{a:.8f},ch_a\n")
                    fl.write(f"{ti:.6f},{b:.8f},ch_b\n")
            parsed = spectrum_analyze.read_csv_channels(str(long))
            self.assertEqual(parsed["format"], "long")
            self.assertEqual([c["name"] for c in parsed["channels"]], ["ch_a", "ch_b"])
            res = spectrum_analyze.analyze_file(
                input_path=str(wide), signal_type="voltage", fs_arg=fs,
            )
            self.assertEqual(res["channel_names"], ["ch_a", "ch_b"])
            self.assertAlmostEqual(res["channels"][0]["top_peaks"][0]["frequency_hz"], 50.0, delta=1.0)
            self.assertAlmostEqual(res["channels"][1]["top_peaks"][0]["frequency_hz"], 80.0, delta=1.0)

    def test_cli_stdlib_outputs_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "result.json"
            out_md = Path(td) / "report.md"
            proc = run_cli("spectrum_analyze.py", [
                "--input", FIXTURES / "current_broken_bar.csv",
                "--signal-type", "current",
                "--motor-json", FIXTURES / "current_broken_bar_motor.json",
                "--fft-backend", "stdlib",
                "--out-json", out_json,
                "--out-md", out_md,
            ])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            ch = payload["channels"][0]
            self.assertEqual(ch["spectrum"]["fft_backend"], "stdlib")
            self.assertEqual(ch["candidates"][0]["fault_id"], "broken_rotor_bar")
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("## 5. 候选故障排序与证据", md)
            self.assertIn("[证据: channels[0].candidates[0].evidence[0]]", md)
            self.assertGreaterEqual(len(report_render.CITATION_RE.findall(md)), 20)
            report_render.validate_citations(md, payload)


class TestReportRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "current_broken_bar.csv"),
            signal_type="current",
            motor_json_path=str(FIXTURES / "current_broken_bar_motor.json"),
            symptom="合成测试：50 Hz 基频 + 断条边频",
        )

    def test_report_sections_and_citations(self):
        md = report_render.render_report(self.result)
        for heading in [
            "## 1. 现象与输入摘要",
            "## 2. 数据与分析前提",
            "## 3. 特征频率表",
            "## 4. 各通道频谱与专项分析",
            "## 5. 候选故障排序与证据",
            "## 6. 建议补测项",
            "## 7. 结论边界与免责声明",
        ]:
            self.assertIn(heading, md)
        self.assertIn("[证据: channels[0].candidates[0].evidence[0]]", md)
        self.assertIn("46.0001", md)
        self.assertIn("53.9999", md)
        self.assertNotIn("TODO", md)
        report_render.validate_citations(md, self.result)

    def test_report_does_not_fabricate_when_no_motor(self):
        res = spectrum_analyze.analyze_file(
            input_path=str(FIXTURES / "current_broken_bar.csv"),
            signal_type="current",
            motor_json_path=None,
        )
        md = report_render.render_report(res)
        self.assertIn("未提供 `motor-json`", md)
        self.assertIn("不据此下故障结论", md)
        report_render.validate_citations(md, res)

    def test_report_cli_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as td:
            jpath = Path(td) / "result.json"
            mpath = Path(td) / "report.md"
            jpath.write_text(json.dumps(self.result, ensure_ascii=False), encoding="utf-8")
            proc = run_cli("report_render.py", ["--analysis-json", jpath, "--out-md", mpath, "--symptom", "现场描述"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            md = mpath.read_text(encoding="utf-8")
            self.assertIn("现场描述", md)
            report_render.validate_citations(md, self.result)
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            proc2 = run_cli("report_render.py", ["--analysis-json", bad])
            self.assertEqual(proc2.returncode, 2)
            payload = json.loads(proc2.stdout)
            self.assertEqual(payload["status"], "error")

    def test_invalid_citation_path_raises(self):
        with self.assertRaises(KeyError):
            report_render.resolve_json_path(self.result, "channels[9].sampling")
        with self.assertRaises(KeyError):
            report_render.resolve_json_path(self.result, "channels[0].no_such_key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
