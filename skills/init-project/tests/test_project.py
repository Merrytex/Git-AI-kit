"""python3 -B tests/test_project.py; add RUN_DOCKER_TEST=1 for an isolated live stack."""

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "starter/scripts"))
import project


class SkillTest(unittest.TestCase):
    def test_manual_skill_and_resources(self):
        document = (SKILL / "SKILL.md").read_text()
        _, header, _ = document.split("---\n", 2)
        self.assertIn("name: " + SKILL.name + "\n", header)
        self.assertIn("disable-model-invocation: true\n", header)
        self.assertIn("/init-project", header)
        self.assertLess(len(document.splitlines()), 500)
        for guide in SKILL.glob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", guide.read_text()):
                target = urlsplit(link)
                if not target.scheme and not target.netloc and target.path:
                    self.assertTrue((guide.parent / target.path).is_file(), (guide.name, link))
        self.assertTrue((SKILL / "starter/.gitignore").is_file())


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        shutil.copytree(str(SKILL / "starter"), str(root))
        self.live = Path(tmp.name) / "live"
        self.live.mkdir()
        changes = patch.multiple(project, ROOT=root, APPS=root / "apps", LIVE=self.live)
        changes.start()
        self.addCleanup(changes.stop)
        self.name = "test-" + secrets.token_hex(6)
        self.app = project.APPS / self.name

    def git(self, *args):
        return project.output("git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                              "-c", "commit.gpgsign=false", *args)

    def cli(self, action, *extra):
        with patch.object(sys, "argv", ["project.py", action, self.name, *extra]), \
                patch.object(Path, "cwd", return_value=project.ROOT):
            project.main()

    def prepare_git(self):
        remote = str(self.live.parent / "origin.git")
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", "-b", "main", remote)
        self.git("remote", "add", "origin", remote)
        self.git("add", ".")
        self.git("commit", "-qm", "template")
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-q", "--no-track", "-c", "project/" + self.name, "origin/main")
        self.cli("new")
        self.git("add", "apps/" + self.name)
        self.git("commit", "-qm", "new app")
        self.git("push", "-q", "origin", "HEAD")

    def test_generation(self):
        with self.assertRaisesRegex(ValueError, "独立业务仓库"):
            self.cli("new")
        self.git("init", "-q", "-b", "main")
        self.cli("new", "--origin", "https://example.org")
        data = project.check(self.app, self.name, offline=True)
        self.assertEqual(project.config(data)["PUBLIC_URL"],
                         "https://example.org/{}/webapp/".format(self.name))
        with self.assertRaises(ValueError):
            project.create(self.name, None, "")
        with self.assertRaises(ValueError):
            project.create("other", data["port"], "")
        with self.assertRaises(ValueError):
            project.create("other", None, "https://example.org/path")
        self.assertFalse((self.app / "config.env").exists())
        self.assertFalse((project.APPS / "_template/project.json").exists())
        for name in ("../app", "9demo", "_template", "a-", "a" * 41):
            with self.assertRaises(ValueError):
                project.validate(name, 18001, "")

    def test_export_only_pushed_app(self):
        self.prepare_git()
        (self.app / "config.env").write_text("IGNORED=1\n")
        stage = self.live / "stage"
        project.stage_commit(self.name, stage)
        self.assertFalse((stage / "config.env").exists())
        self.assertFalse((stage / "scripts").exists())
        self.assertTrue((stage / "compose.yaml").is_file())
        self.git("commit", "--allow-empty", "-qm", "not pushed")
        with self.assertRaisesRegex(ValueError, "远端分支"):
            project.stage_commit(self.name, stage)

    @unittest.skipUnless(os.getenv("RUN_DOCKER_TEST") == "1", "显式启用容器测试")
    def test_live_stack(self):
        self.prepare_git()
        name = self.name
        live = self.live / name
        current = live / "current"
        env = live / "config.env"

        def run(*args):
            project.compose(current, env, name, *args)

        def cleanup():
            # Only this fixture's randomly named project and temporary volumes.
            if (current / "compose.yaml").exists() and env.exists():
                run("down", "--volumes", "--rmi", "local")

        self.addCleanup(cleanup)
        self.cli("deploy")
        revision = (current / ".revision").read_text()
        original = env.read_bytes()
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        data = json.loads((current / "project.json").read_text())
        self.cli("deploy")
        self.assertFalse((self.live / "_backups").exists())
        run("stop", "redis")
        with self.assertRaises(HTTPError) as error:
            project.health(data)
        self.assertEqual(error.exception.code, 503)
        run("up", "-d", "--wait", "redis")
        (self.app / "change.txt").write_text("second version\n")
        self.git("add", "apps/" + name)
        self.git("commit", "-qm", "second release")
        self.git("push", "-q", "origin", "HEAD")
        self.cli("deploy")
        self.assertTrue((current / "change.txt").exists())
        backup, = (self.live / "_backups" / name).iterdir()
        self.assertRegex(backup.name, project.BACKUP)
        self.assertGreater((backup / "postgres.dump").stat().st_size, 0)
        self.cli("rollback", "--backup", backup.name)
        self.assertEqual((current / ".revision").read_text(), revision)
        self.assertFalse((current / "change.txt").exists())
        self.assertTrue(env.read_bytes() == original)
        self.cli("health")


if __name__ == "__main__":
    unittest.main(verbosity=2)
