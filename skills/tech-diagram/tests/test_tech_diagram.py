from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFERENCE_MD = SKILL_DIR / "reference.md"
TEMPLATES_DIR = SKILL_DIR / "templates"

EXPECTED_TEMPLATES = (
    "architecture.html",
    "swimlane.html",
    "sequence.html",
    "state-machine.html",
    "er-diagram.html",
    "capability-matrix.html",
)


class TechDiagramSkillTests(unittest.TestCase):
    def test_skill_frontmatter_and_structure(self):
        self.assertTrue(SKILL_MD.is_file(), "SKILL.md must exist")
        self.assertTrue(REFERENCE_MD.is_file(), "reference.md must exist")

        text = SKILL_MD.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(match, "SKILL.md must begin with YAML frontmatter")
        frontmatter = match.group(1)

        self.assertRegex(frontmatter, r"(?m)^name:\s*tech-diagram\s*$")
        self.assertRegex(frontmatter, r"(?m)^description:\s*.+$")
        self.assertIn("reference.md", text)

        for name in EXPECTED_TEMPLATES:
            self.assertTrue((TEMPLATES_DIR / name).is_file(), f"{name} must exist")
            self.assertIn(f"templates/{name}", text)

    def test_showcase_doc_and_relative_assets(self):
        showcase = SKILL_DIR / "showcase.md"
        self.assertTrue(showcase.is_file(), "showcase.md must exist")
        content = showcase.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", content, "showcase.md must use relative paths only")
        img_paths = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", content)
        self.assertGreaterEqual(len(img_paths), len(EXPECTED_TEMPLATES))
        for rel in img_paths:
            self.assertFalse(rel.startswith("/"), f"Image path must be relative: {rel}")
            self.assertTrue((SKILL_DIR / rel).is_file(), f"Missing showcase asset: {rel}")

    def test_templates_are_offline_and_have_export_controls(self):
        for name in EXPECTED_TEMPLATES:
            tpl = TEMPLATES_DIR / name
            html = tpl.read_text(encoding="utf-8")
            with self.subTest(template=name):
                self.assertNotRegex(
                    html,
                    r"""(?:src|href)\s*=\s*["']https?://""",
                    f"{name} must not depend on external CDN links",
                )
                for required_id in (
                    'id="diagram-canvas"',
                    'id="connector-layer"',
                    'id="btn-export-svg"',
                    'id="btn-export-png"',
                    'id="btn-print"',
                ):
                    self.assertIn(required_id, html)
                self.assertIn("function compilePureSVG()", html)
                self.assertIn("export-mode", html)
                self.assertIn("@media print", html)

    def test_template_connector_references_exist_in_dom(self):
        for name in EXPECTED_TEMPLATES:
            if name == "capability-matrix.html":
                continue
            tpl = TEMPLATES_DIR / name
            html = tpl.read_text(encoding="utf-8")
            with self.subTest(template=name):
                dom_ids = set(re.findall(r'\bid="([^"]+)"', html))
                script_match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
                self.assertIsNotNone(script_match)
                script = script_match.group(1)
                config_match = re.search(
                    r"const DIAGRAM_CONFIG\s*=\s*(\{.*?\n\s*\});", script, re.DOTALL
                )
                self.assertIsNotNone(config_match, "DIAGRAM_CONFIG block must exist")
                config_block = config_match.group(1)
                referenced = set(
                    re.findall(r"\b(?:from|to|el)\s*:\s*'([^']+)'", config_block)
                )
                if name == "sequence.html":
                    part_match = re.search(r"participants\s*:\s*\[([^\]]+)\]", config_block)
                    self.assertIsNotNone(part_match)
                    referenced |= set(re.findall(r"'([^']+)'", part_match.group(1)))
                self.assertTrue(referenced, "DIAGRAM_CONFIG must reference node IDs")
                missing = referenced - dom_ids
                self.assertEqual(
                    missing, set(), f"{name} references unknown IDs: {missing}"
                )

    def test_template_inline_javascript_syntax(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available for JS syntax validation")

        for name in EXPECTED_TEMPLATES:
            tpl = TEMPLATES_DIR / name
            html = tpl.read_text(encoding="utf-8")
            script_match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
            self.assertIsNotNone(script_match)
            with self.subTest(template=name):
                with tempfile.NamedTemporaryFile(
                    suffix=".js", mode="w", encoding="utf-8", delete=False
                ) as tmp:
                    tmp.write(script_match.group(1))
                    tmp_path = Path(tmp.name)
                try:
                    proc = subprocess.run(
                        [node, "--check", str(tmp_path)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"JS syntax error in {name}:\n{proc.stderr}",
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
