#!/usr/bin/env python3
"""Generate deterministic synthetic motor-test fixtures in tests/fixtures/."""
from __future__ import annotations

import json
import math
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")


def _write_csv(name: str, header: str, times, values) -> None:
    path = os.path.join(FIXTURES, name)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(header + "\n")
        for t, v in zip(times, values):
            fh.write(f"{t:.8f},{v:.8f}\n")


def _write_json(name: str, obj) -> None:
    with open(os.path.join(FIXTURES, name), "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def make_current() -> None:
    fs = 4000.0
    duration = 2.0
    n = int(fs * duration)
    t = [i / fs for i in range(n)]
    rng = random.Random(20261218)
    f1, s = 50.0, 0.04
    lsb, usb = f1 * (1 - 2 * s), f1 * (1 + 2 * s)
    values = []
    for ti in t:
        v = (
            0.05
            + 10.0 * math.sin(2 * math.pi * f1 * ti + 0.2)
            + 1.5 * math.sin(2 * math.pi * lsb * ti - 0.5)
            + 0.8 * math.sin(2 * math.pi * usb * ti + 0.7)
            + 0.25 * math.sin(2 * math.pi * 150.0 * ti + 0.1)
            + rng.gauss(0.0, 0.02)
        )
        values.append(v)
    _write_csv("current_broken_bar.csv", "time,signal", t, values)
    _write_json("current_broken_bar_motor.json", {
        "motor_type": "induction",
        "pole_pairs": 2,
        "speed_rpm": 1440.0,
        "f1_hz": 50.0,
        "rotor_bars": 28,
        "stator_slots": 36,
        "bearing": {"n": 9, "D": 39.04, "d": 7.94, "contact_angle_deg": 0.0},
    })


def make_vibration() -> None:
    fs = 8000.0
    duration = 2.0
    n = int(fs * duration)
    t = [0.0] * n
    rng = random.Random(20261219)
    sig = [0.0] * n
    fr = 24.0  # 1440 rpm
    n_balls, pitch_d, ball_d, contact_deg = 9, 39.04, 7.94, 0.0
    ratio = ball_d / pitch_d * math.cos(math.radians(contact_deg))
    bpfo = 0.5 * n_balls * fr * (1.0 - ratio)
    fn = 2000.0
    beta = 900.0
    t0 = 0.01
    k = 0
    while t0 + k / bpfo < duration:
        start = t0 + k / bpfo
        i0 = int(math.ceil(start * fs))
        length = int(0.008 * fs)
        for i in range(i0, min(n, i0 + length)):
            dt = i / fs - start
            sig[i] += math.exp(-beta * dt) * math.sin(2 * math.pi * fn * dt)
        k += 1
    values = [sig[i] + rng.gauss(0.0, 0.02) for i in range(n)]
    t = [i / fs for i in range(n)]
    _write_csv("vibration_bpfo.csv", "time,accel", t, values)
    _write_json("vibration_bpfo_motor.json", {
        "motor_type": "induction",
        "pole_pairs": 2,
        "speed_rpm": 1440.0,
        "f1_hz": 50.0,
        "bearing": {"n": n_balls, "D": pitch_d, "d": ball_d, "contact_angle_deg": contact_deg},
    })


def make_torque() -> None:
    fs = 4000.0
    duration = 2.0
    n = int(fs * duration)
    t = [i / fs for i in range(n)]
    rng = random.Random(20261220)
    values = []
    for ti in t:
        v = (
            10.0
            + 1.0 * math.sin(2 * math.pi * 300.0 * ti + 0.3)   # 6 x f1 (f1=50 Hz)
            + 0.3 * math.sin(2 * math.pi * 600.0 * ti - 0.4)   # 12 x f1
            + 0.2 * math.sin(2 * math.pi * 25.0 * ti + 0.2)    # 1 x fr (1500 rpm)
            + rng.gauss(0.0, 0.01)
        )
        values.append(v)
    _write_csv("torque_6x.csv", "time,torque", t, values)
    _write_json("torque_6x_motor.json", {
        "motor_type": "pmsm",
        "pole_pairs": 2,
        "speed_rpm": 1500.0,
        "stator_slots": 48,
    })


def make_three_phase() -> None:
    """Three-phase current with known sequence content: I1=5.0 A, I2=0.75 A (15%), I0=0.30 A (6%)."""
    fs = 2000.0
    duration = 1.0
    n = int(fs * duration)
    f1 = 50.0
    w = 2.0 * math.pi * f1
    p_amp, n_amp, z_amp = 5.0, 0.75, 0.30
    phases_deg = (0.0, -120.0, 120.0)
    path = os.path.join(FIXTURES, "three_phase_unbalanced.csv")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("time,ia,ib,ic\n")
        for i in range(n):
            t = i / fs
            vals = []
            for k, ph in enumerate(phases_deg):
                pos = p_amp * math.cos(w * t + math.radians(ph))
                neg = n_amp * math.cos(w * t - math.radians(ph))  # 反向序
                zero = z_amp * math.cos(w * t + 0.4)
                vals.append(pos + neg + zero)
            fh.write(f"{t:.8f},{vals[0]:.8f},{vals[1]:.8f},{vals[2]:.8f}\n")


def make_missing() -> None:
    _write_json("missing_params_induction.json", {
        "motor_type": "induction",
        "pole_pairs": 2,
        "speed_rpm": 1440.0,
    })


def main() -> None:
    os.makedirs(FIXTURES, exist_ok=True)
    make_current()
    make_vibration()
    make_torque()
    make_three_phase()
    make_missing()
    for name in sorted(os.listdir(FIXTURES)):
        path = os.path.join(FIXTURES, name)
        print(f"{name}: {os.path.getsize(path)} bytes")


if __name__ == "__main__":
    main()
