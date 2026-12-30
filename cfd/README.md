# ARIS-CFD (`cfd-waterlily` Branch)

Domain adaptation of ARIS for **WaterLily v1.13+ 2D/3D bluff-body CFD and FSI research**, preserving upstream ARIS syncability (`main`) while embedding deterministic numerical Verification Gates (`G0–G5`) and full Windows/Linux remote portability.

- **Domain Glossary**: [GLOSSARY.md](../GLOSSARY.md)
- **Architecture Decision Records**: [docs/adr/](../docs/adr/)

## Quick Start on Any Machine (Windows or Linux)

### 1. Clone Tool Repo (Once per Machine)

```bash
git clone -b cfd-waterlily https://github.com/burningtoash/Auto-claude-code-research-in-sleep.git aris-cfd
cd aris-cfd
julia --project=cfd/env/julia --startup-file=no -e "using Pkg; Pkg.instantiate(); Pkg.precompile()"
```

### 2. Mount Curated `cfd-core` Skills into a Clean Study Workspace

**Windows (PowerShell 5.1+):**
```powershell
mkdir D:\studies\s001_fixed_cylinder
powershell -ExecutionPolicy Bypass -File D:\aris-cfd\tools\install_aris.ps1 D:\studies\s001_fixed_cylinder -Platform codex -Groups cfd-core -Quiet
```

**Linux / Remote Workstation (Bash):**
```bash
mkdir -p ~/studies/s001_fixed_cylinder
bash ~/aris-cfd/tools/install_aris_codex.sh ~/studies/s001_fixed_cylinder --groups cfd-core --quiet
```

This mounts ONLY the 8 `cfd-core` skills plus their required upstream literature, wiki, audit, and writing dependencies (filtering out patents, grants, ML interview guides, W&B, and cloud-GPU rental skills).

### 3. Run Interactive Machine & Reviewer Bootstrap

```bash
python /path/to/aris-cfd/cfd/scripts/bootstrap.py --study-dir /path/to/study
```

- Local desktop default: `Codex CLI` executor + `antigravity-exec` (`agy`) cross-family reviewer (zero extra API cost).
- Headless remote Linux machine: switches `.aris/reviewer.json` to `gemini-review` Direct API or `llm-chat` (OpenAI-compatible HTTP API) with secrets stored exclusively in untracked `.env` (`chmod 600` on Linux).

### 4. Air-Gapped 800–900 Core HPC Cluster Preparation

```bash
# On a compatible online Linux build node:
python cfd/scripts/bundle_offline_julia.py --stage-dir /tmp/jl_stage --output julia_offline_depot.tar.gz

# Export SLURM or PBS Job-Array scripts after G0-G5 PASS + Human Gate 2 approval:
PYTHONPATH=/path/to/aris-cfd python /path/to/aris-cfd/cfd/engine/batch.py /path/to/study \
  --protocol /path/to/study/vv/approved_numerical_protocol.json \
  --benchmark /path/to/aris-cfd/cfd/benchmarks/B1_fixed_cylinder_Re100 \
  --matrix /path/to/study/case_matrix.csv --export-hpc slurm
```
