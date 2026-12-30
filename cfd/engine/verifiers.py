#!/usr/bin/env python3
"""Deterministic G0-G5 Verification Gate engine for ARIS-CFD (ADR-0002).

Scientific admissibility (`PASS` | `FAIL` | `INCOMPLETE`) is strictly decoupled
from runtime performance budgets (`WITHIN_BUDGET` | `OVER_BUDGET`).

- G0: Physical definition & input contract (diameter D, Re, scale-aware force identity, 2D ceiling)
- G1: Numerical health & data completeness (COMPLETED vs TIMEOUT->INCOMPLETE, CSV completeness vs run.json, Poisson & flux bounds)
- G2: Statistical adequacy (sufficient shedding cycles, subwindow stability, St cross-check)
- G3: Numerical solution independence (distinct comparable mesh levels + dt/domain/tolerance checks + no mixed backend/precision)
- G4: Read-only Benchmark comparison (strictly requires matching geometry, dimension, Re & blockage)
- G5: Numerical Protocol freeze (tamper-evident protocol_sha256 + evidence_sha256 + exact boolean Human Gate 2)
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cfd.engine.metrics import analyze_force_history, evaluate_gci, load_forces_csv


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass
class GateOutcome:
    gate: str
    status: str  # PASS | FAIL | INCOMPLETE
    checks: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "status": self.status,
            "checks": self.checks,
            "diagnostics": self.diagnostics,
        }


def load_benchmark(benchmark_dir: Path) -> tuple[dict[str, Any], str]:
    ref_path = benchmark_dir / "reference.json"
    if not ref_path.is_file():
        raise FileNotFoundError(f"Benchmark reference.json not found: {ref_path}")
    return json.loads(ref_path.read_text(encoding="utf-8-sig")), sha256_file(ref_path)


def evaluate_g0(run_meta: dict[str, Any], benchmark: dict[str, Any], forces_csv: Path | None = None) -> GateOutcome:
    checks: list[dict[str, Any]] = []
    ok = True

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": passed, "detail": detail})

    D = float(run_meta.get("characteristic_length_D", 0.0))
    U = float(run_meta.get("u_inf", 0.0))
    nu = float(run_meta.get("nu", 0.0))
    Re = float(run_meta.get("reynolds_number", 0.0))
    re_calc = (U * D / nu) if nu > 0 else 0.0

    add("positive_scales", D > 0 and U > 0 and nu > 0 and Re > 0, f"D={D}, U={U}, nu={nu}, Re={Re}")
    add(
        "reynolds_definition_diameter",
        abs(re_calc - Re) / max(Re, 1e-12) < 1e-9,
        f"Re_target={Re}, U*D/nu={re_calc}",
    )

    dim = str(run_meta.get("model_dimension", ""))
    re_ceiling = float(benchmark["validity_envelope"]["re_max_2d_laminar"])
    dim_ok = (dim != "2D") or (Re <= re_ceiling)
    add(
        "two_d_physical_validity_ceiling",
        dim_ok,
        f"model_dimension={dim}, Re={Re}, 2D_laminar_ceiling={re_ceiling}",
    )

    add(
        "waterlily_v1_13_plus",
        str(run_meta.get("waterlily_version", "")).startswith("1.13."),
        f"waterlily_version={run_meta.get('waterlily_version')}",
    )

    if forces_csv is not None and forces_csv.is_file():
        data = load_forces_csv(forces_csv)
        if len(data["Fx_total"]) > 0:
            err_x = float(max(abs(data["Fx_total"] - (data["Fx_pressure"] + data["Fx_viscous"]))))
            err_y = float(max(abs(data["Fy_total"] - (data["Fy_pressure"] + data["Fy_viscous"]))))
            scale_x = max(1.0, float(max(abs(data["Fx_total"]))))
            scale_y = max(1.0, float(max(abs(data["Fy_total"]))))
            rel_tol = 1e-5 if str(run_meta.get("precision")) == "Float32" else 1e-9
            decomp_ok = (err_x <= rel_tol * scale_x) and (err_y <= rel_tol * scale_y)
            add(
                "force_decomposition_identity",
                decomp_ok,
                f"max|F_total-(F_p+F_v)|=({err_x:.2e}, {err_y:.2e}), limits=({rel_tol*scale_x:.2e}, {rel_tol*scale_y:.2e})",
            )
            add("positive_mean_drag_sign", float(data["Cd"].mean()) > 0.0, f"raw_mean_Cd={float(data['Cd'].mean()):.4f}")

    return GateOutcome(gate="G0", status="PASS" if ok else "FAIL", checks=checks)


def evaluate_g1(run_meta: dict[str, Any], benchmark: dict[str, Any], forces_csv: Path) -> GateOutcome:
    checks: list[dict[str, Any]] = []
    ok = True
    is_timeout = str(run_meta.get("execution_status", "")) == "TIMEOUT"

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": passed, "detail": detail})

    exec_status = str(run_meta.get("execution_status", ""))
    add("execution_completed", exec_status == "COMPLETED", f"execution_status={exec_status}, failure_code={run_meta.get('failure_code')}")
    add("forces_csv_exists", forces_csv.is_file(), str(forces_csv))

    thr = benchmark["gate_thresholds"]
    p_fail = float(run_meta.get("poisson_fail_fraction", 1.0))
    add(
        "poisson_convergence_rate",
        p_fail <= float(thr["g1_max_poisson_fail_fraction"]),
        f"poisson_fail_fraction={p_fail:.4f}, limit={thr['g1_max_poisson_fail_fraction']}",
    )
    flux_err = float(run_meta.get("max_flux_error", 1.0))
    add(
        "outlet_mass_flux_conservation",
        flux_err <= float(thr["g1_max_flux_error"]),
        f"max_flux_error={flux_err:.3e}, limit={thr['g1_max_flux_error']:.3e}",
    )

    if forces_csv.is_file():
        data = load_forces_csv(forces_csv)
        all_finite = all(bool((v == v).all()) and bool((abs(v) < 1e300).all()) for v in data.values())
        n_rows = len(data["step"])
        add("all_series_finite", all_finite, f"rows={n_rows}")
        add("non_empty_steps", n_rows >= 10, f"steps={n_rows}")

        # Verify CSV completeness & sequence continuity against solver run.json metadata
        expected_steps = run_meta.get("steps")
        if expected_steps is not None:
            exp_n = int(expected_steps)
            seq_ok = (
                n_rows == exp_n
                and n_rows > 0
                and int(data["step"][0]) == 1
                and int(data["step"][-1]) == exp_n
                and bool(((data["step"][1:] - data["step"][:-1]) == 1).all())
            )
            add("csv_step_completeness", seq_ok, f"csv_rows={n_rows}, expected_steps={exp_n}")

        t_reached = run_meta.get("t_end_reached")
        if t_reached is not None and n_rows > 0:
            t_err = abs(float(data["tstar"][-1]) - float(t_reached))
            add("csv_time_coverage", t_err <= 1e-4, f"csv_t_end={float(data['tstar'][-1]):.6f}, run_t_end={float(t_reached):.6f}")

    # Resource timeout is scientifically INCOMPLETE (never misclassified as scientific FAIL)
    if is_timeout:
        other_ok = all(c["passed"] for c in checks if c["check"] != "execution_completed")
        status = "INCOMPLETE" if other_ok else "FAIL"
    else:
        status = "PASS" if ok else "FAIL"

    return GateOutcome(
        gate="G1",
        status=status,
        checks=checks,
        diagnostics={"performance_status": run_meta.get("performance_status", "UNKNOWN")},
    )


def evaluate_g2(metrics: dict[str, Any], benchmark: dict[str, Any]) -> GateOutcome:
    checks: list[dict[str, Any]] = []
    ok = True
    thr = benchmark["gate_thresholds"]

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": passed, "detail": detail})

    add("valid_time_series", bool(metrics.get("valid_series")), str(metrics.get("reason", "ok")))
    cycles = int(metrics.get("cycles_used", 0))
    min_cycles = int(thr["g2_min_cycles"])
    add("sufficient_shedding_cycles", cycles >= min_cycles, f"cycles_used={cycles}, min_required={min_cycles}")

    drift = metrics.get("max_subwindow_drift")
    max_drift = float(thr["g2_max_subwindow_drift"])
    add(
        "subwindow_stationarity",
        drift is not None and float(drift) <= max_drift,
        f"max_subwindow_drift={drift}, limit={max_drift}",
    )

    st_gap = metrics.get("st_method_relative_gap")
    max_gap = float(thr["g2_max_st_method_gap"])
    add(
        "strouhal_zc_vs_fft_agreement",
        st_gap is not None and float(st_gap) <= max_gap,
        f"st_zc={metrics.get('st_zc')}, st_fft={metrics.get('st_fft')}, rel_gap={st_gap}, limit={max_gap}",
    )

    return GateOutcome(gate="G2", status="PASS" if ok else "FAIL", checks=checks)


def evaluate_g3(
    mesh_runs: list[tuple[dict[str, Any], dict[str, Any]]],
    benchmark: dict[str, Any],
    dt_sensitivity: tuple[dict[str, Any], dict[str, Any]] | None = None,
    domain_sensitivity: tuple[dict[str, Any], dict[str, Any]] | None = None,
    tol_sensitivity: tuple[dict[str, Any], dict[str, Any]] | None = None,
    require_sensitivities: bool = False,
) -> GateOutcome:
    """Verify distinct comparable mesh refinements plus dt/domain/tolerance checks."""
    checks: list[dict[str, Any]] = []
    diagnostics: dict[str, Any] = {}
    thr = benchmark["gate_thresholds"]
    ok = True
    incomplete = False

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": passed, "detail": detail})

    if len(mesh_runs) < 2:
        return GateOutcome(
            gate="G3",
            status="INCOMPLETE",
            checks=[{"check": "mesh_sequence_count", "passed": False, "detail": f"Need >=2 mesh levels, got {len(mesh_runs)}"}],
        )

    # Strict comparability & anti-mixing guards across mesh sequence
    backends = {r[0].get("backend") for r in mesh_runs}
    precisions = {r[0].get("precision") for r in mesh_runs}
    wl_versions = {r[0].get("waterlily_version") for r in mesh_runs}
    geometries = {r[0].get("geometry") for r in mesh_runs}
    dims = {r[0].get("model_dimension") for r in mesh_runs}
    re_vals = {round(float(r[0].get("reynolds_number", -1.0)), 6) for r in mesh_runs}
    d_vals = [float(r[0]["characteristic_length_D"]) for r in mesh_runs]

    add("uniform_compute_backend", len(backends) == 1, f"backends={sorted(str(x) for x in backends)}")
    add("uniform_floating_precision", len(precisions) == 1, f"precisions={sorted(str(x) for x in precisions)}")
    add("uniform_solver_version", len(wl_versions) == 1, f"waterlily_versions={sorted(str(x) for x in wl_versions)}")
    add("uniform_physical_case", len(geometries) == 1 and len(dims) == 1 and len(re_vals) == 1, f"geom={geometries}, dim={dims}, Re={re_vals}")
    add("distinct_mesh_resolutions", len(set(d_vals)) == len(d_vals), f"D_levels={sorted(d_vals)}")

    ordered = sorted(mesh_runs, key=lambda pair: float(pair[0]["characteristic_length_D"]))
    med_meta, med_m = ordered[-2]
    fine_meta, fine_m = ordered[-1]

    def rel_diff(a: float | None, b: float | None) -> float:
        if a is None or b is None:
            return float("inf")
        return abs(b - a) / max(abs(b), 1e-12)

    d_cd = rel_diff(med_m.get("cd_mean"), fine_m.get("cd_mean"))
    d_cl = rel_diff(med_m.get("cl_rms"), fine_m.get("cl_rms"))
    d_st = rel_diff(med_m.get("st_zc"), fine_m.get("st_zc"))

    add("mesh_delta_cd_mean", d_cd <= float(thr["g3_max_mesh_delta_cd"]), f"delta={d_cd:.4%}, limit={thr['g3_max_mesh_delta_cd']:.2%}")
    add("mesh_delta_cl_rms", d_cl <= float(thr["g3_max_mesh_delta_cl_rms"]), f"delta={d_cl:.4%}, limit={thr['g3_max_mesh_delta_cl_rms']:.2%}")
    add("mesh_delta_st", d_st <= float(thr["g3_max_mesh_delta_st"]), f"delta={d_st:.4%}, limit={thr['g3_max_mesh_delta_st']:.2%}")

    if len(ordered) >= 3 and len(set(d_vals)) == len(d_vals):
        c_meta, c_m = ordered[-3]
        h_c = 1.0 / float(c_meta["characteristic_length_D"])
        h_m = 1.0 / float(med_meta["characteristic_length_D"])
        h_f = 1.0 / float(fine_meta["characteristic_length_D"])
        gci_report: dict[str, Any] = {}
        for key in ("cd_mean", "cl_rms", "st_zc"):
            if all(m.get(key) is not None for m in (c_m, med_m, fine_m)):
                gci_report[key] = evaluate_gci(h_c, h_m, h_f, float(c_m[key]), float(med_m[key]), float(fine_m[key]))
        diagnostics["gci"] = gci_report

    def check_sensitivity(label: str, pair: tuple[dict[str, Any], dict[str, Any]] | None, limit: float) -> None:
        nonlocal incomplete
        if pair is None:
            if require_sensitivities:
                incomplete = True
                checks.append({"check": f"{label}_sensitivity", "passed": False, "detail": "MISSING_REQUIRED_SENSITIVITY_STUDY"})
            return
        ref_m, alt_m = pair
        diffs = {k: rel_diff(ref_m.get(k), alt_m.get(k)) for k in ("cd_mean", "cl_rms", "st_zc")}
        worst = max(diffs.values())
        add(f"{label}_sensitivity", worst <= limit, f"max_rel_diff={worst:.4%}, details={diffs}, limit={limit:.2%}")

    check_sensitivity("timestep", dt_sensitivity, float(thr["g3_max_dt_delta"]))
    check_sensitivity("domain", domain_sensitivity, float(thr["g3_max_domain_delta"]))
    check_sensitivity("poisson_tol", tol_sensitivity, float(thr["g3_max_tol_delta"]))

    status = "FAIL" if not ok else ("INCOMPLETE" if incomplete else "PASS")
    return GateOutcome(gate="G3", status=status, checks=checks, diagnostics=diagnostics)


def evaluate_g4(run_meta: dict[str, Any], metrics: dict[str, Any], benchmark: dict[str, Any], benchmark_sha: str) -> GateOutcome:
    checks: list[dict[str, Any]] = []
    ok = True
    refs = benchmark["reference_values"]
    thr = benchmark["gate_thresholds"]

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": passed, "detail": detail})

    # Require exact physical condition match before comparing against benchmark values
    geom_match = str(run_meta.get("geometry", "")) == str(benchmark.get("geometry", ""))
    dim_match = str(run_meta.get("model_dimension", "")) == str(benchmark.get("model_dimension", ""))
    re_obs = float(run_meta.get("reynolds_number", -1.0))
    re_ref = float(benchmark.get("reynolds_number", -2.0))
    re_match = abs(re_obs - re_ref) <= 1e-6 * max(1.0, abs(re_ref))
    add(
        "benchmark_physical_match",
        geom_match and dim_match and re_match,
        f"obs=(geom={run_meta.get('geometry')}, dim={run_meta.get('model_dimension')}, Re={re_obs}) "
        f"vs ref=(geom={benchmark.get('geometry')}, dim={benchmark.get('model_dimension')}, Re={re_ref})",
    )

    blockage = float(run_meta.get("blockage_ratio", 1.0))
    add(
        "blockage_ratio_comparable",
        blockage <= float(thr["max_blockage_ratio"]),
        f"blockage_ratio={blockage:.4f}, max_allowed={thr['max_blockage_ratio']}",
    )

    for metric_key, ref_key in (("cd_mean", "cd_mean"), ("cl_rms", "cl_rms"), ("st_zc", "strouhal")):
        obs = metrics.get(metric_key)
        ref_val = float(refs[ref_key]["value"])
        max_err = float(refs[ref_key]["max_relative_error"])
        if obs is None:
            add(f"benchmark_{ref_key}", False, f"Observed {metric_key} is None")
        else:
            rel_err = abs(float(obs) - ref_val) / abs(ref_val)
            add(
                f"benchmark_{ref_key}",
                rel_err <= max_err,
                f"obs={float(obs):.5f}, ref={ref_val:.5f}, rel_err={rel_err:.4%}, limit={max_err:.2%}",
            )

    cl_mean = metrics.get("cl_mean")
    cl_lim = float(refs["cl_mean"]["max_absolute_error"])
    add(
        "benchmark_symmetry_cl_mean",
        cl_mean is not None and abs(float(cl_mean)) <= cl_lim,
        f"obs={cl_mean}, abs_limit={cl_lim}",
    )

    return GateOutcome(
        gate="G4",
        status="PASS" if ok else "FAIL",
        checks=checks,
        diagnostics={"benchmark_id": benchmark["benchmark_id"], "benchmark_sha256": benchmark_sha},
    )


def freeze_numerical_protocol(
    run_meta: dict[str, Any],
    benchmark: dict[str, Any],
    benchmark_sha: str,
    gates: dict[str, GateOutcome],
    out_path: Path,
    human_release_approved: bool = False,
) -> dict[str, Any]:
    """G5: Freeze Numerical Protocol with tamper-evident hashes over BOTH core_spec & gate evidence."""
    all_pass = all(gates[g].status == "PASS" for g in ("G0", "G1", "G2", "G3", "G4"))
    core_spec = {
        "template": run_meta.get("template"),
        "model_dimension": run_meta.get("model_dimension"),
        "geometry": run_meta.get("geometry"),
        "waterlily_version": run_meta.get("waterlily_version"),
        "julia_version": run_meta.get("julia_version"),
        "backend": run_meta.get("backend"),
        "precision": run_meta.get("precision"),
        "characteristic_length_D": run_meta.get("characteristic_length_D"),
        "grid_dims": run_meta.get("grid_dims"),
        "domain_D": run_meta.get("domain_D"),
        "blockage_ratio": run_meta.get("blockage_ratio"),
        "dt_max_cap": run_meta.get("dt_max_cap"),
        "poisson_tol": run_meta.get("poisson_tol"),
        "poisson_itmx": run_meta.get("poisson_itmx"),
        "benchmark_id": benchmark["benchmark_id"],
        "benchmark_sha256": benchmark_sha,
    }
    gates_dict = {k: v.to_dict() for k, v in gates.items()}
    sci_status = "PASS" if all_pass else ("INCOMPLETE" if any(gates[g].status == "INCOMPLETE" for g in ("G0", "G1", "G2", "G3", "G4")) and all(gates[g].status != "FAIL" for g in ("G0", "G1", "G2", "G3", "G4")) else "FAIL")
    approved_bool = (human_release_approved is True) and all_pass

    protocol_sha = canonical_hash(core_spec)
    evidence_sha = canonical_hash({
        "core_spec": core_spec,
        "gates": gates_dict,
        "scientific_status": sci_status,
        "human_release_approved": approved_bool,
    })

    record = {
        "schema_version": "1.1",
        "frozen_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "scientific_status": sci_status,
        "performance_status": run_meta.get("performance_status", "UNKNOWN"),
        "human_release_approved": approved_bool,
        "protocol_sha256": protocol_sha,
        "evidence_sha256": evidence_sha,
        "core_spec": core_spec,
        "gates": gates_dict,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_path)
    return record


def verify_protocol_for_batch(
    protocol_path: Path,
    benchmark_dir: Path | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Fail-closed guard called by Production Batch before launching any formal Case."""
    if not protocol_path.is_file():
        return False, f"Missing frozen Numerical Protocol: {protocol_path}", None
    record = json.loads(protocol_path.read_text(encoding="utf-8-sig"))
    core_spec = record.get("core_spec", {})
    if record.get("protocol_sha256") != canonical_hash(core_spec):
        return False, "Numerical Protocol SHA-256 mismatch (core_spec tampered).", record

    gates = record.get("gates", {})
    expected_evidence_sha = canonical_hash({
        "core_spec": core_spec,
        "gates": gates,
        "scientific_status": record.get("scientific_status"),
        "human_release_approved": record.get("human_release_approved"),
    })
    if record.get("evidence_sha256") != expected_evidence_sha:
        return False, "Numerical Protocol evidence_sha256 mismatch (gate evidence or approval flags tampered).", record

    for req_gate in ("G0", "G1", "G2", "G3", "G4"):
        if not isinstance(gates.get(req_gate), dict) or gates[req_gate].get("status") != "PASS":
            return False, f"Numerical Protocol gate {req_gate} is not PASS.", record

    if record.get("scientific_status") != "PASS":
        return False, f"Numerical Protocol scientific_status is {record.get('scientific_status')} (must be PASS).", record

    if record.get("human_release_approved") is not True:
        return False, "Human Gate 2 pending: Numerical Protocol passed G0-G4 but human_release_approved is not boolean true.", record

    if benchmark_dir is not None:
        bench, active_sha = load_benchmark(benchmark_dir)
        if core_spec.get("benchmark_id") != bench.get("benchmark_id") or core_spec.get("benchmark_sha256") != active_sha:
            return False, "Active Benchmark identity or SHA-256 does not match frozen Numerical Protocol.", record

    return True, "OK", record


def run_single_attempt_gates(
    attempt_dir: Path,
    benchmark_dir: Path,
    mode: str = "benchmark",
    transient_fraction: float = 0.4,
    transient_t_min: float | None = None,
) -> dict[str, Any]:
    """Evaluate deterministic gates for an Attempt.

    - `mode="benchmark"`: runs G0, G1, G2, G4 (for V&V calibration against Benchmark).
    - `mode="production"`: runs G0, G1, G2 (for formal Production Cases at arbitrary Re/params).
    """
    if mode not in ("benchmark", "production"):
        raise ValueError(f"Unsupported verification mode: {mode}")
    run_meta = json.loads((attempt_dir / "run.json").read_text(encoding="utf-8-sig"))
    forces_csv = attempt_dir / str(run_meta.get("forces_csv", "forces.csv"))
    benchmark, bench_sha = load_benchmark(benchmark_dir)

    g0 = evaluate_g0(run_meta, benchmark, forces_csv if forces_csv.is_file() else None)
    g1 = evaluate_g1(run_meta, benchmark, forces_csv)

    metrics: dict[str, Any] = {"valid_series": False, "reason": f"SKIPPED_DUE_TO_G1_{g1.status}"}
    if forces_csv.is_file() and g1.status == "PASS":
        data = load_forces_csv(forces_csv)
        metrics = analyze_force_history(
            data["tstar"],
            data["Cd"],
            data["Cl"],
            transient_fraction=transient_fraction,
            transient_t_min=transient_t_min,
            min_cycles=int(benchmark["gate_thresholds"]["g2_min_cycles"]),
        )
        (attempt_dir / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    if g1.status == "INCOMPLETE":
        g2 = GateOutcome(gate="G2", status="INCOMPLETE", checks=[{"check": "skipped_on_timeout", "passed": False, "detail": "Attempt hit wall-clock timeout"}])
    else:
        g2 = evaluate_g2(metrics, benchmark)

    gates_out: dict[str, GateOutcome] = {"G0": g0, "G1": g1, "G2": g2}
    if mode == "benchmark":
        if g1.status == "INCOMPLETE":
            gates_out["G4"] = GateOutcome(gate="G4", status="INCOMPLETE", checks=[{"check": "skipped_on_timeout", "passed": False, "detail": "Attempt hit wall-clock timeout"}])
        else:
            gates_out["G4"] = evaluate_g4(run_meta, metrics, benchmark, bench_sha)

    statuses = [g.status for g in gates_out.values()]
    if any(s == "FAIL" for s in statuses):
        overall = "FAIL"
    elif any(s == "INCOMPLETE" for s in statuses):
        overall = "INCOMPLETE"
    else:
        overall = "PASS"

    report = {
        "attempt_dir": str(attempt_dir),
        "mode": mode,
        "case_sha256": run_meta.get("case_sha256", ""),
        "protocol_sha256": run_meta.get("protocol_sha256", ""),
        "scientific_status": overall,
        "performance_status": run_meta.get("performance_status", "UNKNOWN"),
        "metrics": metrics,
        "gates": {k: v.to_dict() for k, v in gates_out.items()},
    }
    (attempt_dir / "vv_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _load_sensitivity_pair(
    pair_dirs: list[Path] | None,
    benchmark_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not pair_dirs:
        return None
    if len(pair_dirs) != 2:
        raise ValueError("Sensitivity pair requires exactly 2 attempt directories: <ref> <alt>")
    r0 = run_single_attempt_gates(pair_dirs[0], benchmark_dir, mode="benchmark")
    r1 = run_single_attempt_gates(pair_dirs[1], benchmark_dir, mode="benchmark")
    for idx, rep in enumerate((r0, r1)):
        for g in ("G0", "G1", "G2"):
            if rep["gates"][g]["status"] != "PASS":
                raise ValueError(f"Sensitivity attempt {pair_dirs[idx]} failed prerequisite gate {g}: {rep['gates'][g]['status']}")
    return (r0["metrics"], r1["metrics"])


def main() -> int:
    ap = argparse.ArgumentParser(description="Run deterministic G0-G5 Verification Gates.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_att = sub.add_parser("attempt", help="Evaluate gates on a single Attempt directory")
    p_att.add_argument("attempt_dir", type=Path)
    p_att.add_argument("--benchmark", type=Path, required=True)
    p_att.add_argument("--mode", choices=["benchmark", "production"], default="benchmark")
    p_att.add_argument("--transient-fraction", type=float, default=0.4)
    p_att.add_argument("--transient-t-min", type=float, default=None)

    p_seq = sub.add_parser("freeze", help="Evaluate G0-G5 across a mesh sequence + sensitivities and emit protocol")
    p_seq.add_argument("--attempts", type=Path, nargs="+", required=True, help="Mesh sequence attempt dirs")
    p_seq.add_argument("--benchmark", type=Path, required=True)
    p_seq.add_argument("--out", type=Path, required=True, help="approved_numerical_protocol.json path")
    p_seq.add_argument("--dt-pair", type=Path, nargs=2, default=None, help="Timestep sensitivity pair: <ref> <alt>")
    p_seq.add_argument("--domain-pair", type=Path, nargs=2, default=None, help="Domain sensitivity pair: <ref> <alt>")
    p_seq.add_argument("--tol-pair", type=Path, nargs=2, default=None, help="Poisson tolerance pair: <ref> <alt>")
    p_seq.add_argument("--mesh-only-exploratory", action="store_true", help="Do not require dt/domain/tol pairs (exploratory only)")
    p_seq.add_argument("--approve-human-gate-2", action="store_true", help="Explicit human approval for batch release")

    p_chk = sub.add_parser("check-batch-gate", help="Fail-closed check before Production Batch launch")
    p_chk.add_argument("protocol", type=Path)
    p_chk.add_argument("--benchmark", type=Path, default=None)

    args = ap.parse_args()
    if args.cmd == "attempt":
        rep = run_single_attempt_gates(args.attempt_dir, args.benchmark, mode=args.mode, transient_fraction=args.transient_fraction, transient_t_min=args.transient_t_min)
        print(json.dumps({"scientific_status": rep["scientific_status"], "performance_status": rep["performance_status"]}, indent=2))
        return 0 if rep["scientific_status"] == "PASS" else 2

    if args.cmd == "freeze":
        benchmark, bench_sha = load_benchmark(args.benchmark)
        entries: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
        prereq_failures: list[str] = []
        for att in args.attempts:
            rep = run_single_attempt_gates(att, args.benchmark, mode="benchmark")
            rm = json.loads((att / "run.json").read_text(encoding="utf-8-sig"))
            for g in ("G0", "G1", "G2"):
                if rep["gates"][g]["status"] != "PASS":
                    prereq_failures.append(f"{att.name}:{g}={rep['gates'][g]['status']}")
            entries.append((float(rm.get("characteristic_length_D", 0.0)), rm, rep))

        # Order deterministically by characteristic_length_D so finest mesh is unambiguous
        entries.sort(key=lambda item: item[0])
        pairs = [(rm, rep["metrics"]) for _, rm, rep in entries]
        _, fine_meta, fine_rep = entries[-1]

        try:
            dt_pair = _load_sensitivity_pair(args.dt_pair, args.benchmark)
            dom_pair = _load_sensitivity_pair(args.domain_pair, args.benchmark)
            tol_pair = _load_sensitivity_pair(args.tol_pair, args.benchmark)
        except ValueError as exc:
            print(f"ERROR: {exc}")
            return 2

        g3 = evaluate_g3(
            pairs,
            benchmark,
            dt_sensitivity=dt_pair,
            domain_sensitivity=dom_pair,
            tol_sensitivity=tol_pair,
            require_sensitivities=not args.mesh_only_exploratory,
        )
        if prereq_failures:
            g3.checks.append({"check": "all_mesh_attempts_passed_g0_g1_g2", "passed": False, "detail": ", ".join(prereq_failures)})
            g3.status = "FAIL"

        gates = {
            "G0": GateOutcome(**fine_rep["gates"]["G0"]),
            "G1": GateOutcome(**fine_rep["gates"]["G1"]),
            "G2": GateOutcome(**fine_rep["gates"]["G2"]),
            "G3": g3,
            "G4": GateOutcome(**fine_rep["gates"]["G4"]),
        }
        rec = freeze_numerical_protocol(
            fine_meta,
            benchmark,
            bench_sha,
            gates,
            args.out,
            human_release_approved=args.approve_human_gate_2,
        )
        print(json.dumps({
            "scientific_status": rec["scientific_status"],
            "protocol_sha256": rec["protocol_sha256"],
            "evidence_sha256": rec["evidence_sha256"],
            "human_release_approved": rec["human_release_approved"],
        }, indent=2))
        return 0 if rec["scientific_status"] == "PASS" else 2

    if args.cmd == "check-batch-gate":
        ok, msg, _ = verify_protocol_for_batch(args.protocol, benchmark_dir=args.benchmark)
        print(msg)
        return 0 if ok else 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
