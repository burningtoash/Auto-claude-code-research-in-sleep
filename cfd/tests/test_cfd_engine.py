"""Comprehensive unit, synthetic-signal, and failure-injection tests for ARIS-CFD core."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np
import pytest

from cfd.engine.backends import AttemptLaunchResult, HpcSchedulerBackend, RemoteSshBackend
from cfd.engine.batch import ProductionBatchRunner
from cfd.engine.metrics import analyze_force_history, evaluate_gci
from cfd.engine.verifiers import (
    GateOutcome,
    evaluate_g0,
    evaluate_g1,
    evaluate_g2,
    evaluate_g3,
    evaluate_g4,
    freeze_numerical_protocol,
    load_benchmark,
    verify_protocol_for_batch,
)
from cfd.scripts.bootstrap import _mask_secret, _read_dotenv, _write_dotenv, compute_env_spec_hash

REPO_ROOT = Path(__file__).resolve().parents[2]
B1_DIR = REPO_ROOT / "cfd" / "benchmarks" / "B1_fixed_cylinder_Re100"


def _make_synthetic_shedding(
    cd0: float = 1.34,
    cl_amp: float = 0.23 * math.sqrt(2.0),
    st: float = 0.165,
    t_end: float = 250.0,
    jitter: float = 0.25,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(42)
    t_vals = [0.0]
    while t_vals[-1] < t_end:
        dt = 0.12 * (1.0 + jitter * float(rng.uniform(-0.5, 0.5)))
        t_vals.append(t_vals[-1] + dt)
    t = np.asarray(t_vals, dtype=np.float64)
    # Include an initial decaying transient followed by periodic shedding
    trans = 0.4 * np.exp(-t / 15.0)
    cd = cd0 + trans + 0.015 * np.sin(4.0 * math.pi * st * t)
    cl = cl_amp * (1.0 - np.exp(-t / 12.0)) * np.sin(2.0 * math.pi * st * t)
    return t, cd, cl


def _write_forces_csv(path: Path, t: np.ndarray, cd: np.ndarray, cl: np.ndarray, D: float = 32.0, corrupt_viscous: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "step", "tstar", "dtstar",
            "Fx_total", "Fy_total", "Fx_pressure", "Fy_pressure", "Fx_viscous", "Fy_viscous",
            "Cd", "Cl", "step_seconds", "flux_err", "p_iter", "p_L1", "p_Linf", "p_tol1", "p_ok",
        ])
        for i in range(1, len(t)):
            fx = 0.5 * D * cd[i]
            fy = 0.5 * D * cl[i]
            px = 0.78 * fx
            py = 0.85 * fy
            vx = (fx - px) + (0.05 if corrupt_viscous else 0.0)
            vy = fy - py
            w.writerow([i, t[i], t[i] - t[i - 1], fx, fy, px, py, vx, vy, cd[i], cl[i], 0.01, 1e-12, 3, 1e-5, 1e-4, 1e-3, 1])


def _sample_run_meta(**overrides) -> dict:
    meta = {
        "schema_version": "1.0",
        "template": "waterlily_2d_fixed.jl",
        "case_id": "b1_med",
        "geometry": "cylinder",
        "model_dimension": "2D",
        "reynolds_number": 100.0,
        "characteristic_length_D": 32.0,
        "u_inf": 1.0,
        "nu": 0.32,
        "grid_dims": [1024, 640],
        "blockage_ratio": 0.05,
        "domain_D": {"upstream": 8.0, "downstream": 24.0, "height": 20.0},
        "multigrid_levels": 7,
        "backend": "cpu",
        "precision": "Float64",
        "julia_version": "1.12.6",
        "waterlily_version": "1.13.0",
        "dt_max_cap": 0.5,
        "poisson_tol": 1e-3,
        "poisson_itmx": 32,
        "poisson_fail_fraction": 0.0,
        "max_flux_error": 1e-11,
        "execution_status": "COMPLETED",
        "failure_code": "",
        "performance_status": "WITHIN_BUDGET",
        "forces_csv": "forces.csv",
    }
    meta.update(overrides)
    return meta


def test_codex_review_regressions(tmp_path: Path):
    """Regression suite covering every P1/P2 finding from Codex high-effort review."""
    from cfd.engine.verifiers import run_single_attempt_gates

    bench, bsha = load_benchmark(B1_DIR)
    t, cd, cl = _make_synthetic_shedding(t_end=260.0)

    # 1. G4 MUST reject mismatched physical conditions (e.g., square at Re=80 vs B1 cylinder Re=100)
    m_good = analyze_force_history(t, cd, cl, transient_t_min=80.0, min_cycles=20)
    assert evaluate_g4(_sample_run_meta(geometry="square", reynolds_number=80.0), m_good, bench, bsha).status == "FAIL"

    # 2. G3 MUST reject duplicate mesh levels (passing same D twice) and missing required sensitivities
    m_f = {"cd_mean": 1.341, "cl_rms": 0.2305, "st_zc": 0.1651}
    dup_mesh = [(_sample_run_meta(characteristic_length_D=32.0), m_f), (_sample_run_meta(characteristic_length_D=32.0), m_f)]
    assert evaluate_g3(dup_mesh, bench).status == "FAIL"

    distinct_mesh = [(_sample_run_meta(characteristic_length_D=16.0), m_f), (_sample_run_meta(characteristic_length_D=32.0), m_f)]
    assert evaluate_g3(distinct_mesh, bench, require_sensitivities=True).status == "INCOMPLETE"

    # 3. GCI must NOT report zero uncertainty when coarse==medium but fine jumped
    gci_jump = evaluate_gci(1 / 16, 1 / 32, 1 / 64, 1.34, 1.34, 1.35)
    assert gci_jump["status"] == "INDETERMINATE_ORDER_FINE_CHANGED"
    assert gci_jump["gci_fine"] is None

    # 4. TIMEOUT must yield scientific_status=INCOMPLETE (not FAIL) while preserving OVER_BUDGET
    t_dir = tmp_path / "att_timeout"
    t_dir.mkdir()
    _write_forces_csv(t_dir / "forces.csv", t[:30], cd[:30], cl[:30])
    (t_dir / "run.json").write_text(
        json.dumps(_sample_run_meta(
            execution_status="TIMEOUT",
            performance_status="OVER_BUDGET",
            steps=29,
            t_end_reached=float(t[29]),
        )),
        encoding="utf-8",
    )
    t_rep = run_single_attempt_gates(t_dir, B1_DIR, mode="production")
    assert t_rep["scientific_status"] == "INCOMPLETE"
    assert t_rep["performance_status"] == "OVER_BUDGET"

    # 5. G1 MUST catch truncated forces.csv whose row count disagrees with run.json steps
    trunc_csv = tmp_path / "trunc.csv"
    _write_forces_csv(trunc_csv, t[:25], cd[:25], cl[:25])
    assert evaluate_g1(_sample_run_meta(steps=200, t_end_reached=float(t[-1])), bench, trunc_csv).status == "FAIL"

    # 6. Tampering with gates or string "false" for human_release_approved MUST be rejected by verify_protocol_for_batch
    pass_gates = {g: GateOutcome(gate=g, status="PASS") for g in ("G0", "G1", "G2", "G3", "G4")}
    proto_path = tmp_path / "vv" / "proto.json"
    freeze_numerical_protocol(_sample_run_meta(), bench, bsha, pass_gates, proto_path, human_release_approved=True)
    raw = json.loads(proto_path.read_text(encoding="utf-8"))
    raw["human_release_approved"] = "false"
    proto_path.write_text(json.dumps(raw), encoding="utf-8")
    ok, msg, _ = verify_protocol_for_batch(proto_path, benchmark_dir=B1_DIR)
    assert not ok

    # 7. Production batch: role filtering, case_sha256 binding on parameter change, aggregate scientific_status=PASS, portable LF-only HPC export
    freeze_numerical_protocol(_sample_run_meta(), bench, bsha, pass_gates, proto_path, human_release_approved=True)
    study_dir = tmp_path / "study_reg"
    matrix = study_dir / "case_matrix.csv"
    matrix.parent.mkdir(parents=True)
    matrix.write_text(
        "case_id,reynolds_number,role\n"
        "b1_check,100,benchmark\n"
        "c080,80,production\n",
        encoding="utf-8",
    )

    class ProdFakeBackend:
        def __init__(self):
            self.calls = 0

        def launch(self, case_json: Path, attempt_dir: Path, timeout_s=None) -> AttemptLaunchResult:
            self.calls += 1
            cfg = json.loads(case_json.read_text(encoding="utf-8-sig"))
            tt, cdd, cll = _make_synthetic_shedding(cd0=1.42, t_end=260.0)  # Re=80 Cd differs from Re=100 B1!
            _write_forces_csv(attempt_dir / "forces.csv", tt, cdd, cll)
            (attempt_dir / "run.json").write_text(
                json.dumps(_sample_run_meta(
                    case_id=cfg["case_id"],
                    case_sha256=cfg["case_sha256"],
                    protocol_sha256=cfg["protocol_sha256"],
                    reynolds_number=cfg["reynolds_number"],
                    nu=32.0 / cfg["reynolds_number"],
                    steps=len(tt) - 1,
                    t_end_reached=float(tt[-1]),
                )),
                encoding="utf-8",
            )
            return AttemptLaunchResult("fake", attempt_dir, 0, "COMPLETED")

    fb = ProdFakeBackend()
    runner = ProductionBatchRunner(study_dir, proto_path, B1_DIR, backend=fb)
    res1 = runner.run_matrix(matrix)
    assert fb.calls == 1  # skipped benchmark role, ran c080 only!
    assert res1["results"][0]["action"] == "SKIPPED_NON_PRODUCTION_ROLE"
    assert res1["results"][1]["scientific_status"] == "PASS"  # Re=80 passes production gates (not judged vs Re=100 B1)!
    assert res1["study_state"]["scientific_status"] == "PASS"

    # Re-run unchanged -> skipped
    runner.run_matrix(matrix)
    assert fb.calls == 1

    # Change c080 Re to 90 -> case_sha256 changes -> MUST NOT reuse old attempt!
    matrix.write_text("case_id,reynolds_number,role\nc080,90,production\n", encoding="utf-8")
    runner.run_matrix(matrix)
    assert fb.calls == 2

    # HPC export for a new case uses portable relative paths + LF-only TSV + reserves attempt dir
    matrix.write_text("case_id,reynolds_number,role\nc080,90,production\nc120,120,production\n", encoding="utf-8")
    hpc_script = runner.export_hpc_bundle(matrix, scheduler="slurm", batch_name="reg_batch")
    tsv_bytes = (study_dir / "hpc_submit" / "reg_batch_manifest.tsv").read_bytes()
    assert b"\r\n" not in tsv_bytes
    tsv_text = tsv_bytes.decode("utf-8").strip()
    assert tsv_text.startswith("cases/c120/attempts/001/case_snapshot.json\tcases/c120/attempts/001")
    assert (study_dir / "cases/c120/attempts/001/hpc_reserved.json").is_file()
    script_text = hpc_script.read_text(encoding="utf-8")
    assert "trap stage_back EXIT" in script_text
    assert "SOLVER_RC=$?" in script_text


def test_metrics_on_nonuniform_synthetic_shedding():
    t, cd, cl = _make_synthetic_shedding(cd0=1.34, cl_amp=0.23 * math.sqrt(2.0), st=0.165, t_end=260.0)
    m = analyze_force_history(t, cd, cl, transient_t_min=80.0, min_cycles=20)
    assert m["valid_series"] is True
    assert m["cycles_used"] >= 25
    assert abs(m["cd_mean"] - 1.34) / 1.34 < 0.005
    assert abs(m["cl_rms"] - 0.23) / 0.23 < 0.005
    assert abs(m["cl_mean"]) < 1e-3
    assert abs(m["st_zc"] - 0.165) / 0.165 < 0.003
    assert abs(m["st_fft"] - 0.165) / 0.165 < 0.005
    assert m["max_subwindow_drift"] < 0.005


def test_gci_classifies_monotonic_oscillatory_and_divergent():
    # Second-order monotonic: phi(h) = 1.34 + 0.5 * h^2
    res_mono = evaluate_gci(1 / 16, 1 / 32, 1 / 64, 1.34 + 0.5 / 256, 1.34 + 0.5 / 1024, 1.34 + 0.5 / 4096)
    assert res_mono["status"] == "MONOTONIC_CONVERGENCE"
    assert abs(res_mono["apparent_order"] - 2.0) < 1e-3
    assert abs(res_mono["extrapolated_value"] - 1.34) < 1e-6

    res_osc = evaluate_gci(1 / 16, 1 / 32, 1 / 64, 1.30, 1.36, 1.33)
    assert res_osc["status"] == "OSCILLATORY_CONVERGENCE"
    assert res_osc["gci_fine"] is None

    res_div = evaluate_gci(1 / 16, 1 / 32, 1 / 64, 1.34, 1.35, 1.38)
    assert res_div["status"] == "DIVERGENT_OR_NON_MONOTONIC"

    res_stat = evaluate_gci(1 / 16, 1 / 32, 1 / 64, 1.34, 1.341, 1.3415, stat_uncertainty=0.005)
    assert res_stat["status"] == "STATISTICAL_UNCERTAINTY_DOMINANT"


def test_g0_g1_g2_g4_reject_physical_and_numerical_faults(tmp_path: Path):
    bench, bsha = load_benchmark(B1_DIR)
    t, cd, cl = _make_synthetic_shedding()
    good_csv = tmp_path / "good.csv"
    bad_csv = tmp_path / "bad_visc.csv"
    _write_forces_csv(good_csv, t, cd, cl)
    _write_forces_csv(bad_csv, t, cd, cl, corrupt_viscous=True)

    # G0 passes on clean setup
    assert evaluate_g0(_sample_run_meta(), bench, good_csv).status == "PASS"
    # G0 fails if Re exceeds 2D physical ceiling (Mode A onset 188.5)
    assert evaluate_g0(_sample_run_meta(reynolds_number=250.0, nu=32.0 / 250.0), bench, good_csv).status == "FAIL"
    # G0 fails if viscous decomposition is broken
    assert evaluate_g0(_sample_run_meta(), bench, bad_csv).status == "FAIL"
    # G0 fails if WaterLily version is old 1.8.0
    assert evaluate_g0(_sample_run_meta(waterlily_version="1.8.0"), bench, good_csv).status == "FAIL"

    # G1 fails on TIMEOUT/FAILED or high flux error
    assert evaluate_g1(_sample_run_meta(), bench, good_csv).status == "PASS"
    assert evaluate_g1(_sample_run_meta(execution_status="FAILED_NUMERICAL"), bench, good_csv).status == "FAIL"
    assert evaluate_g1(_sample_run_meta(max_flux_error=1e-2), bench, good_csv).status == "FAIL"

    # G2 fails when too few shedding cycles exist
    t_short, cd_short, cl_short = _make_synthetic_shedding(t_end=35.0)
    m_short = analyze_force_history(t_short, cd_short, cl_short, transient_t_min=10.0, min_cycles=20)
    assert evaluate_g2(m_short, bench).status == "FAIL"

    # G4 fails on excessive blockage ratio
    m_good = analyze_force_history(t, cd, cl, transient_t_min=80.0, min_cycles=20)
    assert evaluate_g4(_sample_run_meta(blockage_ratio=0.05), m_good, bench, bsha).status == "PASS"
    assert evaluate_g4(_sample_run_meta(blockage_ratio=0.10), m_good, bench, bsha).status == "FAIL"


def test_g3_blocks_mixed_backend_or_mixed_precision():
    bench, _ = load_benchmark(B1_DIR)
    m_c = {"cd_mean": 1.355, "cl_rms": 0.236, "st_zc": 0.1665}
    m_m = {"cd_mean": 1.344, "cl_rms": 0.232, "st_zc": 0.1655}
    m_f = {"cd_mean": 1.341, "cl_rms": 0.2305, "st_zc": 0.1651}

    clean_seq = [
        (_sample_run_meta(characteristic_length_D=16.0), m_c),
        (_sample_run_meta(characteristic_length_D=32.0), m_m),
        (_sample_run_meta(characteristic_length_D=64.0), m_f),
    ]
    g3_clean = evaluate_g3(clean_seq, bench)
    assert g3_clean.status == "PASS"
    assert g3_clean.diagnostics["gci"]["cd_mean"]["status"] == "MONOTONIC_CONVERGENCE"

    mixed_backend = [
        (_sample_run_meta(characteristic_length_D=16.0, backend="cpu"), m_c),
        (_sample_run_meta(characteristic_length_D=32.0, backend="cuda"), m_m),
    ]
    assert evaluate_g3(mixed_backend, bench).status == "FAIL"

    mixed_prec = [
        (_sample_run_meta(characteristic_length_D=16.0, precision="Float64"), m_c),
        (_sample_run_meta(characteristic_length_D=32.0, precision="Float32"), m_m),
    ]
    assert evaluate_g3(mixed_prec, bench).status == "FAIL"


def test_g5_protocol_freeze_tamper_detection_and_human_gate_2(tmp_path: Path):
    bench, bsha = load_benchmark(B1_DIR)
    pass_gates = {g: GateOutcome(gate=g, status="PASS") for g in ("G0", "G1", "G2", "G3", "G4")}
    proto_path = tmp_path / "approved_numerical_protocol.json"

    # Without Human Gate 2 approval, Production Batch MUST be blocked
    freeze_numerical_protocol(_sample_run_meta(), bench, bsha, pass_gates, proto_path, human_release_approved=False)
    ok, msg, _ = verify_protocol_for_batch(proto_path)
    assert not ok
    assert "Human Gate 2" in msg

    # With Human Gate 2 approval, check passes
    freeze_numerical_protocol(_sample_run_meta(), bench, bsha, pass_gates, proto_path, human_release_approved=True)
    ok, msg, _ = verify_protocol_for_batch(proto_path)
    assert ok and msg == "OK"

    # Post-freeze tampering MUST be caught by SHA-256 mismatch
    raw = json.loads(proto_path.read_text(encoding="utf-8"))
    raw["core_spec"]["poisson_tol"] = 0.5
    proto_path.write_text(json.dumps(raw), encoding="utf-8")
    ok, msg, _ = verify_protocol_for_batch(proto_path, benchmark_dir=B1_DIR)
    assert not ok
    assert "SHA-256" in msg


def test_production_batch_resume_and_zero_retry_on_numerical_fail(tmp_path: Path):
    bench, bsha = load_benchmark(B1_DIR)
    pass_gates = {g: GateOutcome(gate=g, status="PASS") for g in ("G0", "G1", "G2", "G3", "G4")}
    proto_path = tmp_path / "vv" / "approved_numerical_protocol.json"
    freeze_numerical_protocol(_sample_run_meta(), bench, bsha, pass_gates, proto_path, human_release_approved=True)

    matrix = tmp_path / "case_matrix.csv"
    matrix.write_text("case_id,reynolds_number\nc001,80\nc002,100\n", encoding="utf-8")

    class FakeBackend:
        def __init__(self):
            self.calls: list[str] = []

        def launch(self, case_json: Path, attempt_dir: Path, timeout_s=None) -> AttemptLaunchResult:
            cfg = json.loads(case_json.read_text(encoding="utf-8"))
            cid = cfg["case_id"]
            self.calls.append(cid)
            attempt_dir.mkdir(parents=True, exist_ok=True)
            if cid == "c001":
                t, cd, cl = _make_synthetic_shedding(t_end=260.0)
                _write_forces_csv(attempt_dir / "forces.csv", t, cd, cl)
                (attempt_dir / "run.json").write_text(
                    json.dumps(_sample_run_meta(
                        case_id=cid,
                        case_sha256=cfg["case_sha256"],
                        protocol_sha256=cfg["protocol_sha256"],
                        reynolds_number=80.0,
                        nu=32.0 / 80.0,
                        steps=len(t) - 1,
                        t_end_reached=float(t[-1]),
                    )),
                    encoding="utf-8",
                )
                return AttemptLaunchResult("fake", attempt_dir, 0, "COMPLETED")
            (attempt_dir / "run.json").write_text(
                json.dumps(_sample_run_meta(
                    case_id=cid,
                    case_sha256=cfg["case_sha256"],
                    protocol_sha256=cfg["protocol_sha256"],
                    execution_status="FAILED_NUMERICAL",
                    failure_code="NAN_OR_INF_FORCE",
                )),
                encoding="utf-8",
            )
            return AttemptLaunchResult("fake", attempt_dir, 2, "FAILED")

    fb = FakeBackend()
    runner = ProductionBatchRunner(tmp_path, proto_path, B1_DIR, backend=fb)
    out1 = runner.run_matrix(matrix)
    assert fb.calls == ["c001", "c002"]
    assert out1["results"][0]["action"] == "COMPLETED"
    assert out1["results"][1]["action"] == "FAILED"

    # Re-run: c001 must be SKIPPED_COMPLETED; c002 must HALT without retrying deterministic NaN
    out2 = runner.run_matrix(matrix)
    assert fb.calls == ["c001", "c002"]
    assert out2["results"][0]["action"] == "SKIPPED_COMPLETED"
    assert out2["results"][1]["action"] == "HALTED_DETERMINISTIC_NUMERICAL_FAILURE"


def test_hpc_and_remote_ssh_rendering():
    slurm = HpcSchedulerBackend(scheduler="slurm", cpus_per_task=4).render_job_array_script("m.tsv", "cyl", 10)
    assert "#SBATCH --array=1-10" in slurm
    assert "JULIA_PKG_OFFLINE=true" in slurm
    assert "OPENBLAS_NUM_THREADS=1" in slurm
    assert "OMP_NUM_THREADS=1" in slurm

    pbs = HpcSchedulerBackend(scheduler="pbs", cpus_per_task=2).render_job_array_script("m.tsv", "cyl", 5)
    assert "#PBS -J 1-5" in pbs
    assert "JULIA_PKG_OFFLINE=true" in pbs

    ssh_cmd = RemoteSshBackend("lab-box", "/srv/aris-cfd", "/srv/studies/s1").build_remote_launch_command(
        "/srv/studies/s1/c1/case.json", "/srv/studies/s1/c1/attempts/001"
    )
    assert "screen" not in ssh_cmd
    assert "nohup" in ssh_cmd
    assert "exit_code.txt" in ssh_cmd


def test_bootstrap_env_spec_hash_and_secret_masking(tmp_path: Path):
    h = compute_env_spec_hash()
    assert len(h) == 8
    assert _mask_secret("") == "<未配置>"
    assert _mask_secret("sk-1234567890abcdef") == "sk-1...cdef"
    dotenv = tmp_path / ".env"
    _write_dotenv(dotenv, {"GEMINI_API_KEY": "secret-val", "EMPTY": ""})
    loaded = _read_dotenv(dotenv)
    assert loaded == {"GEMINI_API_KEY": "secret-val"}


def test_daily_report_strict_single_page_pdf_and_pptx(tmp_path: Path):
    import fitz
    from pptx import Presentation

    from cfd.reporting.daily_report import generate_daily_bundle

    payload = {
        "date": "2026-12-30",
        "study_name": "二维固定单圆柱基准验证",
        "stage": "W1.5 V&V",
        "protocol_sha256": "abcdef1234567890",
        "scientific_status": "IN_PROGRESS",
        "accomplishments": ["完成 WaterLily v1.13 模板自检", "验证 G0-G5 门禁单元测试全绿"],
        "issues": ["细网格算力耗时评估待补"],
        "resolved": "锁定直径 D 与总力分解公式，堵死半径混用陷阱",
        "next_plan": ["在干净目录跑通粗/中/细三网格 V&V 序列", "确认 Human Gate 2 后启动 Re 扫描"],
    }
    outputs = generate_daily_bundle(payload, tmp_path / "daily")
    assert outputs["pdf"].is_file()
    assert outputs["pptx"].is_file()
    assert outputs["wechat_txt"].is_file()

    with fitz.open(str(outputs["pdf"])) as doc:
        assert doc.page_count == 1
    prs = Presentation(str(outputs["pptx"]))
    assert len(prs.slides) == 1
    txt = outputs["wechat_txt"].read_text(encoding="utf-8")
    for marker in ("1. 今日完成", "2. 遇到问题", "3. 解决情况", "4. 明日计划"):
        assert marker in txt


def test_extract_paper_style_multi_exemplar_corpus(tmp_path: Path):
    import subprocess
    import sys

    from cfd.reporting.daily_report import render_pdf

    corpus = tmp_path / "exemplars"
    corpus.mkdir()
    # One LaTeX exemplar + one PDF exemplar
    (corpus / "pof_sample.tex").write_text(
        r"\documentclass{article}\begin{document}"
        r"\section{Introduction} Flow past bluff bodies governs marine structures. "
        r"\section{Numerical Method} We solve incompressible Navier-Stokes equations. "
        r"\begin{figure}\caption{Wake vorticity.}\end{figure}"
        r"\section{Results} Vortex shedding occurs above Re=47."
        r"\end{document}",
        encoding="utf-8",
    )
    render_pdf({"study_name": "Exemplar Paper", "accomplishments": ["Vortex shedding analysis"]}, corpus / "jfs_sample.pdf")

    out_cache = tmp_path / "cache"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "extract_paper_style.py"), "--corpus", str(corpus), "--out", str(out_cache)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cache_dir = Path(proc.stdout.strip().splitlines()[-1])
    manifest = json.loads((cache_dir / "source_manifest.json").read_text(encoding="utf-8"))
    profile = (cache_dir / "style_profile.md").read_text(encoding="utf-8")
    assert manifest["source_type"] == "style_corpus"
    assert manifest["paper_count"] == 2
    assert "WRITER-SIDE ONLY" in profile

