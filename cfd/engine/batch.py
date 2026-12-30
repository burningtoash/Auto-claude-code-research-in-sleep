#!/usr/bin/env python3
"""Fail-closed, resumable Production Batch orchestrator for ARIS-CFD.

Enforces ADR-0002 & Human Gate 2:
- Refuses to launch ANY formal Case unless `approved_numerical_protocol.json`
  verifies BOTH `protocol_sha256` & `evidence_sha256`, matches the active
  Benchmark SHA-256, has `scientific_status == "PASS"`, and has exact boolean
  `human_release_approved is True`.
- Evaluates formal Production Cases with `mode="production"` (G0/G1/G2) so
  non-benchmark Re cases are never judged against Re=100 B1 reference numbers.
- Binds every Attempt to an immutable `case_sha256` + `case_snapshot.json`;
  skips a Case on resume ONLY when a matching `case_sha256` Attempt has
  `vv_report.json` with `scientific_status == "PASS"`.
- Re-evaluates completed-but-unverified Attempts (e.g., returned from HPC/SSH)
  before deciding whether to skip or run.
- Honors `role` column (`production` vs `benchmark`/`verification`).
- Emits aggregate `scientific_status` in `study_state.json` for W2 readiness.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cfd.engine.backends import (
    HpcSchedulerBackend,
    LocalCpuBackend,
    LocalCudaBackend,
    RemoteSshBackend,
)
from cfd.engine.verifiers import canonical_hash, run_single_attempt_gates, verify_protocol_for_batch

ALLOWED_ROLES = {"production", "benchmark", "verification"}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_case_matrix(matrix_csv: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with matrix_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            role = (row.get("role") or "production").strip().lower()
            if role not in ALLOWED_ROLES:
                raise ValueError(f"Unknown case role {role!r} for case_id={row.get('case_id')!r}; allowed: {sorted(ALLOWED_ROLES)}")
            row["role"] = role
            rows.append(dict(row))
    if not rows:
        raise ValueError(f"Empty case matrix: {matrix_csv}")
    return rows


def materialize_case_spec(row: dict[str, Any], protocol_record: dict[str, Any]) -> dict[str, Any]:
    core = protocol_record["core_spec"]
    dom = core["domain_D"]
    base_spec = {
        "case_id": str(row["case_id"]),
        "role": str(row.get("role") or "production"),
        "protocol_sha256": protocol_record["protocol_sha256"],
        "geometry": str(row.get("geometry") or core["geometry"]),
        "reynolds_number": float(row["reynolds_number"]),
        "cells_per_diameter": float(core["characteristic_length_D"]),
        "domain_upstream_D": float(dom["upstream"]),
        "domain_downstream_D": float(dom["downstream"]),
        "domain_height_D": float(dom["height"]),
        "u_inf": float(row.get("u_inf") or 1.0),
        "dt_max": float(core["dt_max_cap"]),
        "poisson_tol": float(core["poisson_tol"]),
        "poisson_itmx": int(core["poisson_itmx"]),
        "t_end": float(row.get("t_end") or 260.0),
        "perturb_amp": float(row.get("perturb_amp") or 0.01),
        "backend": str(core["backend"]),
        "precision": str(core["precision"]),
        "wall_clock_budget_seconds": float(row.get("wall_clock_budget_seconds") or 0.0),
    }
    base_spec["case_sha256"] = canonical_hash(base_spec)
    return base_spec


def reserve_next_attempt_dir(case_dir: Path, spec: dict[str, Any]) -> Path:
    attempts_root = case_dir / "attempts"
    attempts_root.mkdir(parents=True, exist_ok=True)
    existing = sorted(
        int(p.name) for p in attempts_root.iterdir() if p.is_dir() and p.name.isdigit()
    )
    nxt = (existing[-1] + 1) if existing else 1
    att_dir = attempts_root / f"{nxt:03d}"
    att_dir.mkdir(parents=True, exist_ok=False)
    _atomic_write_json(att_dir / "case_snapshot.json", spec)
    return att_dir


def _attempt_case_sha(att_dir: Path) -> str:
    snap = att_dir / "case_snapshot.json"
    if snap.is_file():
        return str(json.loads(snap.read_text(encoding="utf-8-sig")).get("case_sha256", ""))
    run_path = att_dir / "run.json"
    if run_path.is_file():
        return str(json.loads(run_path.read_text(encoding="utf-8-sig")).get("case_sha256", ""))
    return ""


def find_matching_attempts(case_dir: Path, expected_case_sha: str) -> list[Path]:
    attempts_root = case_dir / "attempts"
    if not attempts_root.is_dir():
        return []
    matched: list[Path] = []
    for att in sorted(p for p in attempts_root.iterdir() if p.is_dir()):
        if _attempt_case_sha(att) == expected_case_sha:
            matched.append(att)
    return matched


def latest_validated_attempt(case_dir: Path, expected_case_sha: str | None = None) -> Path | None:
    attempts_root = case_dir / "attempts"
    if not attempts_root.is_dir():
        return None
    for att in sorted((p for p in attempts_root.iterdir() if p.is_dir()), reverse=True):
        if expected_case_sha is not None and _attempt_case_sha(att) != expected_case_sha:
            continue
        run_path = att / "run.json"
        vv_path = att / "vv_report.json"
        if not (run_path.is_file() and vv_path.is_file() and (att / "forces.csv").is_file()):
            continue
        run_meta = json.loads(run_path.read_text(encoding="utf-8-sig"))
        vv_rep = json.loads(vv_path.read_text(encoding="utf-8-sig"))
        if run_meta.get("execution_status") == "COMPLETED" and vv_rep.get("scientific_status") == "PASS":
            return att
    return None


def rebuild_study_state(
    study_dir: Path,
    protocol_path: Path,
    benchmark_dir: Path | None = None,
) -> dict[str, Any]:
    """Reconstruct authoritative `study_state.json` atomically from disk artifacts."""
    ok, msg, proto = verify_protocol_for_batch(protocol_path, benchmark_dir=benchmark_dir)
    cases_root = study_dir / "cases"
    case_summaries: dict[str, Any] = {}
    prod_statuses: list[str] = []

    if cases_root.is_dir():
        for case_dir in sorted(p for p in cases_root.iterdir() if p.is_dir()):
            case_id = case_dir.name
            active_spec = json.loads((case_dir / "case.json").read_text(encoding="utf-8-sig")) if (case_dir / "case.json").is_file() else {}
            active_sha = str(active_spec.get("case_sha256", ""))
            attempts_info: list[dict[str, Any]] = []
            valid_attempt: str | None = None
            latest_matching_status = "PENDING"

            attempts_root = case_dir / "attempts"
            if attempts_root.is_dir():
                for att in sorted(p for p in attempts_root.iterdir() if p.is_dir()):
                    run_meta = json.loads((att / "run.json").read_text(encoding="utf-8-sig")) if (att / "run.json").is_file() else {}
                    vv_rep = json.loads((att / "vv_report.json").read_text(encoding="utf-8-sig")) if (att / "vv_report.json").is_file() else {}
                    att_sha = _attempt_case_sha(att)
                    matches_active = (not active_sha) or (att_sha == active_sha)
                    info = {
                        "attempt": att.name,
                        "case_sha256": att_sha,
                        "matches_active_case": matches_active,
                        "execution_status": run_meta.get("execution_status", "RESERVED" if (att / "hpc_reserved.json").is_file() else ("SUBMITTED" if (att / "remote_job.json").is_file() else "PENDING")),
                        "performance_status": run_meta.get("performance_status", "UNKNOWN"),
                        "scientific_status": vv_rep.get("scientific_status", "UNVERIFIED"),
                        "failure_code": run_meta.get("failure_code", ""),
                    }
                    attempts_info.append(info)
                    if matches_active:
                        latest_matching_status = info["scientific_status"]
                        if info["execution_status"] == "COMPLETED" and info["scientific_status"] == "PASS" and (att / "forces.csv").is_file():
                            valid_attempt = att.name

            case_status = "PASS" if valid_attempt else ("FAIL" if latest_matching_status == "FAIL" else "INCOMPLETE")
            prod_statuses.append(case_status)
            case_summaries[case_id] = {
                "case_sha256": active_sha,
                "valid_attempt": valid_attempt,
                "scientific_status": case_status,
                "attempt_count": len(attempts_info),
                "attempts": attempts_info,
            }

    if not ok:
        agg_status = "FAIL"
    elif not prod_statuses:
        agg_status = "INCOMPLETE"
    elif all(s == "PASS" for s in prod_statuses):
        agg_status = "PASS"
    elif any(s == "FAIL" for s in prod_statuses):
        agg_status = "FAIL"
    else:
        agg_status = "INCOMPLETE"

    state = {
        "schema_version": "1.1",
        "updated_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "protocol_ready": ok,
        "protocol_message": msg,
        "protocol_sha256": proto["protocol_sha256"] if proto else None,
        "scientific_status": agg_status,
        "cases": case_summaries,
    }
    _atomic_write_json(study_dir / "study_state.json", state)
    return state


class ProductionBatchRunner:
    def __init__(
        self,
        study_dir: Path,
        protocol_path: Path,
        benchmark_dir: Path,
        backend: Any | None = None,
    ) -> None:
        self.study_dir = study_dir.resolve()
        self.protocol_path = protocol_path.resolve()
        self.benchmark_dir = benchmark_dir.resolve()
        self.backend = backend

    def _resolve_backend(self, proto: dict[str, Any]) -> Any:
        if self.backend is not None:
            return self.backend
        bname = proto["core_spec"].get("backend", "cpu")
        if bname == "cuda":
            return LocalCudaBackend()
        return LocalCpuBackend()

    def _evaluate_existing_matching_attempts(
        self,
        case_dir: Path,
        case_sha: str,
        run_gates: bool,
    ) -> tuple[str | None, dict[str, Any] | None]:
        """Inspect matching attempts for resume eligibility & re-verify unverified completions."""
        matching = find_matching_attempts(case_dir, case_sha)
        # Re-verify any completed matching attempt lacking vv_report.json (e.g., returned from HPC/SSH)
        if run_gates:
            for att in matching:
                if (att / "run.json").is_file() and not (att / "vv_report.json").is_file():
                    meta = json.loads((att / "run.json").read_text(encoding="utf-8-sig"))
                    if meta.get("execution_status") in ("COMPLETED", "TIMEOUT", "FAILED_NUMERICAL"):
                        run_single_attempt_gates(att, self.benchmark_dir, mode="production")

        valid = latest_validated_attempt(case_dir, expected_case_sha=case_sha)
        if valid is not None:
            return "SKIPPED_COMPLETED", {"attempt": valid.name, "scientific_status": "PASS"}

        if matching:
            last = matching[-1]
            if (last / "run.json").is_file():
                prev_meta = json.loads((last / "run.json").read_text(encoding="utf-8-sig"))
                if prev_meta.get("execution_status") == "FAILED_NUMERICAL":
                    return "HALTED_DETERMINISTIC_NUMERICAL_FAILURE", {
                        "attempt": last.name,
                        "failure_code": prev_meta.get("failure_code", ""),
                    }
            elif (last / "remote_job.json").is_file() or (last / "hpc_reserved.json").is_file():
                return "IN_FLIGHT_OR_RESERVED", {"attempt": last.name}
        return None, None

    def run_matrix(self, matrix_csv: Path, run_gates: bool = True) -> dict[str, Any]:
        ok, msg, proto = verify_protocol_for_batch(self.protocol_path, benchmark_dir=self.benchmark_dir)
        if not ok or proto is None:
            raise PermissionError(f"Production Batch BLOCKED: {msg}")

        rows = load_case_matrix(matrix_csv)
        backend = self._resolve_backend(proto)
        results: list[dict[str, Any]] = []

        for row in rows:
            if row["role"] != "production":
                results.append({"case_id": row["case_id"], "action": "SKIPPED_NON_PRODUCTION_ROLE", "role": row["role"]})
                continue

            spec = materialize_case_spec(row, proto)
            case_id = spec["case_id"]
            case_sha = spec["case_sha256"]
            case_dir = self.study_dir / "cases" / case_id
            case_dir.mkdir(parents=True, exist_ok=True)

            action, info = self._evaluate_existing_matching_attempts(case_dir, case_sha, run_gates=run_gates)
            _atomic_write_json(case_dir / "case.json", spec)
            if action is not None:
                results.append({"case_id": case_id, "action": action, **(info or {})})
                continue

            att_dir = reserve_next_attempt_dir(case_dir, spec)
            launch_res = backend.launch(att_dir / "case_snapshot.json", att_dir)
            entry: dict[str, Any] = {
                "case_id": case_id,
                "action": launch_res.status,
                "attempt": att_dir.name,
                "exit_code": launch_res.exit_code,
            }
            if run_gates and launch_res.status != "SUBMITTED" and (att_dir / "run.json").is_file():
                rep = run_single_attempt_gates(att_dir, self.benchmark_dir, mode="production")
                entry["scientific_status"] = rep["scientific_status"]
                entry["performance_status"] = rep["performance_status"]
            results.append(entry)
            rebuild_study_state(self.study_dir, self.protocol_path, benchmark_dir=self.benchmark_dir)

        final_state = rebuild_study_state(self.study_dir, self.protocol_path, benchmark_dir=self.benchmark_dir)
        return {"results": results, "study_state": final_state}

    def reconcile_remote(self, backend: RemoteSshBackend, tiers: tuple[str, ...] = ("L0", "L1")) -> dict[str, Any]:
        """Poll detached SSH attempts, fetch L0/L1 artifacts on finish, and run production gates."""
        updates: list[dict[str, Any]] = []
        cases_root = self.study_dir / "cases"
        if cases_root.is_dir():
            for case_dir in sorted(p for p in cases_root.iterdir() if p.is_dir()):
                attempts_root = case_dir / "attempts"
                if not attempts_root.is_dir():
                    continue
                for att in sorted(p for p in attempts_root.iterdir() if p.is_dir()):
                    if not (att / "remote_job.json").is_file() or (att / "vv_report.json").is_file():
                        continue
                    poll_res = backend.poll(att)
                    rec: dict[str, Any] = {"case_id": case_dir.name, "attempt": att.name, **poll_res}
                    if poll_res["state"] in ("COMPLETED", "FAILED"):
                        pulled = backend.fetch_artifacts(att, tiers=tiers)
                        rec["pulled"] = pulled
                        if (att / "run.json").is_file():
                            rep = run_single_attempt_gates(att, self.benchmark_dir, mode="production")
                            rec["scientific_status"] = rep["scientific_status"]
                    updates.append(rec)
        state = rebuild_study_state(self.study_dir, self.protocol_path, benchmark_dir=self.benchmark_dir)
        return {"updates": updates, "study_state": state}

    def export_hpc_bundle(self, matrix_csv: Path, scheduler: str = "slurm", batch_name: str = "cfd_batch") -> Path:
        ok, msg, proto = verify_protocol_for_batch(self.protocol_path, benchmark_dir=self.benchmark_dir)
        if not ok or proto is None:
            raise PermissionError(f"HPC Export BLOCKED: {msg}")
        rows = load_case_matrix(matrix_csv)
        hpc_dir = self.study_dir / "hpc_submit"
        hpc_dir.mkdir(parents=True, exist_ok=True)
        manifest_lines: list[str] = []

        for row in rows:
            if row["role"] != "production":
                continue
            spec = materialize_case_spec(row, proto)
            case_dir = self.study_dir / "cases" / spec["case_id"]
            case_dir.mkdir(parents=True, exist_ok=True)
            action, _ = self._evaluate_existing_matching_attempts(case_dir, spec["case_sha256"], run_gates=True)
            _atomic_write_json(case_dir / "case.json", spec)
            if action is not None:
                continue

            att_dir = reserve_next_attempt_dir(case_dir, spec)
            _atomic_write_json(att_dir / "hpc_reserved.json", {"scheduler": scheduler, "batch_name": batch_name})
            rel_case = (att_dir / "case_snapshot.json").relative_to(self.study_dir).as_posix()
            rel_att = att_dir.relative_to(self.study_dir).as_posix()
            manifest_lines.append(f"{rel_case}\t{rel_att}")

        if not manifest_lines:
            raise ValueError("No eligible pending production cases to export for HPC submission.")

        manifest_path = hpc_dir / f"{batch_name}_manifest.tsv"
        manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8", newline="\n")
        manifest_rel = manifest_path.relative_to(self.study_dir).as_posix()
        hpc = HpcSchedulerBackend(scheduler=scheduler)
        script_text = hpc.render_job_array_script(manifest_rel, batch_name, len(manifest_lines))
        script_path = hpc_dir / f"submit_{scheduler}.sh"
        script_path.write_text(script_text, encoding="utf-8", newline="\n")
        rebuild_study_state(self.study_dir, self.protocol_path, benchmark_dir=self.benchmark_dir)
        return script_path


def main() -> int:
    ap = argparse.ArgumentParser(description="Fail-closed resumable Production Batch runner.")
    ap.add_argument("study_dir", type=Path)
    ap.add_argument("--protocol", type=Path, required=True)
    ap.add_argument("--benchmark", type=Path, required=True)
    ap.add_argument("--matrix", type=Path, default=None)
    ap.add_argument("--backend", choices=["auto", "local-cpu", "local-cuda", "remote-ssh"], default="auto")
    ap.add_argument("--ssh-host", default=None)
    ap.add_argument("--remote-repo-dir", default=None)
    ap.add_argument("--remote-study-dir", default=None)
    ap.add_argument("--poll-remote", action="store_true")
    ap.add_argument("--export-hpc", choices=["slurm", "pbs"], default=None)
    args = ap.parse_args()

    backend_obj: Any = None
    if args.backend == "local-cpu":
        backend_obj = LocalCpuBackend()
    elif args.backend == "local-cuda":
        backend_obj = LocalCudaBackend()
    elif args.backend == "remote-ssh" or args.poll_remote:
        if not (args.ssh_host and args.remote_repo_dir and args.remote_study_dir):
            ap.error("--ssh-host, --remote-repo-dir, and --remote-study-dir are required for remote-ssh / --poll-remote")
        backend_obj = RemoteSshBackend(args.ssh_host, args.remote_repo_dir, args.remote_study_dir)

    runner = ProductionBatchRunner(args.study_dir, args.protocol, args.benchmark, backend=backend_obj)
    if args.poll_remote:
        out = runner.reconcile_remote(backend_obj)
        print(json.dumps(out["updates"], indent=2))
        return 0
    if args.matrix is None:
        ap.error("--matrix is required unless --poll-remote is set")
    if args.export_hpc:
        script = runner.export_hpc_bundle(args.matrix, scheduler=args.export_hpc)
        print(f"HPC_SCRIPT_WRITTEN {script}")
        return 0
    out = runner.run_matrix(args.matrix)
    print(json.dumps(out["results"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
