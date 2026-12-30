#!/usr/bin/env python3
"""Cross-platform Compute Backend adapters for ARIS-CFD (Q1A / Q6A / Q16A).

Supports four backend shapes with one uniform interface:
- `local-cpu`: local Julia CPU threads with strict BLAS/OMP=1 anti-oversubscription
- `local-cuda`: local NVIDIA CUDA GPU execution with explicit precision tracking
- `remote-ssh`: direct remote Linux workstation over SSH (no `screen` dependency;
  detached PID + sentinel files + L0/L1/L2 selective fetch)
- `hpc-scheduler`: SLURM and PBS job-array script generator for air-gapped CPU
  clusters (`JULIA_PKG_OFFLINE=true`, node-local writable depot, failure-preserving
  L0/L1 staging, and cluster-relative portable paths)
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_JULIA_ENV = REPO_ROOT / "cfd" / "env" / "julia"
DEFAULT_TEMPLATE = REPO_ROOT / "cfd" / "templates" / "waterlily_2d_fixed.jl"


@dataclass
class AttemptLaunchResult:
    backend: str
    attempt_dir: Path
    exit_code: int
    status: str  # COMPLETED | FAILED | TIMEOUT | SUBMITTED
    remote_job: dict[str, Any] | None = None
    stderr_tail: str = ""


def _base_julia_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["MPLBACKEND"] = "Agg"
    if extra:
        env.update(extra)
    return env


class LocalCpuBackend:
    name = "local-cpu"

    def __init__(
        self,
        julia_env: Path = DEFAULT_JULIA_ENV,
        template: Path = DEFAULT_TEMPLATE,
        threads: int = 4,
    ) -> None:
        self.julia_env = julia_env.resolve()
        self.template = template.resolve()
        self.threads = max(1, int(threads))

    def launch(self, case_json: Path, attempt_dir: Path, timeout_s: float | None = None) -> AttemptLaunchResult:
        julia_bin = shutil.which("julia")
        if not julia_bin:
            raise RuntimeError("julia executable not found on PATH")
        attempt_dir.mkdir(parents=True, exist_ok=True)
        stdout_log = attempt_dir / "solver.stdout.log"
        stderr_log = attempt_dir / "solver.stderr.log"

        cmd = [
            julia_bin,
            f"--project={self.julia_env}",
            "--startup-file=no",
            f"-t{self.threads}",
            str(self.template),
            str(case_json.resolve()),
            str(attempt_dir.resolve()),
        ]
        try:
            proc = subprocess.run(
                cmd,
                env=_base_julia_env(),
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            stdout_log.write_text(proc.stdout or "", encoding="utf-8")
            stderr_log.write_text(proc.stderr or "", encoding="utf-8")
            status = "COMPLETED" if proc.returncode == 0 else "FAILED"
            run_json = attempt_dir / "run.json"
            if run_json.is_file():
                meta = json.loads(run_json.read_text(encoding="utf-8-sig"))
                if meta.get("execution_status") == "TIMEOUT":
                    status = "TIMEOUT"
            return AttemptLaunchResult(
                backend=self.name,
                attempt_dir=attempt_dir,
                exit_code=proc.returncode,
                status=status,
                stderr_tail=(proc.stderr or "")[-600:],
            )
        except subprocess.TimeoutExpired as exc:
            stdout_log.write_text((exc.stdout or "") if isinstance(exc.stdout, str) else "", encoding="utf-8")
            stderr_log.write_text("WALL_CLOCK_TIMEOUT\n", encoding="utf-8")
            return AttemptLaunchResult(
                backend=self.name,
                attempt_dir=attempt_dir,
                exit_code=124,
                status="TIMEOUT",
                stderr_tail="WALL_CLOCK_TIMEOUT",
            )


class LocalCudaBackend(LocalCpuBackend):
    name = "local-cuda"

    def __init__(
        self,
        julia_env: Path = DEFAULT_JULIA_ENV,
        template: Path = DEFAULT_TEMPLATE,
        threads: int = 2,
    ) -> None:
        super().__init__(julia_env=julia_env, template=template, threads=threads)

    def launch(self, case_json: Path, attempt_dir: Path, timeout_s: float | None = None) -> AttemptLaunchResult:
        cfg = json.loads(case_json.read_text(encoding="utf-8-sig"))
        if cfg.get("backend") != "cuda":
            raise ValueError(f"LocalCudaBackend requires case.json backend='cuda', got {cfg.get('backend')!r}")
        return super().launch(case_json=case_json, attempt_dir=attempt_dir, timeout_s=timeout_s)


class RemoteSshBackend:
    """Direct SSH remote workstation backend without `screen` dependency.

    Uses detached `nohup` with explicit `pid.txt` and `exit_code.txt` sentinel
    files so interrupted SSH sessions never lose track of a running Attempt.
    Implements uniform `launch(case_json, attempt_dir)` alongside `poll()` and `fetch_artifacts()`.
    """

    name = "remote-ssh"

    def __init__(
        self,
        ssh_host: str,
        remote_repo_dir: str,
        remote_study_dir: str,
        threads: int = 4,
    ) -> None:
        self.ssh_host = ssh_host
        self.remote_repo_dir = remote_repo_dir.rstrip("/")
        self.remote_study_dir = remote_study_dir.rstrip("/")
        self.threads = max(1, int(threads))

    def _ssh(self, remote_cmd: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
        ssh_bin = shutil.which("ssh")
        if not ssh_bin:
            raise RuntimeError("ssh executable not found on PATH")
        return subprocess.run(
            [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", self.ssh_host, remote_cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _scp_to_remote(self, local_path: Path, remote_path: str) -> None:
        scp_bin = shutil.which("scp")
        if not scp_bin:
            raise RuntimeError("scp executable not found on PATH")
        proc = subprocess.run(
            [scp_bin, "-q", str(local_path), f"{self.ssh_host}:{remote_path}"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"scp upload failed: {proc.stderr}")

    def build_remote_launch_command(self, remote_case_json: str, remote_attempt_dir: str) -> str:
        julia_env = f"{self.remote_repo_dir}/cfd/env/julia"
        template = f"{self.remote_repo_dir}/cfd/templates/waterlily_2d_fixed.jl"
        inner = (
            f"OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 MPLBACKEND=Agg "
            f"julia --project={shlex.quote(julia_env)} --startup-file=no -t{self.threads} "
            f"{shlex.quote(template)} {shlex.quote(remote_case_json)} {shlex.quote(remote_attempt_dir)} "
            f"> {shlex.quote(remote_attempt_dir + '/solver.stdout.log')} "
            f"2> {shlex.quote(remote_attempt_dir + '/solver.stderr.log')}; "
            f"echo $? > {shlex.quote(remote_attempt_dir + '/exit_code.txt')}"
        )
        return (
            f"mkdir -p {shlex.quote(remote_attempt_dir)} && "
            f"nohup bash -lc {shlex.quote(inner)} >/dev/null 2>&1 & "
            f"PID=$!; echo $PID > {shlex.quote(remote_attempt_dir + '/pid.txt')}; echo $PID"
        )

    def launch(self, case_json: Path, attempt_dir: Path, timeout_s: float | None = None) -> AttemptLaunchResult:
        del timeout_s  # detached remote execution tracks wall budget inside case.json
        case_id = attempt_dir.parents[1].name if len(attempt_dir.parents) >= 2 else "case"
        rel_attempt_id = f"cases/{case_id}/attempts/{attempt_dir.name}"
        return self.launch_detached(case_json, attempt_dir, rel_attempt_id)

    def launch_detached(self, case_json: Path, attempt_dir: Path, rel_attempt_id: str) -> AttemptLaunchResult:
        attempt_dir.mkdir(parents=True, exist_ok=True)
        remote_attempt = f"{self.remote_study_dir}/{rel_attempt_id}"
        remote_case = f"{remote_attempt}/case.json"

        mk = self._ssh(f"mkdir -p {shlex.quote(remote_attempt)}")
        if mk.returncode != 0:
            return AttemptLaunchResult(self.name, attempt_dir, mk.returncode, "FAILED", stderr_tail=mk.stderr[-400:])

        self._scp_to_remote(case_json, remote_case)
        cmd = self.build_remote_launch_command(remote_case, remote_attempt)
        proc = self._ssh(cmd)
        if proc.returncode != 0:
            return AttemptLaunchResult(self.name, attempt_dir, proc.returncode, "FAILED", stderr_tail=proc.stderr[-400:])

        pid_str = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        job_info = {
            "backend": self.name,
            "ssh_host": self.ssh_host,
            "remote_attempt_dir": remote_attempt,
            "pid": pid_str,
        }
        (attempt_dir / "remote_job.json").write_text(json.dumps(job_info, indent=2) + "\n", encoding="utf-8")
        return AttemptLaunchResult(self.name, attempt_dir, 0, "SUBMITTED", remote_job=job_info)

    def poll(self, attempt_dir: Path) -> dict[str, Any]:
        job = json.loads((attempt_dir / "remote_job.json").read_text(encoding="utf-8-sig"))
        rdir = job["remote_attempt_dir"]
        pid = job["pid"]
        check_cmd = (
            f"if [ -f {shlex.quote(rdir + '/exit_code.txt')} ]; then "
            f"echo DONE:$(cat {shlex.quote(rdir + '/exit_code.txt')}); "
            f"elif [ -n {shlex.quote(pid)} ] && kill -0 {shlex.quote(pid)} 2>/dev/null; then "
            f"echo RUNNING; else echo LOST; fi"
        )
        proc = self._ssh(check_cmd)
        raw = proc.stdout.strip()
        if raw.startswith("DONE:"):
            code = int(raw.split(":", 1)[1].strip())
            return {"state": "COMPLETED" if code == 0 else "FAILED", "exit_code": code}
        if raw == "RUNNING":
            return {"state": "RUNNING", "exit_code": None}
        return {"state": "LOST", "exit_code": None, "detail": proc.stderr.strip()}

    def fetch_artifacts(self, attempt_dir: Path, tiers: tuple[str, ...] = ("L0", "L1")) -> list[str]:
        """Selectively pull L0/L1/L2 artifacts without touching heavy L3/L4 node-local data."""
        job = json.loads((attempt_dir / "remote_job.json").read_text(encoding="utf-8-sig"))
        rdir = job["remote_attempt_dir"]
        scp_bin = shutil.which("scp")
        if not scp_bin:
            raise RuntimeError("scp executable not found on PATH")

        tier_files: dict[str, list[str]] = {
            "L0": ["run.json", "metrics.json", "vv_report.json", "solver.stdout.log", "solver.stderr.log"],
            "L1": ["forces.csv"],
            "L2": ["fields_L2"],
        }
        pulled: list[str] = []
        for tier in tiers:
            for item in tier_files.get(tier, []):
                src = f"{self.ssh_host}:{rdir}/{item}"
                flags = ["-r", "-q"] if item == "fields_L2" else ["-q"]
                proc = subprocess.run([scp_bin, *flags, src, str(attempt_dir)], capture_output=True, text=True, check=False)
                if proc.returncode == 0:
                    pulled.append(item)
        return pulled


class HpcSchedulerBackend:
    """SLURM / PBS Job-Array script generator for air-gapped 800-900 core CPU clusters."""

    name = "hpc-scheduler"

    def __init__(
        self,
        scheduler: str = "slurm",
        partition: str = "cpu",
        cpus_per_task: int = 2,
        mem_per_cpu: str = "4G",
        walltime: str = "04:00:00",
        shared_julia_depot: str = "/shared/aris_cfd/julia_depot",
        remote_repo_dir: str = "/shared/aris_cfd/repo",
    ) -> None:
        if scheduler not in ("slurm", "pbs"):
            raise ValueError("scheduler must be 'slurm' or 'pbs'")
        self.scheduler = scheduler
        self.partition = partition
        self.cpus_per_task = max(1, int(cpus_per_task))
        self.mem_per_cpu = mem_per_cpu
        self.walltime = walltime
        self.shared_julia_depot = shared_julia_depot.rstrip("/")
        self.remote_repo_dir = remote_repo_dir.rstrip("/")

    def render_job_array_script(self, manifest_rel_path: str, batch_name: str, num_cases: int) -> str:
        if num_cases < 1:
            raise ValueError("num_cases must be >= 1")
        if self.scheduler == "slurm":
            header = "\n".join([
                "#!/usr/bin/env bash",
                f"#SBATCH --job-name={batch_name}",
                f"#SBATCH --partition={self.partition}",
                f"#SBATCH --array=1-{num_cases}",
                f"#SBATCH --cpus-per-task={self.cpus_per_task}",
                f"#SBATCH --mem-per-cpu={self.mem_per_cpu}",
                f"#SBATCH --time={self.walltime}",
                f"#SBATCH --output=logs/{batch_name}_%A_%a.out",
                f"#SBATCH --error=logs/{batch_name}_%A_%a.err",
            ])
            idx_var = "${SLURM_ARRAY_TASK_ID}"
        else:
            header = "\n".join([
                "#!/usr/bin/env bash",
                f"#PBS -N {batch_name}",
                f"#PBS -q {self.partition}",
                f"#PBS -J 1-{num_cases}",
                f"#PBS -l select=1:ncpus={self.cpus_per_task}:mem={self.mem_per_cpu}",
                f"#PBS -l walltime={self.walltime}",
                f"#PBS -o logs/{batch_name}.out",
                f"#PBS -e logs/{batch_name}.err",
            ])
            idx_var = "${PBS_ARRAY_INDEX}"

        body = f"""
set -euo pipefail

# Portable cluster-relative resolution: submit from Study root or pass STUDY_ROOT
STUDY_ROOT="${{STUDY_ROOT:-$(pwd)}}"
ARIS_REPO="${{ARIS_REPO:-{self.remote_repo_dir}}}"
SHARED_DEPOT="${{SHARED_JULIA_DEPOT:-{self.shared_julia_depot}}}"
MANIFEST_PATH="$STUDY_ROOT/{manifest_rel_path.lstrip('/')}"

# Prevent thread oversubscription on multi-core CPU nodes
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
export MPLBACKEND=Agg

# Offline air-gapped Julia depot: node-local writable layer + shared read-only depot
export JULIA_PKG_OFFLINE=true
LOCAL_DEPOT="${{TMPDIR:-/tmp}}/julia_depot_${{USER:-cfd}}_$$"
mkdir -p "$LOCAL_DEPOT"
export JULIA_DEPOT_PATH="$LOCAL_DEPOT:$SHARED_DEPOT"

TASK_IDX="{idx_var}"
LINE=$(sed -n "${{TASK_IDX}}p" "$MANIFEST_PATH" | tr -d '\\r')
CASE_REL=$(echo "$LINE" | cut -f1)
ATTEMPT_REL=$(echo "$LINE" | cut -f2)
CASE_JSON="$STUDY_ROOT/$CASE_REL"
ATTEMPT_DIR="$STUDY_ROOT/$ATTEMPT_REL"

# Write high-frequency I/O on node-local scratch first, then ALWAYS stage L0/L1 back
NODE_WORK="${{TMPDIR:-/tmp}}/aris_cfd_task_${{TASK_IDX}}_$$"
mkdir -p "$NODE_WORK" "$ATTEMPT_DIR"

stage_back() {{
  [ -f "$NODE_WORK/run.json" ] && cp -f "$NODE_WORK/run.json" "$ATTEMPT_DIR/"
  [ -f "$NODE_WORK/forces.csv" ] && cp -f "$NODE_WORK/forces.csv" "$ATTEMPT_DIR/"
  [ -f "$NODE_WORK/solver.stdout.log" ] && cp -f "$NODE_WORK/solver.stdout.log" "$ATTEMPT_DIR/"
  [ -f "$NODE_WORK/solver.stderr.log" ] && cp -f "$NODE_WORK/solver.stderr.log" "$ATTEMPT_DIR/"
  rm -rf "$NODE_WORK" "$LOCAL_DEPOT"
}}
trap stage_back EXIT

set +e
julia --project="$ARIS_REPO/cfd/env/julia" \\
  --startup-file=no \\
  -t{self.cpus_per_task} \\
  "$ARIS_REPO/cfd/templates/waterlily_2d_fixed.jl" \\
  "$CASE_JSON" "$NODE_WORK" \\
  > "$NODE_WORK/solver.stdout.log" 2> "$NODE_WORK/solver.stderr.log"
SOLVER_RC=$?
set -e

exit $SOLVER_RC
"""
        return header + "\n" + body.lstrip("\n")
