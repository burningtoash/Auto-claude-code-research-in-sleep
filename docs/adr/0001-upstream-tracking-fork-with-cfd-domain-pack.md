# Upstream-Tracking Fork with CFD Domain Pack and Workspace Separation

Status: accepted

We keep `burningtoash/Auto-claude-code-research-in-sleep`'s `main` branch synced with upstream ARIS, develop all CFD/WaterLily adaptations on a dedicated `cfd-waterlily` branch as an additive domain skill pack with dedicated selective-install groups, and strictly separate the reusable skill/tool repository from per-Study research workspaces.

## Considered Options

- **Rewrite fork in place as a standalone CFD-only repo**: cleaner at first glance, but forfeits upstream fixes to cross-model review bridges, citation audits, and cross-platform Windows/Linux installers.
- **Monorepo combining skills and study data**: simpler initial pathing, but large CFD outputs pollute git history and block lab-mate reuse and remote migration.

## Consequences

- Upstream ML, patent, and unrelated skills remain in the tool repo, but never enter a Study workspace because selective installation (`install_aris.ps1` / `install_aris_codex.sh`) mounts only the CFD-relevant groups.
- Tool repositories must contain zero study-specific simulation outputs and zero machine-local absolute paths, so any Windows or Linux remote machine can clone and bootstrap cleanly.
