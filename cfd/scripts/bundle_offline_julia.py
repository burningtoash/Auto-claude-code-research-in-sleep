#!/usr/bin/env python3
"""Stage and package an offline Julia depot for air-gapped HPC compute nodes.

Aligned with skills/shared-references/compute-env-contract.md and ADR-0001/0002:
1. Instantiates and precompiles `cfd/env/julia` into an isolated depot directory.
2. Runs a representative WaterLily v1.13 smoke witness to trigger lazy artifacts.
3. Archives the depot into a portable `.tar.gz` ready to copy onto shared read-only
   HPC storage (`JULIA_PKG_OFFLINE=true`).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
JULIA_ENV = REPO_ROOT / "cfd" / "env" / "julia"


def build_offline_bundle(stage_depot: Path, output_archive: Path, skip_archive: bool = False) -> Path:
    julia_bin = shutil.which("julia")
    if not julia_bin:
        raise RuntimeError("julia executable not found on PATH")

    stage_depot = stage_depot.expanduser().resolve()
    stage_depot.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["JULIA_DEPOT_PATH"] = str(stage_depot)
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"

    steps = [
        [julia_bin, f"--project={JULIA_ENV}", "--startup-file=no", "-e", "using Pkg; Pkg.instantiate(); Pkg.precompile()"],
        [
            julia_bin, f"--project={JULIA_ENV}", "--startup-file=no", "-e",
            "using WaterLily; sim = Simulation((32, 32), (1.0, 0.0), 8.0; T=Float64, ν=8.0/100, body=AutoBody((x,t)->sqrt((x[1]-12)^2+(x[2]-16)^2)-4)); sim_step!(sim, 0.1); println(\"OFFLINE_WITNESS_OK \", pkgversion(WaterLily))",
        ],
    ]
    for cmd in steps:
        proc = subprocess.run(cmd, env=env, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}")

    # Verify cold offline boot before archiving.
    offline_env = env.copy()
    offline_env["JULIA_PKG_OFFLINE"] = "true"
    verify = subprocess.run(
        [
            julia_bin, f"--project={JULIA_ENV}", "--startup-file=no", "-e",
            "using WaterLily; println(\"OFFLINE_COLD_START_OK \", pkgversion(WaterLily))",
        ],
        env=offline_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if verify.returncode != 0 or "OFFLINE_COLD_START_OK" not in verify.stdout:
        raise RuntimeError(f"Offline cold-start check failed: {verify.stderr or verify.stdout}")

    if skip_archive:
        return stage_depot

    output_archive = output_archive.expanduser().resolve()
    output_archive.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output_archive, "w:gz") as tar:
        tar.add(stage_depot, arcname="julia_depot")
    return output_archive


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and verify an offline Julia depot archive for HPC clusters.")
    ap.add_argument("--stage-dir", type=Path, required=True, help="Temporary directory to build isolated depot")
    ap.add_argument("--output", type=Path, default=Path("julia_offline_depot.tar.gz"), help="Output .tar.gz path")
    ap.add_argument("--skip-archive", action="store_true", help="Only stage and verify without tarring")
    args = ap.parse_args()

    out = build_offline_bundle(args.stage_dir, args.output, skip_archive=args.skip_archive)
    print(f"OK: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
