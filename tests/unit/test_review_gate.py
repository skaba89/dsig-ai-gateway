from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import review_gate as gate  # noqa: E402

SHA = "a" * 40


def review(user: str, *, state: str = "APPROVED", sha: str = SHA) -> dict:
    return {
        "state": state,
        "commit_id": sha,
        "author_association": "COLLABORATOR",
        "user": {"login": user, "type": "User"},
        "html_url": f"https://github.com/reviews/{user}",
        "submitted_at": "2026-12-09T15:00:00Z",
    }


def test_changed_sha_requires_approval_from_distinct_reviewer():
    with pytest.raises(gate.GateError, match="distinct"):
        gate.approvals("author", SHA, [review("Author"), review("reviewer", sha="b" * 40)])
    assert gate.approvals("author", SHA, [review("reviewer")])[0]["reviewer"] == "reviewer"


def test_unresolved_observation_blocks_new_sha_even_with_another_approval():
    old = review("first", state="CHANGES_REQUESTED", sha="b" * 40)
    with pytest.raises(gate.GateError, match="Demandes de correction actives"):
        gate.approvals("author", SHA, [old, review("second")])
    assert gate.approvals("author", SHA, [old, review("first")])[0]["reviewer"] == "first"


@pytest.mark.parametrize("conclusion", ["FAILURE", "SKIPPED", "CANCELLED", ""])
def test_required_checks_fail_closed(conclusion):
    results = [{"name": "measure", "workflowName": "rag-eval", "conclusion": conclusion, "status": "QUEUED"}]
    with pytest.raises(gate.GateError, match="CI incomplète"):
        gate.check_snapshot(results, {"rag-eval / measure"})


def test_junit_requires_no_skips_or_failures_in_any_suite(tmp_path):
    path = tmp_path / "integration.xml"
    path.write_text('<testsuites><testsuite tests="4" skipped="0" failures="0" errors="0"/></testsuites>')
    assert gate.integration_counts(path) == {"tests": 4, "skipped": 0, "failures": 0, "errors": 0}
    path.write_text('<testsuites><testsuite tests="4" skipped="1" failures="0" errors="0"/></testsuites>')
    with pytest.raises(gate.GateError, match="sans test ignoré"):
        gate.integration_counts(path)


def test_integration_revision_refuses_a_stale_base_or_another_pull_request(tmp_path):
    head, base, merged = SHA, "b" * 40, "c" * 40
    path = tmp_path / "integration-revision.json"
    path.write_text(json.dumps({
        "event": "pull_request", "head_sha": head, "base_sha": base, "pull_request": 73,
        "tested_sha": merged,
    }))
    assert gate.tested_revision(path, head, base=base, pr=73) == merged
    with pytest.raises(gate.GateError, match="autre base"):
        gate.tested_revision(path, head, base="d" * 40, pr=73)
    with pytest.raises(gate.GateError, match="autre PR"):
        gate.tested_revision(path, head, base=base, pr=74)


def test_pre_merge_evidence_requires_a_revision_and_legacy_push_remains_readable(tmp_path):
    path = tmp_path / "integration-revision.json"
    with pytest.raises(gate.GateError, match="absente"):
        gate.tested_revision(path, SHA, base="b" * 40, pr=73)
    assert gate.tested_revision(path, SHA) == SHA


def test_junit_refuses_xml_declarations_of_external_content(tmp_path):
    path = tmp_path / "integration.xml"
    path.write_text('<?xml version="1.0"?><!DOCTYPE testsuite><testsuite/>', encoding="utf-8")
    with pytest.raises(gate.GateError, match="inattendu"):
        gate.integration_counts(path)


def test_reviewer_threads_are_paginated(monkeypatch):
    cursors = []

    def graphql(*args):
        cursor = args[-1] if args[-1].startswith("cursor=") else ""
        cursors.append(cursor)
        i = len(cursors)
        return json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
            "nodes": [{"path": f"file-{i}", "isResolved": i == 1}],
            "pageInfo": {"hasNextPage": i < 3, "endCursor": str(i)},
        }}}}})

    monkeypatch.setattr(gate, "gh", graphql)
    assert gate.unresolved_threads("owner/repo", 12) == ["file-2", "file-3"]
    assert cursors == ["", "cursor=1", "cursor=2"]
