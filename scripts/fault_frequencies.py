#!/usr/bin/env python3
"""Compute motor fault characteristic frequencies with formulas and provenance."""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from typing import Any, Dict, List, Optional

TOOL_ID = "motor-test-diagnostics/fault_frequencies.py"


class InputError(ValueError):
    def __init__(self, message: str, missing_inputs: Optional[List[str]] = None, conflicts: Optional[List[str]] = None):
        super().__init__(message)
        self.missing_inputs = missing_inputs or []
        self.conflicts = conflicts or []


MOTOR_TYPE_ALIASES = {
    "induction": "induction",
    "im": "induction",
    "induction_motor": "induction",
    "asynchronous": "induction",
    "感应": "induction",
    "感应电机": "induction",
    "异步": "induction",
    "异步电机": "induction",
    "pmsm": "pmsm",
    "permanent_magnet_synchronous": "pmsm",
    "permanent_magnet_synchronous_motor": "pmsm",
    "永磁同步": "pmsm",
    "永磁同步电机": "pmsm",
    "永磁": "pmsm",
}
MOTOR_TYPE_ZH = {"induction": "感应电机（笼型异步电机）", "pmsm": "永磁同步电机（PMSM）"}


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise InputError(f"{name} 必须是数值，不能是布尔值")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{name} 必须是数值，收到 {value!r}") from exc
    if not math.isfinite(out):
        raise InputError(f"{name} 必须是有限数值，收到 {value!r}")
    return out


def _as_int(value: Any, name: str, minimum: int = 1) -> int:
    out = _as_float(value, name)
    if abs(out - round(out)) > 1e-9:
        raise InputError(f"{name} 必须是整数，收到 {value!r}")
    ivalue = int(round(out))
    if ivalue < minimum:
        raise InputError(f"{name} 必须 >= {minimum}，收到 {value!r}")
    return ivalue


def _first_present(mapping: Dict[str, Any], keys: List[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def normalize_inputs(params: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(params, dict):
        raise InputError("电机参数必须是 JSON 对象")
    raw_type = _first_present(params, ["motor_type", "motorType", "type"])
    if raw_type is None:
        raise InputError("缺少 motor_type（induction/感应电机 或 pmsm/永磁同步）", missing_inputs=["motor_type"])
    key = str(raw_type).strip().lower().replace(" ", "_").replace("-", "_")
    motor_type = MOTOR_TYPE_ALIASES.get(key)
    if motor_type is None:
        raise InputError(f"不支持的 motor_type: {raw_type!r}（支持 induction/感应电机 或 pmsm/永磁同步）")

    normalized: Dict[str, Any] = {"motor_type": motor_type}

    pole_pairs_val = _first_present(params, ["pole_pairs", "polePairs", "p"])
    poles_val = _first_present(params, ["poles"])
    if pole_pairs_val is not None:
        normalized["pole_pairs"] = _as_int(pole_pairs_val, "pole_pairs", 1)
    elif poles_val is not None:
        poles = _as_int(poles_val, "poles", 2)
        if poles % 2 != 0:
            raise InputError("poles 必须为正偶数（或直接提供 pole_pairs）")
        normalized["pole_pairs"] = poles // 2
    else:
        raise InputError("缺少 pole_pairs（极对数，正整数）", missing_inputs=["pole_pairs"])

    speed = _first_present(params, ["speed_rpm", "speedRpm", "rpm", "speed"])
    if speed is not None:
        normalized["speed_rpm"] = _as_float(speed, "speed_rpm")
        if normalized["speed_rpm"] <= 0:
            raise InputError("speed_rpm 必须 > 0")
    f1 = _first_present(params, ["f1_hz", "f1", "fundamental_hz", "supply_frequency_hz"])
    if f1 is not None:
        normalized["f1_hz"] = _as_float(f1, "f1_hz")
        if normalized["f1_hz"] <= 0:
            raise InputError("f1_hz 必须 > 0")
    slip = _first_present(params, ["slip", "s"])
    if slip is not None:
        normalized["slip"] = _as_float(slip, "slip")

    rotor_bars = _first_present(params, ["rotor_bars", "rotorBars", "rotor_bars_count"])
    if rotor_bars is not None:
        normalized["rotor_bars"] = _as_int(rotor_bars, "rotor_bars", 1)
    stator_slots = _first_present(params, ["stator_slots", "statorSlots"])
    if stator_slots is not None:
        normalized["stator_slots"] = _as_int(stator_slots, "stator_slots", 1)
    gear_teeth = _first_present(params, ["gear_teeth", "gearTeeth"])
    if gear_teeth is not None:
        normalized["gear_teeth"] = _as_int(gear_teeth, "gear_teeth", 1)

    bearing = _first_present(params, ["bearing"])
    if bearing is not None:
        if not isinstance(bearing, dict):
            raise InputError("bearing 必须是对象：{n, D, d, contact_angle_deg}")
        missing = []
        n_val = _first_present(bearing, ["n", "rolling_elements", "ball_count", "num_balls"])
        d_pitch = _first_present(bearing, ["D", "pitch_diameter", "pitch_diameter_mm", "dm"])
        d_ball = _first_present(bearing, ["d", "ball_diameter", "ball_diameter_mm", "ball_d"])
        angle = _first_present(bearing, ["contact_angle_deg", "contact_angle", "contact_angle_degrees", "alpha_deg"])
        if n_val is None:
            missing.append("bearing.n（滚动体数）")
        if d_pitch is None:
            missing.append("bearing.D（节径/节圆直径）")
        if d_ball is None:
            missing.append("bearing.d（滚动体直径）")
        if angle is None:
            missing.append("bearing.contact_angle_deg（接触角，度）")
        if missing:
            raise InputError("轴承几何参数不完整：" + "、".join(missing), missing_inputs=missing)
        n_int = _as_int(n_val, "bearing.n", 1)
        pitch = _as_float(d_pitch, "bearing.D")
        ball = _as_float(d_ball, "bearing.d")
        angle_f = _as_float(angle, "bearing.contact_angle_deg")
        if pitch <= 0 or ball <= 0:
            raise InputError("bearing.D 与 bearing.d 必须 > 0")
        if ball >= pitch:
            raise InputError("bearing.d 必须小于 bearing.D（滚动体直径应小于节径）")
        if angle_f < 0 or angle_f >= 90:
            raise InputError("bearing.contact_angle_deg 必须在 [0, 90) 度内")
        normalized["bearing"] = {
            "n": n_int,
            "D": pitch,
            "d": ball,
            "contact_angle_deg": angle_f,
        }
    return normalized


def compute_operating_point(inputs: Dict[str, Any]) -> Dict[str, Any]:
    motor_type = inputs["motor_type"]
    p = inputs["pole_pairs"]
    speed = inputs.get("speed_rpm")
    f1 = inputs.get("f1_hz")
    slip = inputs.get("slip")
    warnings: List[str] = []
    not_computed: List[Dict[str, str]] = []

    if motor_type == "pmsm":
        if slip is not None and abs(slip) > 1e-9:
            raise InputError("PMSM 的 slip 应为 0（永磁同步电机同步运行）；请删除 slip 或设 0")
        if speed is None and f1 is None:
            raise InputError("PMSM 需要 speed_rpm 或 f1_hz（至少一个）", missing_inputs=["speed_rpm 或 f1_hz"])
        if speed is not None and f1 is not None:
            derived = p * speed / 60.0
            tol = max(0.05, 0.005 * derived)
            if abs(derived - f1) > tol:
                raise InputError(
                    f"PMSM 参数不一致：speed_rpm={speed} rpm、pole_pairs={p} 推出 f1={derived:.6f} Hz，"
                    f"与给定 f1_hz={f1} Hz 不符（容差 ±{tol:.4f} Hz）",
                    conflicts=[f"speed_rpm/pole_pairs -> f1={derived:.6f} Hz vs f1_hz={f1}"],
                )
        if speed is not None:
            f1 = p * speed / 60.0
        else:
            speed = 60.0 * f1 / p
        slip_derived = 0.0
        sync_speed = speed
        not_computed.append({"item": "broken_bar_frequencies", "reason": "PMSM 无笼型转子导条，不计算断条边频"})
    else:
        available = [name for name, value in (("speed_rpm", speed), ("f1_hz", f1), ("slip", slip)) if value is not None]
        if len(available) < 2:
            if len(available) == 0:
                missing = ["speed_rpm、f1_hz、slip 中至少提供两项"]
            elif available == ["speed_rpm"]:
                missing = ["f1_hz 或 slip（至少补一个以确定感应电机基频/转差）"]
            elif available == ["f1_hz"]:
                missing = ["speed_rpm 或 slip（至少补一个以确定感应电机转速/转差）"]
            else:
                missing = ["speed_rpm 或 f1_hz（至少补一个以确定感应电机转速/基频）"]
            raise InputError("感应电机运行参数不足：" + "；".join(missing), missing_inputs=missing)
        if speed is not None and f1 is not None:
            sync_speed = 60.0 * f1 / p
            derived_s = 1.0 - speed / sync_speed
            if derived_s <= -1.0 or derived_s >= 1.0:
                raise InputError(
                    f"由 speed_rpm={speed} 与 f1_hz={f1}（pole_pairs={p}）得到转差率 {derived_s:.6f}，超出 (-1, 1)；请核对参数"
                )
            if slip is not None:
                tol_s = max(0.002, 0.02 * abs(derived_s))
                if abs(derived_s - slip) > tol_s:
                    raise InputError(
                        f"感应电机参数不一致：由 speed_rpm 与 f1_hz 推出 slip={derived_s:.6f}，与给定 slip={slip} 不符（容差 ±{tol_s:.4f}）",
                        conflicts=[f"speed_rpm/f1_hz -> slip={derived_s:.6f} vs slip={slip}"],
                    )
            slip_derived = derived_s
            sync_speed = 60.0 * f1 / p
            speed = sync_speed * (1.0 - slip_derived)
        elif f1 is not None and slip is not None:
            if not (-1.0 < slip < 1.0):
                raise InputError("slip 必须在 (-1, 1) 内")
            sync_speed = 60.0 * f1 / p
            speed = sync_speed * (1.0 - slip)
            if speed <= 0:
                raise InputError("由 f1_hz 与 slip 推出的转速 <= 0，请核对参数")
            slip_derived = slip
        else:  # speed_rpm + slip
            if not (-1.0 < slip < 1.0):
                raise InputError("slip 必须在 (-1, 1) 内")
            if 1.0 - slip <= 0:
                raise InputError("1 - slip 必须 > 0")
            sync_speed = speed / (1.0 - slip)
            f1 = sync_speed * p / 60.0
            slip_derived = slip
        if abs(slip_derived) <= 1e-12:
            warnings.append("转差率约为 0：断条边频 f1·(1±2s) 与基频重合，无法用边频法区分。")
        elif slip_derived < 0:
            warnings.append("转差率为负，处于发电/回馈工况；边频位置仍按 f1·(1±2s) 计算。")
        elif slip_derived > 0.15:
            warnings.append(f"转差率 {slip_derived:.3f} 偏大，请确认是否为特殊运行工况或参数有误。")

    assert f1 is not None and speed is not None
    fr = speed / 60.0
    return {
        "motor_type": motor_type,
        "motor_type_zh": MOTOR_TYPE_ZH[motor_type],
        "pole_pairs": p,
        "f1_hz": _round(f1, 9),
        "sync_speed_rpm": _round(sync_speed, 6),
        "rotor_speed_rpm": _round(speed, 6),
        "slip": _round(slip_derived, 9),
        "rotor_mechanical_frequency_hz": _round(fr, 9),
        "slip_frequency_hz": _round(slip_derived * f1, 9),
        "warnings": warnings,
        "not_computed": not_computed,
    }


def compute_fault_frequencies(params: Dict[str, Any]) -> Dict[str, Any]:
    inputs = normalize_inputs(params)
    op = compute_operating_point(inputs)
    motor_type = op["motor_type"]
    p = op["pole_pairs"]
    f1 = op["f1_hz"]
    fr = op["rotor_mechanical_frequency_hz"]
    slip = op["slip"]

    entries: List[Dict[str, Any]] = []
    not_computed: List[Dict[str, str]] = list(op["not_computed"])
    warnings: List[str] = list(op["warnings"])

    def add(
        fid: str,
        label_zh: str,
        value_hz: float,
        formula: str,
        category: str,
        notes: str = "",
        **extra: Any,
    ) -> None:
        if value_hz <= 0 or not math.isfinite(value_hz):
            warnings.append(f"特征频率 {fid} 计算值非正（{value_hz:.6g} Hz），已跳过。")
            return
        entry: Dict[str, Any] = {
            "id": fid,
            "label_zh": label_zh,
            "value_hz": _round(value_hz, 6),
            "unit": "Hz",
            "formula": formula,
            "category": category,
            "notes": notes,
        }
        entry.update(extra)
        entries.append(entry)

    add(
        "electrical_fundamental_hz",
        "电源/定子电流基频 f1",
        f1,
        "f1 = p·n_s/60",
        "supply",
        "感应电机为定子供电基频；PMSM 为电频率 f_e = p·n_r/60",
    )
    add(
        "rotor_mechanical_frequency_hz",
        "机械转频 f_r",
        fr,
        "f_r = n_r/60（n_r 单位 rpm）",
        "rotor",
        "轴/转子机械旋转频率，振动阶次与轴承频率的基准",
    )
    add(
        "mechanical_2x_hz",
        "2×机械转频",
        2.0 * fr,
        "2·f_r",
        "rotor",
        "不对中、机械松动或电磁不平衡的常见振动参考阶次",
    )
    if motor_type == "induction":
        add(
            "slip_frequency_hz",
            "转差频率 s·f1",
            slip * f1,
            "f_slip = s·f1 = f1 - p·f_r",
            "rotor",
            "感应电机转子电流频率，等于 f1 - p·f_r",
        )
        add(
            "broken_bar_lower_sideband_hz",
            "转子断条下边频（定子电流）",
            f1 * (1.0 - 2.0 * slip),
            "f_LSB = f1·(1 - 2s)",
            "broken_bar",
            "笼型感应电机典型特征；负载工况下下边频通常更显著，需随转差移动验证",
        )
        add(
            "broken_bar_upper_sideband_hz",
            "转子断条上边频（定子电流）",
            f1 * (1.0 + 2.0 * slip),
            "f_USB = f1·(1 + 2s)",
            "broken_bar",
            "与下边频成对出现；上边频幅值通常低于下边频",
        )
    for k in (1, 2):
        low = f1 - k * fr
        high = f1 + k * fr
        if low > 0:
            add(
                f"eccentricity_sideband_k{k}_lower_hz",
                f"气隙偏心电流边频（k={k} 下边频 f1-{k}·f_r）",
                low,
                f"f1 - {k}·f_r",
                "eccentricity",
                "动态/混合偏心在定子电流中常见 f1±k·f_r；静态偏心电流特征较弱，需结合振动 2×f1",
            )
        else:
            warnings.append(f"气隙偏心 k={k} 下边频 f1-{k}·f_r <= 0，已跳过。")
        add(
            f"eccentricity_sideband_k{k}_upper_hz",
            f"气隙偏心电流边频（k={k} 上边频 f1+{k}·f_r）",
            high,
            f"f1 + {k}·f_r",
            "eccentricity",
            "动态/混合偏心在定子电流中常见 f1±k·f_r；静态偏心电流特征较弱，需结合振动 2×f1",
        )
    add(
        "unbalanced_magnetic_pull_hz",
        "2×电频率（不平衡磁拉力/静态偏心振动参考）",
        2.0 * f1,
        "2·f1",
        "eccentricity",
        "振动测点参考；静态偏心在电流频谱中的边频通常不明显",
    )

    if inputs.get("rotor_bars") is not None:
        add(
            "rotor_bar_pass_hz",
            "转子导条通过频率（机械侧）",
            inputs["rotor_bars"] * fr,
            "R·f_r（R 为转子导条数）",
            "rotor",
            "机械侧参考；电流侧槽谐波还与极对数、转差有关",
        )

    bearing = inputs.get("bearing")
    if bearing is not None:
        n = bearing["n"]
        d_pitch = bearing["D"]
        d_ball = bearing["d"]
        cos_a = math.cos(math.radians(bearing["contact_angle_deg"]))
        ratio = d_ball / d_pitch * cos_a
        bpfo = 0.5 * n * fr * (1.0 - ratio)
        bpfi = 0.5 * n * fr * (1.0 + ratio)
        bsf = (d_pitch / (2.0 * d_ball)) * fr * (1.0 - ratio * ratio)
        ftf = 0.5 * fr * (1.0 - ratio)
        add(
            "bearing_bpfo_hz",
            "轴承外圈故障频率 BPFO",
            bpfo,
            "(n/2)·f_r·(1 - (d/D)·cosα)",
            "bearing",
            "外圈静止、内圈随轴旋转；外圈缺陷冲击通常较稳定，包络谱常见 1×/2×BPFO",
            bearing_part="outer_race",
        )
        add(
            "bearing_bpfi_hz",
            "轴承内圈故障频率 BPFI",
            bpfi,
            "(n/2)·f_r·(1 + (d/D)·cosα)",
            "bearing",
            "内圈缺陷随轴旋转，包络谱常在 BPFI 两侧出现 ±f_r 调制边带",
            bearing_part="inner_race",
        )
        add(
            "bearing_bsf_hz",
            "轴承滚动体自转故障频率 BSF",
            bsf,
            "(D/(2d))·f_r·(1 - ((d/D)·cosα)^2)",
            "bearing",
            "滚动体缺陷同时冲击内、外圈，实际包络谱常以 2×BSF 更明显",
            bearing_part="ball",
        )
        add(
            "bearing_bsf_2x_hz",
            "2×滚动体故障频率（常见指示频率）",
            2.0 * bsf,
            "2·BSF",
            "bearing",
            "滚动体缺陷的常见指示频率；可能伴随保持架频率调制",
            bearing_part="ball",
        )
        add(
            "bearing_ftf_hz",
            "轴承保持架频率 FTF",
            ftf,
            "(1/2)·f_r·(1 - (d/D)·cosα)",
            "bearing",
            "保持架/保持架兜孔磨损参考；低频峰易受转速波动与噪声干扰",
            bearing_part="cage",
        )
    else:
        not_computed.append({"item": "bearing_frequencies", "reason": "未提供轴承几何参数（n、D、d、contact_angle_deg）"})

    if inputs.get("stator_slots") is not None:
        q = inputs["stator_slots"]
        add(
            "stator_slot_passing_hz",
            "定子槽通过频率（机械侧 Q_s·f_r）",
            q * fr,
            "Q_s·f_r",
            "slot",
            "按定子槽数×机械转频计算；不同文献与测点对槽频的定义可能不同，需结合结构核对",
        )
        if motor_type == "pmsm":
            order = math.lcm(q, 2 * p)
            add(
                "cogging_torque_frequency_hz",
                "齿槽转矩基频（PMSM）",
                order * fr,
                "LCM(Q_s, 2p)·f_r",
                "slot",
                f"每机械转 LCM({q}, {2 * p}) = {order} 个周期；转矩阶次为 {order}×机械转频",
                mechanical_order=order,
            )
    else:
        not_computed.append({"item": "stator_slot_frequencies", "reason": "未提供定子槽数 stator_slots"})

    if inputs.get("gear_teeth") is not None:
        g = inputs["gear_teeth"]
        add(
            "gear_mesh_hz",
            "齿轮啮合频率",
            g * fr,
            "G·f_r（G 为监测轴齿轮齿数）",
            "gear",
            "常见调制边带为 G·f_r ± f_r；若监测轴不是该齿轮轴，需换算到对应轴转频",
        )
    else:
        not_computed.append({"item": "gear_mesh_frequency", "reason": "未提供齿轮齿数 gear_teeth"})

    add(
        "torque_ripple_6x_electrical_hz",
        "6×电频率（三相电机转矩脉动常见阶次）",
        6.0 * f1,
        "6·f1",
        "torque_reference",
        "三相逆变器死区/反电势 5、7 次谐波常产生 6×电频率转矩脉动",
    )
    add(
        "torque_ripple_12x_electrical_hz",
        "12×电频率（转矩脉动常见阶次）",
        12.0 * f1,
        "12·f1",
        "torque_reference",
        "反电势 11、13 次谐波等常产生 12×电频率转矩脉动",
    )

    op_clean = {
        "motor_type": motor_type,
        "motor_type_zh": op["motor_type_zh"],
        "pole_pairs": p,
        "f1_hz": f1,
        "sync_speed_rpm": op["sync_speed_rpm"],
        "rotor_speed_rpm": op["rotor_speed_rpm"],
        "slip": slip,
        "rotor_mechanical_frequency_hz": fr,
        "slip_frequency_hz": op["slip_frequency_hz"],
    }
    by_id = {e["id"]: e for e in entries}
    return {
        "schema_version": "1.0",
        "status": "ok",
        "tool": TOOL_ID,
        "inputs": inputs,
        "operating_point": op_clean,
        "characteristic_frequencies": entries,
        "by_id": by_id,
        "warnings": warnings,
        "not_computed": not_computed,
    }


def render_markdown(result: Dict[str, Any]) -> str:
    op = result["operating_point"]
    lines: List[str] = []
    lines.append("# 电机故障特征频率计算结果")
    lines.append("")
    lines.append("> 由 `scripts/fault_frequencies.py` 计算；所有数值均为公式推导结果，请核对输入参数与工况假设。")
    lines.append("")
    lines.append("## 运行点")
    lines.append("")
    lines.append("| 项目 | 数值 |")
    lines.append("|---|---:|")
    lines.append(f"| 电机类型 | {op['motor_type_zh']} |")
    lines.append(f"| 极对数 p | {op['pole_pairs']} |")
    lines.append(f"| 基频 f1 (Hz) | {op['f1_hz']:.6g} |")
    lines.append(f"| 同步转速 n_s (rpm) | {op['sync_speed_rpm']:.6g} |")
    lines.append(f"| 转子转速 n_r (rpm) | {op['rotor_speed_rpm']:.6g} |")
    lines.append(f"| 转差率 s | {op['slip']:.6g} |")
    lines.append(f"| 机械转频 f_r (Hz) | {op['rotor_mechanical_frequency_hz']:.6g} |")
    lines.append(f"| 转差频率 s·f1 (Hz) | {op['slip_frequency_hz']:.6g} |")
    lines.append("")
    lines.append("## 特征频率")
    lines.append("")
    lines.append("| ID | 名称 | 数值 (Hz) | 公式 | 说明 |")
    lines.append("|---|---|---:|---|---|")
    for e in result["characteristic_frequencies"]:
        notes = str(e.get("notes", "")).replace("|", "/")
        lines.append(
            f"| `{e['id']}` | {e['label_zh']} | {e['value_hz']:.6f} | `{e['formula']}` | {notes} |"
        )
    if result.get("warnings"):
        lines.append("")
        lines.append("## 提醒")
        lines.append("")
        for w in result["warnings"]:
            lines.append(f"- {w}")
    if result.get("not_computed"):
        lines.append("")
        lines.append("## 未计算项")
        lines.append("")
        for item in result["not_computed"]:
            lines.append(f"- {item['item']}：{item['reason']}")
    lines.append("")
    lines.append("## 使用边界")
    lines.append("")
    lines.append("- 特征频率只说明“应去哪里找峰”，不等于故障已确诊；需结合频谱/包络谱峰值、工况、传感器与结构信息综合判断。")
    lines.append("- 实际转差、转速波动、轴承滑移与结构共振会使实测峰偏离理论值，应使用实测转速并设置合理容差。")
    lines.append("")
    return "\n".join(lines)


def load_motor_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise InputError(f"无法读取电机 JSON：{path}（{exc}）") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"电机 JSON 解析失败：{path}（{exc}）") from exc
    if isinstance(data, dict) and isinstance(data.get("inputs"), dict) and "characteristic_frequencies" in data:
        return copy.deepcopy(data["inputs"])
    if not isinstance(data, dict):
        raise InputError("电机 JSON 顶层必须是对象")
    return copy.deepcopy(data)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="计算感应电机/PMSM 的故障特征频率并输出 JSON/Markdown（公式与单位可溯源）。",
    )
    p.add_argument("--motor-json", help="电机参数 JSON 文件（字段见 README）")
    p.add_argument("--motor-type", help="induction/感应电机 或 pmsm/永磁同步")
    p.add_argument("--pole-pairs", type=int, help="极对数 p")
    p.add_argument("--poles", type=int, help="极数（可选，偶数；未给 pole-pairs 时换算）")
    p.add_argument("--speed-rpm", type=float, help="转子机械转速 (rpm)")
    p.add_argument("--f1-hz", type=float, help="基频/电源频率 (Hz)")
    p.add_argument("--slip", type=float, help="转差率 s（感应电机；PMSM 必须为 0/省略）")
    p.add_argument("--rotor-bars", type=int, help="转子导条数 R")
    p.add_argument("--stator-slots", type=int, help="定子槽数 Q_s")
    p.add_argument("--gear-teeth", type=int, help="监测轴齿轮齿数 G")
    p.add_argument("--bearing-n", type=int, help="轴承滚动体数 n")
    p.add_argument("--bearing-D", dest="bearing_D", type=float, help="轴承节径 D（与 d 同单位）")
    p.add_argument("--bearing-d", dest="bearing_d", type=float, help="滚动体直径 d（与 D 同单位）")
    p.add_argument("--contact-angle-deg", type=float, help="轴承接触角 α（度）")
    p.add_argument("--out-json", help="输出 JSON 路径（不指定且无 --out-md 时打印到 stdout）")
    p.add_argument("--out-md", help="输出 Markdown 路径")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        params: Dict[str, Any] = load_motor_json(args.motor_json) if args.motor_json else {}
        if args.motor_type is not None:
            params["motor_type"] = args.motor_type
        if args.pole_pairs is not None:
            params["pole_pairs"] = args.pole_pairs
        elif args.poles is not None:
            params["poles"] = args.poles
        if args.speed_rpm is not None:
            params["speed_rpm"] = args.speed_rpm
        if args.f1_hz is not None:
            params["f1_hz"] = args.f1_hz
        if args.slip is not None:
            params["slip"] = args.slip
        if args.rotor_bars is not None:
            params["rotor_bars"] = args.rotor_bars
        if args.stator_slots is not None:
            params["stator_slots"] = args.stator_slots
        if args.gear_teeth is not None:
            params["gear_teeth"] = args.gear_teeth
        if any(v is not None for v in (args.bearing_n, args.bearing_D, args.bearing_d, args.contact_angle_deg)):
            bearing = copy.deepcopy(params.get("bearing") or {})
            if args.bearing_n is not None:
                bearing["n"] = args.bearing_n
            if args.bearing_D is not None:
                bearing["D"] = args.bearing_D
            if args.bearing_d is not None:
                bearing["d"] = args.bearing_d
            if args.contact_angle_deg is not None:
                bearing["contact_angle_deg"] = args.contact_angle_deg
            params["bearing"] = bearing
        result = compute_fault_frequencies(params)
    except InputError as exc:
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
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(result))
    if not args.out_json and not args.out_md:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({
            "status": "ok",
            "out_json": args.out_json,
            "out_md": args.out_md,
            "n_frequencies": len(result["characteristic_frequencies"]),
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
