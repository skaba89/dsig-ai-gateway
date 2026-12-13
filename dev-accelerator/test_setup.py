import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from setup_dev import ADAPTERS, apply


class InstallTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "state"
        self.catalog = self.root / "catalog.json"
        self.catalog.write_text('{"dsig-test":"V1"}')
        for key in ADAPTERS:
            path = self.root / "adapters" / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Test")

    def invoke(self, action, preview=False):
        with redirect_stdout(io.StringIO()):
            return apply(self.root, self.state, action, preview, self.root)

    def test_cycle(self):
        self.assertEqual(self.invoke("install", True), len(ADAPTERS) + 2)
        self.assertFalse(self.state.exists())
        self.invoke("install")
        self.assertEqual(self.invoke("install"), 0)
        self.catalog.write_text('{"dsig-test":"V2"}')
        self.assertEqual(self.invoke("update"), 2)
        self.assertEqual(self.invoke("update"), 0)
        self.invoke("rollback")
        skill = self.root / ".agents/skills/dsig-test/SKILL.md"
        self.assertEqual(skill.read_text(), "V1")
        self.invoke("uninstall")
        self.assertFalse(skill.exists())
        self.assertEqual(self.invoke("uninstall"), 0)
        self.invoke("rollback")
        self.assertEqual(skill.read_text(), "V1")

    def test_existing_instructions_are_kept(self):
        path = self.root / "CLAUDE.md"
        path.write_text("original")
        self.assertEqual(self.invoke("install"), len(ADAPTERS) + 1)
        self.assertEqual(self.invoke("update"), 0)
        self.assertEqual(path.read_text(), "original")
        self.invoke("uninstall")
        self.assertEqual(path.read_text(), "original")
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_third_party(self):
        skill = self.root / ".claude/skills/dsig-test/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("tiers")
        with self.assertRaises(ValueError):
            self.invoke("install")
        self.assertFalse((self.root / ".agents").exists())
        self.assertEqual(skill.read_text(), "tiers")
        skill.unlink()
        self.invoke("install")
        path = self.root / "CLAUDE.md"
        path.write_text("edited")
        for action in ("update", "uninstall"):
            with self.assertRaises(ValueError):
                self.invoke(action)
        self.assertEqual(path.read_text(), "edited")

    def test_other_repository_gets_skills_only(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(apply(self.root, self.state, "install", False, self.root, adapters=False), 2)
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_invalid_slug(self):
        self.catalog.write_text('{"dsig-../unsafe":"V1"}')
        with self.assertRaises(ValueError):
            self.invoke("install")

    def test_link(self):
        try:
            (self.root / ".agents").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("symlink unavailable")
        with self.assertRaises(ValueError):
            self.invoke("install")

    def test_recover_io_error(self):
        self.invoke("install")
        self.catalog.write_text('{"dsig-test":"V2"}')
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.invoke("update")
        self.assertEqual(self.invoke("update", True), 2)
