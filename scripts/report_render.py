#!/usr/bin/env python3
"""Render a traceable Chinese diagnostic report draft from spectrum_analyze JSON."""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, Dict, List, Optional, Sequence

TOOL_ID = "motor-test-diagnostics/report_render.py"
CITATION_RE = re.compile(r"\[证据:\s*([A-Za-z_][A-Za-z0-9_]*(?:(?:\.[A-Za-z_][A-Za-z0-9_]*)|(?:\[\d+\]))*)\s*\]")
PATH_TOKEN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]")

SIGNAL_TYPE_ZH = {
    "current": "电流",
    "vibration": "振动",
    "torque": "转矩",
    "voltage": "电压",
}

REFERENCE_ZH = {
    "fundamental_amplitude": "基频幅值",
    "abs_mean_torque": "平均转矩绝对值",
    "ripple_rms": "转矩波动 RMS",
    "raw_ac_rms": "原始振动 AC RMS",
    "raw_max_peak_amplitude": "原始谱最大峰",
    "envelope_spectrum_max_amplitude": "包络谱最大峰",
}

RETEST_SUGGESTIONS = {
    "broken_rotor_bar": [
        "在多个负载/转速工况复测电流频谱，观察 f1±2s·f1 边频是否随转差移动、随负载增大而增强。",
        "核对转子导条/端环状态（必要时停机检查），并可结合转速脉动、起动电流进一步验证。",
    ],
    "airgap_eccentricity": [
        "多工况复测并比较 f1±f_r 边频；核对气隙均匀性、轴承游隙、转子动平衡与安装同轴度。",
        "增加振动测点，检查 2×f1 与转频阶次，以区分动态/静态偏心与机械不平衡。",
    ],
    "current_sensor_zero_offset": [
        "在断电/零电流条件下复核电流传感器零点与采样偏置，检查温漂与 ADC 参考。",
        "用钳形表或标准电流表交叉比对，确认非零均值来自传感器/调理链路还是真实直流分量。",
    ],
    "bearing_outer_race": [
        "核对轴承型号与几何参数（n、D、d、接触角）及实测转速后重算 BPFO，并检查轴承位温升、润滑与听诊。",
        "提高采样时长/采样率，或指定 --envelope-band-hz 在共振频带内取包络；必要时停机检查轴承。",
    ],
    "bearing_inner_race": [
        "核对轴承几何参数与实测转速，检查 BPFI 两侧 ±f_r 调制边带及轴承位温升/润滑状态。",
        "增加测点或带通包络复测；必要时停机检查轴承。",
    ],
    "bearing_ball": [
        "核对轴承几何参数与转速，重点观察 2×BSF 及保持架频率调制；检查润滑与滚道状态。",
        "提高频率分辨率并带通包络复测；必要时停机检查轴承。",
    ],
    "bearing_cage": [
        "核对保持架频率 FTF 与转速稳定性，排除转速波动与低频干扰；检查润滑与保持架磨损。",
    ],
    "rotor_unbalance": [
        "记录振动测点位置/方向，做升速或变负载复测与相位分析，核对动平衡与转子状态。",
        "确认振动单位、传感器安装与结构共振影响。",
    ],
    "misalignment_coupling": [
        "检查联轴器/安装对中、轴弯曲与地脚紧固，比较径向/轴向振动相位。",
        "热态与冷态各复测一次，排除热膨胀导致的对中变化。",
    ],
    "airgap_eccentricity_vibration": [
        "检查气隙均匀性、定转子同轴度与轴承游隙，同时复测电流偏心边频。",
        "排除电源/逆变器谐波、松动与结构共振造成的 2×f1 振动。",
    ],
    "gear_fault": [
        "核对齿数对应轴与啮合频率边带间隔，记录负载/转速工况；检查润滑、油液与齿面状态。",
    ],
    "gear_mesh_torque_ripple": [
        "核对齿轮齿数与监测轴，结合振动啮合频率及边带确认；检查负载侧周期性激励。",
    ],
    "torque_ripple_6x_electrical": [
        "检查反电势/相电流 5、7 次谐波、逆变器死区与导通非线性、电流环带宽与调制策略。",
        "多负载/多转速复测，确认 6×电频率分量随电频率同步移动，排除转矩传感器噪声与机械扭振。",
    ],
    "torque_ripple_12x_electrical": [
        "检查反电势/电流 11、13 次谐波、磁路饱和与调制策略；多负载/多转速复测确认阶次来源。",
    ],
    "torque_ripple_mechanical_1x": [
        "检查转子不平衡、联轴器/安装偏心、负载周期性变化与转矩传感器安装同轴度，并复测振动 1×转频。",
    ],
    "torque_ripple_mechanical_2x": [
        "检查不对中、轴弯曲或机械松动，并复测振动 2×转频与联轴器状态。",
    ],
    "cogging_torque": [
        "核对定子槽数与极对数，低速/空载盘车复测转矩，检查斜槽/斜极、极弧优化与制造偏心。",
    ],
}


class ReportError(ValueError):
    pass


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def resolve_json_path(obj: Any, path: str) -> Any:
    cur = obj
    pos = 0
    for m in PATH_TOKEN_RE.finditer(path):
        between = path[pos:m.start()]
        if between not in ("", "."):
            raise KeyError(f"非法路径片段 {between!r} in {path!r}")
        if m.group(1) is not None:
            key = m.group(1)
            if not isinstance(cur, dict) or key not in cur:
                raise KeyError(f"路径不存在：{path!r}（缺键 {key!r}）")
            cur = cur[key]
        else:
            idx = int(m.group(2))
            if not isinstance(cur, list) or idx < 0 or idx >= len(cur):
                raise KeyError(f"路径不存在：{path!r}（索引 {idx} 越界）")
            cur = cur[idx]
        pos = m.end()
    if pos != len(path) or not path:
        raise KeyError(f"非法证据路径：{path!r}")
    return cur


def validate_citations(markdown_text: str, result: Dict[str, Any]) -> None:
    for match in CITATION_RE.finditer(markdown_text):
        path = match.group(1).strip()
        try:
            resolve_json_path(result, path)
        except KeyError as exc:
            raise ReportError(f"报告引用校验失败：{exc}") from exc


def _fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(value)
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{f:.{digits}g}"


def _pct(ratio: Any, digits: int = 4) -> str:
    if ratio is None:
        return "—"
    try:
        return f"{float(ratio) * 100:.{digits}g}%"
    except (TypeError, ValueError):
        return str(ratio)


def _ref_zh(name: Any) -> str:
    s = str(name)
    return REFERENCE_ZH.get(s, s)


def _require(result: Dict[str, Any]) -> None:
    if not isinstance(result, dict):
        raise ReportError("analysis JSON 顶层必须是对象")
    if result.get("status") != "ok":
        raise ReportError(f"analysis JSON 状态不是 ok：{result.get('status')!r}")
    channels = result.get("channels")
    if not isinstance(channels, list) or not channels:
        raise ReportError("analysis JSON 缺少 channels 或 channels 为空")
    for i, ch in enumerate(channels):
        for key in ("name", "unit", "sampling", "raw_stats", "spectrum", "analysis", "candidates", "observations", "limitations"):
            if key not in ch:
                raise ReportError(f"channels[{i}] 缺少字段 {key!r}")


def _sections_channels_input(result: Dict[str, Any], symptom: Optional[str]) -> List[str]:
    L: List[str] = []
    L.append("## 1. 现象与输入摘要")
    L.append("")
    effective_symptom = symptom if symptom is not None else result.get("symptom")
    L.append(f"- 现象描述：{effective_symptom if effective_symptom else '未提供（建议补充：异常表现、发生时机、负载/转速工况、近期变更）'}")
    if effective_symptom:
        if result.get("symptom") is not None and effective_symptom == result.get("symptom"):
            L.append("  - 证据来源：`symptom` [证据: symptom]")
        else:
            L.append("  - 来源：用户补充输入（非脚本计算结果）")
    L.append(f"- 输入文件：`{result['input_file']}`；信号类型：{SIGNAL_TYPE_ZH.get(result['signal_type'], result['signal_type'])}（`{result['signal_type']}`）；幅值单位：{result['unit']}。 [证据: input_file] [证据: signal_type] [证据: unit]")
    L.append(f"- CSV 格式：`{result.get('csv_format', '—')}`；通道：{', '.join(result.get('channel_names', []))}。 [证据: channel_names]")
    missing = result.get("missing_inputs") or []
    if missing:
        L.append("- 参数缺项/缺失输入：")
        for item in missing:
            L.append(f"  - {item}")
        L.append("  - 证据来源：`missing_inputs` [证据: missing_inputs]")
    motor = result.get("motor")
    if motor:
        op = motor["operating_point"]
        L.append("- 电机运行点（来自 `motor-json` 与命令行覆盖）：")
        L.append("")
        L.append("| 项目 | 数值 |")
        L.append("|---|---:|")
        L.append(f"| 电机类型 | {op.get('motor_type_zh', op.get('motor_type'))} |")
        L.append(f"| 极对数 p | {op.get('pole_pairs')} |")
        L.append(f"| 基频 f1 (Hz) | {_fmt(op.get('f1_hz'))} |")
        L.append(f"| 同步转速 n_s (rpm) | {_fmt(op.get('sync_speed_rpm'))} |")
        L.append(f"| 转子转速 n_r (rpm) | {_fmt(op.get('rotor_speed_rpm'))} |")
        L.append(f"| 转差率 s | {_fmt(op.get('slip'))} |")
        L.append(f"| 机械转频 f_r (Hz) | {_fmt(op.get('rotor_mechanical_frequency_hz'))} |")
        L.append("")
        L.append("  - 证据来源：`motor.operating_point` [证据: motor.operating_point]；输入参数 `motor.inputs` [证据: motor.inputs]")
    else:
        L.append("- 电机运行点：未提供 `motor-json`，本次仅做通用频谱分析，不生成依赖电机参数的特征频率匹配候选。 [证据: missing_inputs]")
    warnings = result.get("warnings") or []
    if warnings:
        L.append("- 数据/采样提醒：")
        for w in warnings:
            L.append(f"  - {w}")
        L.append("  - 证据来源：`warnings` [证据: warnings]")
    L.append("")
    return L


def _sections_data_and_limits(result: Dict[str, Any]) -> List[str]:
    L: List[str] = []
    L.append("## 2. 数据与分析前提")
    L.append("")
    for i, ch in enumerate(result["channels"]):
        s = ch["sampling"]
        sp = ch["spectrum"]
        st = ch["raw_stats"]
        L.append(f"### 通道 `{ch['name']}`")
        L.append("")
        L.append(
            f"- 采样：fs = {_fmt(s['fs_hz'])} Hz，N = {s['n_samples']}，时长 = {_fmt(s['duration_s'])} s，"
            f"Rayleigh 分辨率 = {_fmt(s['rayleigh_resolution_hz'])} Hz，采样率来源 = `{s.get('fs_source')}`。 "
            f"[证据: channels[{i}].sampling]"
        )
        L.append(
            f"- 频谱参数：去均值+线性去趋势，Hann 窗，FFT 长度 {sp['fft_length']}，bin 间距 {_fmt(sp['bin_spacing_hz'])} Hz，"
            f"后端 `{sp['fft_backend']}`，噪声底（幅值谱中位数）{_fmt(sp['noise_floor_amplitude'])} {ch['unit']}，"
            f"匹配容差 ±{_fmt(ch['tolerance_hz'])} Hz。 [证据: channels[{i}].spectrum]"
        )
        L.append(
            f"- 去均值前原始统计：均值 {_fmt(st['mean'])}，标准差 {_fmt(st['std'])}，RMS {_fmt(st['rms'])}，"
            f"范围 [{_fmt(st['min'])}, {_fmt(st['max'])}] {ch['unit']}。 [证据: channels[{i}].raw_stats]"
        )
        L.append("")
    L.append("### 分析局限与前提")
    L.append("")
    for lim in result.get("limitations", []):
        L.append(f"- {lim}")
    L.append("- 证据来源：`limitations` [证据: limitations]")
    L.append("")
    return L


def _sections_characteristic(result: Dict[str, Any]) -> List[str]:
    L: List[str] = []
    L.append("## 3. 特征频率表")
    L.append("")
    motor = result.get("motor")
    if not motor:
        L.append("未提供 `motor-json`，未计算故障特征频率表；不据此下故障结论。 [证据: missing_inputs]")
        L.append("")
        return L
    L.append("| ID | 名称 | 数值 (Hz) | 公式 | 备注 |")
    L.append("|---|---|---:|---|---|")
    for e in motor.get("characteristic_frequencies", []):
        notes = str(e.get("notes", "")).replace("|", "/")
        L.append(f"| `{e['id']}` | {e['label_zh']} | {float(e['value_hz']):.6f} | `{e['formula']}` | {notes} |")
    L.append("")
    L.append("- 证据来源：`motor.characteristic_frequencies` [证据: motor.characteristic_frequencies]")
    if motor.get("warnings"):
        for w in motor["warnings"]:
            L.append(f"- 参数提醒：{w}")
    if motor.get("not_computed"):
        L.append("- 未计算项：")
        for item in motor["not_computed"]:
            L.append(f"  - {item.get('item')}：{item.get('reason')}")
        L.append("  - 证据来源：`motor.not_computed` [证据: motor.not_computed]")
    L.append("")
    return L


def _table_peaks(peaks: Sequence[Dict[str, Any]], unit: str, ratio_key: Optional[str] = None, ratio_label: str = "") -> List[str]:
    L: List[str] = []
    if not peaks:
        L.append("未检出局部谱峰。")
        return L
    header = "| 排名 | 频率 (Hz) | 幅值 | SNR |"
    sep = "|---:|---:|---:|---:|"
    if ratio_key:
        header = f"| 排名 | 频率 (Hz) | 幅值 ({unit}) | 占比（{ratio_label}） | SNR |"
        sep = "|---:|---:|---:|---:|---:|"
    else:
        header = f"| 排名 | 频率 (Hz) | 幅值 ({unit}) | SNR |"
    L.append(header)
    L.append(sep)
    for p in peaks:
        if ratio_key:
            L.append(
                f"| {p.get('rank', '—')} | {_fmt(p.get('frequency_hz'))} | {_fmt(p.get('amplitude'))} | "
                f"{_pct(p.get(ratio_key))} | {_fmt(p.get('snr'))} |"
            )
        else:
            L.append(f"| {p.get('rank', '—')} | {_fmt(p.get('frequency_hz'))} | {_fmt(p.get('amplitude'))} | {_fmt(p.get('snr'))} |")
    return L


def _selected_order_rows(rows: Sequence[Dict[str, Any]], preferred: Sequence[int] = (1, 2, 6, 12, 18, 24), max_rows: int = 14) -> List[Dict[str, Any]]:
    selected = [r for r in rows if int(r["order"]) in preferred or r.get("hit")]
    if len(selected) > max_rows:
        selected = selected[:max_rows]
    return selected


def _sections_channel_spectrum(result: Dict[str, Any], ch_idx: int, ch: Dict[str, Any], signal_type: str) -> List[str]:
    L: List[str] = []
    i = ch_idx
    name = ch["name"]
    unit = ch["unit"]
    analysis = ch["analysis"]
    L.append(f"### 通道 `{name}`")
    L.append("")
    L.append("**主导谱峰（Top-K）**")
    L.append("")
    L.extend(_table_peaks(ch.get("top_peaks", []), unit))
    L.append("")
    L.append(f"证据来源：`channels[{i}].top_peaks` [证据: channels[{i}].top_peaks]")
    L.append("")

    if signal_type == "current":
        f = analysis.get("fundamental", {})
        L.append("**电流基频与边带**")
        L.append("")
        L.append(
            f"- 基频：{_fmt(f.get('frequency_hz'))} Hz，幅值 {_fmt(f.get('amplitude'))} {unit}，SNR {_fmt(f.get('snr'))}，"
            f"来源 `{f.get('source')}`，可信={_fmt(f.get('reliable'))}。 [证据: channels[{i}].analysis.fundamental]"
        )
        sb = analysis.get("sidebands", {})
        L.append(
            f"- 边带搜索：半宽 ±{_fmt(sb.get('search_span_hz'))} Hz，排除基频主瓣 ±{_fmt(sb.get('exclusion_hz'))} Hz。 "
            f"[证据: channels[{i}].analysis.sidebands]"
        )
        tops = sb.get("top_sidebands", [])
        if tops:
            L.append("")
            L.append("| 排名 | 侧 | 频率 (Hz) | 偏移 (Hz) | 幅值 | 占基频 | SNR |")
            L.append("|---:|---|---:|---:|---:|---:|---:|")
            for s in tops:
                L.append(
                    f"| {s.get('rank')} | {s.get('side')} | {_fmt(s.get('frequency_hz'))} | {_fmt(s.get('offset_hz'))} | "
                    f"{_fmt(s.get('amplitude'))} | {_pct(s.get('ratio_to_fundamental'))} | {_fmt(s.get('snr'))} |"
                )
            L.append("")
            L.append(f"证据来源：`channels[{i}].analysis.sidebands.top_sidebands` [证据: channels[{i}].analysis.sidebands.top_sidebands]")
        else:
            L.append("- 搜索范围内未检出除基频主瓣外的显著边带峰。")
        L.append("")
        z = analysis.get("zero_offset_check", {})
        L.append(
            f"- 零偏检查（去均值前）：原始均值 {_fmt(z.get('raw_mean'))} {unit}，占基频幅值 {_pct(z.get('offset_ratio'))}，"
            f"均值显著性 {_fmt(z.get('dc_mean_snr'))}，判定标记={_fmt(z.get('flagged'))}"
            f"（阈值：占比≥{_pct(z.get('threshold_ratio'))} 且显著性≥{_fmt(z.get('threshold_dc_mean_snr'))}）。 "
            f"[证据: channels[{i}].analysis.zero_offset_check]"
        )
        L.append("")
        nf = analysis.get("non_frequency_faults", [])
        if nf:
            L.append("**本数据不能直接判定的故障**")
            L.append("")
            for item in nf:
                L.append(f"- {item.get('fault_zh')}（`{item.get('fault_id')}`）：{item.get('reason')}")
            L.append(f"- 证据来源：`channels[{i}].analysis.non_frequency_faults` [证据: channels[{i}].analysis.non_frequency_faults]")
            L.append("")

    elif signal_type == "vibration":
        raw = analysis.get("raw_spectrum", {})
        env = analysis.get("envelope_analysis", {})
        L.append("**原始振动谱**")
        L.append("")
        L.append(
            f"- 参考量：{_ref_zh(raw.get('reference_name'))} = {_fmt(raw.get('reference_amplitude'))} {unit}"
            f"（原始 AC RMS = {_fmt(raw.get('raw_ac_rms'))} {unit}）。 [证据: channels[{i}].analysis.raw_spectrum]"
        )
        L.append("")
        L.extend(_table_peaks(raw.get("top_peaks", []), unit, ratio_key="ratio_to_raw_ac_rms", ratio_label="原始 AC RMS"))
        L.append("")
        L.append(f"证据来源：`channels[{i}].analysis.raw_spectrum.top_peaks` [证据: channels[{i}].analysis.raw_spectrum.top_peaks]")
        L.append("")
        L.append("**Hilbert 包络谱**")
        L.append("")
        band = env.get("band_hz")
        band_text = f"{_fmt(band[0])}–{_fmt(band[1])} Hz" if band else "全频带（未带通）"
        L.append(
            f"- 方法 `{env.get('method')}`；带通：{band_text}；包络噪声底 {_fmt(env.get('envelope_noise_floor_amplitude'))} {unit}；"
            f"参考值（包络谱最大峰）= {_fmt(env.get('reference_amplitude'))} {unit}，展示上限 {_fmt(env.get('max_frequency_hz'))} Hz。 "
            f"[证据: channels[{i}].analysis.envelope_analysis]"
        )
        L.append("")
        L.extend(_table_peaks(env.get("top_peaks", []), unit, ratio_key="ratio_to_envelope_max", ratio_label="包络谱最大峰"))
        L.append("")
        L.append(f"证据来源：`channels[{i}].analysis.envelope_analysis.top_peaks` [证据: channels[{i}].analysis.envelope_analysis.top_peaks]")
        L.append("")

    elif signal_type == "torque":
        ts = analysis.get("torque_stats", {})
        L.append("**转矩波动统计**")
        L.append("")
        L.append(
            f"- 平均转矩 {_fmt(ts.get('raw_mean'))} {unit}，转矩波动 RMS {_fmt(ts.get('ripple_rms'))} {unit}，"
            f"波动率 {_fmt(ts.get('ripple_rate_pct'))}%（参考量：{_ref_zh(ts.get('reference_name'))} = {_fmt(ts.get('reference_amplitude'))} {unit}），"
            f"噪声底 {_fmt(ts.get('noise_floor_amplitude'))} {unit}。 [证据: channels[{i}].analysis.torque_stats]"
        )
        L.append("")
        for key, label in (("electrical_orders", "相对电频率 f1 的阶次分解"), ("mechanical_orders", "相对机械转频 f_r 的阶次分解")):
            sec = analysis.get(key)
            if not sec:
                L.append(f"**{label}**：未计算（缺少电机参数）。 [证据: channels[{i}].analysis.{key}]")
                L.append("")
                continue
            L.append(f"**{label}**")
            L.append("")
            thd_text = f"{_fmt(sec.get('thd_pct'))}%" if sec.get("thd_pct") is not None else "无法计算（1× 分量接近 0）"
            L.append(
                f"- 基频 `{_fmt(sec.get('base_frequency_hz'))}` Hz；已计算至 {sec.get('max_order_computed')} 阶"
                f"（请求 {sec.get('max_order_requested')} 阶，Nyquist 受限={_fmt(sec.get('nyquist_limited'))}）；THD = {thd_text}。 "
                f"[证据: channels[{i}].analysis.{key}]"
            )
            L.append(f"- THD 说明：{sec.get('thd_note')}")
            L.append("")
            rows = _selected_order_rows(sec.get("orders", []))
            L.append("| 阶次 | 频率 (Hz) | 幅值 | 占参考 | 相对 1× | SNR | 命中 |")
            L.append("|---:|---:|---:|---:|---:|---:|:---:|")
            for r in rows:
                L.append(
                    f"| {r['order']} | {_fmt(r.get('frequency_hz'))} | {_fmt(r.get('amplitude'))} | {_pct(r.get('ratio'))} | "
                    f"{_pct(r.get('ratio_to_1x')) if r.get('ratio_to_1x') is not None else '—'} | {_fmt(r.get('snr'))} | {_fmt(r.get('hit'))} |"
                )
            L.append("")
            L.append(f"（报告中仅列 1/2/6/12/18/24 阶及命中阶次；完整阶次表见 `channels[{i}].analysis.{key}.orders` [证据: channels[{i}].analysis.{key}.orders]）")
            L.append("")
        special = analysis.get("special_components", [])
        if special:
            L.append("**特殊频率分量（齿槽/啮合等）**")
            L.append("")
            L.append("| ID | 名称 | 频率 (Hz) | 机械阶次 | 幅值 | 占参考 | SNR | 命中 |")
            L.append("|---|---|---:|---:|---:|---:|---:|:---:|")
            for s in special:
                L.append(
                    f"| `{s.get('id')}` | {s.get('label_zh')} | {_fmt(s.get('frequency_hz'))} | {s.get('mechanical_order') if s.get('mechanical_order') is not None else '—'} | "
                    f"{_fmt(s.get('amplitude'))} | {_pct(s.get('ratio'))} | {_fmt(s.get('snr'))} | {_fmt(s.get('hit'))} |"
                )
            L.append("")
            L.append(f"证据来源：`channels[{i}].analysis.special_components` [证据: channels[{i}].analysis.special_components]")
            L.append("")

    elif signal_type == "voltage":
        h = analysis.get("harmonics", {})
        L.append("**电压谐波/THD**")
        L.append("")
        thd_text = f"{_fmt(h.get('thd_pct'))}%" if h.get("thd_pct") is not None else "无法计算"
        L.append(
            f"- 基频 {_fmt(h.get('base_frequency_hz'))} Hz（来源 `{h.get('base_source')}`）；已计算至 {h.get('max_order_computed')} 阶；THD = {thd_text}。 "
            f"[证据: channels[{i}].analysis.harmonics]"
        )
        L.append(f"- 说明：{h.get('thd_note')}")
        L.append("")
        rows = _selected_order_rows(h.get("orders", []), preferred=(1, 3, 5, 7, 11, 13, 17, 19, 23), max_rows=12)
        L.append("| 阶次 | 频率 (Hz) | 幅值 | SNR | 命中 |")
        L.append("|---:|---:|---:|---:|:---:|")
        for r in rows:
            L.append(f"| {r['order']} | {_fmt(r.get('frequency_hz'))} | {_fmt(r.get('amplitude'))} | {_fmt(r.get('snr'))} | {_fmt(r.get('hit'))} |")
        L.append("")
        L.append(f"证据来源：`channels[{i}].analysis.harmonics.orders` [证据: channels[{i}].analysis.harmonics.orders]")
        L.append("")

    obs = ch.get("observations", [])
    if obs:
        L.append("**数据观察**")
        L.append("")
        for o in obs:
            L.append(f"- {o.get('text')} [证据: {o.get('json_path')}]")
        L.append("")
    return L


def _sections_candidates(result: Dict[str, Any]) -> List[str]:
    L: List[str] = []
    L.append("## 5. 候选故障排序与证据")
    L.append("")
    L.append("> 匹配分是证据加权排序值（0–1），不是故障概率；请结合工况、传感器与现场检查综合判断。")
    L.append("")
    any_cand = False
    for i, ch in enumerate(result["channels"]):
        L.append(f"### 通道 `{ch['name']}`")
        L.append("")
        cands = ch.get("candidates", [])
        if not cands:
            L.append("未检出达到阈值（`--min-score`）的故障特征候选；这不等于设备正常，需查看未评估项与补测建议。 [证据: channels[%d].candidates]" % i)
            L.append("")
        else:
            any_cand = True
            L.append("| 排名 | 候选故障 | 匹配分 | 证据等级 | 命中/预期 |")
            L.append("|---:|---|---:|---|---:|")
            for c in cands:
                hc = c.get("evidence_count", {})
                L.append(
                    f"| {c.get('rank')} | {c.get('fault_zh')}（`{c.get('fault_id')}`） | {_fmt(c.get('score'), 4)} | "
                    f"{c.get('level')} | {hc.get('hit', '—')}/{hc.get('total', '—')} |"
                )
            L.append("")
            L.append(f"证据来源：`channels[{i}].candidates` [证据: channels[{i}].candidates]")
            L.append("")
            for c in cands:
                L.append(f"#### {c.get('rank')}. {c.get('fault_zh')}（`{c.get('fault_id')}`）")
                L.append("")
                L.append(f"- 结论：倾向 **{c.get('fault_zh')}**；匹配分 {_fmt(c.get('score'), 4)}（{c.get('level')}）。 {c.get('summary_zh')} [证据: {c.get('json_path')}]")
                L.append("- 证据明细：")
                for ev in c.get("evidence", []):
                    err = ev.get("frequency_error_hz")
                    err_text = "—" if err is None else f"{float(err):+.4g} Hz"
                    L.append(
                        f"  - `{ev.get('feature_id')}` {ev.get('label_zh')}：理论 {_fmt(ev.get('expected_hz'))} Hz，"
                        f"实测 {_fmt(ev.get('peak_freq_hz'))} Hz（偏差 {err_text}），幅值 {_fmt(ev.get('amplitude'))} {ev.get('amplitude_unit')}，"
                        f"占比 {_pct(ev.get('ratio'))}（参考：{_ref_zh(ev.get('ratio_reference'))}），SNR {_fmt(ev.get('snr'))}，"
                        f"命中={_fmt(ev.get('hit'))}，权重 {_fmt(ev.get('weight'))}，强度 {_fmt(ev.get('strength'))} "
                        f"[证据: {ev.get('evidence_id')}]"
                    )
                if c.get("caveats"):
                    L.append("- 误判提醒：")
                    for cav in c["caveats"]:
                        L.append(f"  - {cav}")
                L.append("")
        ne = ch.get("not_evaluated", [])
        if ne:
            L.append("**未评估项**")
            L.append("")
            for item in ne:
                L.append(f"- `{item.get('fault_id')}`：{item.get('reason')}")
            L.append(f"- 证据来源：`channels[{i}].not_evaluated` [证据: channels[{i}].not_evaluated]")
            L.append("")
    return L


def _sections_suggestions(result: Dict[str, Any], title: str) -> List[str]:
    L: List[str] = []
    L.append("## 6. 建议补测项")
    L.append("")
    suggestions: List[str] = []
    if result.get("missing_inputs"):
        suggestions.append("补齐缺失输入：" + "；".join(result["missing_inputs"]) + "。")
    motor = result.get("motor")
    if motor and motor.get("not_computed"):
        suggestions.append("补齐未计算项所需参数：" + "；".join(f"{x.get('item')}（{x.get('reason')}）" for x in motor["not_computed"]) + "。")
    suggestions.extend([
        "记录并固定工况点：转速、负载/转矩、母线电压、控制方式、环境温度与传感器量程/单位；确保分析窗内转速与负载近似恒定。",
        "至少选择两个工况（不同负载或转速）复测，观察特征峰是否随转差/转速按公式移动，以区分固定频率干扰。",
        "核对采样率、抗混叠滤波与采样时长：提高时长可改善 Rayleigh 分辨率；采样率应满足目标最高分析频率的抗混叠要求。",
    ])
    seen = set()
    fault_ids = []
    for ch in result["channels"]:
        for c in ch.get("candidates", []):
            fid = c.get("fault_id")
            if fid and fid not in seen:
                seen.add(fid)
                fault_ids.append(fid)
    if fault_ids:
        suggestions.append("针对候选故障的定向复核：")
        for fid in fault_ids:
            for s in RETEST_SUGGESTIONS.get(fid, []):
                suggestions.append(f"（{fid}）{s}")
    else:
        suggestions.append("若仍怀疑故障，补充电机类型/极对数/转速/基频/转差、轴承几何、槽数、齿数等参数，以及多测点电流/振动/转矩数据后复算。")
    for s in suggestions:
        L.append(f"- {s}")
    L.append("")
    L.append("## 7. 结论边界与免责声明")
    L.append("")
    L.append("- 本报告为脚本自动生成的结构化诊断草稿；所有数值来自 `spectrum_analyze.py` 输出 JSON，候选排序仅用于辅助排查。")
    L.append("- 报告中的特征频率基于输入参数与理想公式，实际机组受转差、转速波动、轴承滑移、结构共振、传感器与传递路径影响。")
    L.append("- 本工具不替代标准试验、解体检查与专家结论；请遵守电气安全、旋转机械防护与数据脱敏规定。")
    L.append("")
    L.append("---")
    L.append(f"*{title} · 由 {TOOL_ID} 生成 · 引用格式 `[证据: JSON路径]` 均已校验可解析*")
    L.append("")
    return L


def render_report(result: Dict[str, Any], symptom: Optional[str] = None, title: Optional[str] = None) -> str:
    _require(result)
    symptom_text = symptom if symptom is not None else result.get("symptom")
    report_title = title or "电机测试数据诊断报告草稿"
    L: List[str] = []
    L.append(f"# {report_title}")
    L.append("")
    L.append("> 本报告由 `motor-test-diagnostics` 脚本根据输入 CSV 与电机参数自动生成；结论可溯源到 JSON 字段，仅辅助分析，不替代标准试验与专家结论。")
    L.append("")
    L.extend(_sections_channels_input(result, symptom_text))
    L.extend(_sections_data_and_limits(result))
    L.extend(_sections_characteristic(result))
    L.append("## 4. 各通道频谱与专项分析")
    L.append("")
    for i, ch in enumerate(result["channels"]):
        L.extend(_sections_channel_spectrum(result, i, ch, result["signal_type"]))
    L.extend(_sections_candidates(result))
    L.extend(_sections_suggestions(result, report_title))
    text = "\n".join(L)
    validate_citations(text, result)
    return text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="从 spectrum_analyze.py 的 JSON 生成中文诊断报告草稿（含证据引用校验）。")
    p.add_argument("--analysis-json", required=True, help="spectrum_analyze.py 输出的 JSON")
    p.add_argument("--out-md", help="输出 Markdown 路径（不指定则打印到 stdout）")
    p.add_argument("--symptom", help="补充现象描述（覆盖 JSON 中的 symptom 字段）")
    p.add_argument("--title", help="报告标题（默认：电机测试数据诊断报告草稿）")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        with open(args.analysis_json, "r", encoding="utf-8-sig") as fh:
            result = json.load(fh)
        md = render_report(result, symptom=args.symptom, title=args.title)
    except (OSError, json.JSONDecodeError, ReportError) as exc:
        print(json.dumps({"status": "error", "tool": TOOL_ID, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(md)
        print(json.dumps({"status": "ok", "out_md": args.out_md, "chars": len(md)}, ensure_ascii=False))
    else:
        print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
