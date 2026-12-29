#!/usr/bin/env python3
"""Three-phase current sequence components and Park-vector analysis.

Complements spectrum_analyze.py (single-channel spectra): given three
synchronised phase-current channels (A, B, C order) from a motor test, compute

  * per-phase RMS / DC offset / fundamental amplitude & phase / THD;
  * symmetrical components at the fundamental frequency:
    positive / negative / zero sequence amplitudes and I2/I1, I0/I1 ratios;
  * Park vector in the synchronous frame rotating at f1:
    mean (d, q) magnitude, ellipse semi-axes / ellipticity and dq ripple.

Pure standard library (NumPy is optional and only used for the FFT-based f1
estimation when available).  Outputs JSON + a Markdown report draft whose
observation lines carry [证据: JSON路径] references that are validated before
writing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dsp_core as dsp  # noqa: E402
import spectrum_analyze as sa  # noqa: E402

TOOL_ID = "motor-test-diagnostics/three_phase_analyze.py"
SCHEMA_VERSION = "1.0"
SQRT3 = math.sqrt(3.0)


def _round(value: float, digits: int = 9) -> float:
    return float(round(float(value), digits))


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Core DSP helpers
# ---------------------------------------------------------------------------

def phasor_at(values: Sequence[float], fs: float, freq_hz: float) -> complex:
    """Windowed single-tone DFT at freq_hz, amplitude- and phase-preserving.

    Returns X with |X| = peak amplitude of the tone and arg(X) = phase in
    radians relative to cos(2*pi*freq_hz*t) at sample index 0 (t = 0).
    """
    n = len(values)
    w = dsp.hann_window(n)
    sum_w = sum(w)
    if sum_w <= 0 or n == 0:
        return 0j
    omega = 2.0 * math.pi * freq_hz / fs
    step = complex(math.cos(omega), -math.sin(omega))
    z = 1.0 + 0.0j
    acc = 0.0 + 0.0j
    for i in range(n):
        acc += (values[i] * w[i]) * z
        z *= step
        if (i & 1023) == 1023:  # renormalise to stop unit-circle drift
            norm = abs(z)
            if norm > 0:
                z /= norm
    return 2.0 * acc / sum_w


def _phase_deg(z: complex) -> float:
    return math.degrees(math.atan2(z.imag, z.real))


def _clarke_park(values: Sequence[Sequence[float]], fs: float, f1: float) -> Dict[str, Any]:
    """Clarke (stationary αβ) trajectory and synchronous-frame dq components.

    * αβ plane: unbalanced fundamental currents trace an ellipse whose
      ellipticity (minor/major) equals (|I1|-|I2|)/(|I1|+|I2|);
      balanced currents give a circle (ellipticity 1).
    * dq frame (rotating at f1): positive sequence is DC (mean d, q), negative
      sequence appears as a 2·f1 component whose amplitude equals |I2|.
    """
    ia, ib, ic = values[0], values[1], values[2]
    n = len(ia)
    omega = 2.0 * math.pi * f1 / fs
    cos_t, sin_t = 1.0, 0.0
    step_c, step_s = math.cos(omega), math.sin(omega)
    alpha_vals = [0.0] * n
    beta_vals = [0.0] * n
    d_vals = [0.0] * n
    q_vals = [0.0] * n
    sa = sb = sd = sq = 0.0
    for i in range(n):
        c, s = cos_t, sin_t
        cos_t, sin_t = c * step_c - s * step_s, s * step_c + c * step_s
        if (i & 1023) == 1023:
            norm = math.hypot(cos_t, sin_t)
            if norm > 0:
                cos_t /= norm
                sin_t /= norm
        a, b, cc = ia[i], ib[i], ic[i]
        alpha = (2.0 / 3.0) * (a - 0.5 * b - 0.5 * cc)
        beta = (b - cc) / SQRT3
        alpha_vals[i] = alpha
        beta_vals[i] = beta
        dv = alpha * c + beta * s
        qv = -alpha * s + beta * c
        d_vals[i] = dv
        q_vals[i] = qv
        sa += alpha
        sb += beta
        sd += dv
        sq += qv

    # --- stationary αβ ellipse ---
    ma, mb = sa / n, sb / n
    caa = cbb = cab = 0.0
    for i in range(n):
        da = alpha_vals[i] - ma
        db = beta_vals[i] - mb
        caa += da * da
        cbb += db * db
        cab += da * db
    caa /= n
    cbb /= n
    cab /= n
    tr_ab = caa + cbb
    diff_ab = caa - cbb
    disc_ab = math.sqrt(max(0.0, diff_ab * diff_ab + 4.0 * cab * cab))
    lmax_ab = max(0.0, (tr_ab + disc_ab) / 2.0)
    lmin_ab = max(0.0, (tr_ab - disc_ab) / 2.0)
    semi_major_ab = math.sqrt(2.0 * lmax_ab)  # circle radius A -> variance A^2/2 per axis
    semi_minor_ab = math.sqrt(2.0 * lmin_ab)
    if lmax_ab <= 1e-18:
        ell_ab = 1.0
    else:
        ell_ab = math.sqrt(max(0.0, lmin_ab) / lmax_ab)
    if lmax_ab > 0 and lmin_ab / lmax_ab > (1.0 - 1e-12):
        ell_ab = 1.0

    # --- synchronous dq ---
    md, mq = sd / n, sq / n
    d_res = [v - md for v in d_vals]
    q_res = [v - mq for v in q_vals]
    cdd = cqq = cdq = 0.0
    for i in range(n):
        dd = d_res[i]
        qq = q_res[i]
        cdd += dd * dd
        cqq += qq * qq
        cdq += dd * qq
    cdd /= n
    cqq /= n
    cdq /= n
    tr = cdd + cqq
    magnitude = math.hypot(md, mq)
    resid_rms = math.sqrt(max(0.0, tr))
    amp_2f1 = None
    neg_pct_dq = None
    if 2.0 * f1 < fs / 2.0 - 1e-9:
        amp_d = abs(phasor_at(d_res, fs, 2.0 * f1))
        amp_q = abs(phasor_at(q_res, fs, 2.0 * f1))
        amp_2f1 = 0.5 * (amp_d + amp_q)
        if magnitude > 1e-12:
            neg_pct_dq = amp_2f1 / magnitude * 100.0

    return {
        "alpha_beta": {
            "semi_major": semi_major_ab,
            "semi_minor": semi_minor_ab,
            "ellipticity": ell_ab,
        },
        "dq": {
            "mean_d": md,
            "mean_q": mq,
            "mean_magnitude": magnitude,
            "dq_ripple_rms_pct": (resid_rms / magnitude * 100.0) if magnitude > 1e-12 else None,
            "dq_2f1_amplitude": amp_2f1,
            "negative_sequence_pct_from_dq": neg_pct_dq,
        },
    }


# ---------------------------------------------------------------------------
# Input resolution
# ---------------------------------------------------------------------------

def _pick_channels(csv_data: Dict[str, Any], columns_text: Optional[str]) -> Tuple[List[Dict[str, Any]], bool]:
    channels = csv_data["channels"]
    by_name = {c["name"]: c for c in channels}
    lower_map = {c["name"].lower(): c for c in channels}
    if columns_text:
        wanted = [p.strip() for p in columns_text.split(",") if p.strip()]
        if len(wanted) != 3:
            raise sa.AnalysisError(
                f"--columns 需要 3 个通道名（ABC 顺序），当前给了 {len(wanted)} 个：{columns_text!r}"
            )
        picked = []
        missing = []
        for name in wanted:
            ch = by_name.get(name) or lower_map.get(name.lower())
            if ch is None:
                missing.append(name)
            else:
                picked.append(ch)
        if missing:
            raise sa.AnalysisError(
                f"--columns 中的通道不存在：{', '.join(missing)}；CSV 可用通道：{', '.join(c['name'] for c in channels)}",
                missing_inputs=["--columns"],
            )
        if len({c["name"] for c in picked}) != 3:
            raise sa.AnalysisError("--columns 不能重复指定同一通道")
        return picked, False
    if len(channels) != 3:
        raise sa.AnalysisError(
            f"三相分析需要 3 个电流通道，CSV 中有 {len(channels)} 个通道（{', '.join(c['name'] for c in channels)}）；"
            "请用 --columns a,b,c 指定三相列",
            missing_inputs=["--columns"],
        )
    return list(channels), True


def _resolve_f1(
    first_values: Sequence[float],
    fs: float,
    f1_arg: Optional[float],
    motor_json_path: Optional[str],
    speed_rpm: Optional[float],
    fft_backend: str,
) -> Tuple[float, str, Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[str]]:
    warnings: List[str] = []
    motor_result = None
    motor_inputs = None
    if f1_arg is not None:
        if f1_arg <= 0 or not math.isfinite(f1_arg):
            raise sa.AnalysisError(f"--f1-hz 必须 > 0（当前 {f1_arg}）")
        return float(f1_arg), "cli", None, None, warnings

    motor_missing: List[str] = []
    if motor_json_path is not None:
        motor_result, motor_inputs, motor_missing = sa.load_motor_context(motor_json_path, speed_rpm)
        op = motor_result.get("operating_point") or {}
        f1_val = op.get("f1_hz")
        if f1_val is not None and float(f1_val) > 0:
            return float(f1_val), "motor_json", motor_result, motor_inputs, warnings
        warnings.append("motor-json 未给出 f1_hz（可能只给了转速），已改用 A 相频谱估计基频。")

    # Estimate f1 from the phase-A spectrum (dominant peak above 1 Hz).
    detrended = dsp.remove_linear_trend(first_values)
    spec = dsp.amplitude_spectrum(detrended, fs, backend=fft_backend)
    freqs = spec["freqs"]
    amps = spec["amplitudes"]
    floor = dsp.median([a for f, a in zip(freqs, amps) if f > 0] or list(amps))
    floor = floor if floor > 0 else 1e-15
    peaks = dsp.pick_peaks(freqs, amps, floor, limit=3, min_freq_hz=1.0)
    if not peaks:
        raise sa.AnalysisError(
            "未提供 --f1-hz 或 motor-json，且 A 相频谱未能自动识别基频峰值；请用 --f1-hz 指定基频",
            missing_inputs=["--f1-hz"],
        )
    est = float(peaks[0]["frequency_hz"])
    warnings.append(
        f"未提供 --f1-hz / motor-json，已用 A 相频谱最大峰估计基频 f1={est:.6g} Hz；"
        "相位与序分量精度取决于 f1 估计误差，建议用 --f1-hz 指定实测基频。"
    )
    return est, "estimated_from_phase_spectrum", motor_result, motor_inputs, warnings


def _resolve_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        while "[" in part:
            name, rest = part.split("[", 1)
            idx_text, part = rest.split("]", 1)
            if name:
                cur = cur[name]
            cur = cur[int(idx_text)]
        if part:
            cur = cur[part]
    return cur


def validate_evidence(result: Dict[str, Any], text: str) -> None:
    """Every ``[证据: path]`` marker in the report must resolve in the JSON."""
    for line in text.splitlines():
        if "[证据:" not in line:
            continue
        tail = line.rsplit("[证据:", 1)[1].strip()
        if not tail.endswith("]"):
            raise sa.AnalysisError(f"报告证据标记格式错误：{line!r}")
        path = tail[:-1].strip()
        try:
            _resolve_path(result, path)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise sa.AnalysisError(f"报告证据路径无法解析：{path}（{exc}）") from exc


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def analyze_file(
    input_path: str,
    columns: Optional[str] = None,
    fs_arg: Optional[float] = None,
    f1_hz: Optional[float] = None,
    motor_json_path: Optional[str] = None,
    speed_rpm: Optional[float] = None,
    unit: str = "A",
    max_harmonic: int = 13,
    fft_backend: str = "auto",
    symptom: Optional[str] = None,
) -> Dict[str, Any]:
    if max_harmonic < 2:
        raise sa.AnalysisError("--max-harmonic 必须 >= 2")
    if fft_backend not in ("auto", "numpy", "stdlib"):
        raise sa.AnalysisError("--fft-backend 必须为 auto/numpy/stdlib")
    if fft_backend == "numpy" and dsp._np is None:  # type: ignore[attr-defined]
        raise sa.AnalysisError("请求了 numpy 后端，但当前环境未安装 numpy")

    csv_data = sa.read_csv_channels(input_path)
    picked, order_assumed = _pick_channels(csv_data, columns)
    phase_names = [c["name"] for c in picked]
    values = [list(c["values"]) for c in picked]
    n = len(values[0])
    for ch, vals in zip(picked, values):
        if len(vals) != n:
            raise sa.AnalysisError(f"通道 {ch['name']} 的长度（{len(vals)}）与 {phase_names[0]}（{n}）不一致")
        if ch["times"] is not None and picked[0]["times"] is not None and ch["times"] != picked[0]["times"]:
            raise sa.AnalysisError(f"通道 {ch['name']} 的 time 列与 {phase_names[0]} 不一致或未同步")
    times = picked[0]["times"]
    fs, sampling, samp_warnings = sa.resolve_sampling(times, values[0], fs_arg)
    warnings: List[str] = list(csv_data.get("warnings", [])) + list(samp_warnings)
    if order_assumed:
        warnings.append(
            f"未指定 --columns，已按 CSV 通道顺序将 {tuple(phase_names)} 作为 ABC 三相；"
            "若实际相序不同，正/负序结果会互换，请用 --columns 明确指定。"
        )

    f1, f1_source, motor_result, motor_inputs, f1_warnings = _resolve_f1(
        values[0], fs, f1_hz, motor_json_path, speed_rpm, fft_backend
    )
    warnings.extend(f1_warnings)
    if f1 >= fs / 2.0:
        raise sa.AnalysisError(f"基频 f1={f1:.6g} Hz 达到或超过 Nyquist 频率 {fs / 2.0:.6g} Hz，请检查 f1/采样率")

    duration = float(sampling["duration_s"])
    rayleigh = float(sampling["rayleigh_resolution_hz"])
    cycles = f1 * duration
    if cycles < 5:
        warnings.append(f"记录仅覆盖约 {cycles:.2f} 个基波周期（< 5），基波幅值/相位与序分量误差较大，建议加长采样。")
    if f1 < 3.0 * rayleigh:
        warnings.append(
            f"频率分辨率不足：f1={f1:.6g} Hz 仅有 {f1 / rayleigh:.2f} 个频点（Rayleigh {rayleigh:.6g} Hz），"
            "基波/谐波分离与相位估计可信度下降。"
        )

    # 去均值即可：Hann 窗单频 DFT 在 f1 处对直流/缓变漂移不敏感；不去线性趋势，
    # 避免对整周期正弦引入微小幅相偏差（会把完美对称三相的 Park 椭圆度拉低 ~1e-4）。
    detrended_phases = [[v - dsp.mean(vals) for v in vals] for vals in values]
    phasors = [phasor_at(y, fs, f1) for y in detrended_phases]
    phasor_amps = [abs(z) for z in phasors]
    phasor_phases = [_phase_deg(z) for z in phasors]

    # ---- per-phase harmonics / THD ----
    phases_out: List[Dict[str, Any]] = []
    for idx, (name, raw) in enumerate(zip(phase_names, values)):
        a1 = phasor_amps[idx]
        harmonics = []
        sum_sq = 0.0
        for k in range(2, max_harmonic + 1):
            fk = k * f1
            if fk >= fs / 2.0 - 1e-9:
                break
            ak = abs(phasor_at(detrended_phases[idx], fs, fk))
            sum_sq += ak * ak
            harmonics.append({
                "order": k,
                "frequency_hz": _round(fk, 6),
                "amplitude": _round(ak, 9),
                "ratio_to_fundamental_pct": _round(ak / a1 * 100.0, 6) if a1 > 0 else None,
            })
        thd = (math.sqrt(sum_sq) / a1 * 100.0) if a1 > 0 else None
        phases_out.append({
            "index": idx,
            "name": name,
            "rms_raw": _round(dsp.rms(raw), 9),
            "dc_offset": _round(dsp.mean(raw), 9),
            "rms_ac": _round(dsp.rms(detrended_phases[idx]), 9),
            "fundamental_amplitude": _round(a1, 9),
            "fundamental_phase_deg": _round(phasor_phases[idx], 6),
            "thd_pct": _round(thd, 6) if thd is not None else None,
            "harmonics": harmonics,
        })

    # ---- symmetrical components (fundamental) ----
    a_op = complex(math.cos(2.0 * math.pi / 3.0), math.sin(2.0 * math.pi / 3.0))
    pa, pb, pc = phasors
    i1 = (pa + a_op * pb + a_op * a_op * pc) / 3.0
    i2 = (pa + a_op * a_op * pb + a_op * pc) / 3.0
    i0 = (pa + pb + pc) / 3.0
    p1, p2, p0 = abs(i1), abs(i2), abs(i0)
    peak_max = max(phasor_amps) if phasor_amps else 0.0
    tiny = 1e-9 * max(peak_max, 1e-12)
    neg_pct = (p2 / p1 * 100.0) if p1 > tiny else None
    zero_pct = (p0 / p1 * 100.0) if p1 > tiny else None
    mean_amp = sum(phasor_amps) / 3.0
    dev_pct = ((max(phasor_amps) - min(phasor_amps)) / mean_amp * 100.0) if mean_amp > 0 else None
    if neg_pct is None:
        warnings.append("正序分量接近零（|I1| ≈ 0），负序/零序占比无法计算（已置 null）；请检查相序与通道对应关系。")

    sequence = {
        "positive": {"amplitude": _round(p1, 9), "phase_deg": _round(_phase_deg(i1), 6)},
        "negative": {"amplitude": _round(p2, 9), "phase_deg": _round(_phase_deg(i2), 6)},
        "zero": {"amplitude": _round(p0, 9), "phase_deg": _round(_phase_deg(i0), 6)},
        "negative_sequence_pct": _round(neg_pct, 6) if neg_pct is not None else None,
        "zero_sequence_pct": _round(zero_pct, 6) if zero_pct is not None else None,
        "max_phase_magnitude_deviation_pct": _round(dev_pct, 6) if dev_pct is not None else None,
        "definition": "基波对称分量：I1=(A+aB+a²C)/3，I2=(A+a²B+aC)/3，I0=(A+B+C)/3，a=e^{j120°}；占比为 |I2|/|I1|、|I0|/|I1|。",
    }

    # ---- Clarke αβ trajectory and synchronous-frame dq ----
    cp = _clarke_park(detrended_phases, fs, f1)
    ab = cp["alpha_beta"]
    dq = cp["dq"]
    ell_ab = ab["ellipticity"]
    ell_seq = ((p1 - p2) / (p1 + p2)) if (p1 + p2) > 0 and p1 > p2 else None
    alpha_beta_out = {
        "semi_major": _round(ab["semi_major"], 9),
        "semi_minor": _round(ab["semi_minor"], 9),
        "ellipticity": _round(ell_ab, 6),
        "ellipticity_from_sequence": _round(ell_seq, 6) if ell_seq is not None else None,
        "definition": (
            "αβ 静止坐标系：α=(2/3)(ia-0.5ib-0.5ic)，β=(ib-ic)/√3；"
            "基波不平衡时矢端轨迹为椭圆，椭圆度=短半轴/长半轴（1 为圆），"
            "理论值 (|I1|-|I2|)/(|I1|+|I2|)，只含正/负序、不含零序。"
        ),
    }
    park_dq_out = {
        "mean_d": _round(dq["mean_d"], 9),
        "mean_q": _round(dq["mean_q"], 9),
        "mean_magnitude": _round(dq["mean_magnitude"], 9),
        "dq_ripple_rms_pct": _round(dq["dq_ripple_rms_pct"], 6) if dq["dq_ripple_rms_pct"] is not None else None,
        "dq_2f1_amplitude": _round(dq["dq_2f1_amplitude"], 9) if dq["dq_2f1_amplitude"] is not None else None,
        "negative_sequence_pct_from_dq": (
            _round(dq["negative_sequence_pct_from_dq"], 6)
            if dq["negative_sequence_pct_from_dq"] is not None else None
        ),
        "definition": (
            "同步旋转 dq（Park 角 θ=2πf1·t）：正序为直流量 (mean_d, mean_q)，"
            "负序表现为 2·f1 分量；dq_2f1_amplitude 取 d、q 残余在 2·f1 处幅值的平均，"
            "折合占比 = dq_2f1_amplitude / mean_magnitude。"
        ),
    }
    if ell_seq is not None and abs(ell_ab - ell_seq) > 0.05:
        warnings.append(
            f"αβ 轨迹椭圆度实测 {ell_ab:.4g} 与序分量推算 {ell_seq:.4g} 相差超过 0.05；"
            "可能来自谐波、转速/频率漂移、采样窗口非整周期或传感器相位误差。"
        )
    if any(abs(p["dc_offset"]) > 0.05 * p["rms_ac"] for p in phases_out if p["rms_ac"] > 0):
        warnings.append("存在明显直流偏置（|DC| > 5% RMS_ac）：基波相量已去均值，不受直流影响；但提示电流传感器零偏/量化问题。")

    observations = []
    observations.append({
        "id": "phase_fundamentals",
        "text": (
            f"三相基波幅值 {phasor_amps[0]:.5g} / {phasor_amps[1]:.5g} / {phasor_amps[2]:.5g} {unit}，"
            f"基波相位 {phasor_phases[0]:.2f}° / {phasor_phases[1]:.2f}° / {phasor_phases[2]:.2f}°"
            f"（相对各相 t=0 的余弦参考）。"
        ),
        "json_path": "phases[0].fundamental_amplitude",
    })
    dev_txt = (
        f"，三相基波幅值最大偏差 {dev_pct:.3f}%。" if dev_pct is not None else "。"
    )
    observations.append({
        "id": "sequence_ratios",
        "text": (
            "基波负序电流占比 |I2|/|I1| = "
            + (f"{neg_pct:.3f}%" if neg_pct is not None else "不可计算")
            + "，零序占比 |I0|/|I1| = "
            + (f"{zero_pct:.3f}%" if zero_pct is not None else "不可计算")
            + dev_txt
        ),
        "json_path": "sequence_components.negative_sequence_pct",
    })
    observations.append({
        "id": "clarke_ellipse",
        "text": (
            f"Clarke αβ 电流矢端轨迹椭圆度 {ell_ab:.4f}"
            + (f"（序分量推算 {ell_seq:.4f}）" if ell_seq is not None else "")
            + "; "
            + f"同步旋转 dq 平均幅值 {dq['mean_magnitude']:.5g} {unit}"
            + "，dq 残余波动 RMS 占比 "
            + (f"{dq['dq_ripple_rms_pct']:.3f}%" if dq["dq_ripple_rms_pct"] is not None else "不可计算")
            + ("，2·f1 分量幅值 " + f"{dq['dq_2f1_amplitude']:.4g} {unit}" if dq["dq_2f1_amplitude"] is not None else "")
            + "。"
        ),
        "json_path": "alpha_beta.ellipticity",
    })
    observations.append({
        "id": "thd",
        "text": "各相电流 THD（2–{0} 次谐波）：".format(max_harmonic)
        + " / ".join(
            (f"{p['thd_pct']:.3f}%" if p["thd_pct"] is not None else "null") for p in phases_out
        )
        + "。",
        "json_path": "phases[0].thd_pct",
    })

    limitations = [
        "假设三相电流同步采样、通道增益与相位一致、按 ABC 相序排列；任一通道的变比/增益/延时误差会直接表现为负序或零序分量，先核对传感器与采集链路。",
        "基波相量来自整段记录在 f1 处的单频 DFT（周期 Hann 窗）；f1 必须准确且窗内稳态，否则相邻谱泄漏会使相位与序分量偏差。",
        "THD 只统计 2..max_harmonic 次整数次谐波，不包含间谐波与高于上限的谐波；PWM 驱动电流的 THD 受载波比/开关频率影响，不能直接当作故障。",
        "αβ 轨迹椭圆度与 dq 2·f1 分量适用于稳态基波；谐波、转速波动、负载瞬变都会使椭圆度偏离序分量推算值。",
        "本工具不内置负序/零序占比的合格阈值：限值随电机类型、负载、供电质量与标准（如 IEC 60034-26 / NEMA MG 1）而不同，请结合基线、标准与现场条件判断。",
        "本工具仅辅助分析，不替代标准试验、绝缘/耐压测试、解体检查与专家结论；请遵守电气与旋转机械安全规程。",
    ]

    result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "tool": TOOL_ID,
        "input_file": input_path,
        "symptom": symptom,
        "unit": unit,
        "phase_names": phase_names,
        "phase_order_assumed_abc": order_assumed,
        "csv_format": csv_data["format"],
        "sampling": sampling,
        "f1": {
            "value_hz": _round(f1, 9),
            "source": f1_source,
            "cycles_in_record": _round(cycles, 6),
        },
        "parameters": {
            "fs_arg_hz": fs_arg,
            "f1_hz_arg": f1_hz,
            "speed_rpm_override": speed_rpm,
            "max_harmonic": max_harmonic,
            "fft_backend_requested": fft_backend,
        },
        "motor_inputs": motor_inputs,
        "phases": phases_out,
        "sequence_components": sequence,
        "alpha_beta": alpha_beta_out,
        "park_dq": park_dq_out,
        "observations": observations,
        "warnings": warnings,
        "limitations": limitations,
    }
    for obs in observations:
        try:
            _resolve_path(result, obs["json_path"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise sa.AnalysisError(f"内部错误：观察项证据路径无效 {obs['json_path']}（{exc}）") from exc
    return result


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------

def render_report(result: Dict[str, Any]) -> str:
    r = result
    unit = r["unit"]
    lines: List[str] = []
    lines.append("# 三相电流序分量与 Clarke/Park 矢量分析报告（草稿）")
    lines.append("")
    lines.append(f"- 工具：`{r['tool']}`（schema {r['schema_version']}）")
    lines.append(f"- 输入：`{r['input_file']}`")
    if r.get("symptom"):
        lines.append(f"- 现象描述：{r['symptom']}")
    lines.append(
        f"- 相通道顺序（ABC）：{', '.join(r['phase_names'])}"
        + ("（按 CSV 通道顺序假定，需确认）" if r.get("phase_order_assumed_abc") else "（由 --columns 指定）")
    )
    s = r["sampling"]
    lines.append(
        f"- 采样：fs={s['fs_hz']:.6g} Hz，n={s['n_samples']}，时长={s['duration_s']:.6g} s，"
        f"Rayleigh 分辨率={s['rayleigh_resolution_hz']:.6g} Hz"
    )
    lines.append(
        f"- 基频 f1={r['f1']['value_hz']:.6g} Hz（来源：{r['f1']['source']}），"
        f"记录内约 {r['f1']['cycles_in_record']:.2f} 个周期"
    )
    lines.append("")

    lines.append("## 1. 各相基波与 THD")
    lines.append("")
    lines.append(f"| 相 | RMS ({unit}) | 直流偏置 ({unit}) | 基波幅值 ({unit}) | 基波相位 (°) | THD (%) |")
    lines.append("|---|---|---|---|---|---|")
    for p in r["phases"]:
        thd = "—" if p["thd_pct"] is None else f"{p['thd_pct']:.3f}"
        lines.append(
            f"| {p['name']} | {p['rms_raw']:.5g} | {p['dc_offset']:.5g} | "
            f"{p['fundamental_amplitude']:.6g} | {p['fundamental_phase_deg']:.3f} | {thd} |"
        )
    lines.append("")

    seq = r["sequence_components"]
    lines.append("## 2. 基波对称分量")
    lines.append("")
    lines.append("| 分量 | 幅值 (峰值) | 相位 (°) | 相对正序占比 (%) |")
    lines.append("|---|---|---|---|")
    lines.append(
        f"| 正序 I1 | {seq['positive']['amplitude']:.6g} | {seq['positive']['phase_deg']:.3f} | 100% |"
    )
    neg = "—" if seq["negative_sequence_pct"] is None else f"{seq['negative_sequence_pct']:.4f}%"
    zero = "—" if seq["zero_sequence_pct"] is None else f"{seq['zero_sequence_pct']:.4f}%"
    lines.append(f"| 负序 I2 | {seq['negative']['amplitude']:.6g} | {seq['negative']['phase_deg']:.3f} | |I2|/|I1| = {neg} |")
    lines.append(f"| 零序 I0 | {seq['zero']['amplitude']:.6g} | {seq['zero']['phase_deg']:.3f} | |I0|/|I1| = {zero} |")
    lines.append("")
    lines.append(f"- 三相基波幅值最大偏差（(max−min)/mean）："
                 + ("—" if seq["max_phase_magnitude_deviation_pct"] is None
                    else f"{seq['max_phase_magnitude_deviation_pct']:.4f}%"))
    lines.append(f"- 口径：{seq['definition']}")
    lines.append("")

    ab = r["alpha_beta"]
    dq = r["park_dq"]
    lines.append("## 3. Clarke αβ 轨迹与同步旋转 dq 分量")
    lines.append("")
    lines.append("### 3.1 Clarke（αβ 静止坐标系）矢端轨迹")
    lines.append("")
    lines.append(
        f"- 长半轴 {ab['semi_major']:.6g} {unit}，短半轴 {ab['semi_minor']:.6g} {unit}，"
        f"椭圆度（短/长）= {ab['ellipticity']:.4f}"
        + (f"；由序分量推算 (|I1|-|I2|)/(|I1|+|I2|) = {ab['ellipticity_from_sequence']:.4f}"
           if ab["ellipticity_from_sequence"] is not None else "")
    )
    lines.append("- 椭圆度 1 表示三相基波对称（圆）；小于 1 提示负序分量；零序不进入 αβ。")
    lines.append(f"- 口径：{ab['definition']}")
    lines.append("")
    lines.append("### 3.2 同步旋转 dq（Park 变换，θ=2πf1·t）")
    lines.append("")
    lines.append(f"- 平均 (d, q) = ({dq['mean_d']:.6g}, {dq['mean_q']:.6g})，平均幅值 = {dq['mean_magnitude']:.6g} {unit}")
    lines.append(
        "- dq 残余波动 RMS 占比："
        + ("—" if dq["dq_ripple_rms_pct"] is None else f"{dq['dq_ripple_rms_pct']:.4f}%")
        + "；2·f1 分量幅值："
        + ("—" if dq["dq_2f1_amplitude"] is None else f"{dq['dq_2f1_amplitude']:.6g} {unit}")
        + ("（折合负序占比 " + f"{dq['negative_sequence_pct_from_dq']:.4f}%）"
           if dq["negative_sequence_pct_from_dq"] is not None else "")
    )
    lines.append(f"- 口径：{dq['definition']}")
    lines.append("")

    lines.append("## 4. 观察（每条附证据路径）")
    lines.append("")
    for obs in r["observations"]:
        lines.append(f"- {obs['text']} [证据: {obs['json_path']}]")
    lines.append("")

    lines.append("## 5. 告警")
    lines.append("")
    if r["warnings"]:
        for w in r["warnings"]:
            lines.append(f"- {w}")
    else:
        lines.append("- 无")
    lines.append("")

    lines.append("## 6. 局限与免责声明")
    lines.append("")
    for item in r["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="三相电流序分量与 Park 矢量分析：负序/零序占比、Park 轨迹椭圆度、各相基波与 THD（纯标准库）。",
    )
    p.add_argument("--input", required=True, help="CSV 文件（宽表 time,a,b,c 或长表 time,signal,channel；需每相各自一列/通道）")
    p.add_argument("--columns", help="三相通道名，按 ABC 顺序逗号分隔（如 ia,ib,ic；缺省时 CSV 恰有 3 个通道则按列顺序）")
    p.add_argument("--fs", type=float, help="采样率 Hz（可省略，由 time 列推断；无 time 列时必填）")
    p.add_argument("--f1-hz", type=float, help="基频 Hz（可省略：由 motor-json 读取，否则用 A 相频谱最大峰估计）")
    p.add_argument("--motor-json", help="电机参数 JSON（取 operating_point.f1_hz）")
    p.add_argument("--speed-rpm", type=float, help="实测转速 rpm（覆盖 motor-json 转速后重算 f1）")
    p.add_argument("--unit", default="A", help="电流单位（默认 A）")
    p.add_argument("--max-harmonic", type=int, default=13, help="THD 统计的最高谐波次数（默认 13）")
    p.add_argument("--fft-backend", choices=["auto", "numpy", "stdlib"], default="auto",
                   help="FFT 后端（仅用于 f1 估计；默认 auto）")
    p.add_argument("--symptom", help="现象描述，写入结果与报告")
    p.add_argument("--out-json", help="输出 JSON 路径（未指定且无 --out-md 时打印到 stdout）")
    p.add_argument("--out-md", help="输出 Markdown 报告路径")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        result = analyze_file(
            input_path=args.input,
            columns=args.columns,
            fs_arg=args.fs,
            f1_hz=args.f1_hz,
            motor_json_path=args.motor_json,
            speed_rpm=args.speed_rpm,
            unit=args.unit,
            max_harmonic=args.max_harmonic,
            fft_backend=args.fft_backend,
            symptom=args.symptom,
        )
        report_md = render_report(result) if args.out_md else None
        if report_md is not None:
            validate_evidence(result, report_md)
    except sa.AnalysisError as exc:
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
    if args.out_md and report_md is not None:
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(report_md)
    if not args.out_json and not args.out_md:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({
            "status": "ok",
            "out_json": args.out_json,
            "out_md": args.out_md,
            "phase_names": result["phase_names"],
            "f1_hz": result["f1"]["value_hz"],
            "negative_sequence_pct": result["sequence_components"]["negative_sequence_pct"],
            "zero_sequence_pct": result["sequence_components"]["zero_sequence_pct"],
            "alpha_beta_ellipticity": result["alpha_beta"]["ellipticity"],
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
