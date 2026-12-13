import json
import unittest
from pathlib import Path

ROOT = Path(__file__).parent


class SkillTests(unittest.TestCase):
    def test_catalog(self):
        catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(len(catalog), 20)
        self.assertTrue({"dsig-review", "dsig-ci"}.issubset(catalog))
        for name, body in catalog.items():
            with self.subTest(name=name):
                self.assertRegex(name, r"^dsig-[a-z]+(-[a-z]+)*$")
                self.assertRegex(body, rf"^---\nname: {name}\ndescription: [^:\n]+\n---\n\n1\. ")
                self.assertIn("\n3. ", body)

    def test_templates(self):
        root = ROOT / "adapters"
        self.assertTrue((root / "AGENTS.md").is_file())
        self.assertIn("@AGENTS.md", (root / "CLAUDE.md").read_text(encoding="utf-8"))
        rule = (root / ".cursor/rules/dsig.mdc").read_text(encoding="utf-8")
        self.assertIn('globs: "dev-accelerator/**"\nalwaysApply: false\n---', rule)
        self.assertFalse(list(root.rglob("*mcp*")))
