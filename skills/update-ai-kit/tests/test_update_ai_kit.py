"""Offline unit tests for the update-ai-kit skill.

Run from ai-kit root:
    python3 -B -m unittest discover -s skills/update-ai-kit/tests -v
"""

import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit


SKILL = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL.parents[1]
PY_SCRIPT = SKILL / "scripts" / "update_ai_kit.py"
PS_SCRIPT = SKILL / "scripts" / "update_ai_kit.ps1"


def load_module():
    spec = importlib.util.spec_from_file_location("update_ai_kit_mod", str(PY_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


MOD = load_module()


def git(*args, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    })
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=check,
    )


def run_cli(*args, env=None, check: bool = True) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-B", str(PY_SCRIPT), *args],
        env=merged,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=check,
    )


def write_files(root: Path, files: dict) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def init_bare_upstream(tmp: Path, layout: str = "root"):
    bare = tmp / "upstream.git"
    work = tmp / "work"
    bare.mkdir()
    work.mkdir()
    git("init", "--bare", str(bare), cwd=tmp)
    git("init", "-b", "main", cwd=work)
    git("remote", "add", "origin", str(bare), cwd=work)

    prefix = "" if layout == "root" else "plugins/ai-kit/"
    base_files = {
        f"{prefix}.cursor-plugin/plugin.json": json.dumps({
            "name": "ai-kit",
            "version": "1.4.0",
            "description": "test plugin",
        }),
        ".cursor-plugin/marketplace.json": json.dumps({"name": "ai-kit"}),
        f"{prefix}skills/alpha/SKILL.md": "---\nname: alpha\n---\nalpha v1\n",
        f"{prefix}skills/alpha/scripts/run.sh": "#!/bin/sh\necho ok\n",
        f"{prefix}skills/beta/SKILL.md": "---\nname: beta\n---\nbeta v1\n",
        f"{prefix}rules/style.mdc": "---\nalwaysApply: false\n---\nrule v1\n",
        f"{prefix}mcp.json": "{}\n",
    }
    write_files(work, base_files)
    os.chmod(str(work / f"{prefix}skills/alpha/scripts/run.sh"), 0o755)
    git("add", "-A", cwd=work)
    git("commit", "-m", "feat: initial v1.4.0", cwd=work)
    git("push", "-u", "origin", "main", cwd=work)
    return bare, work


class SkillMetadataTest(unittest.TestCase):
    def test_frontmatter_links_and_natural_language_invocation(self):
        document = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        parts = document.split("---\n", 2)
        self.assertEqual(len(parts), 3)
        header = parts[1]
        self.assertIn("name: " + SKILL.name + "\n", header)
        self.assertIn("/update-ai-kit", header)
        self.assertIn("更新一下 ai-kit", header)
        # Must allow model auto-invocation so natural language triggers work
        self.assertNotIn("disable-model-invocation: true", header)
        self.assertLess(len(document.splitlines()), 500)

        for guide in SKILL.glob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", guide.read_text(encoding="utf-8")):
                target = urlsplit(link)
                if not target.scheme and not target.netloc and target.path:
                    self.assertTrue((guide.parent / target.path).is_file(), (guide.name, link))

    def test_scripts_exist_valid_and_ps1_has_utf8_bom(self):
        self.assertTrue(PY_SCRIPT.is_file())
        self.assertTrue(os.access(str(PY_SCRIPT), os.X_OK))
        self.assertTrue(PS_SCRIPT.is_file())

        # Python syntax check
        compile(PY_SCRIPT.read_text(encoding="utf-8"), str(PY_SCRIPT), "exec")

        # PowerShell UTF-8 BOM check (critical for Windows PowerShell 5.1 Chinese text)
        raw_ps1 = PS_SCRIPT.read_bytes()
        self.assertTrue(raw_ps1.startswith(b"\xef\xbb\xbf"), "update_ai_kit.ps1 must have UTF-8 BOM")
        ps1_text = raw_ps1.decode("utf-8-sig")
        for token in (
            "preflight",
            "sync",
            "status",
            "enable-auto",
            "disable-auto",
            "TexCloud-ai-kit-auto-update",
            "-WindowStyle Hidden",
            "plugins",
        ):
            self.assertIn(token, ps1_text)

    def test_readme_bash_oneliner_valid_syntax(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("/update-ai-kit", readme)
        blocks = re.findall(r"```bash\n(.*?)\n```", readme, flags=re.S)
        self.assertTrue(blocks, "Expected macOS bash one-liner in README.md")
        res = subprocess.run(
            ["bash", "-n", "-c", blocks[0]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


class RemoteSshGuardTest(unittest.TestCase):
    def test_remote_detection_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            cursor_dir = Path(tmp) / ".cursor"

            # Local macOS and Windows always allowed
            self.assertEqual(MOD.detect_remote_ssh("Darwin", {"SSH_CONNECTION": "1.2.3.4"}, 501, cursor_dir)[0], False)
            self.assertEqual(MOD.detect_remote_ssh("Windows", {}, None, cursor_dir)[0], False)

            # Linux remote indicators blocked
            for label, env, euid in [
                ("ssh_connection", {"SSH_CONNECTION": "10.0.0.1 12345 10.0.0.2 22", "DISPLAY": ":0"}, 1000),
                ("ssh_tty", {"SSH_TTY": "/dev/pts/0", "DISPLAY": ":0"}, 1000),
                ("cursor_server_path", {"PATH": "/home/u/.cursor-server/bin/abc:/usr/bin", "DISPLAY": ":0"}, 1000),
                ("antigravity_server_path", {"PATH": "/home/u/.antigravity-server/bin/x:/usr/bin", "DISPLAY": ":0"}, 1000),
                ("remote_containers", {"REMOTE_CONTAINERS": "true", "DISPLAY": ":0"}, 1000),
                ("root_linux", {"DISPLAY": ":0"}, 0),
                ("headless_linux", {"PATH": "/usr/bin"}, 1000),
            ]:
                with self.subTest(case=label):
                    blocked, reasons = MOD.detect_remote_ssh("Linux", env, euid, cursor_dir)
                    self.assertTrue(blocked, label)
                    self.assertTrue(reasons, label)

            # Local Linux desktop with GUI allowed
            blocked, reasons = MOD.detect_remote_ssh(
                "Linux",
                {"PATH": "/usr/local/bin:/usr/bin", "DISPLAY": ":0"},
                1000,
                cursor_dir,
            )
            self.assertFalse(blocked, reasons)


class SyncEngineTest(unittest.TestCase):
    def test_root_layout_first_install_incremental_update_and_force_push(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            bare, work = init_bare_upstream(tmp, layout="root")
            cache_dir = tmp / "cache"
            cursor_dir = tmp / ".cursor"
            target_dir = cursor_dir / "plugins" / "local" / "ai-kit"

            # 1) First install
            res1 = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--repo", str(bare),
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            r1 = json.loads(res1.stdout)
            self.assertTrue(r1["first_install"])
            self.assertTrue(r1["updated"])
            self.assertEqual(r1["layout"], "root")
            self.assertEqual(r1["after_version"], "1.4.0")
            self.assertEqual(r1["skills_diff"]["added"], ["alpha", "beta"])
            self.assertEqual(r1["rules_diff"]["added"], ["style.mdc"])
            self.assertTrue((target_dir / ".cursor-plugin" / "plugin.json").is_file())
            self.assertFalse((target_dir / ".cursor-plugin" / "marketplace.json").exists())
            self.assertTrue(os.access(str(target_dir / "skills" / "alpha" / "scripts" / "run.sh"), os.X_OK))

            # 2) Repeat sync when up-to-date
            res_same = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            r_same = json.loads(res_same.stdout)
            self.assertFalse(r_same["first_install"])
            self.assertFalse(r_same["updated"])
            self.assertFalse(r_same["files_changed"])

            # 3) Upstream incremental update: bump version, modify alpha, remove beta, add gamma, add rule
            write_files(work, {
                ".cursor-plugin/plugin.json": json.dumps({"name": "ai-kit", "version": "1.5.0"}),
                "skills/alpha/SKILL.md": "---\nname: alpha\n---\nalpha v2\n",
                "skills/gamma/SKILL.md": "---\nname: gamma\n---\ngamma v1\n",
                "rules/style.mdc": "---\nalwaysApply: false\n---\nrule v2\n",
                "rules/api.mdc": "---\nalwaysApply: true\n---\napi rule\n",
            })
            (work / "skills" / "beta" / "SKILL.md").unlink()
            git("add", "-A", cwd=work)
            git("commit", "-m", "feat: add gamma and update alpha", cwd=work)
            git("push", "origin", "main", cwd=work)

            res2 = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            r2 = json.loads(res2.stdout)
            self.assertTrue(r2["updated"])
            self.assertFalse(r2["force_pushed"])
            self.assertEqual(r2["before_version"], "1.4.0")
            self.assertEqual(r2["after_version"], "1.5.0")
            self.assertEqual(r2["commit_count"], 1)
            self.assertEqual(r2["skills_diff"]["added"], ["gamma"])
            self.assertEqual(r2["skills_diff"]["modified"], ["alpha"])
            self.assertEqual(r2["skills_diff"]["removed"], ["beta"])
            self.assertEqual(r2["rules_diff"]["added"], ["api.mdc"])
            self.assertEqual(r2["rules_diff"]["modified"], ["style.mdc"])
            self.assertFalse((target_dir / "skills" / "beta").exists())
            self.assertTrue((target_dir / "skills" / "gamma" / "SKILL.md").is_file())

            # 4) Upstream force-push (rewrite history)
            write_files(work, {
                ".cursor-plugin/plugin.json": json.dumps({"name": "ai-kit", "version": "1.5.1"}),
                "skills/gamma/SKILL.md": "---\nname: gamma\n---\ngamma rewritten\n",
            })
            git("add", "-A", cwd=work)
            git("commit", "--amend", "-m", "feat: rewritten history v1.5.1", cwd=work)
            git("push", "--force", "origin", "main", cwd=work)

            res3 = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            r3 = json.loads(res3.stdout)
            self.assertTrue(r3["updated"])
            self.assertTrue(r3["force_pushed"])
            self.assertEqual(r3["before_version"], "1.5.0")
            self.assertEqual(r3["after_version"], "1.5.1")
            self.assertEqual(r3["skills_diff"]["modified"], ["gamma"])
            self.assertIn("gamma rewritten", (target_dir / "skills" / "gamma" / "SKILL.md").read_text(encoding="utf-8"))

    def test_plugins_subdir_layout_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            bare, _ = init_bare_upstream(tmp, layout="plugins/ai-kit")
            cache_dir = tmp / "cache"
            cursor_dir = tmp / ".cursor"
            target_dir = cursor_dir / "plugins" / "local" / "ai-kit"

            res = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--repo", str(bare),
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            report = json.loads(res.stdout)
            self.assertEqual(report["layout"], "plugins/ai-kit")
            self.assertTrue((target_dir / ".cursor-plugin" / "plugin.json").is_file())
            self.assertTrue((target_dir / "skills" / "alpha" / "SKILL.md").is_file())
            self.assertFalse((target_dir / "plugins").exists())

    def test_takeover_from_manual_install_without_state_file(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            bare, _ = init_bare_upstream(tmp, layout="root")
            cache_dir = tmp / "cache"
            cursor_dir = tmp / ".cursor"
            target_dir = cursor_dir / "plugins" / "local" / "ai-kit"

            # Pre-populate target manually with an older version
            write_files(target_dir, {
                ".cursor-plugin/plugin.json": json.dumps({"name": "ai-kit", "version": "1.2.0"}),
                "skills/alpha/SKILL.md": "---\nname: alpha\n---\nalpha old\n",
                "rules/style.mdc": "rule old\n",
            })

            res = run_cli(
                "sync",
                "--allow-remote",
                "--json",
                "--repo", str(bare),
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            report = json.loads(res.stdout)
            self.assertFalse(report["first_install"])
            self.assertEqual(report["before_version"], "1.2.0")
            self.assertEqual(report["after_version"], "1.4.0")
            self.assertIsNone(report["before_commit"])
            self.assertEqual(report["skills_diff"]["added"], ["beta"])
            self.assertEqual(report["skills_diff"]["modified"], ["alpha"])
            self.assertEqual(report["rules_diff"]["modified"], ["style.mdc"])


class ConflictDetectionAndSchedulerTest(unittest.TestCase):
    def test_conflict_detection_precision(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            cursor_dir = Path(tmp_str) / ".cursor"
            # Legacy marketplace caches
            (cursor_dir / "plugins" / "cache" / "ai-kit" / "ai-kit" / "abc123").mkdir(parents=True)
            (cursor_dir / "plugins" / "cache" / "texcloud" / "ai-kit" / "def456").mkdir(parents=True)
            # Unrelated marketplace plugin (must NOT be flagged)
            (cursor_dir / "plugins" / "cache" / "cursor-public" / "figma" / "999").mkdir(parents=True)
            # Duplicate personal skill + unrelated personal skill
            (cursor_dir / "skills" / "stability-review").mkdir(parents=True)
            (cursor_dir / "skills" / "huashu-design").mkdir(parents=True)

            conflicts = MOD.detect_conflicts(cursor_dir, ["stability-review", "update-ai-kit"])
            self.assertEqual(len(conflicts["marketplace_caches"]), 2)
            self.assertTrue(any("cache/ai-kit" in p for p in conflicts["marketplace_caches"]))
            self.assertTrue(any("texcloud/ai-kit" in p for p in conflicts["marketplace_caches"]))
            self.assertFalse(any("figma" in p for p in conflicts["marketplace_caches"]))
            self.assertEqual(len(conflicts["duplicate_personal_skills"]), 1)
            self.assertTrue(conflicts["duplicate_personal_skills"][0].endswith("stability-review"))

    def test_launchd_plist_rendering_and_quiet_logging(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            bare, _ = init_bare_upstream(tmp, layout="root")
            cache_dir = tmp / "cache"
            cursor_dir = tmp / ".cursor"
            target_dir = cursor_dir / "plugins" / "local" / "ai-kit"

            plist_bytes = MOD.render_launchd_plist(target_dir, cache_dir, cursor_dir, interval_minutes=30)
            parsed = plistlib.loads(plist_bytes)
            self.assertEqual(parsed["Label"], MOD.LAUNCHD_LABEL)
            self.assertTrue(parsed["RunAtLoad"])
            self.assertEqual(parsed["StartInterval"], 1800)
            self.assertIn("/opt/homebrew/bin", parsed["EnvironmentVariables"]["PATH"])
            self.assertIn("sync --quiet", parsed["ProgramArguments"][2])

            # Dry-run CLI works and rejects invalid intervals
            dry = run_cli(
                "enable-auto",
                "--allow-remote",
                "--dry-run",
                "--interval-minutes", "45",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            self.assertIn("DRY-RUN", dry.stdout)

            bad = run_cli(
                "enable-auto",
                "--allow-remote",
                "--dry-run",
                "--interval-minutes", "2",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
                check=False,
            )
            self.assertNotEqual(bad.returncode, 0)

            # Quiet sync writes timestamped log and suppresses stdout
            q = run_cli(
                "sync",
                "--allow-remote",
                "--quiet",
                "--repo", str(bare),
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            self.assertEqual(q.stdout.strip(), "")
            log_file = cache_dir / "auto-update.log"
            self.assertTrue(log_file.is_file())
            self.assertIn("UPDATED", log_file.read_text(encoding="utf-8"))

            # Status command works cleanly
            st = run_cli(
                "status",
                "--allow-remote",
                "--json",
                "--cache-dir", str(cache_dir),
                "--target-dir", str(target_dir),
                "--cursor-dir", str(cursor_dir),
            )
            st_data = json.loads(st.stdout)
            self.assertTrue(st_data["installed"])
            self.assertEqual(st_data["version"], "1.4.0")
            self.assertEqual(st_data["skills"], ["alpha", "beta"])


if __name__ == "__main__":
    unittest.main()
