"""Dépôt privé : les bancs longs restent manuels, les contrôles exigés par la porte restent automatiques."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def triggers(name: str) -> str:
    text = (ROOT / ".github/workflows" / f"{name}.yml").read_text(encoding="utf-8")
    return text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]


@pytest.mark.parametrize("name", ["model-bench", "d03-qwen-diagnostic", "dev-accelerator-qualification"])
def test_long_benches_are_manual(name):
    on = triggers(name)
    assert "  workflow_dispatch:" in on
    assert "pull_request:" not in on and "push:" not in on


@pytest.mark.parametrize("name", ["ci", "integration", "backup-restore"])
def test_gate_workflows_still_run_after_merge(name):
    on = triggers(name)
    assert "  pull_request:" in on
    assert '    branches: [main, "integration/**"]' in on


def test_required_pr_workflows_have_no_path_filter():
    for name in ("ci", "integration"):
        assert "paths" not in triggers(name)


def test_a_publication_is_never_cancelled():
    text = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text
