"""Small DSP core for motor-test-diagnostics. Standard library only; NumPy is optional."""
from __future__ import annotations

import math
import statistics
from typing import Dict, List, Optional, Sequence, Tuple

try:  # optional accelerator
    import numpy as _np
except Exception:  # pragma: no cover
    _np = None


def next_power_of_two(n: int) -> int:
    if n <= 0:
        raise ValueError("next_power_of_two requires n > 0")
    if n == 1:
        return 1
    return 1 << (n - 1).bit_length()


def _fft_radix2(values: Sequence[complex], inverse: bool = False) -> List[complex]:
    n = len(values)
    if n == 0 or (n & (n - 1)) != 0:
        raise ValueError("radix-2 FFT requires a power-of-two length")
    a = [complex(v) for v in values]
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    length = 2
    sign = 1.0 if inverse else -1.0
    while length <= n:
        angle = sign * 2.0 * math.pi / length
        wlen = complex(math.cos(angle), math.sin(angle))
        half = length // 2
        for start in range(0, n, length):
            w = 1.0 + 0.0j
            for k in range(half):
                u = a[start + k]
                v = a[start + k + half] * w
                a[start + k] = u + v
                a[start + k + half] = u - v
                w *= wlen
        length <<= 1
    if inverse:
        return [x / n for x in a]
    return a


def _fft_bluestein(values: Sequence[complex], inverse: bool = False) -> List[complex]:
    n = len(values)
    if n == 0:
        raise ValueError("FFT requires at least one sample")
    if n & (n - 1) == 0:
        return _fft_radix2(values, inverse=inverse)
    if inverse:
        conj = [complex(v).conjugate() for v in values]
        out = _fft_bluestein(conj, inverse=False)
        return [v.conjugate() / n for v in out]
    seg_len = next_power_of_two(2 * n - 1)
    chirp = [complex(math.cos(-math.pi * ((k * k) % (2 * n)) / n),
                     math.sin(-math.pi * ((k * k) % (2 * n)) / n)) for k in range(n)]
    a = [0j] * seg_len
    b = [0j] * seg_len
    for k in range(n):
        a[k] = complex(values[k]) * chirp[k]
    b[0] = chirp[0].conjugate()
    for j in range(1, n):
        bj = chirp[j].conjugate()
        b[j] = bj
        b[seg_len - j] = bj
    fa = _fft_radix2(a)
    fb = _fft_radix2(b)
    fc = [fa[i] * fb[i] for i in range(seg_len)]
    conv = _fft_radix2(fc, inverse=True)
    return [chirp[k] * conv[k] for k in range(n)]


def fft_complex(values: Sequence[complex], inverse: bool = False, backend: str = "auto") -> List[complex]:
    if backend not in ("auto", "numpy", "stdlib"):
        raise ValueError("backend must be auto, numpy, or stdlib")
    if len(values) == 0:
        raise ValueError("FFT requires at least one sample")
    use_numpy = backend == "numpy" or (backend == "auto" and _np is not None)
    if backend == "numpy" and _np is None:
        raise RuntimeError("NumPy backend requested but numpy is not installed")
    if use_numpy:
        arr = _np.asarray([complex(v) for v in values], dtype=complex)
        out = _np.fft.ifft(arr) if inverse else _np.fft.fft(arr)
        return [complex(v) for v in out.tolist()]
    return _fft_bluestein(values, inverse=inverse)


def _resolve_backend(backend: str) -> str:
    if backend not in ("auto", "numpy", "stdlib"):
        raise ValueError("backend must be auto, numpy, or stdlib")
    if backend == "numpy" and _np is None:
        raise RuntimeError("NumPy backend requested but numpy is not installed")
    if backend == "auto":
        return "numpy" if _np is not None else "stdlib"
    return backend


def hann_window(n: int) -> List[float]:
    if n <= 0:
        raise ValueError("window length must be positive")
    if n == 1:
        return [1.0]
    return [0.5 - 0.5 * math.cos(2.0 * math.pi * i / n) for i in range(n)]


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def std_pop(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    m = mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def rms(values: Sequence[float]) -> float:
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else 0.0


def remove_linear_trend(values: Sequence[float]) -> List[float]:
    n = len(values)
    if n < 2:
        raise ValueError("detrend requires at least 2 samples")
    m = mean(values)
    i_mean = (n - 1) / 2.0
    sxx = sum((i - i_mean) ** 2 for i in range(n))
    sxy = sum((i - i_mean) * (values[i] - m) for i in range(n))
    slope = sxy / sxx if sxx > 0 else 0.0
    intercept = m - slope * i_mean
    return [values[i] - (intercept + slope * i) for i in range(n)]


def amplitude_spectrum(x_detrended: Sequence[float], fs: float, backend: str = "auto") -> Dict[str, object]:
    n = len(x_detrended)
    if n < 4:
        raise ValueError("amplitude_spectrum requires at least 4 samples")
    if fs <= 0:
        raise ValueError("fs must be > 0")
    resolved = _resolve_backend(backend)
    w = hann_window(n)
    sum_w = sum(w)
    buf = [complex(x_detrended[i] * w[i], 0.0) for i in range(n)]
    spectrum = fft_complex(buf, inverse=False, backend=resolved)
    half = n // 2
    freqs = [k * fs / n for k in range(half + 1)]
    amps: List[float] = []
    for k in range(half + 1):
        mag = abs(spectrum[k]) / sum_w
        if k == 0 or (n % 2 == 0 and k == half):
            amps.append(mag)
        else:
            amps.append(2.0 * mag)
    return {
        "freqs": freqs,
        "amplitudes": amps,
        "fft_length": n,
        "bin_spacing_hz": fs / n,
        "rayleigh_hz": fs / n,
        "window": "hann_periodic",
        "window_sum": sum_w,
        "backend": resolved,
    }


def median(values: Sequence[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def noise_floor_from_spectrum(freqs: Sequence[float], amps: Sequence[float], exclude_below_hz: float = 0.0) -> float:
    vals = [a for f, a in zip(freqs, amps) if f > exclude_below_hz]
    if not vals:
        vals = list(amps)
    floor = median(vals)
    return floor if floor > 0 else 1e-15


def _parabolic_frequency(freqs: Sequence[float], amps: Sequence[float], idx: int) -> float:
    if idx <= 0 or idx >= len(amps) - 1:
        return freqs[idx]
    y0, y1, y2 = amps[idx - 1], amps[idx], amps[idx + 1]
    denom = y0 - 2.0 * y1 + y2
    if denom == 0:
        return freqs[idx]
    delta = 0.5 * (y0 - y2) / denom
    delta = max(-0.5, min(0.5, delta))
    df = freqs[1] - freqs[0] if len(freqs) > 1 else 0.0
    return freqs[idx] + delta * df


def pick_peaks(
    freqs: Sequence[float],
    amps: Sequence[float],
    floor: float,
    limit: int = 10,
    min_freq_hz: float = 0.0,
    max_freq_hz: Optional[float] = None,
    min_separation_hz: float = 0.0,
) -> List[Dict[str, object]]:
    if len(freqs) != len(amps):
        raise ValueError("freqs and amps must have the same length")
    if limit <= 0:
        return []
    candidates: List[Dict[str, object]] = []
    last = len(amps) - 1
    for i in range(1, last):
        if max_freq_hz is not None and freqs[i] > max_freq_hz:
            break
        if freqs[i] < min_freq_hz:
            continue
        if amps[i] > amps[i - 1] and amps[i] >= amps[i + 1]:
            f = _parabolic_frequency(freqs, amps, i)
            candidates.append({
                "frequency_hz": f,
                "amplitude": amps[i],
                "bin_index": i,
                "snr": amps[i] / floor if floor > 0 else 0.0,
            })
    candidates.sort(key=lambda p: (-float(p["amplitude"]), float(p["frequency_hz"])))
    selected: List[Dict[str, object]] = []
    for cand in candidates:
        if min_separation_hz > 0 and any(abs(float(cand["frequency_hz"]) - float(s["frequency_hz"])) < min_separation_hz for s in selected):
            continue
        selected.append(cand)
        if len(selected) >= limit:
            break
    for rank, peak in enumerate(selected, start=1):
        peak["rank"] = rank
    return selected


def find_peak_within(
    freqs: Sequence[float],
    amps: Sequence[float],
    target_hz: float,
    tol_hz: float,
    floor: float,
) -> Optional[Dict[str, object]]:
    if target_hz <= 0 or not freqs:
        return None
    best_idx = None
    best_amp = -1.0
    for i, f in enumerate(freqs):
        if abs(f - target_hz) <= tol_hz and amps[i] > best_amp:
            best_amp = amps[i]
            best_idx = i
    if best_idx is None:
        return None
    f_peak = _parabolic_frequency(freqs, amps, best_idx)
    return {
        "frequency_hz": f_peak,
        "amplitude": amps[best_idx],
        "bin_index": best_idx,
        "snr": amps[best_idx] / floor if floor > 0 else 0.0,
    }


def tone_amplitude(x_detrended: Sequence[float], fs: float, freq_hz: float, window: Optional[Sequence[float]] = None) -> float:
    n = len(x_detrended)
    if n == 0 or fs <= 0:
        raise ValueError("tone_amplitude requires samples and fs > 0")
    if freq_hz < 0 or freq_hz > fs / 2.0:
        raise ValueError("freq_hz must lie in [0, fs/2]")
    w = window if window is not None else hann_window(n)
    sum_w = sum(w)
    omega = 2.0 * math.pi * freq_hz / fs
    step = complex(math.cos(omega), -math.sin(omega))
    z = 1.0 + 0.0j
    acc = 0.0 + 0.0j
    for i in range(n):
        acc += (x_detrended[i] * w[i]) * z
        z *= step
    mag = abs(acc) / sum_w
    if freq_hz <= 1e-12 or abs(freq_hz - fs / 2.0) <= 1e-12:
        return mag
    return 2.0 * mag


def hilbert_envelope(
    x: Sequence[float],
    fs: float,
    band_hz: Optional[Tuple[float, float]] = None,
    backend: str = "auto",
) -> List[float]:
    n = len(x)
    if n < 4:
        raise ValueError("hilbert_envelope requires at least 4 samples")
    if fs <= 0:
        raise ValueError("fs must be > 0")
    if band_hz is not None:
        low, high = band_hz
        if low < 0 or high <= low or high > fs / 2.0:
            raise ValueError("band_hz must satisfy 0 <= low < high <= fs/2")
    resolved = _resolve_backend(backend)
    buf = [complex(v, 0.0) for v in x]
    spectrum = fft_complex(buf, inverse=False, backend=resolved)
    analytic = [0j] * n
    half = n // 2
    for k in range(n):
        if k == 0:
            f_signed = 0.0
            z = spectrum[k]
        elif k <= half:
            f_signed = k * fs / n
            is_nyquist = (n % 2 == 0 and k == half)
            z = spectrum[k] if is_nyquist else 2.0 * spectrum[k]
        else:
            f_signed = -(n - k) * fs / n
            z = 0j
        if band_hz is not None and not (low <= abs(f_signed) <= high):
            z = 0j
        analytic[k] = z
    analytic_t = fft_complex(analytic, inverse=True, backend=resolved)
    return [abs(analytic_t[i]) for i in range(n)]
