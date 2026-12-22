#!/usr/bin/env python3
"""Cross-platform sync, conflict detection, and auto-update manager for ai-kit.

Maintains the Cursor local plugin under ~/.cursor/plugins/local/ai-kit/ from a
fixed local Git cache (~/.cache/ai-kit/repo) using git fetch + reset --hard.
Supports both root repository layout and plugins/ai-kit/ layout, guards against
accidental execution on Remote-SSH Linux hosts, detects legacy marketplace cache
conflicts, and configures background auto-updates (macOS launchd, Windows Task
Scheduler, or local Linux systemd user timer).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


DEFAULT_REPO_URL = "git@git.texcloud.co:TexCloud/ai-kit.git"
DEFAULT_BRANCH = "main"
DEFAULT_INTERVAL_MINUTES = 30
LAUNCHD_LABEL = "co.texcloud.ai-kit.auto-update"
WINDOWS_TASK_NAME = "TexCloud-ai-kit-auto-update"
SYSTEMD_UNIT_NAME = "ai-kit-auto-update"
MAX_LOG_BYTES = 256 * 1024
LOCK_STALE_SECONDS = 300

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_REMOTE_BLOCKED = 2

EXCLUDED_NAMES = {
    ".git",
    ".DS_Store",
    "Thumbs.db",
    "__pycache__",
}
EXCLUDED_SUFFIXES = (".pyc", ".pyo")
EXCLUDED_REL_PATHS = {
    ".cursor-plugin/marketplace.json",
}


class SyncError(RuntimeError):
    """Expected operational failure with an actionable message."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def default_cache_dir() -> Path:
    override = os.environ.get("AI_KIT_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "ai-kit"


def default_cursor_dir() -> Path:
    override = os.environ.get("AI_KIT_CURSOR_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cursor"


def default_target_dir(cursor_dir: Optional[Path] = None) -> Path:
    override = os.environ.get("AI_KIT_TARGET_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    base = cursor_dir if cursor_dir is not None else default_cursor_dir()
    return base / "plugins" / "local" / "ai-kit"


def detect_remote_ssh(
    system: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    euid: Optional[int] = None,
    cursor_dir: Optional[Path] = None,
) -> Tuple[bool, List[str]]:
    """Detect whether execution is happening on a Remote-SSH Linux server."""
    sys_name = system if system is not None else platform.system()
    env_map = env if env is not None else dict(os.environ)
    c_dir = cursor_dir if cursor_dir is not None else default_cursor_dir()

    if sys_name != "Linux":
        return False, []

    reasons: List[str] = []

    for var in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        if env_map.get(var, "").strip():
            reasons.append(f"检测到环境变量 {var}")

    path_val = env_map.get("PATH", "")
    for marker in (".cursor-server", ".vscode-server", ".antigravity-server"):
        if marker in path_val:
            reasons.append(f"PATH 包含远程服务端目录 {marker}")

    for var in ("REMOTE_CONTAINERS", "CODESPACES", "CURSOR_REMOTE_SSH", "VSCODE_REMOTE_SSH"):
        if env_map.get(var, "").strip():
            reasons.append(f"检测到远程环境变量 {var}")

    auth_sock = env_map.get("SSH_AUTH_SOCK", "")
    if any(token in auth_sock for token in ("vscode-ssh-auth", "cursor-ssh-auth", "antigravity-ssh-auth")):
        reasons.append("检测到远程 IDE 转发的 SSH_AUTH_SOCK")

    effective_uid = euid
    if effective_uid is None and hasattr(os, "geteuid"):
        effective_uid = os.geteuid()
    if effective_uid == 0:
        reasons.append("当前为 Linux root 用户（疑似远程服务器）")

    has_gui = any(env_map.get(v, "").strip() for v in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP"))
    is_wsl = any(env_map.get(v, "").strip() for v in ("WSL_DISTRO_NAME", "WSL_INTEROP"))
    if not has_gui and not is_wsl and not (c_dir / "plugins" / "local").exists():
        reasons.append("当前 Linux 主机无图形桌面环境且不存在本机 Cursor 插件目录")

    return bool(reasons), reasons


def guard_remote_or_exit(allow_remote: bool, cursor_dir: Path) -> None:
    if allow_remote:
        return
    is_remote, reasons = detect_remote_ssh(cursor_dir=cursor_dir)
    if is_remote:
        reason_text = "；".join(reasons)
        sys.stderr.write(
            "[BLOCKED] 检测到当前处于 Remote-SSH 远程 Linux 主机环境，已中止操作，避免把插件更新到服务器上。\n"
            f"判定依据：{reason_text}\n"
            "请切回本机桌面 Cursor 窗口（非 Remote-SSH 窗口）后再发送 /update-ai-kit 或「更新一下 ai-kit」。\n"
        )
        raise SystemExit(EXIT_REMOTE_BLOCKED)


def run_cmd(
    args: Sequence[str],
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    merged_env = os.environ.copy()
    merged_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    if env:
        merged_env.update(env)
    return subprocess.run(
        list(args),
        cwd=str(cwd) if cwd is not None else None,
        env=merged_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=check,
    )


def load_json_file(path: Path) -> Dict[str, object]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json_file(path: Path, data: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, str(path))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


class SyncLock:
    """Simple cross-platform file lock with stale-lock recovery."""

    def __init__(self, lock_path: Path):
        self.lock_path = lock_path
        self.acquired = False

    def __enter__(self) -> "SyncLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"pid": os.getpid(), "created_at": time.time()}))
                self.acquired = True
                return self
            except FileExistsError:
                if self._is_stale():
                    try:
                        self.lock_path.unlink()
                    except OSError:
                        pass
                    continue
                raise SyncError(
                    f"检测到另一个 ai-kit 更新任务正在运行（锁文件：{self.lock_path}），请稍后重试。"
                )
        raise SyncError(f"无法获取更新锁：{self.lock_path}")

    def _is_stale(self) -> bool:
        try:
            mtime = self.lock_path.stat().st_mtime
        except OSError:
            return True
        if time.time() - mtime > LOCK_STALE_SECONDS:
            return True
        info = load_json_file(self.lock_path)
        pid = info.get("pid")
        if isinstance(pid, int) and pid > 0 and platform.system() != "Windows":
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
        return False

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.acquired:
            try:
                self.lock_path.unlink()
            except OSError:
                pass
            self.acquired = False


def is_excluded(rel_posix: str, name: str) -> bool:
    if name in EXCLUDED_NAMES:
        return True
    if any(name.endswith(sfx) for sfx in EXCLUDED_SUFFIXES):
        return True
    if rel_posix in EXCLUDED_REL_PATHS:
        return True
    parts = rel_posix.split("/")
    if any(p in EXCLUDED_NAMES for p in parts):
        return True
    return False


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def snapshot_plugin_dir(root: Path) -> Dict[str, str]:
    """Return {rel_posix_path: sha256} for all sync-eligible files under root."""
    result: Dict[str, str] = {}
    if not root.is_dir():
        return result
    for dirpath, dirnames, filenames in os.walk(str(root)):
        rel_dir = Path(dirpath).relative_to(root)
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            rel_d = (rel_dir / d).as_posix() if str(rel_dir) != "." else d
            if not is_excluded(rel_d, d):
                kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            rel_f = (rel_dir / fname).as_posix() if str(rel_dir) != "." else fname
            if is_excluded(rel_f, fname):
                continue
            full_path = Path(dirpath) / fname
            if full_path.is_file():
                result[rel_f] = sha256_file(full_path)
    return result


def summarize_components(snapshot: Dict[str, str]) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    """Split snapshot into skills map, rules map, and other files map."""
    skill_buckets: Dict[str, List[Tuple[str, str]]] = {}
    rules: Dict[str, str] = {}
    others: Dict[str, str] = {}

    for rel, digest in sorted(snapshot.items()):
        parts = rel.split("/")
        if len(parts) >= 3 and parts[0] == "skills":
            skill_buckets.setdefault(parts[1], []).append((rel, digest))
        elif len(parts) >= 2 and parts[0] == "rules":
            rules["/".join(parts[1:])] = digest
        else:
            others[rel] = digest

    skills: Dict[str, str] = {}
    for skill_name, items in sorted(skill_buckets.items()):
        h = hashlib.sha256()
        for rel, digest in sorted(items):
            h.update(f"{rel}:{digest}\n".encode("utf-8"))
        skills[skill_name] = h.hexdigest()

    return skills, rules, others


def diff_maps(before: Dict[str, str], after: Dict[str, str]) -> Dict[str, List[str]]:
    added = sorted(k for k in after if k not in before)
    removed = sorted(k for k in before if k not in after)
    modified = sorted(k for k in after if k in before and before[k] != after[k])
    return {"added": added, "modified": modified, "removed": removed}


def read_plugin_manifest(plugin_root: Path) -> Dict[str, object]:
    return load_json_file(plugin_root / ".cursor-plugin" / "plugin.json")


def resolve_plugin_source(repo_dir: Path) -> Tuple[Path, str]:
    """Resolve plugin source root supporting both root and plugins/ai-kit/ layouts."""
    candidates = [
        (repo_dir, "root"),
        (repo_dir / "plugins" / "ai-kit", "plugins/ai-kit"),
    ]
    for path, layout in candidates:
        manifest_path = path / ".cursor-plugin" / "plugin.json"
        if manifest_path.is_file():
            manifest = load_json_file(manifest_path)
            if manifest.get("name"):
                return path, layout
            raise SyncError(f"插件清单格式无效（缺少 name 字段）：{manifest_path}")
    raise SyncError(
        f"未在仓库中找到有效的 .cursor-plugin/plugin.json（已检查根目录与 plugins/ai-kit/）：{repo_dir}"
    )


def get_remote_default_branch(repo_dir: Path) -> Optional[str]:
    res = run_cmd(
        ["git", "-C", str(repo_dir), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        check=False,
    )
    if res.returncode == 0:
        ref = res.stdout.strip()
        if ref.startswith("origin/"):
            return ref[len("origin/"):]
    return None


def ensure_cache_repo(
    repo_dir: Path,
    repo_url: str,
    branch: str,
    explicit_repo: bool = False,
    explicit_branch: bool = False,
    skip_fetch: bool = False,
) -> Tuple[str, str, str]:
    """Clone or fetch + hard-reset cache repo. Returns (effective_url, effective_branch, head_sha)."""
    if skip_fetch:
        if not (repo_dir / ".git").exists():
            raise SyncError(f"指定了 --skip-fetch，但缓存仓库不存在：{repo_dir}")
        res_url = run_cmd(["git", "-C", str(repo_dir), "remote", "get-url", "origin"], check=False)
        eff_url = res_url.stdout.strip() if res_url.returncode == 0 and res_url.stdout.strip() else repo_url
        res_br = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"], check=False)
        eff_br = res_br.stdout.strip() if res_br.returncode == 0 and res_br.stdout.strip() not in ("", "HEAD") else branch
        res_head = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], check=False)
        if res_head.returncode != 0:
            raise SyncError(f"无法读取缓存仓库当前提交：{res_head.stderr.strip()}")
        return eff_url, eff_br, res_head.stdout.strip()

    if not shutil.which("git"):
        raise SyncError("未找到 git 命令，请先安装 Git 并确保在 PATH 中。")

    needs_clone = not (repo_dir / ".git").exists()
    if not needs_clone:
        check_git = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "--is-inside-work-tree"], check=False)
        if check_git.returncode != 0:
            shutil.rmtree(str(repo_dir), ignore_errors=True)
            needs_clone = True

    if needs_clone:
        if repo_dir.exists():
            shutil.rmtree(str(repo_dir))
        repo_dir.parent.mkdir(parents=True, exist_ok=True)
        clone_cmd = ["git", "clone", "--", repo_url, str(repo_dir)]
        res = run_cmd(clone_cmd, check=False)
        if res.returncode != 0:
            hint = (
                "请检查网络连接和仓库访问权限；若未配置 SSH 密钥，可改用 HTTPS 地址重试："
                " --repo https://git.texcloud.co/TexCloud/ai-kit.git"
            )
            raise SyncError(f"克隆仓库失败（{repo_url}）：{res.stderr.strip() or res.stdout.strip()}\n{hint}")
        eff_url = repo_url
    else:
        res_url = run_cmd(["git", "-C", str(repo_dir), "remote", "get-url", "origin"], check=False)
        current_url = res_url.stdout.strip() if res_url.returncode == 0 else ""
        if explicit_repo and repo_url and repo_url != current_url:
            run_cmd(["git", "-C", str(repo_dir), "remote", "set-url", "origin", repo_url])
            eff_url = repo_url
        else:
            eff_url = current_url or repo_url

    fetch = run_cmd(["git", "-C", str(repo_dir), "fetch", "--prune", "origin"], check=False)
    if fetch.returncode != 0:
        raise SyncError(f"拉取远端更新失败（{eff_url}）：{fetch.stderr.strip() or fetch.stdout.strip()}")

    eff_branch = branch
    verify_ref = run_cmd(
        ["git", "-C", str(repo_dir), "rev-parse", "--verify", f"refs/remotes/origin/{eff_branch}"],
        check=False,
    )
    if verify_ref.returncode != 0 and not explicit_branch:
        detected = get_remote_default_branch(repo_dir)
        if detected:
            eff_branch = detected
            verify_ref = run_cmd(
                ["git", "-C", str(repo_dir), "rev-parse", "--verify", f"refs/remotes/origin/{eff_branch}"],
                check=False,
            )
    if verify_ref.returncode != 0:
        raise SyncError(f"远端不存在分支 origin/{eff_branch}，请确认分支名称。")

    checkout = run_cmd(
        ["git", "-C", str(repo_dir), "checkout", "-B", eff_branch, f"origin/{eff_branch}"],
        check=False,
    )
    if checkout.returncode != 0:
        raise SyncError(f"切换本地缓存分支失败：{checkout.stderr.strip()}")

    reset = run_cmd(
        ["git", "-C", str(repo_dir), "reset", "--hard", f"origin/{eff_branch}"],
        check=False,
    )
    if reset.returncode != 0:
        raise SyncError(f"重置缓存仓库失败：{reset.stderr.strip()}")

    run_cmd(["git", "-C", str(repo_dir), "clean", "-fd"], check=False)

    head = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "HEAD"])
    return eff_url, eff_branch, head.stdout.strip()


def copy_file_safely(src_file: Path, dst_file: Path) -> None:
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    src_mode = stat.S_IMODE(src_file.stat().st_mode)
    is_posix = platform.system() != "Windows"

    if dst_file.is_file():
        if sha256_file(src_file) == sha256_file(dst_file):
            if is_posix:
                dst_mode = stat.S_IMODE(dst_file.stat().st_mode)
                if (src_mode & 0o111) != (dst_mode & 0o111):
                    os.chmod(str(dst_file), src_mode)
            return

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".ai-kit-sync-", dir=str(dst_file.parent))
    try:
        with src_file.open("rb") as rfh, os.fdopen(tmp_fd, "wb") as wfh:
            shutil.copyfileobj(rfh, wfh)
        if is_posix:
            os.chmod(tmp_name, src_mode)
        try:
            os.replace(tmp_name, str(dst_file))
        except PermissionError:
            shutil.copy2(str(src_file), str(dst_file))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def mirror_directory(src_root: Path, dst_root: Path) -> Tuple[int, int]:
    """Mirror src_root into dst_root in-place. Returns (files_copied_or_checked, paths_removed)."""
    dst_root.mkdir(parents=True, exist_ok=True)

    desired_files: Dict[str, Path] = {}
    desired_dirs: set = set()

    for dirpath, dirnames, filenames in os.walk(str(src_root)):
        rel_dir = Path(dirpath).relative_to(src_root)
        if str(rel_dir) != ".":
            desired_dirs.add(rel_dir.as_posix())
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            rel_d = (rel_dir / d).as_posix() if str(rel_dir) != "." else d
            if not is_excluded(rel_d, d):
                kept_dirs.append(d)
                desired_dirs.add(rel_d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            rel_f = (rel_dir / fname).as_posix() if str(rel_dir) != "." else fname
            if is_excluded(rel_f, fname):
                continue
            full_src = Path(dirpath) / fname
            if full_src.is_file():
                desired_files[rel_f] = full_src

    for rel_f, full_src in sorted(desired_files.items()):
        copy_file_safely(full_src, dst_root / Path(rel_f))

    removed = 0
    for dirpath, dirnames, filenames in os.walk(str(dst_root), topdown=False):
        rel_dir = Path(dirpath).relative_to(dst_root)
        for fname in filenames:
            rel_f = (rel_dir / fname).as_posix() if str(rel_dir) != "." else fname
            if rel_f not in desired_files:
                target_file = Path(dirpath) / fname
                try:
                    target_file.unlink()
                    removed += 1
                except OSError:
                    pass
        for d in dirnames:
            rel_d = (rel_dir / d).as_posix() if str(rel_dir) != "." else d
            if rel_d not in desired_dirs:
                target_sub = Path(dirpath) / d
                try:
                    shutil.rmtree(str(target_sub))
                    removed += 1
                except OSError:
                    pass

    return len(desired_files), removed


def collect_commit_history(
    repo_dir: Path, before_commit: Optional[str], after_commit: str
) -> Tuple[int, List[str], bool]:
    """Return (commit_count, commit_lines, force_pushed)."""
    if not before_commit or before_commit == after_commit:
        return 0, [], False

    valid_old = run_cmd(
        ["git", "-C", str(repo_dir), "cat-file", "-e", f"{before_commit}^{{commit}}"],
        check=False,
    )
    if valid_old.returncode != 0:
        recent = run_cmd(["git", "-C", str(repo_dir), "log", "-n", "5", "--oneline", after_commit], check=False)
        lines = [line.strip() for line in recent.stdout.splitlines() if line.strip()]
        return len(lines), lines, True

    anc = run_cmd(
        ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", before_commit, after_commit],
        check=False,
    )
    if anc.returncode != 0:
        recent = run_cmd(["git", "-C", str(repo_dir), "log", "-n", "5", "--oneline", after_commit], check=False)
        lines = [line.strip() for line in recent.stdout.splitlines() if line.strip()]
        return len(lines), lines, True

    count_res = run_cmd(
        ["git", "-C", str(repo_dir), "rev-list", "--count", f"{before_commit}..{after_commit}"],
        check=False,
    )
    count = int(count_res.stdout.strip()) if count_res.returncode == 0 and count_res.stdout.strip().isdigit() else 0
    log_res = run_cmd(
        ["git", "-C", str(repo_dir), "log", "-n", "10", "--oneline", f"{before_commit}..{after_commit}"],
        check=False,
    )
    lines = [line.strip() for line in log_res.stdout.splitlines() if line.strip()]
    return count, lines, False


def detect_conflicts(cursor_dir: Path, installed_skills: Iterable[str]) -> Dict[str, List[str]]:
    """Detect legacy marketplace cache ai-kit copies and duplicate personal skills."""
    marketplace_caches: List[str] = []
    seen: set = set()

    cache_root = cursor_dir / "plugins" / "cache"
    if cache_root.is_dir():
        direct = cache_root / "ai-kit"
        if direct.exists() and any(direct.iterdir()):
            resolved = str(direct)
            seen.add(resolved)
            marketplace_caches.append(resolved)
        for child in sorted(cache_root.iterdir()):
            if not child.is_dir():
                continue
            nested = child / "ai-kit"
            if nested.exists():
                parent_str = str(child)
                nested_str = str(nested)
                if parent_str not in seen and nested_str not in seen:
                    seen.add(nested_str)
                    marketplace_caches.append(nested_str)

    duplicate_personal_skills: List[str] = []
    personal_skills_dir = cursor_dir / "skills"
    if personal_skills_dir.is_dir():
        for skill in sorted(set(installed_skills)):
            candidate = personal_skills_dir / skill
            if candidate.exists():
                duplicate_personal_skills.append(str(candidate))

    return {
        "marketplace_caches": marketplace_caches,
        "duplicate_personal_skills": duplicate_personal_skills,
    }


def append_auto_log(log_path: Path, line: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.is_file():
        try:
            if log_path.stat().st_size > MAX_LOG_BYTES:
                raw = log_path.read_bytes()
                keep = raw[-(MAX_LOG_BYTES // 2):]
                nl = keep.find(b"\n")
                if nl != -1:
                    keep = keep[nl + 1:]
                log_path.write_bytes(keep)
        except OSError:
            pass
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{utc_now_iso()}] {line}\n")


def render_launchd_plist(
    target_dir: Path,
    cache_dir: Path,
    cursor_dir: Path,
    interval_minutes: int,
    label: str = LAUNCHD_LABEL,
) -> bytes:
    script_path = target_dir / "skills" / "update-ai-kit" / "scripts" / "update_ai_kit.py"
    log_path = cache_dir / "auto-update.log"
    shell_cmd = (
        'PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"; '
        f"exec python3 -B {shlex.quote(str(script_path))} sync --quiet "
        f"--cache-dir {shlex.quote(str(cache_dir))} "
        f"--target-dir {shlex.quote(str(target_dir))} "
        f"--cursor-dir {shlex.quote(str(cursor_dir))}"
    )
    payload = {
        "Label": label,
        "ProgramArguments": ["/bin/sh", "-c", shell_cmd],
        "RunAtLoad": True,
        "StartInterval": int(interval_minutes) * 60,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
    }
    return plistlib.dumps(payload)


def get_auto_update_status(
    system: Optional[str] = None,
    launch_agents_dir: Optional[Path] = None,
    systemd_user_dir: Optional[Path] = None,
) -> Dict[str, object]:
    sys_name = system if system is not None else platform.system()
    if sys_name == "Darwin":
        la_dir = launch_agents_dir if launch_agents_dir is not None else Path.home() / "Library" / "LaunchAgents"
        plist_path = la_dir / f"{LAUNCHD_LABEL}.plist"
        if not plist_path.is_file():
            return {"enabled": False, "platform": "macOS (launchd)", "config_path": str(plist_path)}
        interval_minutes = None
        try:
            data = plistlib.loads(plist_path.read_bytes())
            sec = data.get("StartInterval")
            if isinstance(sec, int):
                interval_minutes = sec // 60
        except Exception:
            pass
        return {
            "enabled": True,
            "platform": "macOS (launchd)",
            "label": LAUNCHD_LABEL,
            "config_path": str(plist_path),
            "interval_minutes": interval_minutes,
        }

    if sys_name == "Windows":
        ps_cmd = (
            f"$t = Get-ScheduledTask -TaskName '{WINDOWS_TASK_NAME}' -ErrorAction SilentlyContinue; "
            "if ($t) { Write-Output ('ENABLED:' + $t.State) } else { Write-Output 'DISABLED' }"
        )
        res = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], check=False)
        out = res.stdout.strip()
        if out.startswith("ENABLED:"):
            return {
                "enabled": True,
                "platform": "Windows (Task Scheduler)",
                "task_name": WINDOWS_TASK_NAME,
                "state": out.split(":", 1)[1],
            }
        return {
            "enabled": False,
            "platform": "Windows (Task Scheduler)",
            "task_name": WINDOWS_TASK_NAME,
        }

    sd_dir = systemd_user_dir if systemd_user_dir is not None else Path.home() / ".config" / "systemd" / "user"
    timer_path = sd_dir / f"{SYSTEMD_UNIT_NAME}.timer"
    return {
        "enabled": timer_path.is_file(),
        "platform": "Linux (systemd --user)",
        "config_path": str(timer_path),
    }


def enable_auto_update(
    target_dir: Path,
    cache_dir: Path,
    cursor_dir: Path,
    interval_minutes: int,
    dry_run: bool = False,
    launch_agents_dir: Optional[Path] = None,
    systemd_user_dir: Optional[Path] = None,
) -> Dict[str, object]:
    if interval_minutes < 5 or interval_minutes > 1440:
        raise SyncError("自动更新间隔必须在 5 到 1440 分钟之间。")

    sys_name = platform.system()
    if sys_name == "Darwin":
        la_dir = launch_agents_dir if launch_agents_dir is not None else Path.home() / "Library" / "LaunchAgents"
        plist_path = la_dir / f"{LAUNCHD_LABEL}.plist"
        plist_bytes = render_launchd_plist(target_dir, cache_dir, cursor_dir, interval_minutes)
        if dry_run:
            return {
                "action": "enable-auto",
                "dry_run": True,
                "platform": "macOS (launchd)",
                "config_path": str(plist_path),
                "interval_minutes": interval_minutes,
                "content": plist_bytes.decode("utf-8"),
            }
        la_dir.mkdir(parents=True, exist_ok=True)
        plist_path.write_bytes(plist_bytes)
        uid = os.getuid()
        domain = f"gui/{uid}"
        run_cmd(["launchctl", "bootout", domain, str(plist_path)], check=False)
        boot = run_cmd(["launchctl", "bootstrap", domain, str(plist_path)], check=False)
        if boot.returncode != 0:
            load = run_cmd(["launchctl", "load", "-w", str(plist_path)], check=False)
            if load.returncode != 0:
                raise SyncError(
                    f"加载 macOS launchd 任务失败：{boot.stderr.strip() or load.stderr.strip()}"
                )
        return {
            "action": "enable-auto",
            "enabled": True,
            "platform": "macOS (launchd)",
            "label": LAUNCHD_LABEL,
            "config_path": str(plist_path),
            "interval_minutes": interval_minutes,
            "log_path": str(cache_dir / "auto-update.log"),
        }

    if sys_name == "Windows":
        ps1_path = target_dir / "skills" / "update-ai-kit" / "scripts" / "update_ai_kit.ps1"
        if not ps1_path.is_file():
            raise SyncError(f"未找到 Windows 自动更新脚本：{ps1_path}")
        ps_cmd = (
            f"& '{str(ps1_path)}' enable-auto "
            f"-IntervalMinutes {interval_minutes} "
            f"-SkipInitialSync "
            f"-CacheDir '{str(cache_dir)}' "
            f"-TargetDir '{str(target_dir)}' "
            f"-CursorDir '{str(cursor_dir)}'"
        )
        if dry_run:
            return {
                "action": "enable-auto",
                "dry_run": True,
                "platform": "Windows (Task Scheduler)",
                "task_name": WINDOWS_TASK_NAME,
                "interval_minutes": interval_minutes,
                "command": ps_cmd,
            }
        res = run_cmd(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            check=False,
        )
        if res.returncode != 0:
            raise SyncError(f"注册 Windows 计划任务失败：{res.stderr.strip() or res.stdout.strip()}")
        return {
            "action": "enable-auto",
            "enabled": True,
            "platform": "Windows (Task Scheduler)",
            "task_name": WINDOWS_TASK_NAME,
            "interval_minutes": interval_minutes,
            "log_path": str(cache_dir / "auto-update.log"),
        }

    # Local Linux desktop (systemd --user)
    sd_dir = systemd_user_dir if systemd_user_dir is not None else Path.home() / ".config" / "systemd" / "user"
    service_path = sd_dir / f"{SYSTEMD_UNIT_NAME}.service"
    timer_path = sd_dir / f"{SYSTEMD_UNIT_NAME}.timer"
    script_path = target_dir / "skills" / "update-ai-kit" / "scripts" / "update_ai_kit.py"
    python_bin = sys.executable or "python3"
    service_content = (
        "[Unit]\n"
        "Description=Sync ai-kit local Cursor plugin\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={shlex.quote(python_bin)} -B {shlex.quote(str(script_path))} sync --quiet "
        f"--cache-dir {shlex.quote(str(cache_dir))} "
        f"--target-dir {shlex.quote(str(target_dir))} "
        f"--cursor-dir {shlex.quote(str(cursor_dir))}\n"
    )
    timer_content = (
        "[Unit]\n"
        "Description=Periodically sync ai-kit local Cursor plugin\n\n"
        "[Timer]\n"
        "OnBootSec=2min\n"
        f"OnUnitActiveSec={interval_minutes}min\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    if dry_run:
        return {
            "action": "enable-auto",
            "dry_run": True,
            "platform": "Linux (systemd --user)",
            "service_path": str(service_path),
            "timer_path": str(timer_path),
            "interval_minutes": interval_minutes,
            "service_content": service_content,
            "timer_content": timer_content,
        }
    sd_dir.mkdir(parents=True, exist_ok=True)
    service_path.write_text(service_content, encoding="utf-8")
    timer_path.write_text(timer_content, encoding="utf-8")
    res = run_cmd(["systemctl", "--user", "daemon-reload"], check=False)
    if res.returncode != 0:
        raise SyncError(f"systemd --user 不可用：{res.stderr.strip()}")
    en = run_cmd(["systemctl", "--user", "enable", "--now", f"{SYSTEMD_UNIT_NAME}.timer"], check=False)
    if en.returncode != 0:
        raise SyncError(f"启用 systemd 用户定时器失败：{en.stderr.strip()}")
    return {
        "action": "enable-auto",
        "enabled": True,
        "platform": "Linux (systemd --user)",
        "config_path": str(timer_path),
        "interval_minutes": interval_minutes,
        "log_path": str(cache_dir / "auto-update.log"),
    }


def disable_auto_update(
    launch_agents_dir: Optional[Path] = None,
    systemd_user_dir: Optional[Path] = None,
) -> Dict[str, object]:
    sys_name = platform.system()
    if sys_name == "Darwin":
        la_dir = launch_agents_dir if launch_agents_dir is not None else Path.home() / "Library" / "LaunchAgents"
        plist_path = la_dir / f"{LAUNCHD_LABEL}.plist"
        existed = plist_path.is_file()
        if existed:
            uid = os.getuid()
            run_cmd(["launchctl", "bootout", f"gui/{uid}", str(plist_path)], check=False)
            run_cmd(["launchctl", "unload", "-w", str(plist_path)], check=False)
            try:
                plist_path.unlink()
            except OSError:
                pass
        return {
            "action": "disable-auto",
            "enabled": False,
            "was_enabled": existed,
            "platform": "macOS (launchd)",
            "config_path": str(plist_path),
        }

    if sys_name == "Windows":
        ps_cmd = (
            f"$t = Get-ScheduledTask -TaskName '{WINDOWS_TASK_NAME}' -ErrorAction SilentlyContinue; "
            f"if ($t) {{ Unregister-ScheduledTask -TaskName '{WINDOWS_TASK_NAME}' -Confirm:$false; Write-Output 'REMOVED' }} "
            "else { Write-Output 'ABSENT' }"
        )
        res = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], check=False)
        if res.returncode != 0:
            raise SyncError(f"删除 Windows 计划任务失败：{res.stderr.strip() or res.stdout.strip()}")
        return {
            "action": "disable-auto",
            "enabled": False,
            "was_enabled": "REMOVED" in res.stdout,
            "platform": "Windows (Task Scheduler)",
            "task_name": WINDOWS_TASK_NAME,
        }

    sd_dir = systemd_user_dir if systemd_user_dir is not None else Path.home() / ".config" / "systemd" / "user"
    service_path = sd_dir / f"{SYSTEMD_UNIT_NAME}.service"
    timer_path = sd_dir / f"{SYSTEMD_UNIT_NAME}.timer"
    existed = service_path.is_file() or timer_path.is_file()
    if existed:
        run_cmd(["systemctl", "--user", "disable", "--now", f"{SYSTEMD_UNIT_NAME}.timer"], check=False)
        for p in (timer_path, service_path):
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
        run_cmd(["systemctl", "--user", "daemon-reload"], check=False)
    return {
        "action": "disable-auto",
        "enabled": False,
        "was_enabled": existed,
        "platform": "Linux (systemd --user)",
        "config_path": str(timer_path),
    }


def perform_sync(
    cache_dir: Path,
    target_dir: Path,
    cursor_dir: Path,
    repo_url: Optional[str],
    branch: Optional[str],
    skip_fetch: bool = False,
    quiet: bool = False,
) -> Dict[str, object]:
    state_path = cache_dir / "state.json"
    repo_dir = cache_dir / "repo"
    lock_path = cache_dir / "sync.lock"
    log_path = cache_dir / "auto-update.log"

    with SyncLock(lock_path):
        prev_state = load_json_file(state_path)
        target_existed = (target_dir / ".cursor-plugin" / "plugin.json").is_file()

        before_snapshot = snapshot_plugin_dir(target_dir) if target_dir.is_dir() else {}
        before_skills, before_rules, before_others = summarize_components(before_snapshot)
        before_manifest = read_plugin_manifest(target_dir) if target_existed else {}
        before_version = str(before_manifest.get("version")) if before_manifest.get("version") else None
        before_commit = str(prev_state.get("installed_commit")) if (target_existed and prev_state.get("installed_commit")) else None

        explicit_repo = bool(repo_url)
        explicit_branch = bool(branch)
        eff_repo_url = (
            repo_url
            or os.environ.get("AI_KIT_REPO_URL", "").strip()
            or str(prev_state.get("repo_url") or "").strip()
            or DEFAULT_REPO_URL
        )
        eff_branch = (
            branch
            or os.environ.get("AI_KIT_BRANCH", "").strip()
            or str(prev_state.get("branch") or "").strip()
            or DEFAULT_BRANCH
        )

        final_url, final_branch, after_commit = ensure_cache_repo(
            repo_dir=repo_dir,
            repo_url=eff_repo_url,
            branch=eff_branch,
            explicit_repo=explicit_repo,
            explicit_branch=explicit_branch,
            skip_fetch=skip_fetch,
        )

        plugin_src, layout = resolve_plugin_source(repo_dir)
        after_manifest = read_plugin_manifest(plugin_src)
        after_version = str(after_manifest.get("version") or "unknown")
        after_snapshot = snapshot_plugin_dir(plugin_src)
        after_skills, after_rules, after_others = summarize_components(after_snapshot)

        files_total, paths_removed = mirror_directory(plugin_src, target_dir)

        skill_diff = diff_maps(before_skills, after_skills)
        rule_diff = diff_maps(before_rules, after_rules)
        other_diff = diff_maps(before_others, after_others)
        files_changed = (
            before_snapshot != after_snapshot
            or not target_existed
        )
        commit_count, commit_lines, force_pushed = collect_commit_history(repo_dir, before_commit, after_commit)

        conflicts = detect_conflicts(cursor_dir, after_skills.keys())
        auto_status = get_auto_update_status()

        synced_at = utc_now_iso()
        new_state = {
            "repo_url": final_url,
            "branch": final_branch,
            "layout": layout,
            "installed_commit": after_commit,
            "installed_short_commit": after_commit[:7],
            "installed_version": after_version,
            "last_sync_at": synced_at,
            "target_dir": str(target_dir),
            "skills": sorted(after_skills.keys()),
            "rules": sorted(after_rules.keys()),
        }
        save_json_file(state_path, new_state)

        report = {
            "action": "sync",
            "first_install": not target_existed,
            "updated": files_changed or (before_commit is not None and before_commit != after_commit),
            "files_changed": files_changed,
            "files_total": files_total,
            "paths_removed": paths_removed,
            "repo_url": final_url,
            "branch": final_branch,
            "layout": layout,
            "cache_repo": str(repo_dir),
            "target_dir": str(target_dir),
            "before_version": before_version,
            "after_version": after_version,
            "before_commit": before_commit,
            "before_short_commit": before_commit[:7] if before_commit else None,
            "after_commit": after_commit,
            "after_short_commit": after_commit[:7],
            "commit_count": commit_count,
            "commits": commit_lines,
            "force_pushed": force_pushed,
            "skills_diff": skill_diff,
            "rules_diff": rule_diff,
            "other_diff": other_diff,
            "current_skills": sorted(after_skills.keys()),
            "current_rules": sorted(after_rules.keys()),
            "conflicts": conflicts,
            "auto_update": auto_status,
            "synced_at": synced_at,
        }

        if quiet:
            status_tag = "UPDATED" if report["updated"] else "UP_TO_DATE"
            append_auto_log(
                log_path,
                f"{status_tag} version={before_version or 'none'}->{after_version} "
                f"commit={(before_commit[:7] if before_commit else 'none')}->{after_commit[:7]} "
                f"layout={layout}",
            )

        return report


def format_diff_summary(diff: Dict[str, List[str]]) -> str:
    parts: List[str] = []
    if diff["added"]:
        parts.append("新增：" + "、".join(diff["added"]))
    if diff["modified"]:
        parts.append("更新：" + "、".join(diff["modified"]))
    if diff["removed"]:
        parts.append("移除：" + "、".join(diff["removed"]))
    return "；".join(parts) if parts else "无变更"


def format_sync_report(report: Dict[str, object]) -> str:
    lines: List[str] = []
    if report["first_install"]:
        lines.append("=== ai-kit 首次安装完成 ===")
    elif report["updated"]:
        lines.append("=== ai-kit 更新完成 ===")
    else:
        lines.append("=== ai-kit 已是最新版本 ===")

    before_ver = report["before_version"] or "首次安装"
    after_ver = report["after_version"]
    ver_str = f"{before_ver} -> {after_ver}" if before_ver != after_ver else f"{after_ver}（版本号未变）"

    before_sha = report["before_short_commit"] or ("首次安装" if report["first_install"] else "未知（首次托管同步）")
    after_sha = report["after_short_commit"]
    if report["before_commit"] == report["after_commit"] and report["before_commit"]:
        commit_str = f"{after_sha}（无新提交）"
    else:
        commit_str = f"{before_sha} -> {after_sha}"
        if report["force_pushed"]:
            commit_str += "（检测到上游历史改写/强推，已自动强制对齐）"
        elif report["commit_count"]:
            commit_str += f"（共 {report['commit_count']} 个新提交）"

    layout_label = "根目录结构" if report["layout"] == "root" else "plugins/ai-kit/ 子目录结构"

    lines.append(f"版本：{ver_str}")
    lines.append(f"提交：{commit_str}")
    lines.append(f"仓库：{report['repo_url']}（分支：{report['branch']}，{layout_label}）")
    lines.append(f"同步目录：{report['target_dir']}")

    commits = report["commits"]
    if commits:
        lines.append("近期提交：")
        for c in commits[:8]:
            lines.append(f"  - {c}")

    lines.append(f"技能（skills/）变化：{format_diff_summary(report['skills_diff'])}")
    lines.append(f"规则（rules/）变化：{format_diff_summary(report['rules_diff'])}")
    other_summary = format_diff_summary(report["other_diff"])
    if other_summary != "无变更":
        lines.append(f"其他文件变化：{other_summary}")

    lines.append(f"当前已安装技能（{len(report['current_skills'])}）：" + ("、".join(report["current_skills"]) or "无"))
    lines.append(f"当前已安装规则（{len(report['current_rules'])}）：" + ("、".join(report["current_rules"]) or "无"))

    conflicts = report["conflicts"]
    mc = conflicts["marketplace_caches"]
    dup = conflicts["duplicate_personal_skills"]
    if mc:
        lines.append("")
        lines.append("[冲突提醒] 检测到旧版 Marketplace 缓存的 ai-kit：")
        for p in mc:
            lines.append(f"  - {p}")
        lines.append("  建议操作：请在 Cursor 的 Plugins / Installed 面板中卸载旧的 Marketplace 版 ai-kit（只需清理一次），避免与本地版重复加载或技能冲突。")
    if dup:
        lines.append("")
        lines.append("[重复技能提醒] 检测到 ~/.cursor/skills/ 下存在与 ai-kit 同名的个人技能：")
        for p in dup:
            lines.append(f"  - {p}")
        lines.append("  如无本地私有修改，建议移除重复目录，避免覆盖插件内新版技能。")
    if not mc and not dup:
        lines.append("冲突检测：未发现旧版 Marketplace 缓存或重复技能。")

    auto = report["auto_update"]
    if auto.get("enabled"):
        interval = auto.get("interval_minutes")
        interval_txt = f"每 {interval} 分钟" if interval else "定时"
        lines.append(f"后台自动更新：已开启（{auto.get('platform')}，{interval_txt} + 开机/登录静默同步）")
    else:
        lines.append("后台自动更新：未开启（发送「/update-ai-kit 开启自动更新」可一键配置后台定时同步）")

    return "\n".join(lines)


def format_status_report(
    cache_dir: Path, target_dir: Path, cursor_dir: Path
) -> Dict[str, object]:
    state = load_json_file(cache_dir / "state.json")
    manifest = read_plugin_manifest(target_dir)
    snapshot = snapshot_plugin_dir(target_dir)
    skills, rules, _ = summarize_components(snapshot)
    conflicts = detect_conflicts(cursor_dir, skills.keys())
    auto_status = get_auto_update_status()

    log_path = cache_dir / "auto-update.log"
    recent_logs: List[str] = []
    if log_path.is_file():
        try:
            recent_logs = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-5:]
        except OSError:
            pass

    return {
        "action": "status",
        "installed": (target_dir / ".cursor-plugin" / "plugin.json").is_file(),
        "version": manifest.get("version"),
        "commit": state.get("installed_commit"),
        "short_commit": state.get("installed_short_commit"),
        "last_sync_at": state.get("last_sync_at"),
        "repo_url": state.get("repo_url") or DEFAULT_REPO_URL,
        "branch": state.get("branch") or DEFAULT_BRANCH,
        "layout": state.get("layout"),
        "target_dir": str(target_dir),
        "cache_repo": str(cache_dir / "repo"),
        "skills": sorted(skills.keys()),
        "rules": sorted(rules.keys()),
        "conflicts": conflicts,
        "auto_update": auto_status,
        "recent_logs": recent_logs,
    }


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cache-dir", help="本地缓存目录（默认 ~/.cache/ai-kit）")
    common.add_argument("--target-dir", help="本地插件目录（默认 ~/.cursor/plugins/local/ai-kit）")
    common.add_argument("--cursor-dir", help="Cursor 配置根目录（默认 ~/.cursor）")
    common.add_argument("--allow-remote", action="store_true", help="仅测试/特殊情况使用：跳过 Remote-SSH 检查")
    common.add_argument("--json", action="store_true", help="输出 JSON 格式报告")

    parser = argparse.ArgumentParser(description="ai-kit 本地插件自更新与后台自动同步工具")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("preflight", parents=[common], help="只读环境检查（防 Remote-SSH 误操作与冲突检测）")

    p_sync = sub.add_parser("sync", parents=[common], help="拉取最新仓库并同步到 ~/.cursor/plugins/local/ai-kit/")
    p_sync.add_argument("--repo", help="Git 仓库地址（默认沿用缓存配置或团队仓库）")
    p_sync.add_argument("--branch", help="目标分支（默认 main）")
    p_sync.add_argument("--skip-fetch", action="store_true", help="跳过 git fetch，直接从现有缓存目录同步")
    p_sync.add_argument("--quiet", action="store_true", help="静默模式（供后台定时任务调用，写入日志）")

    sub.add_parser("status", parents=[common], help="查看当前安装版本、冲突与后台自动更新状态")

    p_enable = sub.add_parser("enable-auto", parents=[common], help="开启后台自动更新定时任务")
    p_enable.add_argument("--repo", help="Git 仓库地址")
    p_enable.add_argument("--branch", help="目标分支")
    p_enable.add_argument(
        "--interval-minutes",
        type=int,
        default=DEFAULT_INTERVAL_MINUTES,
        help="同步间隔（分钟，默认 30）",
    )
    p_enable.add_argument("--skip-initial-sync", action="store_true", help="仅配置定时任务，跳过首次同步")
    p_enable.add_argument("--dry-run", action="store_true", help="仅打印将生成的定时任务配置，不实际注册")
    p_enable.add_argument("--launch-agents-dir", help="测试用：覆盖 macOS LaunchAgents 目录")

    p_disable = sub.add_parser("disable-auto", parents=[common], help="关闭并移除后台自动更新定时任务")
    p_disable.add_argument("--launch-agents-dir", help="测试用：覆盖 macOS LaunchAgents 目录")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cursor_dir = Path(args.cursor_dir).expanduser() if args.cursor_dir else default_cursor_dir()
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else default_cache_dir()
    target_dir = Path(args.target_dir).expanduser() if args.target_dir else default_target_dir(cursor_dir)

    guard_remote_or_exit(args.allow_remote, cursor_dir)

    try:
        if args.command == "preflight":
            status = format_status_report(cache_dir, target_dir, cursor_dir)
            result = {
                "action": "preflight",
                "platform": platform.system(),
                "remote_ssh_detected": False,
                "target_dir": str(target_dir),
                "cache_dir": str(cache_dir),
                "installed": status["installed"],
                "version": status["version"],
                "conflicts": status["conflicts"],
                "auto_update": status["auto_update"],
            }
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"环境检查通过（本机平台：{platform.system()}，非 Remote-SSH 远程主机）")
                print(f"本地插件目录：{target_dir}（{'已安装 v' + str(status['version']) if status['installed'] else '尚未安装'}）")
                mc = status["conflicts"]["marketplace_caches"]
                if mc:
                    print("检测到旧版 Marketplace 缓存：" + "、".join(mc))
                else:
                    print("未检测到旧版 Marketplace 缓存冲突。")
            return EXIT_OK

        if args.command == "sync":
            report = perform_sync(
                cache_dir=cache_dir,
                target_dir=target_dir,
                cursor_dir=cursor_dir,
                repo_url=args.repo,
                branch=args.branch,
                skip_fetch=args.skip_fetch,
                quiet=args.quiet,
            )
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            elif not args.quiet:
                print(format_sync_report(report))
            return EXIT_OK

        if args.command == "status":
            status = format_status_report(cache_dir, target_dir, cursor_dir)
            if args.json:
                print(json.dumps(status, ensure_ascii=False, indent=2))
            else:
                print("=== ai-kit 状态 ===")
                print(f"安装状态：{'已安装' if status['installed'] else '未安装'}")
                if status["version"]:
                    print(f"当前版本：{status['version']}（提交：{status['short_commit'] or '未知'}）")
                print(f"上次同步：{status['last_sync_at'] or '未记录'}")
                print(f"同步目录：{status['target_dir']}")
                print(f"技能（{len(status['skills'])}）：" + ("、".join(status["skills"]) or "无"))
                print(f"规则（{len(status['rules'])}）：" + ("、".join(status["rules"]) or "无"))
                mc = status["conflicts"]["marketplace_caches"]
                dup = status["conflicts"]["duplicate_personal_skills"]
                if mc:
                    print("[冲突提醒] 旧版 Marketplace 缓存：" + "、".join(mc))
                if dup:
                    print("[重复技能提醒] ~/.cursor/skills/ 同名目录：" + "、".join(dup))
                if not mc and not dup:
                    print("冲突检测：无冲突")
                auto = status["auto_update"]
                print(f"后台自动更新：{'已开启' if auto.get('enabled') else '未开启'}（{auto.get('platform')}）")
                if status["recent_logs"]:
                    print("最近自动更新日志：")
                    for line in status["recent_logs"]:
                        print(f"  {line}")
            return EXIT_OK

        if args.command == "enable-auto":
            sync_report = None
            if not args.skip_initial_sync and not args.dry_run:
                sync_report = perform_sync(
                    cache_dir=cache_dir,
                    target_dir=target_dir,
                    cursor_dir=cursor_dir,
                    repo_url=args.repo,
                    branch=args.branch,
                    skip_fetch=False,
                    quiet=False,
                )
            la_dir = Path(args.launch_agents_dir).expanduser() if args.launch_agents_dir else None
            auto_res = enable_auto_update(
                target_dir=target_dir,
                cache_dir=cache_dir,
                cursor_dir=cursor_dir,
                interval_minutes=args.interval_minutes,
                dry_run=args.dry_run,
                launch_agents_dir=la_dir,
            )
            combined = {"sync": sync_report, "auto_update": auto_res}
            if args.json:
                print(json.dumps(combined, ensure_ascii=False, indent=2))
            else:
                if sync_report:
                    print(format_sync_report(sync_report))
                    print("")
                if args.dry_run:
                    print(f"[DRY-RUN] 将配置 {auto_res['platform']} 自动更新（每 {args.interval_minutes} 分钟 + 开机/登录）：")
                    if "content" in auto_res:
                        print(auto_res["content"])
                    elif "command" in auto_res:
                        print(auto_res["command"])
                else:
                    print(f"已开启后台自动更新（{auto_res['platform']}）：每 {args.interval_minutes} 分钟及开机/登录时静默同步。")
                    if auto_res.get("config_path"):
                        print(f"配置文件：{auto_res['config_path']}")
                    if auto_res.get("task_name"):
                        print(f"计划任务名：{auto_res['task_name']}")
                    print(f"日志文件：{auto_res.get('log_path')}")
            return EXIT_OK

        if args.command == "disable-auto":
            la_dir = Path(args.launch_agents_dir).expanduser() if args.launch_agents_dir else None
            res = disable_auto_update(launch_agents_dir=la_dir)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                if res["was_enabled"]:
                    print(f"已关闭并移除后台自动更新（{res['platform']}）。已安装的 ai-kit 插件保持不变。")
                else:
                    print(f"后台自动更新本就未开启（{res['platform']}），无需清理。")
            return EXIT_OK

    except SyncError as exc:
        if getattr(args, "quiet", False):
            append_auto_log(cache_dir / "auto-update.log", f"ERROR {exc}")
        sys.stderr.write(f"[ERROR] {exc}\n")
        return EXIT_ERROR

    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
