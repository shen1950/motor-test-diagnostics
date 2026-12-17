#!/usr/bin/env python3
"""Motor test signal spectrum analysis: current sidebands, vibration envelope, torque orders."""
from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dsp_core as dsp  # noqa: E402
import fault_frequencies as ff  # noqa: E402

TOOL_ID = "motor-test-diagnostics/spectrum_analyze.py"
SCHEMA_VERSION = "1.0"

DEFAULT_UNITS = {
    "current": "A",
    "voltage": "V",
    "torque": "N·m",
    "vibration": "输入信号单位",
}


class AnalysisError(ValueError):
    def __init__(self, message: str, missing_inputs: Optional[List[str]] = None, conflicts: Optional[List[str]] = None):
        super().__init__(message)
        self.missing_inputs = missing_inputs or []
        self.conflicts = conflicts or []


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _round(value: float, digits: int = 9) -> float:
    return float(round(float(value), digits))


def _level_from_score(score: float) -> str:
    if score >= 0.70:
        return "强提示"
    if score >= 0.45:
        return "中等提示"
    if score >= 0.25:
        return "弱提示"
    return "证据不足"


def _strength(snr: float, ratio: float, min_snr: float, min_rel_amp: float) -> float:
    if snr < min_snr or ratio < min_rel_amp or snr <= 0 or ratio <= 0:
        return 0.0
    snr_score = _clamp(0.2 + 0.8 * (math.log10(snr) - math.log10(min_snr)) / 3.0)
    amp_score = _clamp(0.25 + 0.75 * (math.log10(ratio) - math.log10(min_rel_amp)) / 2.0)
    return math.sqrt(snr_score * amp_score)


def _template_units(signal_type: str, unit_override: Optional[str]) -> str:
    return unit_override if unit_override else DEFAULT_UNITS[signal_type]


def read_csv_channels(path: str) -> Dict[str, Any]:
    try:
        fh = open(path, "r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise AnalysisError(f"无法读取输入 CSV：{path}（{exc}）") from exc
    with fh:
        reader = csv.reader(fh)
        try:
            header_raw = next(reader)
        except StopIteration as exc:
            raise AnalysisError("CSV 为空，缺少表头与数据") from exc
        while header_raw and all(not c.strip() for c in header_raw):
            try:
                header_raw = next(reader)
            except StopIteration as exc:
                raise AnalysisError("CSV 为空，缺少表头与数据") from exc
        header = [c.strip() for c in header_raw]
        lower = [c.lower() for c in header]
        if len(header) < 1:
            raise AnalysisError("CSV 表头为空")

        time_aliases = {"time", "t", "timestamp", "time_s", "time_sec", "sec", "seconds", "时间", "时间(s)", "时间（s）"}
        time_idx = None
        for i, name in enumerate(lower):
            if name in time_aliases or name.startswith("time") or "时间" in name:
                time_idx = i
                break
        is_long = ("signal" in lower or "信号" in lower) and ("channel" in lower or "通道" in lower)
        rows = []
        warnings: List[str] = []

        if is_long:
            sig_idx = lower.index("signal") if "signal" in lower else lower.index("信号")
            ch_idx_col = lower.index("channel") if "channel" in lower else lower.index("通道")
            if time_idx is None:
                raise AnalysisError("长表 CSV（time,signal,channel）缺少 time 列")
            grouped: Dict[str, Dict[str, List[float]]] = {}
            order: List[str] = []
            for line_no, row in enumerate(reader, start=2):
                if not row or all(not c.strip() for c in row):
                    continue
                if len(row) <= max(time_idx, sig_idx, ch_idx_col):
                    raise AnalysisError(f"CSV 第 {line_no} 行列数不足：{row!r}")
                channel = row[ch_idx_col].strip()
                if not channel:
                    raise AnalysisError(f"CSV 第 {line_no} 行 channel 为空")
                try:
                    t_val = float(row[time_idx])
                    s_val = float(row[sig_idx])
                except ValueError as exc:
                    raise AnalysisError(f"CSV 第 {line_no} 行存在非数值：{row[time_idx]!r}, {row[sig_idx]!r}") from exc
                if not (math.isfinite(t_val) and math.isfinite(s_val)):
                    raise AnalysisError(f"CSV 第 {line_no} 行存在非有限数值（NaN/Inf）")
                if channel not in grouped:
                    grouped[channel] = {"times": [], "values": []}
                    order.append(channel)
                grouped[channel]["times"].append(t_val)
                grouped[channel]["values"].append(s_val)
            if not order:
                raise AnalysisError("CSV 没有数据行")
            channels = [{"name": name, "times": grouped[name]["times"], "values": grouped[name]["values"]} for name in order]
            return {"format": "long", "time_column": header[time_idx], "channels": channels, "warnings": warnings}

        time_provided = True
        assumed_time = False
        if time_idx is None:
            if len(header) == 1:
                time_provided = False
                data_indices = [0]
            else:
                time_idx = 0
                assumed_time = True
                time_provided = True
                warnings.append(f"表头未找到 time 列，已将第一列 {header[0]!r} 当作时间列。")
                data_indices = list(range(1, len(header)))
        else:
            data_indices = [i for i in range(len(header)) if i != time_idx]
        if not data_indices:
            raise AnalysisError("CSV 至少需要 time 与 signal 两列（或单列 signal 并配合 --fs）")
        names: List[str] = []
        used = set()
        for i in data_indices:
            base = header[i] if header[i] else f"channel_{len(names) + 1}"
            name = base
            n = 2
            while name in used:
                name = f"{base}_{n}"
                n += 1
            used.add(name)
            names.append(name)
        columns: Dict[str, Dict[str, List[float]]] = {
            name: {"times": [], "values": []} for name in names
        }
        for line_no, row in enumerate(reader, start=2):
            if not row or all(not c.strip() for c in row):
                continue
            if len(row) < len(header):
                raise AnalysisError(f"CSV 第 {line_no} 行列数不足：期望 {len(header)} 列，实际 {len(row)} 列")
            t_val: Optional[float] = None
            if time_provided:
                assert time_idx is not None
                try:
                    t_val = float(row[time_idx])
                except ValueError as exc:
                    raise AnalysisError(f"CSV 第 {line_no} 行 time 非数值：{row[time_idx]!r}") from exc
                if not math.isfinite(t_val):
                    raise AnalysisError(f"CSV 第 {line_no} 行 time 非有限数值")
            for col_pos, idx in enumerate(data_indices):
                name = names[col_pos]
                try:
                    s_val = float(row[idx])
                except ValueError as exc:
                    raise AnalysisError(f"CSV 第 {line_no} 行 {name} 非数值：{row[idx]!r}") from exc
                if not math.isfinite(s_val):
                    raise AnalysisError(f"CSV 第 {line_no} 行 {name} 存在非有限数值")
                columns[name]["values"].append(s_val)
                if t_val is not None:
                    columns[name]["times"].append(t_val)
        if not columns[names[0]]["values"]:
            raise AnalysisError("CSV 没有数据行")
        channels = []
        for name in names:
            channels.append({
                "name": name,
                "times": columns[name]["times"] if time_provided else None,
                "values": columns[name]["values"],
            })
        return {
            "format": "wide",
            "time_column": header[time_idx] if time_provided and time_idx is not None else None,
            "time_provided": time_provided,
            "assumed_time": assumed_time,
            "channels": channels,
            "warnings": warnings,
        }


def resolve_sampling(
    times: Optional[Sequence[float]],
    values: Sequence[float],
    fs_arg: Optional[float],
) -> Tuple[float, Dict[str, Any], List[str]]:
    n = len(values)
    warnings: List[str] = []
    if n < 8:
        raise AnalysisError(f"样本数过少（{n}），至少需要 8 个采样点")
    if fs_arg is not None and fs_arg <= 0:
        raise AnalysisError("--fs 必须 > 0")
    if times is None:
        if fs_arg is None:
            raise AnalysisError("CSV 未提供 time 列时必须用 --fs 指定采样率", missing_inputs=["--fs"])
        fs = float(fs_arg)
        return fs, {
            "fs_hz": _round(fs, 9),
            "n_samples": n,
            "duration_s": _round(n / fs, 9),
            "rayleigh_resolution_hz": _round(fs / n, 9),
            "time_provided": False,
            "time_uniform": None,
            "fs_source": "cli_fs",
        }, warnings
    if len(times) != n:
        raise AnalysisError("time 列与信号列长度不一致")
    diffs = [times[i + 1] - times[i] for i in range(n - 1)]
    if any(d <= 0 for d in diffs):
        raise AnalysisError("time 列必须严格递增（存在非正时间间隔）")
    median_dt = dsp.median(diffs)
    if median_dt <= 0:
        raise AnalysisError("time 列间隔中位数非正")
    inferred_fs = 1.0 / median_dt
    max_dev = max(abs(d - median_dt) / median_dt for d in diffs)
    if max_dev > 0.05:
        raise AnalysisError(
            f"time 列不是均匀采样（相邻间隔最大相对偏差 {max_dev:.2%} > 5%）；FFT 要求均匀采样，请先重采样或检查导出设置"
        )
    if max_dev > 0.01:
        warnings.append(f"time 列存在轻微间隔抖动（最大相对偏差 {max_dev:.2%}），按中位采样率处理。")
    if fs_arg is None:
        fs = inferred_fs
        source = "time_column"
        warnings.append(f"未提供 --fs，已由 time 列推断采样率 {fs:.6g} Hz。")
    else:
        fs = float(fs_arg)
        source = "cli_fs_checked_against_time"
        rel = abs(fs - inferred_fs) / inferred_fs
        if rel > 0.02:
            raise AnalysisError(
                f"--fs={fs:.6g} Hz 与 time 列推断采样率 {inferred_fs:.6g} Hz 不一致（相对差 {rel:.2%} > 2%），请核对"
            )
    duration = n / fs
    return fs, {
        "fs_hz": _round(fs, 9),
        "n_samples": n,
        "duration_s": _round(duration, 9),
        "rayleigh_resolution_hz": _round(fs / n, 9),
        "time_provided": True,
        "time_uniform": True,
        "time_max_relative_dt_deviation": _round(max_dev, 9),
        "fs_inferred_from_time_hz": _round(inferred_fs, 9),
        "fs_source": source,
    }, warnings


def load_motor_context(motor_json_path: Optional[str], speed_override: Optional[float]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[str]]:
    if motor_json_path is None:
        return None, None, ["motor-json（未提供电机参数，无法计算/比对故障特征频率，仅做通用频谱分析）"]
    try:
        with open(motor_json_path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise AnalysisError(f"无法读取 motor-json：{motor_json_path}（{exc}）") from exc
    except json.JSONDecodeError as exc:
        raise AnalysisError(f"motor-json 解析失败：{motor_json_path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise AnalysisError("motor-json 顶层必须是 JSON 对象")
    if isinstance(data.get("inputs"), dict) and "characteristic_frequencies" in data:
        raw_inputs = copy.deepcopy(data["inputs"])
    else:
        raw_inputs = copy.deepcopy(data)
    if speed_override is not None:
        if speed_override <= 0:
            raise AnalysisError("--speed-rpm 必须 > 0")
        raw_type = str(raw_inputs.get("motor_type", "")).strip().lower().replace(" ", "_").replace("-", "_")
        motor_type = ff.MOTOR_TYPE_ALIASES.get(raw_type, raw_type)
        raw_inputs["speed_rpm"] = float(speed_override)
        if motor_type == "induction":
            if "f1_hz" in raw_inputs and "slip" in raw_inputs:
                raw_inputs.pop("slip")
        elif motor_type == "pmsm":
            raw_inputs.pop("f1_hz", None)
    try:
        motor_result = ff.compute_fault_frequencies(raw_inputs)
    except ff.InputError as exc:
        raise AnalysisError(
            f"motor-json 参数不足或冲突：{exc}",
            missing_inputs=exc.missing_inputs,
            conflicts=exc.conflicts,
        ) from exc
    return motor_result, raw_inputs, []


def _evidence_spectrum(
    feature_id: str,
    label_zh: str,
    expected_hz: float,
    domain: str,
    freqs: Sequence[float],
    amps: Sequence[float],
    floor: float,
    tol_hz: float,
    ref_amp: float,
    ref_name: str,
    unit: str,
    min_snr: float,
    min_rel_amp: float,
    weight: float,
    core: bool = False,
) -> Dict[str, Any]:
    peak = dsp.find_peak_within(freqs, amps, expected_hz, tol_hz, floor)
    if peak is None:
        return {
            "feature_id": feature_id,
            "label_zh": label_zh,
            "expected_hz": _round(expected_hz, 6),
            "domain": domain,
            "peak_freq_hz": None,
            "amplitude": 0.0,
            "amplitude_unit": unit,
            "ratio": 0.0,
            "ratio_reference": ref_name,
            "snr": 0.0,
            "frequency_error_hz": None,
            "hit": False,
            "core": core,
            "weight": weight,
            "strength": 0.0,
        }
    amp = float(peak["amplitude"])
    ratio = amp / ref_amp if ref_amp > 0 else 0.0
    snr = float(peak["snr"])
    strength = _strength(snr, ratio, min_snr, min_rel_amp)
    return {
        "feature_id": feature_id,
        "label_zh": label_zh,
        "expected_hz": _round(expected_hz, 6),
        "domain": domain,
        "peak_freq_hz": _round(float(peak["frequency_hz"]), 6),
        "amplitude": _round(amp, 9),
        "amplitude_unit": unit,
        "ratio": _round(ratio, 9),
        "ratio_reference": ref_name,
        "snr": _round(snr, 6),
        "frequency_error_hz": _round(float(peak["frequency_hz"]) - expected_hz, 6),
        "hit": bool(strength > 0),
        "core": core,
        "weight": weight,
        "strength": _round(strength, 6),
    }


def _evidence_tone(
    feature_id: str,
    label_zh: str,
    expected_hz: float,
    domain: str,
    amp: float,
    floor: float,
    ref_amp: float,
    ref_name: str,
    unit: str,
    min_snr: float,
    min_rel_amp: float,
    weight: float,
    core: bool = False,
) -> Dict[str, Any]:
    ratio = amp / ref_amp if ref_amp > 0 else 0.0
    snr = amp / floor if floor > 0 else (1e12 if amp > 0 else 0.0)
    strength = _strength(snr, ratio, min_snr, min_rel_amp)
    return {
        "feature_id": feature_id,
        "label_zh": label_zh,
        "expected_hz": _round(expected_hz, 6),
        "domain": domain,
        "peak_freq_hz": _round(expected_hz, 6),
        "amplitude": _round(amp, 9),
        "amplitude_unit": unit,
        "ratio": _round(ratio, 9),
        "ratio_reference": ref_name,
        "snr": _round(snr, 6),
        "frequency_error_hz": 0.0,
        "measurement_method": "tone_amplitude_hann_dft_at_expected_frequency",
        "hit": bool(strength > 0),
        "core": core,
        "weight": weight,
        "strength": _round(strength, 6),
    }


def _make_candidate(
    fault_id: str,
    fault_zh: str,
    evidence: List[Dict[str, Any]],
    min_score: float,
    caveats: Optional[List[str]] = None,
    summary_override: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if not evidence:
        return None
    total_weight = sum(float(e["weight"]) for e in evidence)
    if total_weight <= 0:
        return None
    score = sum(float(e["weight"]) * float(e["strength"]) for e in evidence) / total_weight
    hits = [e for e in evidence if e["hit"]]
    if not hits or score < min_score:
        return None
    best = max(hits, key=lambda e: float(e["weight"]) * float(e["strength"]))
    ratio_pct = float(best["ratio"]) * 100.0
    if summary_override:
        summary = summary_override
    else:
        snr_text = f"{float(best['snr']):.3g}"
        summary = (
            f"命中 {len(hits)}/{len(evidence)} 个预期特征；最强命中为“{best['label_zh']}”"
            f"（理论 {float(best['expected_hz']):.4g} Hz，实测 {float(best['peak_freq_hz']):.4g} Hz，"
            f"幅值 {float(best['amplitude']):.4g} {best['amplitude_unit']}，占参考 {ratio_pct:.3g}%，SNR {snr_text}）。"
        )
    return {
        "fault_id": fault_id,
        "fault_zh": fault_zh,
        "score": _round(score, 4),
        "level": _level_from_score(score),
        "summary_zh": summary,
        "evidence_count": {"hit": len(hits), "total": len(evidence)},
        "evidence": evidence,
        "caveats": caveats or [],
    }


def _finalize_candidates(channel_idx: int, candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    candidates.sort(key=lambda c: (-float(c["score"]), str(c["fault_id"])))
    for rank, cand in enumerate(candidates, start=1):
        cand["rank"] = rank
        cand["json_path"] = f"channels[{channel_idx}].candidates[{rank - 1}]"
        for e_idx, ev in enumerate(cand["evidence"]):
            ev["evidence_id"] = f"channels[{channel_idx}].candidates[{rank - 1}].evidence[{e_idx}]"
    return candidates


def _basic_spectrum_output(
    spec: Dict[str, Any],
    unit: str,
    top_k: int,
) -> Tuple[List[Dict[str, Any]], float]:
    freqs = spec["freqs"]
    amps = spec["amplitudes"]
    floor = dsp.noise_floor_from_spectrum(freqs, amps, exclude_below_hz=0.0)
    guard_hz = max(1.0, 2.0 * float(spec["rayleigh_hz"]))
    peaks = dsp.pick_peaks(freqs, amps, floor, limit=top_k, min_freq_hz=guard_hz)
    out = []
    for p in peaks:
        out.append({
            "rank": p["rank"],
            "frequency_hz": _round(float(p["frequency_hz"]), 6),
            "amplitude": _round(float(p["amplitude"]), 9),
            "amplitude_unit": unit,
            "snr": _round(float(p["snr"]), 6),
        })
    return out, floor


def _analyze_current(
    raw_stats: Dict[str, float],
    detrended: Sequence[float],
    spec: Dict[str, Any],
    fs: float,
    unit: str,
    motor: Optional[Dict[str, Any]],
    tol_hz: float,
    top_k: int,
    min_snr: float,
    min_score: float,
    sideband_span_hz: Optional[float],
    backend: str,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, str]]]:
    freqs, amps = spec["freqs"], spec["amplitudes"]
    floor = dsp.noise_floor_from_spectrum(freqs, amps, exclude_below_hz=0.0)
    rayleigh = float(spec["rayleigh_hz"])
    df = float(spec["bin_spacing_hz"])
    observations: List[Dict[str, str]] = []
    not_evaluated: List[Dict[str, str]] = []
    min_rel = 0.002

    if motor is not None:
        f1 = float(motor["operating_point"]["f1_hz"])
        fundamental_amp = dsp.tone_amplitude(detrended, fs, f1)
        peak_near = dsp.find_peak_within(freqs, amps, f1, max(tol_hz, 1.5 * rayleigh), floor)
        fund_source = "motor_operating_point_f1"
        if fundamental_amp <= 0 or fundamental_amp / floor < min_snr:
            observations.append({
                "id": "weak_fundamental",
                "text": f"在电机参数给出的 f1={f1:.4g} Hz 处未检出可信基频（单频幅值 {fundamental_amp:.4g} {unit}，噪声底 {floor:.4g}）。",
            })
    else:
        peaks = dsp.pick_peaks(freqs, amps, floor, limit=1, min_freq_hz=max(0.5, 2.0 * df))
        if not peaks:
            raise AnalysisError("电流信号中未找到可用的频谱峰，无法确定基频")
        f1 = float(peaks[0]["frequency_hz"])
        fundamental_amp = dsp.tone_amplitude(detrended, fs, f1)
        peak_near = peaks[0]
        fund_source = "dominant_spectrum_peak"
        not_evaluated.append({"fault_id": "broken_rotor_bar", "reason": "缺少 motor-json（转速/转差/极对数），无法计算断条边频"})
        not_evaluated.append({"fault_id": "airgap_eccentricity", "reason": "缺少 motor-json（转速/极对数），无法计算偏心边频"})

    fundamental_reliable = fundamental_amp > 0 and (fundamental_amp / floor) >= min_snr
    if not fundamental_reliable:
        not_evaluated.append({"fault_id": "current_sideband_faults", "reason": "基频不可信，未生成边频类候选故障"})

    span = float(sideband_span_hz) if sideband_span_hz is not None else 0.5 * f1
    if span <= 0:
        raise AnalysisError("--sideband-span-hz 必须 > 0")
    exclude_hz = max(tol_hz, 1.5 * rayleigh)
    all_peaks = dsp.pick_peaks(
        freqs,
        amps,
        floor,
        limit=max(50, top_k * 5),
        min_freq_hz=max(0.0, f1 - span),
        max_freq_hz=f1 + span,
    )
    side_peaks = [
        p for p in all_peaks
        if abs(float(p["frequency_hz"]) - f1) > exclude_hz and float(p["snr"]) >= min_snr
    ]
    sidebands = []
    for idx, p in enumerate(side_peaks[:top_k], start=1):
        fp = float(p["frequency_hz"])
        amp = float(p["amplitude"])
        sidebands.append({
            "rank": idx,
            "side": "lower" if fp < f1 else "upper",
            "frequency_hz": _round(fp, 6),
            "offset_hz": _round(fp - f1, 6),
            "amplitude": _round(amp, 9),
            "amplitude_unit": unit,
            "ratio_to_fundamental": _round(amp / fundamental_amp, 9) if fundamental_amp > 0 else 0.0,
            "snr": _round(float(p["snr"]), 6),
        })

    candidates: List[Dict[str, Any]] = []
    by_id = motor["by_id"] if motor is not None else {}
    motor_type = motor["operating_point"]["motor_type"] if motor is not None else None
    ref_name = "fundamental_amplitude"

    if fundamental_reliable and motor is not None:
        if motor_type == "induction":
            if "broken_bar_lower_sideband_hz" in by_id and "broken_bar_upper_sideband_hz" in by_id:
                lo = by_id["broken_bar_lower_sideband_hz"]
                up = by_id["broken_bar_upper_sideband_hz"]
                ev = [
                    _evidence_spectrum(
                        "broken_bar_lower_sideband", "断条下边频 (1-2s)·f1", float(lo["value_hz"]), "current_spectrum",
                        freqs, amps, floor, tol_hz, fundamental_amp, ref_name, unit, min_snr, min_rel, 1.5, core=True,
                    ),
                    _evidence_spectrum(
                        "broken_bar_upper_sideband", "断条上边频 (1+2s)·f1", float(up["value_hz"]), "current_spectrum",
                        freqs, amps, floor, tol_hz, fundamental_amp, ref_name, unit, min_snr, min_rel, 1.0, core=True,
                    ),
                ]
                cand = _make_candidate(
                    "broken_rotor_bar",
                    "转子断条（笼条/端环回路异常）",
                    ev,
                    min_score,
                    caveats=[
                        "需排除负载/转速波动、变频器低频谐波与电源电压波动造成的边频。",
                        "建议在多个负载点复测：断条边频应随转差 s 移动，且在负载增大时更明显。",
                        "单相电流频谱不能单独确诊，需结合转速脉动、起动电流或停机检查。",
                    ],
                )
                if cand:
                    candidates.append(cand)
        else:
            not_evaluated.append({"fault_id": "broken_rotor_bar", "reason": "PMSM 无笼型转子导条，不适用断条边频"})

        ecc_specs = [
            ("eccentricity_sideband_k1_lower_hz", "偏心边频 k=1 下边频 f1-f_r", 1.5, True),
            ("eccentricity_sideband_k1_upper_hz", "偏心边频 k=1 上边频 f1+f_r", 1.5, True),
            ("eccentricity_sideband_k2_lower_hz", "偏心边频 k=2 下边频 f1-2f_r", 0.35, False),
            ("eccentricity_sideband_k2_upper_hz", "偏心边频 k=2 上边频 f1+2f_r", 0.35, False),
        ]
        ecc_ev = []
        for cid, label, weight, core in ecc_specs:
            if cid in by_id:
                ecc_ev.append(_evidence_spectrum(
                    cid, label, float(by_id[cid]["value_hz"]), "current_spectrum",
                    freqs, amps, floor, tol_hz, fundamental_amp, ref_name, unit, min_snr, min_rel, weight, core=core,
                ))
        if ecc_ev:
            cand = _make_candidate(
                "airgap_eccentricity",
                "气隙偏心（动态/混合偏心电流边频）",
                ecc_ev,
                min_score,
                caveats=[
                    "静态偏心在定子电流中通常较弱，振动 2×f1 与气隙检查更直接。",
                    "当 f_r≈2s·f1 时，偏心边频与断条边频可能重合，需变负载验证或结合振动区分。",
                    "需排除电源谐波、负载不平衡与传感器通道差异。",
                ],
            )
            if cand:
                candidates.append(cand)
    elif motor is not None and not fundamental_reliable:
        not_evaluated.append({"fault_id": "broken_rotor_bar", "reason": "基频不可信"})
        not_evaluated.append({"fault_id": "airgap_eccentricity", "reason": "基频不可信"})

    raw_mean = float(raw_stats["mean"])
    raw_std = float(raw_stats["std"])
    dc_mean_snr = abs(raw_mean) / (raw_std / math.sqrt(raw_stats["n"])) if raw_std > 0 else (1e12 if abs(raw_mean) > 0 else 0.0)
    offset_ratio = abs(raw_mean) / fundamental_amp if fundamental_amp > 0 else 0.0
    offset_threshold = 0.02
    offset_flagged = offset_ratio >= offset_threshold and dc_mean_snr >= 5.0
    if offset_flagged:
        score = _clamp(0.25 + (offset_ratio - offset_threshold) / 0.08 * 0.45, 0.25, 0.70)
        ev = {
            "feature_id": "dc_offset_ratio",
            "label_zh": "去均值前直流分量占基频幅值比",
            "expected_hz": 0.0,
            "domain": "current_dc_offset",
            "peak_freq_hz": 0.0,
            "amplitude": _round(raw_mean, 9),
            "amplitude_unit": unit,
            "ratio": _round(offset_ratio, 9),
            "ratio_reference": "fundamental_amplitude",
            "snr": _round(dc_mean_snr, 6),
            "snr_definition": "|raw_mean| / (raw_std / sqrt(N))",
            "frequency_error_hz": 0.0,
            "hit": True,
            "core": True,
            "weight": 1.0,
            "strength": _round(score, 6),
        }
        cand = _make_candidate(
            "current_sensor_zero_offset",
            "疑似电流传感器零偏/采样偏置（需零点复核）",
            [ev],
            min_score,
            caveats=[
                "稳态定子电流理论均值为 0，但真实直流分量、采样窗口截断、传感器温漂/偏置或信号调理都可能产生非零均值。",
                "需在断电/零电流条件复核零点，并用标准电流表交叉比对；不要仅凭均值直接判定传感器故障。",
            ],
            summary_override=(
                f"去均值前直流分量 {raw_mean:.4g} {unit}，占基频幅值 {offset_ratio * 100:.3g}%，"
                f"均值显著性 {dc_mean_snr:.3g}（阈值：占比≥{offset_threshold:.1%} 且显著性≥5）；建议先做零点复核。"
            ),
        )
        if cand:
            candidates.append(cand)

    analysis = {
        "fundamental": {
            "frequency_hz": _round(f1, 6),
            "amplitude": _round(fundamental_amp, 9),
            "amplitude_unit": unit,
            "snr": _round(fundamental_amp / floor, 6) if floor > 0 else 0.0,
            "source": fund_source,
            "peak_near_f1": None if peak_near is None else {
                "frequency_hz": _round(float(peak_near["frequency_hz"]), 6),
                "amplitude": _round(float(peak_near["amplitude"]), 9),
                "snr": _round(float(peak_near["snr"]), 6),
            },
            "reliable": bool(fundamental_reliable),
        },
        "sidebands": {
            "search_span_hz": _round(span, 6),
            "exclusion_hz": _round(exclude_hz, 6),
            "top_sidebands": sidebands,
        },
        "zero_offset_check": {
            "raw_mean": _round(raw_mean, 9),
            "raw_std": _round(raw_std, 9),
            "fundamental_amplitude": _round(fundamental_amp, 9),
            "offset_ratio": _round(offset_ratio, 9),
            "dc_mean_snr": _round(dc_mean_snr, 6),
            "threshold_ratio": offset_threshold,
            "threshold_dc_mean_snr": 5.0,
            "flagged": bool(offset_flagged),
        },
        "non_frequency_faults": [
            {
                "fault_id": "stator_itsc",
                "fault_zh": "定子匝间短路（ITSC）",
                "assessment": "not_determined",
                "reason": "单通道电流频谱无唯一特征频率；需三相电流负序/零序、Park 矢量轨迹、三相不平衡度、温升/绝缘等补充证据。",
            },
            {
                "fault_id": "demagnetization",
                "fault_zh": "永磁体退磁",
                "assessment": "not_determined",
                "reason": "退磁主要改变反电势/转矩常数与电流幅值关系，频谱特征不唯一；需反电势测试、空载电流、温升与负载能力对比。",
            },
        ],
        "not_evaluated": not_evaluated,
    }
    return analysis, candidates, observations, not_evaluated


def _analyze_vibration(
    raw_stats: Dict[str, float],
    detrended: Sequence[float],
    spec: Dict[str, Any],
    fs: float,
    unit: str,
    motor: Optional[Dict[str, Any]],
    tol_hz: float,
    top_k: int,
    min_snr: float,
    min_score: float,
    envelope_band_hz: Optional[Tuple[float, float]],
    envelope_max_freq_hz: float,
    backend: str,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, str]]]:
    freqs, amps = spec["freqs"], spec["amplitudes"]
    floor = dsp.noise_floor_from_spectrum(freqs, amps, exclude_below_hz=0.0)
    df = float(spec["bin_spacing_hz"])
    raw_ac_rms = dsp.rms(detrended)
    guard_hz = max(1.0, 2.0 * float(spec["rayleigh_hz"]))
    raw_peaks_full = dsp.pick_peaks(freqs, amps, floor, limit=top_k, min_freq_hz=guard_hz)
    raw_ref = raw_ac_rms if raw_ac_rms > 0 else (float(raw_peaks_full[0]["amplitude"]) if raw_peaks_full else 0.0)
    raw_ref_name = "raw_ac_rms" if raw_ac_rms > 0 else "raw_max_peak_amplitude"
    raw_peaks = []
    for p in raw_peaks_full:
        amp = float(p["amplitude"])
        raw_peaks.append({
            "rank": p["rank"],
            "frequency_hz": _round(float(p["frequency_hz"]), 6),
            "amplitude": _round(amp, 9),
            "amplitude_unit": unit,
            "ratio_to_raw_ac_rms": _round(amp / raw_ref, 9) if raw_ref > 0 else 0.0,
            "snr": _round(float(p["snr"]), 6),
        })

    env_raw = dsp.hilbert_envelope(detrended, fs, band_hz=envelope_band_hz, backend=backend)
    env_detrended = dsp.remove_linear_trend(env_raw)
    env_spec = dsp.amplitude_spectrum(env_detrended, fs, backend=backend)
    env_freqs, env_amps = env_spec["freqs"], env_spec["amplitudes"]
    env_floor = dsp.noise_floor_from_spectrum(env_freqs, env_amps, exclude_below_hz=0.0)
    env_df = float(env_spec["bin_spacing_hz"])
    env_max_hz = min(float(envelope_max_freq_hz), fs / 2.0)
    if env_max_hz <= 0:
        raise AnalysisError("--envelope-max-freq-hz 必须 > 0")
    env_peaks_full = dsp.pick_peaks(
        env_freqs,
        env_amps,
        env_floor,
        limit=top_k,
        min_freq_hz=max(1.0, 2.0 * env_df),
        max_freq_hz=env_max_hz,
    )
    env_mask = [a for f, a in zip(env_freqs, env_amps) if 0.0 < f <= env_max_hz]
    env_ref = max(env_mask) if env_mask else 0.0
    env_ref_name = "envelope_spectrum_max_amplitude"
    env_peaks = []
    for p in env_peaks_full:
        amp = float(p["amplitude"])
        env_peaks.append({
            "rank": p["rank"],
            "frequency_hz": _round(float(p["frequency_hz"]), 6),
            "amplitude": _round(amp, 9),
            "amplitude_unit": unit,
            "ratio_to_envelope_max": _round(amp / env_ref, 9) if env_ref > 0 else 0.0,
            "snr": _round(float(p["snr"]), 6),
        })

    candidates: List[Dict[str, Any]] = []
    observations: List[Dict[str, str]] = []
    not_evaluated: List[Dict[str, str]] = []
    min_rel_raw = 0.01
    min_rel_env = 0.02
    raw_domain = "vibration_raw_spectrum"
    env_domain = "vibration_envelope_spectrum"

    if motor is not None:
        op = motor["operating_point"]
        fr = float(op["rotor_mechanical_frequency_hz"])
        f1 = float(op["f1_hz"])
        by_id = motor["by_id"]

        def raw_ev(cid: str, label: str, expected: float, weight: float, core: bool = False) -> Dict[str, Any]:
            return _evidence_spectrum(
                cid, label, expected, raw_domain, freqs, amps, floor, tol_hz, raw_ref, raw_ref_name, unit,
                min_snr, min_rel_raw, weight, core=core,
            )

        def env_ev(cid: str, label: str, expected: float, weight: float, core: bool = False) -> Dict[str, Any]:
            return _evidence_spectrum(
                cid, label, expected, env_domain, env_freqs, env_amps, env_floor, tol_hz, env_ref, env_ref_name, unit,
                min_snr, min_rel_env, weight, core=core,
            )

        cand = _make_candidate(
            "rotor_unbalance",
            "转子不平衡/质量偏心（1×机械转频振动）",
            [raw_ev("vibration_1x_fr", "1×机械转频 f_r", fr, 1.5, core=True),
             raw_ev("vibration_2x_fr_support", "2×机械转频 f_r（辅助）", 2.0 * fr, 0.25)],
            min_score,
            caveats=["1×转频也可能来自转子偏心、轴承不对中或基础共振，需结合相位与升速/降速伯德图判断。",
                     "需确认振动单位（加速度/速度/位移）、测点位置与传感器安装方式。"],
        )
        if cand:
            candidates.append(cand)

        cand = _make_candidate(
            "misalignment_coupling",
            "不对中/联轴器或安装缺陷（2×机械转频振动）",
            [raw_ev("vibration_2x_fr", "2×机械转频 2·f_r", 2.0 * fr, 1.5, core=True),
             raw_ev("vibration_1x_fr_support", "1×机械转频 f_r（辅助）", fr, 0.4),
             raw_ev("vibration_3x_fr", "3×机械转频 3·f_r", 3.0 * fr, 0.3)],
            min_score,
            caveats=["2×转频也可能来自轴弯曲、松动、电磁不平衡或松动部件；应结合轴向/径向相位与热态复测。"],
        )
        if cand:
            candidates.append(cand)

        if "unbalanced_magnetic_pull_hz" in by_id:
            ump = float(by_id["unbalanced_magnetic_pull_hz"]["value_hz"])
            cand = _make_candidate(
                "airgap_eccentricity_vibration",
                "气隙偏心相关电磁振动（2×电频率参考）",
                [raw_ev("vibration_2x_f1", "2×电频率 2·f1（不平衡磁拉力参考）", ump, 1.2, core=True)],
                min_score,
                caveats=["2×电频率振动也可能来自电源/逆变器谐波、绕组不对称、松动或结构共振；需结合气隙检查与电流边频。"],
            )
            if cand:
                candidates.append(cand)

        if "gear_mesh_hz" in by_id:
            gmf = float(by_id["gear_mesh_hz"]["value_hz"])
            g_ev = [
                raw_ev("gear_mesh", "齿轮啮合频率 G·f_r", gmf, 1.5, core=True),
                raw_ev("gear_mesh_2x", "2×齿轮啮合频率", 2.0 * gmf, 0.5),
                raw_ev("gear_mesh_lower_sideband", "啮合频率下边带 G·f_r - f_r", gmf - fr, 0.4),
                raw_ev("gear_mesh_upper_sideband", "啮合频率上边带 G·f_r + f_r", gmf + fr, 0.4),
            ]
            cand = _make_candidate(
                "gear_fault",
                "齿轮啮合异常（啮合频率及边带）",
                g_ev,
                min_score,
                caveats=["需确认齿轮齿数对应监测轴；边带间隔可指示故障齿轮所在轴。",
                         "啮合频率能量受负载、传递路径与结构共振影响，应结合油液/温升/听诊检查。"],
            )
            if cand:
                candidates.append(cand)
        else:
            not_evaluated.append({"fault_id": "gear_fault", "reason": "未提供 gear_teeth，无法计算齿轮啮合频率"})

        bearing_ids = ["bearing_bpfo_hz", "bearing_bpfi_hz", "bearing_bsf_hz", "bearing_bsf_2x_hz", "bearing_ftf_hz"]
        if all(bid in by_id for bid in bearing_ids):
            bpfo = float(by_id["bearing_bpfo_hz"]["value_hz"])
            bpfi = float(by_id["bearing_bpfi_hz"]["value_hz"])
            bsf = float(by_id["bearing_bsf_hz"]["value_hz"])
            bsf2 = float(by_id["bearing_bsf_2x_hz"]["value_hz"])
            ftf = float(by_id["bearing_ftf_hz"]["value_hz"])

            cand = _make_candidate(
                "bearing_outer_race",
                "轴承外圈故障（BPFO 及其倍频）",
                [env_ev("bearing_bpfo", "外圈故障频率 BPFO", bpfo, 1.5, core=True),
                 env_ev("bearing_bpfo_2x", "2×BPFO", 2.0 * bpfo, 0.7),
                 env_ev("bearing_bpfo_3x", "3×BPFO", 3.0 * bpfo, 0.4)],
                min_score,
                caveats=["需核对轴承型号/几何参数与实测转速；轴承滑移会使实测峰略偏离理论 BPFO。",
                         "包络谱命中只是提示，应结合轴承位温升、润滑、听诊与停机检查确认。"],
            )
            if cand:
                candidates.append(cand)

            inner_ev = [env_ev("bearing_bpfi", "内圈故障频率 BPFI", bpfi, 1.5, core=True)]
            if bpfi - fr > 0:
                inner_ev.append(env_ev("bearing_bpfi_lower_sideband", "BPFI - f_r 调制边带", bpfi - fr, 0.6))
            inner_ev.append(env_ev("bearing_bpfi_upper_sideband", "BPFI + f_r 调制边带", bpfi + fr, 0.6))
            inner_ev.append(env_ev("bearing_bpfi_2x", "2×BPFI", 2.0 * bpfi, 0.5))
            cand = _make_candidate(
                "bearing_inner_race",
                "轴承内圈故障（BPFI 及 ±f_r 调制边带）",
                inner_ev,
                min_score,
                caveats=["内圈随轴旋转，缺陷频率常被轴转频 f_r 调制；若边带不明显，需检查测点与传递路径。",
                         "需核对轴承几何参数与转速，并结合温升/润滑/拆检确认。"],
            )
            if cand:
                candidates.append(cand)

            cand = _make_candidate(
                "bearing_ball",
                "轴承滚动体故障（2×BSF / BSF）",
                [env_ev("bearing_bsf_2x", "2×滚动体故障频率 2×BSF", bsf2, 1.5, core=True),
                 env_ev("bearing_bsf", "滚动体自转故障频率 BSF", bsf, 0.6)],
                min_score,
                caveats=["滚动体缺陷通常同时冲击内、外圈，包络谱常以 2×BSF 更明显，并可能伴随保持架频率调制。",
                         "需核对轴承几何参数、转速与润滑状态；单峰命中不足以确诊。"],
            )
            if cand:
                candidates.append(cand)

            cand = _make_candidate(
                "bearing_cage",
                "轴承保持架故障/异常（FTF）",
                [env_ev("bearing_ftf", "保持架频率 FTF", ftf, 1.2, core=True)],
                min_score,
                caveats=["FTF 为低频分量，易受转速波动、转频谐波与噪声干扰；通常需结合温升、润滑与拆检。"],
            )
            if cand:
                candidates.append(cand)
        else:
            not_evaluated.append({"fault_id": "bearing_faults", "reason": "未提供完整轴承几何参数（n、D、d、contact_angle_deg）"})
    else:
        for fid, reason in [
            ("rotor_unbalance", "缺少 motor-json（转速），无法计算 1×机械转频"),
            ("misalignment_coupling", "缺少 motor-json（转速），无法计算 2×机械转频"),
            ("gear_fault", "缺少 motor-json（转速/齿数），无法计算啮合频率"),
            ("bearing_faults", "缺少 motor-json（转速/轴承几何），无法计算 BPFO/BPFI/BSF/FTF"),
        ]:
            not_evaluated.append({"fault_id": fid, "reason": reason})

    if envelope_band_hz is None:
        observations.append({
            "id": "envelope_broadband",
            "text": "未指定 --envelope-band-hz，包络分析使用全频带 Hilbert 包络；实际轴承诊断建议围绕结构共振频带带通后再取包络。",
        })
    observations.append({
        "id": "envelope_reference",
        "text": f"包络谱幅值参考取 {env_max_hz:.6g} Hz 以内包络谱最大峰（{env_ref:.6g} {unit}）；包络幅值不是原始振动量纲的绝对指标。",
    })

    analysis = {
        "raw_spectrum": {
            "reference_amplitude": _round(raw_ref, 9),
            "reference_name": raw_ref_name,
            "raw_ac_rms": _round(raw_ac_rms, 9),
            "top_peaks": raw_peaks,
        },
        "envelope_analysis": {
            "method": "hilbert_envelope",
            "band_hz": list(envelope_band_hz) if envelope_band_hz is not None else None,
            "envelope_rms": _round(dsp.rms(env_detrended), 9),
            "envelope_noise_floor_amplitude": _round(env_floor, 9),
            "reference_amplitude": _round(env_ref, 9),
            "reference_name": env_ref_name,
            "max_frequency_hz": _round(env_max_hz, 6),
            "top_peaks": env_peaks,
        },
        "not_evaluated": not_evaluated,
    }
    return analysis, candidates, observations, not_evaluated


def _analyze_torque(
    raw_stats: Dict[str, float],
    detrended: Sequence[float],
    spec: Dict[str, Any],
    fs: float,
    unit: str,
    motor: Optional[Dict[str, Any]],
    min_snr: float,
    min_score: float,
    max_order: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, str]]]:
    freqs, amps = spec["freqs"], spec["amplitudes"]
    floor = dsp.noise_floor_from_spectrum(freqs, amps, exclude_below_hz=0.0)
    observations: List[Dict[str, str]] = []
    not_evaluated: List[Dict[str, str]] = []
    n = len(detrended)
    raw_mean = float(raw_stats["mean"])
    ripple_rms = dsp.rms(detrended)
    if abs(raw_mean) > 1e-12:
        ref_amp = abs(raw_mean)
        ref_name = "abs_mean_torque"
    else:
        ref_amp = ripple_rms if ripple_rms > 0 else 1.0
        ref_name = "ripple_rms"
        observations.append({
            "id": "zero_mean_torque",
            "text": "平均转矩接近 0，幅值占比改用去均值后的转矩波动 RMS 作为参考，请结合实际工况解读。",
        })
    ripple_rate_pct = ripple_rms / ref_amp * 100.0 if ref_amp > 0 else 0.0
    min_rel = 0.005
    window = dsp.hann_window(n)

    analysis: Dict[str, Any] = {
        "torque_stats": {
            "raw_mean": _round(raw_mean, 9),
            "raw_std": _round(float(raw_stats["std"]), 9),
            "raw_rms": _round(float(raw_stats["rms"]), 9),
            "ripple_rms": _round(ripple_rms, 9),
            "ripple_rate_pct": _round(ripple_rate_pct, 6),
            "reference_amplitude": _round(ref_amp, 9),
            "reference_name": ref_name,
            "amplitude_unit": unit,
            "noise_floor_amplitude": _round(floor, 9),
        },
        "electrical_orders": None,
        "mechanical_orders": None,
        "special_components": [],
        "not_evaluated": not_evaluated,
    }
    if motor is None:
        not_evaluated.append({"fault_id": "torque_ripple", "reason": "缺少 motor-json（f1/转速），无法做相对电频率/机械转频的阶次分解"})
        return analysis, [], observations, not_evaluated

    op = motor["operating_point"]
    f1 = float(op["f1_hz"])
    fr = float(op["rotor_mechanical_frequency_hz"])
    motor_type = op["motor_type"]
    by_id = motor["by_id"]

    def build_orders(base_freq: float, domain: str, base_label: str) -> Dict[str, Any]:
        rows: List[Dict[str, Any]] = []
        a1: Optional[float] = None
        a1_hit = False
        nyquist_limited = False
        for h in range(1, max_order + 1):
            f = h * base_freq
            if f >= fs / 2.0 - 1e-9:
                nyquist_limited = True
                break
            amp = dsp.tone_amplitude(detrended, fs, f, window)
            snr = amp / floor if floor > 0 else (1e12 if amp > 0 else 0.0)
            ratio = amp / ref_amp if ref_amp > 0 else 0.0
            strength = _strength(snr, ratio, min_snr, min_rel)
            rows.append({
                "order": h,
                "frequency_hz": _round(f, 6),
                "amplitude": _round(amp, 9),
                "amplitude_unit": unit,
                "ratio": _round(ratio, 9),
                "ratio_reference": ref_name,
                "snr": _round(snr, 6),
                "hit": bool(strength > 0),
                "strength": _round(strength, 6),
            })
            if h == 1:
                a1 = amp
                a1_hit = bool(strength > 0)
        thd_pct: Optional[float] = None
        if a1 is not None and a1 > 0 and a1_hit:
            harmonic_sq = sum(float(r["amplitude"]) ** 2 for r in rows if int(r["order"]) >= 2)
            thd_pct = math.sqrt(harmonic_sq) / a1 * 100.0
            thd_note = f"THD = sqrt(Σ_(h≥2) A_h²) / A_1，基于 1..{len(rows)} 阶单频 Hann DFT 幅值（以 {base_label} 为基波）。"
        else:
            thd_note = (
                "1× 分量未达到可信命中阈值（SNR 或幅值占比不足），THD 相对 1× 无意义；"
                "请参考 ripple_rate_pct 与各阶次幅值。"
            )
        for row in rows:
            row["ratio_to_1x"] = _round(float(row["amplitude"]) / a1, 9) if (a1 is not None and a1 > 1e-15) else None
        return {
            "base_frequency_hz": _round(base_freq, 6),
            "base_label": base_label,
            "max_order_requested": max_order,
            "max_order_computed": len(rows),
            "nyquist_limited": nyquist_limited,
            "orders": rows,
            "thd_pct": None if thd_pct is None else _round(thd_pct, 4),
            "thd_note": thd_note,
        }

    elec = build_orders(f1, "torque_electrical_order", "电频率 f1")
    mech = build_orders(fr, "torque_mechanical_order", "机械转频 f_r")
    analysis["electrical_orders"] = elec
    analysis["mechanical_orders"] = mech

    special_defs = []
    if "cogging_torque_frequency_hz" in by_id:
        c = by_id["cogging_torque_frequency_hz"]
        special_defs.append(("cogging_torque", "齿槽转矩基频 LCM(Q_s,2p)·f_r", float(c["value_hz"]), c.get("mechanical_order"), 1.5, True))
        special_defs.append(("cogging_torque_2x", "2×齿槽转矩基频", 2.0 * float(c["value_hz"]), None, 0.5, False))
    if "gear_mesh_hz" in by_id:
        g = by_id["gear_mesh_hz"]
        special_defs.append(("gear_mesh_torque", "齿轮啮合频率 G·f_r", float(g["value_hz"]), None, 1.5, True))
        special_defs.append(("gear_mesh_torque_2x", "2×齿轮啮合频率", 2.0 * float(g["value_hz"]), None, 0.5, False))

    special_map: Dict[str, Dict[str, Any]] = {}
    for sid, label, freq, order, weight, core in special_defs:
        if freq <= 0 or freq >= fs / 2.0 - 1e-9:
            not_evaluated.append({"fault_id": sid, "reason": f"频率 {freq:.6g} Hz 超出可分析范围（Nyquist={fs / 2.0:.6g} Hz）"})
            continue
        amp = dsp.tone_amplitude(detrended, fs, freq, window)
        ev = _evidence_tone(sid, label, freq, "torque_special_component", amp, floor, ref_amp, ref_name, unit, min_snr, min_rel, weight, core=core)
        ev["mechanical_order"] = order
        special_map[sid] = ev
        analysis["special_components"].append({
            "id": sid,
            "label_zh": label,
            "frequency_hz": _round(freq, 6),
            "mechanical_order": order,
            "amplitude": _round(amp, 9),
            "amplitude_unit": unit,
            "ratio": _round(amp / ref_amp, 9) if ref_amp > 0 else 0.0,
            "ratio_reference": ref_name,
            "snr": _round(amp / floor, 6) if floor > 0 else 0.0,
            "hit": bool(ev["hit"]),
            "strength": _round(float(ev["strength"]), 6),
        })

    def order_ev(rows: List[Dict[str, Any]], order: int, label: str, domain: str, weight: float, core: bool = False) -> Optional[Dict[str, Any]]:
        for row in rows:
            if int(row["order"]) == order:
                return {
                    "feature_id": f"{domain}_{order}",
                    "label_zh": label,
                    "expected_hz": _round(float(row["frequency_hz"]), 6),
                    "domain": domain,
                    "peak_freq_hz": _round(float(row["frequency_hz"]), 6),
                    "amplitude": _round(float(row["amplitude"]), 9),
                    "amplitude_unit": unit,
                    "ratio": _round(float(row["ratio"]), 9),
                    "ratio_reference": ref_name,
                    "snr": _round(float(row["snr"]), 6),
                    "frequency_error_hz": 0.0,
                    "measurement_method": "tone_amplitude_hann_dft_at_order_frequency",
                    "hit": bool(row["hit"]),
                    "core": core,
                    "weight": weight,
                    "strength": _round(float(row["strength"]), 6),
                }
        return None

    candidates: List[Dict[str, Any]] = []
    elec_rows = elec["orders"]
    mech_rows = mech["orders"]

    def add_order_candidate(fault_id: str, fault_zh: str, rows: List[Dict[str, Any]], domain: str, specs: List[Tuple[int, str, float, bool]], caveats: List[str]) -> None:
        ev = []
        for order, label, weight, core in specs:
            item = order_ev(rows, order, label, domain, weight, core)
            if item is not None:
                ev.append(item)
        cand = _make_candidate(fault_id, fault_zh, ev, min_score, caveats=caveats)
        if cand:
            candidates.append(cand)

    add_order_candidate(
        "torque_ripple_6x_electrical",
        "6×电频率转矩脉动相关分量（三相电机常见）",
        elec_rows,
        "torque_electrical_order",
        [(6, "6×电频率转矩谐波", 1.5, True), (12, "12×电频率转矩谐波（辅助）", 0.5, False), (18, "18×电频率转矩谐波（辅助）", 0.3, False)],
        [
            "6×电频率转矩脉动常见来源：三相逆变器死区/导通非线性、相电流 5/7 次谐波、反电势谐波与齿槽效应。",
            "需结合电流 THD、反电势波形、控制方式与负载工况排除传感器噪声/机械扭振。",
            "阶次分析假设窗内转速近似恒定；变速工况需阶次跟踪或稳态短窗。",
        ],
    )
    add_order_candidate(
        "torque_ripple_12x_electrical",
        "12×电频率转矩脉动相关分量",
        elec_rows,
        "torque_electrical_order",
        [(12, "12×电频率转矩谐波", 1.5, True), (24, "24×电频率转矩谐波（辅助）", 0.5, False), (6, "6×电频率转矩谐波（辅助）", 0.4, False)],
        [
            "12×电频率常与 11/13 次反电势或电流谐波、调制策略及磁路饱和有关。",
            "需确认阶次是否随电频率同步移动，以区别于结构共振或固定频率干扰。",
        ],
    )
    add_order_candidate(
        "torque_ripple_mechanical_1x",
        "1×机械转频转矩脉动相关分量",
        mech_rows,
        "torque_mechanical_order",
        [(1, "1×机械转频转矩谐波", 1.5, True), (2, "2×机械转频转矩谐波（辅助）", 0.4, False)],
        [
            "1×机械转频转矩波动可能来自转子不平衡、联轴器/安装偏心、负载周期性变化或转矩传感器安装同轴度问题。",
            "需结合振动 1×转频、转速波动与被试件连接状态判断。",
        ],
    )
    add_order_candidate(
        "torque_ripple_mechanical_2x",
        "2×机械转频转矩脉动相关分量",
        mech_rows,
        "torque_mechanical_order",
        [(2, "2×机械转频转矩谐波", 1.5, True), (1, "1×机械转频转矩谐波（辅助）", 0.4, False), (4, "4×机械转频转矩谐波（辅助）", 0.3, False)],
        [
            "2×机械转频常与不对中、轴弯曲或机械松动相关，也可能由负载侧周期性激励引起。",
            "需结合振动 2×转频与联轴器状态确认来源。",
        ],
    )

    if "cogging_torque" in special_map:
        ev = [special_map["cogging_torque"]]
        if "cogging_torque_2x" in special_map:
            ev.append(special_map["cogging_torque_2x"])
        cand = _make_candidate(
            "cogging_torque",
            "齿槽转矩基频及倍频（PMSM）",
            ev,
            min_score,
            caveats=[
                "齿槽转矩基频阶次为 LCM(Q_s, 2p)×机械转频；请核对定子槽数与极对数。",
                "低速/空载盘车测量更易观察齿槽转矩；负载下可能被电流谐波转矩脉动掩盖。",
                "斜槽/斜极、极弧优化和制造偏心都会改变其幅值。",
            ],
        )
        if cand:
            candidates.append(cand)
    elif motor_type == "pmsm":
        not_evaluated.append({"fault_id": "cogging_torque", "reason": "未提供 stator_slots，无法计算齿槽转矩阶次"})

    if "gear_mesh_torque" in special_map:
        ev = [special_map["gear_mesh_torque"]]
        if "gear_mesh_torque_2x" in special_map:
            ev.append(special_map["gear_mesh_torque_2x"])
        cand = _make_candidate(
            "gear_mesh_torque_ripple",
            "齿轮啮合引起的转矩脉动",
            ev,
            min_score,
            caveats=["需确认齿轮齿数对应监测轴，并结合振动啮合频率与边带确认。"],
        )
        if cand:
            candidates.append(cand)
    else:
        not_evaluated.append({"fault_id": "gear_mesh_torque_ripple", "reason": "未提供 gear_teeth 或其啮合频率超出分析范围"})

    return analysis, candidates, observations, not_evaluated


def _analyze_voltage(
    detrended: Sequence[float],
    spec: Dict[str, Any],
    fs: float,
    unit: str,
    motor: Optional[Dict[str, Any]],
    min_snr: float,
    max_order: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, str]]]:
    freqs, amps = spec["freqs"], spec["amplitudes"]
    floor = dsp.noise_floor_from_spectrum(freqs, amps, exclude_below_hz=0.0)
    df = float(spec["bin_spacing_hz"])
    observations: List[Dict[str, str]] = []
    not_evaluated: List[Dict[str, str]] = [
        {"fault_id": "voltage_unbalance", "reason": "需要三相线电压/相电压通道，并按拓扑计算不平衡度；本单通道频谱不做判定"}
    ]
    n = len(detrended)
    window = dsp.hann_window(n)
    if motor is not None:
        base_f = float(motor["operating_point"]["f1_hz"])
        base_source = "motor_operating_point_f1"
    else:
        peaks = dsp.pick_peaks(freqs, amps, floor, limit=1, min_freq_hz=max(0.5, 2.0 * df))
        if not peaks:
            raise AnalysisError("电压信号中未找到可用频谱峰，无法确定基频")
        base_f = float(peaks[0]["frequency_hz"])
        base_source = "dominant_spectrum_peak"
        observations.append({"id": "voltage_base_inferred", "text": f"未提供 motor-json，基频取主导谱峰 {base_f:.6g} Hz。"})
    rows = []
    a1 = None
    nyquist_limited = False
    for h in range(1, max_order + 1):
        f = h * base_f
        if f >= fs / 2.0 - 1e-9:
            nyquist_limited = True
            break
        amp = dsp.tone_amplitude(detrended, fs, f, window)
        snr = amp / floor if floor > 0 else (1e12 if amp > 0 else 0.0)
        rows.append({
            "order": h,
            "frequency_hz": _round(f, 6),
            "amplitude": _round(amp, 9),
            "amplitude_unit": unit,
            "snr": _round(snr, 6),
            "hit": bool(snr >= min_snr and amp > 0),
        })
        if h == 1:
            a1 = amp
    thd = None
    if a1 is not None and a1 > 1e-12:
        thd = math.sqrt(sum(float(r["amplitude"]) ** 2 for r in rows if int(r["order"]) >= 2)) / a1 * 100.0
        note = f"THD 以基频 {base_f:.6g} Hz 为基波，基于 1..{len(rows)} 阶单频 Hann DFT 幅值；PWM 电压含开关频率边带，窄带 THD 受阶次上限影响。"
    else:
        note = "基频幅值接近 0，THD 无法计算。"
    analysis = {
        "harmonics": {
            "base_frequency_hz": _round(base_f, 6),
            "base_source": base_source,
            "max_order_requested": max_order,
            "max_order_computed": len(rows),
            "nyquist_limited": nyquist_limited,
            "orders": rows,
            "thd_pct": None if thd is None else _round(thd, 4),
            "thd_note": note,
        },
        "not_evaluated": not_evaluated,
    }
    return analysis, [], observations, not_evaluated


def analyze_file(
    input_path: str,
    signal_type: str,
    fs_arg: Optional[float] = None,
    motor_json_path: Optional[str] = None,
    speed_rpm: Optional[float] = None,
    unit_override: Optional[str] = None,
    top_k: int = 10,
    tolerance_hz: Optional[float] = None,
    min_snr: float = 5.0,
    min_score: float = 0.25,
    max_order: int = 24,
    sideband_span_hz: Optional[float] = None,
    envelope_band_hz: Optional[Tuple[float, float]] = None,
    envelope_max_freq_hz: float = 500.0,
    fft_backend: str = "auto",
    symptom: Optional[str] = None,
) -> Dict[str, Any]:
    if signal_type not in DEFAULT_UNITS:
        raise AnalysisError(f"不支持的 signal_type: {signal_type!r}")
    if top_k < 1:
        raise AnalysisError("--top-k 必须 >= 1")
    if min_snr <= 0:
        raise AnalysisError("--min-snr 必须 > 0")
    if not (0 <= min_score <= 1):
        raise AnalysisError("--min-score 必须在 [0, 1] 内")
    if max_order < 1:
        raise AnalysisError("--max-order 必须 >= 1")
    if tolerance_hz is not None and tolerance_hz <= 0:
        raise AnalysisError("--tolerance-hz 必须 > 0")
    if envelope_max_freq_hz <= 0:
        raise AnalysisError("--envelope-max-freq-hz 必须 > 0")
    if fft_backend not in ("auto", "numpy", "stdlib"):
        raise AnalysisError("--fft-backend 必须为 auto/numpy/stdlib")
    if fft_backend == "numpy" and dsp._np is None:  # type: ignore[attr-defined]
        raise AnalysisError("请求了 numpy FFT 后端，但当前环境未安装 numpy")

    csv_data = read_csv_channels(input_path)
    motor_result, motor_inputs, motor_missing = load_motor_context(motor_json_path, speed_rpm)
    unit = _template_units(signal_type, unit_override)

    channels_out: List[Dict[str, Any]] = []
    all_warnings: List[str] = list(csv_data.get("warnings", []))
    rayleigh_values: List[float] = []
    tolerances: List[float] = []

    for ch_idx, ch in enumerate(csv_data["channels"]):
        values = ch["values"]
        fs, sampling, samp_warnings = resolve_sampling(ch["times"], values, fs_arg)
        all_warnings.extend([f"{ch['name']}: {w}" for w in samp_warnings])
        rayleigh = float(sampling["rayleigh_resolution_hz"])
        rayleigh_values.append(rayleigh)
        tol = float(tolerance_hz) if tolerance_hz is not None else max(1.0, 1.5 * rayleigh)
        # for shorter records with T<1 s, rayleigh>1.5 -> tol=1.5*rayleigh; for long records min 1 Hz
        tolerances.append(tol)
        raw_stats = {
            "n": len(values),
            "mean": dsp.mean(values),
            "std": dsp.std_pop(values),
            "rms": dsp.rms(values),
            "min": min(values),
            "max": max(values),
        }
        detrended = dsp.remove_linear_trend(values)
        spec = dsp.amplitude_spectrum(detrended, fs, backend=fft_backend)
        resolved_backend = spec["backend"]
        top_peaks, floor = _basic_spectrum_output(spec, unit, top_k)

        observations: List[Dict[str, str]] = []
        not_evaluated: List[Dict[str, str]] = []
        if signal_type == "current":
            analysis, candidates, observations, not_evaluated = _analyze_current(
                raw_stats, detrended, spec, fs, unit, motor_result, tol, top_k, min_snr, min_score,
                sideband_span_hz, resolved_backend,
            )
        elif signal_type == "vibration":
            analysis, candidates, observations, not_evaluated = _analyze_vibration(
                raw_stats, detrended, spec, fs, unit, motor_result, tol, top_k, min_snr, min_score,
                envelope_band_hz, envelope_max_freq_hz, resolved_backend,
            )
        elif signal_type == "torque":
            analysis, candidates, observations, not_evaluated = _analyze_torque(
                raw_stats, detrended, spec, fs, unit, motor_result, min_snr, min_score, max_order,
            )
        else:
            analysis, candidates, observations, not_evaluated = _analyze_voltage(
                detrended, spec, fs, unit, motor_result, min_snr, max_order,
            )
        candidates = _finalize_candidates(ch_idx, candidates)
        obs_out = []
        for j, obs in enumerate(observations):
            obs_out.append({
                "id": obs["id"],
                "text": obs["text"],
                "json_path": f"channels[{ch_idx}].observations[{j}]",
            })

        channel_limits = [
            f"采样时长 {sampling['duration_s']:.6g} s，Rayleigh 分辨率约 {rayleigh:.6g} Hz；相距小于约 {rayleigh:.3g} Hz 的分量难以可靠分开，峰位抛物线插值只改善读数精度，不提高真实分辨率。",
            f"特征频率匹配容差 ±{tol:.6g} Hz（可用 --tolerance-hz 调整）；容差过大可能把邻近谐波误匹配为特征频率。",
            "FFT 假设分析窗内采样均匀、转速/负载近似恒定；变速或强冲击非平稳工况需阶次跟踪/分窗分析。",
        ]
        if signal_type == "vibration":
            channel_limits.append("振动测点、安装方向、传递路径与结构共振会显著影响幅值；包络谱峰需结合轴承几何与实测转速核对。")
        if signal_type == "torque":
            channel_limits.append("转矩阶次与 THD 假设窗内转速恒定且转矩传感器带宽/滤波不衰减目标阶次；需核对传感器量程与安装同轴度。")

        channels_out.append({
            "name": ch["name"],
            "unit": unit,
            "sampling": sampling,
            "raw_stats": {k: (_round(v, 9) if isinstance(v, float) else v) for k, v in raw_stats.items()},
            "preprocessing": {
                "detrend": "remove_mean_and_linear_trend",
                "window": "hann_periodic",
                "amplitude_scaling": "two_sided_fft_magnitude_scaled_by_2_over_window_sum",
            },
            "spectrum": {
                "fft_backend": resolved_backend,
                "fft_length": int(spec["fft_length"]),
                "bin_spacing_hz": _round(float(spec["bin_spacing_hz"]), 9),
                "rayleigh_resolution_hz": _round(rayleigh, 9),
                "window": spec["window"],
                "noise_floor_amplitude": _round(floor, 9),
            },
            "tolerance_hz": _round(tol, 6),
            "top_peaks": top_peaks,
            "analysis": analysis,
            "candidates": candidates,
            "observations": obs_out,
            "not_evaluated": not_evaluated,
            "limitations": channel_limits,
        })

    if rayleigh_values:
        rmin, rmax = min(rayleigh_values), max(rayleigh_values)
        rtext = f"{rmin:.3g}–{rmax:.3g} Hz" if len(set(rayleigh_values)) > 1 else f"{rmin:.3g} Hz"
    else:
        rtext = "未知"
    tmin, tmax = (min(tolerances), max(tolerances)) if tolerances else (0.0, 0.0)
    ttext = f"{tmin:.3g}–{tmax:.3g} Hz" if len(set(tolerances)) > 1 else f"{tmin:.3g} Hz"
    limitations = [
        f"频率分辨率（Rayleigh）约 {rtext}；相距小于约 1 个 Rayleigh 分辨率的频率分量难以可靠分开，峰位抛物线插值只改善读数精度，不提高真实分辨率。",
        f"特征频率匹配容差约 ±{ttext}（默认 max(1.0 Hz, 1.5×Rayleigh)，可用 --tolerance-hz 覆盖）；容差过大易把邻近谐波误判为特征频率。",
        "FFT 假设分析窗内采样均匀、转速与负载近似恒定；变速/冲击/非平稳工况需分窗、阶次跟踪或时频分析。",
        "匹配分为证据加权排序（0–1），用于排序与提示，不是故障概率；未量化传感器误差、传递路径、结构共振、控制策略与装配差异。",
        "单通道频谱不能评估三相不平衡/负序/零序；匝间短路、退磁等需补充三相电流、反电势、温升与绝缘等试验。",
        "理论特征频率随实际转差/转速、轴承滑移、结构参数偏差而偏移；应使用实测转速与准确几何参数，并设置合理容差。",
        "本工具仅辅助分析，不替代标准试验、解体检查与专家结论；请遵守现场电气与旋转机械安全规程。",
    ]
    result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "tool": TOOL_ID,
        "input_file": input_path,
        "signal_type": signal_type,
        "unit": unit,
        "symptom": symptom,
        "csv_format": csv_data["format"],
        "channel_names": [c["name"] for c in channels_out],
        "parameters": {
            "fs_arg_hz": fs_arg,
            "speed_rpm_override": speed_rpm,
            "top_k": top_k,
            "tolerance_hz_arg": tolerance_hz,
            "min_snr": min_snr,
            "min_score": min_score,
            "max_order": max_order,
            "sideband_span_hz": sideband_span_hz,
            "envelope_band_hz": list(envelope_band_hz) if envelope_band_hz is not None else None,
            "envelope_max_freq_hz": envelope_max_freq_hz,
            "fft_backend_requested": fft_backend,
        },
        "motor_inputs": motor_inputs,
        "motor": None if motor_result is None else {
            "operating_point": motor_result["operating_point"],
            "inputs": motor_result["inputs"],
            "characteristic_frequencies": motor_result["characteristic_frequencies"],
            "warnings": motor_result["warnings"],
            "not_computed": motor_result["not_computed"],
        },
        "missing_inputs": motor_missing,
        "channels": channels_out,
        "warnings": all_warnings,
        "limitations": limitations,
    }
    return result


def _parse_envelope_band(text: Optional[str]) -> Optional[Tuple[float, float]]:
    if text is None:
        return None
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 2:
        raise AnalysisError("--envelope-band-hz 格式应为 LOW,HIGH（Hz），例如 1500,2500")
    try:
        low, high = float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise AnalysisError("--envelope-band-hz 必须为两个数值：LOW,HIGH") from exc
    if not (math.isfinite(low) and math.isfinite(high)) or low < 0 or high <= low:
        raise AnalysisError("--envelope-band-hz 必须满足 0 <= LOW < HIGH")
    return low, high


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="电机测试 CSV 频谱分析：电流边带、振动包络谱、转矩阶次/THD，输出 JSON + Markdown。",
    )
    p.add_argument("--input", required=True, help="CSV 文件（列：time, signal[, channel]；支持宽表多通道）")
    p.add_argument("--fs", type=float, help="采样率 Hz（可省略，由 time 列推断；单列 CSV 时必填）")
    p.add_argument("--signal-type", required=True, choices=["current", "vibration", "torque", "voltage"], help="信号类型")
    p.add_argument("--speed-rpm", type=float, help="实测转速 rpm（覆盖 motor-json 中的转速）")
    p.add_argument("--motor-json", help="电机参数 JSON（原始参数对象或 fault_frequencies.py 输出）")
    p.add_argument("--unit", help="幅值单位（默认：current=A, voltage=V, torque=N·m, vibration=输入信号单位）")
    p.add_argument("--top-k", type=int, default=10, help="输出谱峰数量（默认 10）")
    p.add_argument("--tolerance-hz", type=float, help="特征频率匹配容差 Hz（默认 max(1.0, 1.5×Rayleigh)）")
    p.add_argument("--min-snr", type=float, default=5.0, help="峰命中最低 SNR（相对谱线噪声底中位数，默认 5）")
    p.add_argument("--min-score", type=float, default=0.25, help="候选故障最低匹配分（默认 0.25）")
    p.add_argument("--max-order", type=int, default=24, help="转矩/电压阶次分析最高阶次（默认 24）")
    p.add_argument("--sideband-span-hz", type=float, help="电流基频两侧边带搜索半宽 Hz（默认 0.5×f1）")
    p.add_argument("--envelope-band-hz", help="振动包络带通 LOW,HIGH（Hz，可选）")
    p.add_argument("--envelope-max-freq-hz", type=float, default=500.0, help="包络谱展示与参考峰上限 Hz（默认 500）")
    p.add_argument("--fft-backend", choices=["auto", "numpy", "stdlib"], default="auto", help="FFT 后端（默认 auto：有 numpy 用 numpy，否则纯 Python radix-2）")
    p.add_argument("--symptom", help="现象描述，写入结果供报告草稿引用")
    p.add_argument("--out-json", help="输出 JSON 路径（未指定且无 --out-md 时打印到 stdout）")
    p.add_argument("--out-md", help="输出 Markdown 报告路径")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        band = _parse_envelope_band(args.envelope_band_hz)
        result = analyze_file(
            input_path=args.input,
            signal_type=args.signal_type,
            fs_arg=args.fs,
            motor_json_path=args.motor_json,
            speed_rpm=args.speed_rpm,
            unit_override=args.unit,
            top_k=args.top_k,
            tolerance_hz=args.tolerance_hz,
            min_snr=args.min_snr,
            min_score=args.min_score,
            max_order=args.max_order,
            sideband_span_hz=args.sideband_span_hz,
            envelope_band_hz=band,
            envelope_max_freq_hz=args.envelope_max_freq_hz,
            fft_backend=args.fft_backend,
            symptom=args.symptom,
        )
    except AnalysisError as exc:
        error_obj = {
            "status": "error",
            "tool": TOOL_ID,
            "error": str(exc),
            "missing_inputs": exc.missing_inputs,
            "conflicts": exc.conflicts,
        }
        print(json.dumps(error_obj, ensure_ascii=False, indent=2))
        return 2

    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    if args.out_md:
        import report_render
        report_md = report_render.render_report(result)
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(report_md)
    if not args.out_json and not args.out_md:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        cand_counts = [len(c["candidates"]) for c in result["channels"]]
        print(json.dumps({
            "status": "ok",
            "out_json": args.out_json,
            "out_md": args.out_md,
            "n_channels": len(result["channels"]),
            "n_candidates_per_channel": cand_counts,
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
