import tempfile
import unittest
from pathlib import Path

import memory

ROOT = memory.FILE.parents[1]


class MemoryTests(unittest.TestCase):
    def test_project_memory_is_valid(self):
        self.assertEqual(memory.check(memory.FILE.read_text("utf-8"), ROOT), [])

    def test_add_then_check(self):
        text = memory.add("# Mémoire\n", "Choix", "#1, `a.txt`", "raison", "2026-12-13")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            memory.git(root, "init", "-q")
            self.assertEqual(memory.check(text, root), ["Choix : fichier a.txt introuvable"])
            (root / "a.txt").write_text("x")
            self.assertEqual(memory.check(text, root), [])
            self.assertEqual(memory.check(text.replace("a.txt", "abcdef1"), root),
                             ["Choix : commit abcdef1 absent de l'historique"])
            stale = text.replace("a.txt", "parti.txt").replace("Statut : actif", "Statut : remplacé")
            self.assertEqual(memory.check(stale, root), [])
        with self.assertRaises(ValueError):
            memory.add("", "Choix", "#1", "deux\nlignes", "2026-12-13")

    def test_invalid_entries(self):
        good = memory.add("", "Choix", "#1", "raison", "2026-12-13")
        for bad, expected in {
            good.replace("#1", "aucune"): "aucune preuve",
            good.replace("actif", "peut-être"): "statut",
            good.replace("2026-12-13", "2026-13-99"): "date invalide",
            good.replace(" — ", " - "): "titre attendu",
            good + memory.add("", "Avant", "#1", "raison", "2026-12-01"): "ordre chronologique",
            good + good: "titre en double",
            good.replace("raison", "password = abc"): "secret",
            good + "x" * memory.LIMIT: "octets",
        }.items():
            with self.subTest(expected):
                self.assertIn(expected, " ".join(memory.check(bad, ROOT)))
