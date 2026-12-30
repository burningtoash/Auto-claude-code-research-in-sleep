#!/usr/bin/env python3
"""Deterministic CFD time-series metrics and grid-convergence diagnostics.

Shared by W1.5 Verification Gates (G2/G3/G4) and downstream analysis/plotting:
- Non-uniform time-step trapezoidal integration for mean and de-meaned RMS
- Upward zero-crossing shedding cycle extraction with linear interpolation
- Uniformly resampled Hann-windowed FFT Strouhal cross-check
- Multi-subwindow stationarity check
- Generalized Richardson / GCI diagnostics with honest non-monotonicity guards
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


def _trapz(y: np.ndarray, x: np.ndarray) -> float:
    fn = getattr(np, "trapezoid", None) or getattr(np, "trapz")
    return float(fn(y, x))


def load_forces_csv(csv_path: Path) -> dict[str, np.ndarray]:
    cols: dict[str, list[float]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError(f"Empty forces CSV: {csv_path}")
        for name in reader.fieldnames:
            cols[name] = []
        for row in reader:
            for name in reader.fieldnames:
                cols[name].append(float(row[name]))
    return {k: np.asarray(v, dtype=np.float64) for k, v in cols.items()}


def time_weighted_mean(t: np.ndarray, y: np.ndarray) -> float:
    span = float(t[-1] - t[0])
    if len(t) < 2 or span <= 0.0:
        raise ValueError("Time span must be positive with at least 2 points.")
    return _trapz(y, t) / span


def time_weighted_rms_fluct(t: np.ndarray, y: np.ndarray) -> float:
    mean = time_weighted_mean(t, y)
    span = float(t[-1] - t[0])
    return math.sqrt(max(0.0, _trapz((y - mean) ** 2, t) / span))


def slice_interpolated(t: np.ndarray, y: np.ndarray, t_lo: float, t_hi: float) -> tuple[np.ndarray, np.ndarray]:
    if t_hi <= t_lo:
        raise ValueError("t_hi must exceed t_lo")
    mask = (t > t_lo) & (t < t_hi)
    y_lo = float(np.interp(t_lo, t, y))
    y_hi = float(np.interp(t_hi, t, y))
    ts = np.concatenate(([t_lo], t[mask], [t_hi]))
    ys = np.concatenate(([y_lo], y[mask], [y_hi]))
    return ts, ys


def find_upward_zero_crossings(t: np.ndarray, y: np.ndarray, t_start: float = 0.0) -> np.ndarray:
    """Return linearly interpolated upward crossings of (y - mean(y)) after t_start."""
    mask = t >= t_start
    t_sub = t[mask]
    y_sub = y[mask]
    if len(t_sub) < 3:
        return np.asarray([], dtype=np.float64)
    y_centered = y_sub - time_weighted_mean(t_sub, y_sub)
    crossings: list[float] = []
    for idx in range(len(t_sub) - 1):
        y0, y1 = float(y_centered[idx]), float(y_centered[idx + 1])
        if y0 < 0.0 <= y1 and (y1 - y0) > 0.0:
            frac = -y0 / (y1 - y0)
            crossings.append(float(t_sub[idx] + frac * (t_sub[idx + 1] - t_sub[idx])))
    return np.asarray(crossings, dtype=np.float64)


def strouhal_resampled_fft(t: np.ndarray, y: np.ndarray, oversample: int = 4) -> dict[str, float | None]:
    span = float(t[-1] - t[0])
    if len(t) < 16 or span <= 0.0:
        return {"st_fft": None, "df": None, "n_uniform": 0}
    dt_med = float(np.median(np.diff(t)))
    if dt_med <= 0.0:
        return {"st_fft": None, "df": None, "n_uniform": 0}
    n_samples = max(256, int(round(span / dt_med)))
    t_uni = np.linspace(float(t[0]), float(t[-1]), n_samples, endpoint=False)
    dt_uni = float(t_uni[1] - t_uni[0])
    y_uni = np.interp(t_uni, t, y)
    y_uni = y_uni - float(np.mean(y_uni))
    window = np.hanning(n_samples)
    n_fft = int(2 ** math.ceil(math.log2(n_samples * max(1, oversample))))
    spec = np.abs(np.fft.rfft(y_uni * window, n=n_fft))
    freqs = np.fft.rfftfreq(n_fft, d=dt_uni)
    if len(spec) < 3:
        return {"st_fft": None, "df": None, "n_uniform": n_samples}
    spec[0] = 0.0
    peak_idx = int(np.argmax(spec))
    # Parabolic peak refinement on log magnitude for sub-bin accuracy
    st_peak = float(freqs[peak_idx])
    if 0 < peak_idx < len(spec) - 1 and spec[peak_idx - 1] > 0 and spec[peak_idx] > 0 and spec[peak_idx + 1] > 0:
        a = math.log(float(spec[peak_idx - 1]))
        b = math.log(float(spec[peak_idx]))
        c = math.log(float(spec[peak_idx + 1]))
        denom = a - 2.0 * b + c
        if denom < 0.0:
            delta = 0.5 * (a - c) / denom
            df_fft = float(freqs[1] - freqs[0])
            st_peak = float(freqs[peak_idx] + delta * df_fft)
    return {
        "st_fft": st_peak,
        "df_raw": 1.0 / span,
        "n_uniform": n_samples,
    }


def compute_window_metrics(t: np.ndarray, cd: np.ndarray, cl: np.ndarray, t_lo: float, t_hi: float, n_cycles: int) -> dict[str, float]:
    ts_d, ds = slice_interpolated(t, cd, t_lo, t_hi)
    ts_l, ls = slice_interpolated(t, cl, t_lo, t_hi)
    return {
        "cd_mean": time_weighted_mean(ts_d, ds),
        "cl_mean": time_weighted_mean(ts_l, ls),
        "cl_rms": time_weighted_rms_fluct(ts_l, ls),
        "st_zc": n_cycles / (t_hi - t_lo),
        "t_lo": float(t_lo),
        "t_hi": float(t_hi),
        "n_cycles": int(n_cycles),
    }


def analyze_force_history(
    t: np.ndarray,
    cd: np.ndarray,
    cl: np.ndarray,
    transient_fraction: float = 0.4,
    transient_t_min: float | None = None,
    min_cycles: int = 20,
) -> dict[str, Any]:
    """Compute time-weighted flow metrics and stationarity diagnostics."""
    if len(t) < 4 or not (np.all(np.isfinite(t)) and np.all(np.isfinite(cd)) and np.all(np.isfinite(cl))):
        return {"valid_series": False, "reason": "NON_FINITE_OR_TOO_SHORT"}
    if np.any(np.diff(t) <= 0.0):
        return {"valid_series": False, "reason": "NON_MONOTONIC_TIME"}

    t0, t1 = float(t[0]), float(t[-1])
    t_cut = transient_t_min if transient_t_min is not None else (t0 + transient_fraction * (t1 - t0))
    t_cut = min(max(t_cut, t0), t1)

    crossings = find_upward_zero_crossings(t, cl, t_start=t_cut)
    n_cycles_avail = max(0, len(crossings) - 1)

    if n_cycles_avail >= 2:
        use_cycles = min(n_cycles_avail, max(min_cycles, n_cycles_avail))
        # Prefer whole shedding cycles from the end of the signal.
        c_end = crossings[-1]
        c_start = crossings[-(use_cycles + 1)]
        summary = compute_window_metrics(t, cd, cl, float(c_start), float(c_end), use_cycles)
        ts_l, ls = slice_interpolated(t, cl, float(c_start), float(c_end))
        fft_info = strouhal_resampled_fft(ts_l, ls)
        st_fft = fft_info["st_fft"]
        st_gap = (
            abs(st_fft - summary["st_zc"]) / summary["st_zc"]
            if (st_fft is not None and summary["st_zc"] > 0.0)
            else None
        )

        # Subwindow stationarity check: compare first half vs second half of cycles
        half = use_cycles // 2
        if half >= 1:
            mid = crossings[-(half + 1)]
            w1 = compute_window_metrics(t, cd, cl, float(crossings[-(2 * half + 1)]), float(mid), half)
            w2 = compute_window_metrics(t, cd, cl, float(mid), float(c_end), half)
            drifts = {
                "cd_mean": abs(w2["cd_mean"] - w1["cd_mean"]) / max(abs(w2["cd_mean"]), 1e-12),
                "cl_rms": abs(w2["cl_rms"] - w1["cl_rms"]) / max(abs(w2["cl_rms"]), 1e-12),
                "st_zc": abs(w2["st_zc"] - w1["st_zc"]) / max(abs(w2["st_zc"]), 1e-12),
            }
            max_drift = max(drifts.values())
        else:
            drifts = {"cd_mean": None, "cl_rms": None, "st_zc": None}
            max_drift = None

        return {
            "valid_series": True,
            "t_total_start": t0,
            "t_total_end": t1,
            "t_transient_cut": t_cut,
            "cycles_available": n_cycles_avail,
            "cycles_used": use_cycles,
            "cd_mean": summary["cd_mean"],
            "cl_mean": summary["cl_mean"],
            "cl_rms": summary["cl_rms"],
            "st_zc": summary["st_zc"],
            "st_fft": st_fft,
            "st_method_relative_gap": st_gap,
            "fft_df_raw": fft_info.get("df_raw"),
            "subwindow_drifts": drifts,
            "max_subwindow_drift": max_drift,
            "window": {"t_lo": summary["t_lo"], "t_hi": summary["t_hi"]},
        }

    # Fallback when fewer than 2 shedding cycles exist (e.g., short smoke run or steady wake)
    ts_d, ds = slice_interpolated(t, cd, t_cut, t1) if t1 > t_cut else (t, cd)
    ts_l, ls = slice_interpolated(t, cl, t_cut, t1) if t1 > t_cut else (t, cl)
    fft_info = strouhal_resampled_fft(ts_l, ls)
    return {
        "valid_series": True,
        "t_total_start": t0,
        "t_total_end": t1,
        "t_transient_cut": t_cut,
        "cycles_available": n_cycles_avail,
        "cycles_used": 0,
        "cd_mean": time_weighted_mean(ts_d, ds),
        "cl_mean": time_weighted_mean(ts_l, ls),
        "cl_rms": time_weighted_rms_fluct(ts_l, ls),
        "st_zc": None,
        "st_fft": fft_info["st_fft"],
        "st_method_relative_gap": None,
        "fft_df_raw": fft_info.get("df_raw"),
        "subwindow_drifts": {"cd_mean": None, "cl_rms": None, "st_zc": None},
        "max_subwindow_drift": None,
        "window": {"t_lo": float(ts_d[0]), "t_hi": float(ts_d[-1])},
    }


def evaluate_gci(
    h_coarse: float,
    h_medium: float,
    h_fine: float,
    phi_coarse: float,
    phi_medium: float,
    phi_fine: float,
    stat_uncertainty: float = 0.0,
) -> dict[str, Any]:
    """Generalized three-grid convergence diagnostics with strict monotonicity guards.

    Grid spacing must satisfy h_coarse > h_medium > h_fine > 0.
    """
    if not (h_coarse > h_medium > h_fine > 0.0):
        raise ValueError("Grid spacings must satisfy h_coarse > h_medium > h_fine > 0")

    r21 = h_medium / h_fine
    r32 = h_coarse / h_medium
    eps21 = phi_fine - phi_medium
    eps32 = phi_medium - phi_coarse
    rel_delta_fine = abs(eps21) / max(abs(phi_fine), 1e-12)

    if stat_uncertainty > 0.0 and abs(eps21) < 2.0 * stat_uncertainty:
        return {
            "status": "STATISTICAL_UNCERTAINTY_DOMINANT",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": None,
            "extrapolated_value": None,
        }

    if abs(eps32) < 1e-15 and abs(eps21) < 1e-15:
        return {
            "status": "EXACT_OR_ZERO_CHANGE",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": 0.0,
            "extrapolated_value": phi_fine,
        }
    if abs(eps32) < 1e-15:
        return {
            "status": "INDETERMINATE_ORDER_FINE_CHANGED",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": None,
            "extrapolated_value": None,
        }
    if abs(eps21) < 1e-15:
        return {
            "status": "CONVERGED_MEDIUM_FINE_IDENTICAL",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": 0.0,
            "extrapolated_value": phi_fine,
        }

    ratio = eps32 / eps21
    if ratio < 0.0:
        return {
            "status": "OSCILLATORY_CONVERGENCE",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": None,
            "extrapolated_value": None,
        }
    if abs(eps21) >= abs(eps32):
        return {
            "status": "DIVERGENT_OR_NON_MONOTONIC",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": None,
            "gci_fine": None,
            "extrapolated_value": None,
        }

    # Fixed-point solve for generalized order p (Celik et al., 2008, ASME JFE)
    s = 1.0
    p = abs(math.log(abs(ratio))) / math.log(r21)
    for _ in range(50):
        q = math.log((r21**p - s) / (r32**p - s))
        p_next = abs(math.log(abs(ratio)) + q) / math.log(r21)
        if abs(p_next - p) < 1e-9:
            p = p_next
            break
        p = p_next

    if not (0.2 <= p <= 6.0):
        return {
            "status": "ABNORMAL_APPARENT_ORDER",
            "relative_delta_medium_fine": rel_delta_fine,
            "apparent_order": p,
            "gci_fine": None,
            "extrapolated_value": None,
        }

    gci_fine = 1.25 * rel_delta_fine / (r21**p - 1.0)
    phi_ext = (r21**p * phi_fine - phi_medium) / (r21**p - 1.0)
    return {
        "status": "MONOTONIC_CONVERGENCE",
        "relative_delta_medium_fine": rel_delta_fine,
        "apparent_order": p,
        "gci_fine": gci_fine,
        "extrapolated_value": phi_ext,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze forces.csv and write metrics.json.")
    ap.add_argument("forces_csv", type=Path, help="Input forces.csv path")
    ap.add_argument("--out", type=Path, default=None, help="Output metrics.json path")
    ap.add_argument("--transient-fraction", type=float, default=0.4)
    ap.add_argument("--transient-t-min", type=float, default=None)
    ap.add_argument("--min-cycles", type=int, default=20)
    args = ap.parse_args()

    data = load_forces_csv(args.forces_csv)
    result = analyze_force_history(
        data["tstar"],
        data["Cd"],
        data["Cl"],
        transient_fraction=args.transient_fraction,
        transient_t_min=args.transient_t_min,
        min_cycles=args.min_cycles,
    )
    out_path = args.out or args.forces_csv.with_name("metrics.json")
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_path)
    print(f"METRICS_SAVED {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
