"""Contrôle des licences npm (lockfile) : politique livré / outil de construction."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("npmlic", ROOT / "scripts" / "check_npm_licences.py")
npmlic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(npmlic)


def lock(tmp_path, packages):
    p = tmp_path / "package-lock.json"
    p.write_text(json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "x"}, **packages}}))
    return p


def test_repository_lockfiles_are_compliant():
    assert npmlic.main([str(ROOT / "cockpit/package-lock.json"), str(ROOT / "sdk/typescript/package-lock.json")]) == 0


def test_runtime_copyleft_and_missing_licences_are_refused(tmp_path):
    p = lock(tmp_path, {
        "node_modules/ok": {"license": "MIT"},
        "node_modules/gpl": {"license": "GPL-3.0-only"},
        "node_modules/mpl-runtime": {"license": "MPL-2.0"},
        "node_modules/none": {},
        "node_modules/agpl-dev": {"license": "AGPL-3.0", "dev": True},
        "node_modules/mpl-dev": {"license": "MPL-2.0", "dev": True},
    })
    problems = npmlic.check(p)
    assert sorted(x.split(": ", 1)[1].split(" :")[0] for x in problems) == ["agpl-dev", "gpl", "mpl-runtime", "none"]


def test_spdx_expressions(tmp_path):
    assert npmlic.accepted("(MIT OR GPL-3.0)", npmlic.PERMISSIVE)
    assert not npmlic.accepted("MIT AND GPL-3.0", npmlic.PERMISSIVE)
    assert npmlic.accepted("(Apache-2.0 AND BSD-3-Clause)", npmlic.PERMISSIVE)
    assert not npmlic.accepted("BUSL-1.1", npmlic.PERMISSIVE | npmlic.DEV_ONLY)


def test_old_lockfile_is_refused(tmp_path):
    p = tmp_path / "package-lock.json"
    p.write_text(json.dumps({"lockfileVersion": 1, "dependencies": {}}))
    assert npmlic.check(p)
