#!/usr/bin/env python3
"""Cross-platform interactive setup and migration bootstrapper for ARIS-CFD.

Guides the user (Windows or Linux, local desktop or headless remote machine) to:
1. Configure untracked credentials (.env) with masked display and strict permissions.
2. Write project-level reviewer routing (.aris/reviewer.json) matching ADR-0003.
3. Optionally configure Codex MCP bridge for local `antigravity-exec` or HTTP API.
4. Run toolchain, Julia/WaterLily, CUDA, Python, and reviewer connectivity checks.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_SPEC_PATH = REPO_ROOT / "cfd" / "env" / "env-spec.yaml"
JULIA_ENV_DIR = REPO_ROOT / "cfd" / "env" / "julia"

REQUIRED_PY_PKGS = [
    "numpy",
    "scipy",
    "matplotlib",
    "pandas",
    "yaml",
    "reportlab",
    "pptx",
    "fitz",
    "requests",
]


def _clean_input(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
        val = val[1:-1].strip()
    return val


def _mask_secret(value: str) -> str:
    if not value:
        return "<未配置>"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _read_dotenv(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = _clean_input(v)
    return data


def _write_dotenv(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# ARIS-CFD local secrets & machine overrides (NEVER commit to Git)",
    ]
    for k, v in sorted(values.items()):
        if v:
            safe = v.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{k}="{safe}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if os.name != "nt":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _prompt(label: str, current: str = "", secret: bool = False) -> str:
    shown = _mask_secret(current) if secret else (current or "<未配置>")
    prompt_text = f"  {label} [当前: {shown}] (回车保留): "
    raw = getpass.getpass(prompt_text) if secret else input(prompt_text)
    cleaned = _clean_input(raw)
    return cleaned if cleaned else current


def _ensure_gitignore(project_root: Path) -> None:
    gi = project_root / ".gitignore"
    required = [
        ".env",
        ".aris/local.json",
        ".aris/reviewer.json",
        "cases/*/attempts/*/fields_L3/",
        "cases/*/attempts/*/checkpoints_L4/",
    ]
    existing = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    missing = [item for item in required if item not in existing]
    if missing:
        with gi.open("a", encoding="utf-8") as fh:
            if existing and existing[-1].strip():
                fh.write("\n")
            fh.write("# ARIS-CFD local secrets & heavy L3/L4 outputs\n")
            for item in missing:
                fh.write(item + "\n")


def compute_env_spec_hash(spec_path: Path = ENV_SPEC_PATH) -> str:
    import yaml

    parsed = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def _find_cmd(*candidates: str) -> str | None:
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return found
    return None


def run_environment_checks(study_dir: Path | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "env_spec_hash": None,
        "tools": {},
        "python_packages": {},
        "julia_waterlily": {"ok": False, "version": None, "cuda_functional": False, "error": None},
        "reviewer_config": None,
        "ok": True,
    }

    try:
        report["env_spec_hash"] = compute_env_spec_hash()
    except Exception as exc:
        report["env_spec_hash"] = f"ERROR: {exc}"
        report["ok"] = False

    for tool, cands in {
        "git": ("git",),
        "julia": ("julia",),
        "codex": ("codex.cmd", "codex"),
        "agy": ("agy.exe", "agy"),
        "ssh": ("ssh",),
        "nvidia-smi": ("nvidia-smi",),
    }.items():
        report["tools"][tool] = _find_cmd(*cands)

    for pkg in REQUIRED_PY_PKGS:
        present = bool(importlib.util.find_spec(pkg))
        report["python_packages"][pkg] = present
        if not present:
            report["ok"] = False

    julia_bin = report["tools"]["julia"]
    if julia_bin and (JULIA_ENV_DIR / "Project.toml").is_file():
        probe = (
            "using WaterLily, CUDA; "
            "println(\"WL=\", pkgversion(WaterLily)); "
            "println(\"CUDA=\", CUDA.functional())"
        )
        proc = subprocess.run(
            [julia_bin, f"--project={JULIA_ENV_DIR}", "--startup-file=no", "-e", probe],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode == 0:
            wl_ver = None
            cuda_ok = False
            for line in proc.stdout.splitlines():
                if line.startswith("WL="):
                    wl_ver = line.split("=", 1)[1].strip()
                elif line.startswith("CUDA="):
                    cuda_ok = line.split("=", 1)[1].strip().lower() == "true"
            report["julia_waterlily"] = {
                "ok": bool(wl_ver and wl_ver.startswith("1.13.")),
                "version": wl_ver,
                "cuda_functional": cuda_ok,
                "error": None if (wl_ver and wl_ver.startswith("1.13.")) else f"Expected WaterLily 1.13.x, got {wl_ver}",
            }
            if not report["julia_waterlily"]["ok"]:
                report["ok"] = False
        else:
            report["julia_waterlily"]["error"] = (proc.stderr or proc.stdout).strip()[:400]
            report["ok"] = False
    else:
        report["julia_waterlily"]["error"] = "julia binary or cfd/env/julia/Project.toml missing"
        report["ok"] = False

    if study_dir is not None:
        rev_path = study_dir / ".aris" / "reviewer.json"
        if rev_path.is_file():
            try:
                report["reviewer_config"] = json.loads(rev_path.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                report["reviewer_config"] = {"error": str(exc)}
                report["ok"] = False

    return report


def _print_check_summary(rep: dict[str, Any]) -> None:
    print("\n=== ARIS-CFD 环境与连通性校验结果 ===")
    print(f"操作系统       : {rep['os']}")
    print(f"Python 版本    : {rep['python']}")
    print(f"环境 Spec 哈希 : {rep['env_spec_hash']}")
    print("命令行工具     :")
    for name, path in rep["tools"].items():
        mark = "[OK]" if path else "[缺失]"
        print(f"  - {name:12s} {mark} {path or ''}")
    missing_pkgs = [k for k, ok in rep["python_packages"].items() if not ok]
    print(f"Python 核心包  : {'[OK] 全部就绪' if not missing_pkgs else '[缺失] ' + ', '.join(missing_pkgs)}")
    wl = rep["julia_waterlily"]
    if wl["ok"]:
        gpu_note = "CUDA 可用" if wl["cuda_functional"] else "纯 CPU 模式"
        print(f"WaterLily 锁定 : [OK] v{wl['version']} ({gpu_note})")
    else:
        print(f"WaterLily 锁定 : [FAIL] {wl['error']}")
    if rep["reviewer_config"] is not None:
        print(f"审稿路由配置   : {json.dumps(rep['reviewer_config'], ensure_ascii=False)}")
    print(f"总体状态       : {'PASS' if rep['ok'] else 'NEEDS_ATTENTION'}")


def run_interactive_wizard(study_dir: Path) -> int:
    print("=== ARIS-CFD 跨平台交互式引导配置 ===")
    print(f"工具仓路径 : {REPO_ROOT}")
    print(f"课题工作区 : {study_dir}\n")

    study_dir.mkdir(parents=True, exist_ok=True)
    _ensure_gitignore(study_dir)

    env_path = study_dir / ".env"
    env_vals = _read_dotenv(env_path)

    print("1) 选择当前机器的跨家族审稿后端（遵循 ADR-0003）：")
    print("   [1] antigravity  (推荐-本机：通过本机已登录的 agy CLI 零 API 费审稿)")
    print("   [2] agy          (推荐-无桌面远程机：通过 gemini-review Direct API 审稿，自动写入 ~/.gemini/.env)")
    print("   [3] llm-chat-mcp (可选-无桌面远程机：配置 OpenAI 兼容 HTTP 审稿兜底服务，不写入非法 reviewer.json 后端)")
    print("   [4] codex        (仅显式降级：同家族 provisional 自审)")
    choice = ""
    while choice not in ("1", "2", "3", "4"):
        raw_choice = _clean_input(input("  请选择 [1-4，默认 1]: ")) or "1"
        if raw_choice in ("1", "2", "3", "4"):
            choice = raw_choice
        else:
            print("  [输入无效] 请明确输入 1、2、3 或 4（禁止因误输入静默降级）。")

    reviewer_cfg: dict[str, Any] | None = None
    if choice == "1":
        model = _prompt("Antigravity 审稿模型", "gemini-3.8-flash-high")
        reviewer_cfg = {"backend": "antigravity", "model": model, "effort": "high"}
    elif choice == "2":
        api_key = _prompt("GEMINI_API_KEY", env_vals.get("GEMINI_API_KEY", ""), secret=True)
        env_vals["GEMINI_API_KEY"] = api_key
        model = _prompt("Gemini API 模型", env_vals.get("GEMINI_REVIEW_MODEL", "gemini-2.5-pro"))
        env_vals["GEMINI_REVIEW_MODEL"] = model
        # Sync to ~/.gemini/.env where mcp-servers/gemini-review/server.py reads credentials
        gemini_home_env = Path.home() / ".gemini" / ".env"
        g_vals = _read_dotenv(gemini_home_env)
        if api_key:
            g_vals["GEMINI_API_KEY"] = api_key
        g_vals["GEMINI_REVIEW_MODEL"] = model
        _write_dotenv(gemini_home_env, g_vals)
        print(f"  [OK] 已同步 Gemini Direct API 凭证至 {gemini_home_env}")
        reviewer_cfg = {"backend": "agy", "model": model}
    elif choice == "3":
        env_vals["LLM_BASE_URL"] = _prompt("LLM_BASE_URL", env_vals.get("LLM_BASE_URL", "https://api.deepseek.com/v1"))
        env_vals["LLM_API_KEY"] = _prompt("LLM_API_KEY", env_vals.get("LLM_API_KEY", ""), secret=True)
        env_vals["LLM_MODEL"] = _prompt("LLM_MODEL", env_vals.get("LLM_MODEL", "deepseek-reasoner"))
        env_vals["LLM_REVIEW_FALLBACK_ENABLED"] = "true"
        local_meta = study_dir / ".aris" / "local.json"
        local_meta.parent.mkdir(parents=True, exist_ok=True)
        local_meta.write_text(
            json.dumps({"http_fallback_mcp": "llm-chat", "llm_model": env_vals["LLM_MODEL"]}, indent=2) + "\n",
            encoding="utf-8",
        )
        print("  [提示] 已写入 llm-chat HTTP 兜底凭证（供 auto-review-loop-llm / reviewer-routing HTTP fallback 使用）；.aris/reviewer.json 保持干净以避免写入不支持的后端名。")
    else:
        print("  [提示] 已显式选择同家族 Codex 自审，审稿状态将严格标记为 provisional。")
        reviewer_cfg = {"backend": "codex", "model": "gpt-6.3-astra", "effort": "xhigh"}

    print("\n2) 可选网络代理与远程算力参数（无需求直接回车跳过）：")
    env_vals["HTTPS_PROXY"] = _prompt("HTTPS_PROXY（可选）", env_vals.get("HTTPS_PROXY", ""))
    env_vals["CFD_REMOTE_SSH_HOST"] = _prompt("远程 SSH 主机别名（如 lab-cpu，可选）", env_vals.get("CFD_REMOTE_SSH_HOST", ""))
    env_vals["CFD_REMOTE_WORKDIR"] = _prompt("远程工作根目录（可选）", env_vals.get("CFD_REMOTE_WORKDIR", ""))

    _write_dotenv(env_path, env_vals)
    rev_path = study_dir / ".aris" / "reviewer.json"
    if reviewer_cfg is not None:
        rev_path.parent.mkdir(parents=True, exist_ok=True)
        rev_path.write_text(json.dumps(reviewer_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"已写入审稿路由配置   : {rev_path}")

    print(f"\n已写入未跟踪凭证文件 : {env_path}")
    if os.name == "nt":
        print("  (Windows 提示：请勿将 .env 提交到 Git，已自动加入 .gitignore)")
    else:
        print("  (已设置权限 chmod 600)")

    codex_bin = _find_cmd("codex.cmd", "codex")
    if choice == "1":
        agy_bin = _find_cmd("agy.exe", "agy")
        if agy_bin and codex_bin:
            ans = _clean_input(input("\n是否自动向 Codex CLI 注册 antigravity MCP 桥并安装审阅 agent？[Y/n]: ")).lower()
            if ans in ("", "y", "yes"):
                _register_antigravity_mcp(agy_bin, codex_bin)
    elif choice == "2" and codex_bin:
        ans = _clean_input(input("\n是否自动向 Codex CLI 注册 gemini-review Direct API MCP 桥？[Y/n]: ")).lower()
        if ans in ("", "y", "yes"):
            _register_gemini_review_mcp(codex_bin, env_vals.get("GEMINI_REVIEW_MODEL", "gemini-2.5-pro"))

    rep = run_environment_checks(study_dir)
    _print_check_summary(rep)
    return 0 if rep["ok"] else 1


def _register_gemini_review_mcp(codex_bin: str, model: str) -> None:
    server_py = REPO_ROOT / "mcp-servers" / "gemini-review" / "server.py"
    cmd = [
        codex_bin, "mcp", "add", "gemini-review",
        "--env", "GEMINI_REVIEW_BACKEND=api",
        "--env", f"GEMINI_REVIEW_MODEL={model}",
        "--", sys.executable, str(server_py),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        print("  [OK] 已注册 gemini-review Direct API MCP 桥")
    else:
        print(f"  [WARN] 注册 gemini-review MCP 返回非零退出码: {(proc.stderr or proc.stdout).strip()[:300]}")


def _register_antigravity_mcp(agy_bin: str, codex_bin: str) -> None:
    agent_src = REPO_ROOT / "mcp-servers" / "antigravity-exec" / "aris-antigravity-review.md"
    agent_dst_dir = Path.home() / ".gemini" / "config" / "agents"
    agent_dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(agent_src, agent_dst_dir / agent_src.name)

    server_py = REPO_ROOT / "mcp-servers" / "antigravity-exec" / "server.py"
    py_exe = sys.executable
    cmd = [
        codex_bin, "mcp", "add", "antigravity",
        "--env", f"AGY_BIN={agy_bin}",
        "--", py_exe, str(server_py),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        print(f"  [OK] 已注册 antigravity MCP 桥并同步审阅 agent 至 {agent_dst_dir}")
    else:
        print(f"  [WARN] 注册 MCP 返回非零退出码: {(proc.stderr or proc.stdout).strip()[:300]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="ARIS-CFD 跨平台交互式引导与环境校验工具")
    ap.add_argument("--study-dir", type=Path, default=Path.cwd(), help="目标课题工作区路径")
    ap.add_argument("--check-only", action="store_true", help="非交互模式，仅执行环境与锁文件校验")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出校验报告")
    args = ap.parse_args()

    study_dir = args.study_dir.expanduser().resolve()
    if args.check_only:
        rep = run_environment_checks(study_dir)
        if args.json:
            print(json.dumps(rep, indent=2, ensure_ascii=False))
        else:
            _print_check_summary(rep)
        return 0 if rep["ok"] else 1
    return run_interactive_wizard(study_dir)


if __name__ == "__main__":
    raise SystemExit(main())
