"""L01 : registre des langues et controle des licences. Fiches synthetiques, aucun modele charge."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))

from language_ai.registry import (  # noqa: E402
    DATA,
    GateRefused,
    Registry,
    RegistryError,
    Stage,
    Status,
    safe_relative,
    verify_artifacts,
)

CONTENT = b"poids factices"
OK_REVIEW = {"status": "approved", "reviewer": "relecteur-01", "date": "2027-01-01", "evidence": "avis-001"}
PENDING = {"status": "pending", "reviewer": "", "date": "", "evidence": ""}


def component(kind, licence="Apache-2.0"):
    return {"kind": kind, "name": "fictif", "licence": licence,
            "evidence_url": "https://example.test/licence", "checked_on": "2027-01-01"}


def model(**changes):
    base = {
        "model_id": "fictif", "task": "tts", "source_url": "https://huggingface.co/exemple/fictif",
        "revision": "a" * 40, "locales": ["sus-Latn"], "generic_codes": [],
        "artifacts": [{"path": "poids/model.safetensors", "sha256": hashlib.sha256(CONTENT).hexdigest(),
                       "size": len(CONTENT)}],
        "components": [component(k) for k in ("weights", "training_data", "voice", "outputs")],
        "reviews": {"legal": OK_REVIEW, "technical": OK_REVIEW, "linguistic": OK_REVIEW},
        "availability": "available", "notes": "",
    }
    return copy.deepcopy(base | changes)


def load(tmp_path, *models, raw=None):
    path = tmp_path / "models.json"
    path.write_text(raw or json.dumps({"schema_version": 1, "models": list(models)}), encoding="utf-8")
    return Registry.load(path)


def test_fully_reviewed_model_is_allowed_at_every_stage(tmp_path):
    registry = load(tmp_path, model())
    for stage in Stage:
        assert registry.require("fictif", stage, "sus-Latn").status is Status.COMMERCIAL_ALLOWED_VERIFIED


@pytest.mark.parametrize("kind", ["weights", "base_model", "training_data", "code", "outputs", "voice"])
@pytest.mark.parametrize(("licence", "status"), [
    ("CC-BY-NC-4.0", "RESEARCH_RESTRICTED"), ("CC-BY-NC-SA-4.0", "RESEARCH_RESTRICTED"),
    ("UNKNOWN", "UNKNOWN_BLOCKED"), ("other", "UNKNOWN_BLOCKED"), ("apache-2.0 ?", "UNKNOWN_BLOCKED"),
])
def test_one_bad_component_blocks_every_stage(tmp_path, kind, licence, status):
    # Cas du modele derive : poids « Apache-2.0 » sur une base non commerciale.
    parts = [c for c in model()["components"] if c["kind"] != kind] + [component(kind, licence)]
    registry = load(tmp_path, model(components=parts))
    for stage in Stage:
        with pytest.raises(GateRefused) as refused:
            registry.require("fictif", stage, "sus-Latn")
        assert f"status:{status}" in refused.value.reasons


@pytest.mark.parametrize("review", [PENDING, PENDING | {"status": "rejected"}])
def test_declared_licence_without_legal_approval_is_refused(tmp_path, review):
    registry = load(tmp_path, model(reviews=model()["reviews"] | {"legal": review}))
    assert registry.reasons("fictif", Stage.ACQUIRE, "sus-Latn") == ["status:REVIEW_REQUIRED"]


@pytest.mark.parametrize("state", ["revoked", "unavailable"])
def test_withdrawn_model_is_refused_even_when_reviewed(tmp_path, state):
    registry = load(tmp_path, model(availability=state))
    assert registry.reasons("fictif", Stage.LOAD, "sus-Latn") == [f"status:{state.upper()}"]


@pytest.mark.parametrize(("locale", "reason"), [
    ("fuf-Latn", "locale_not_exact"), ("ful-Latn", "unsupported_locale"), ("mnk-Latn", "unsupported_locale"),
    ("kss-Latn", "unsupported_locale"), ("sus", "unsupported_locale"), ("", "unsupported_locale"),
])
def test_no_silent_dialect_substitution(tmp_path, locale, reason):
    assert load(tmp_path, model()).reasons("fictif", Stage.RUN, locale) == [reason]


def test_publication_needs_more_than_execution(tmp_path):
    parts = [c for c in model()["components"] if c["kind"] != "outputs"]
    registry = load(tmp_path, model(components=parts, reviews=model()["reviews"] | {
        "technical": PENDING, "linguistic": PENDING}))
    assert registry.reasons("fictif", Stage.RUN, "sus-Latn") == []
    assert registry.reasons("fictif", Stage.PUBLISH, "sus-Latn") == [
        "output_rights_missing", "review_missing:technical", "review_missing:linguistic"]


def test_speech_without_voice_rights_is_refused(tmp_path):
    parts = [c for c in model()["components"] if c["kind"] != "voice"]
    assert load(tmp_path, model(components=parts)).reasons("fictif", Stage.RUN, "sus-Latn") == [
        "voice_rights_missing"]


def test_unpinned_model_and_unknown_inputs_are_refused(tmp_path):
    registry = load(tmp_path, model(artifacts=[]))
    assert registry.reasons("fictif", Stage.ACQUIRE, "sus-Latn") == ["no_pinned_artifact"]
    with pytest.raises(RegistryError, match="unknown_model"):
        registry.require("inconnu", Stage.LOAD, "sus-Latn")
    with pytest.raises(ValueError):
        registry.reasons("fictif", "autre", "sus-Latn")


@pytest.mark.parametrize("change", [
    {"revision": "main"}, {"revision": "a" * 39}, {"task": "chat"}, {"availability": "ok"},
    {"source_url": "http://huggingface.co/a/b"}, {"source_url": "https://169.254.169.254/a/b"},
    {"source_url": "https://huggingface.co.exemple.test/a/b"}, {"source_url": "https://huggingface.co/a/b/../c"},
    {"components": []}, {"components": [component("voice")]}, {"components": [component("autre")]},
    {"locales": ["sus"]}, {"locales": "sus-Latn"}, {"extra": 1}, {"status": "COMMERCIAL_ALLOWED_VERIFIED"},
    {"reviews": {"legal": OK_REVIEW}},
    {"reviews": {k: OK_REVIEW | {"reviewer": ""} for k in ("legal", "technical", "linguistic")}},
    {"reviews": {k: OK_REVIEW | {"evidence": " "} for k in ("legal", "technical", "linguistic")}},
])
def test_malformed_entry_fails_the_whole_registry(tmp_path, change):
    with pytest.raises(RegistryError):
        load(tmp_path, model(), model(model_id="second") | change)


@pytest.mark.parametrize("path", ["../m.safetensors", "/m.safetensors", "a\\m.safetensors", "C:/m.safetensors",
                                  "pytorch_model.bin", "model.pt", "model.pkl", "modeling.py", "poids.zip"])
def test_unsafe_path_or_executable_format_is_refused(tmp_path, path):
    artifact = model()["artifacts"][0] | {"path": path}
    with pytest.raises(RegistryError):
        load(tmp_path, model(artifacts=[artifact]))


@pytest.mark.parametrize("raw", ["", "[]", "{}", '{"schema_version":2,"models":[]}',
                                 '{"schema_version":1,"models":[],"models":[]}', "[" * 200_000])
def test_malformed_registry_is_refused(tmp_path, raw):
    path = tmp_path / "models.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(RegistryError):
        Registry.load(path)


def test_duplicate_model_and_missing_file_are_refused(tmp_path):
    with pytest.raises(RegistryError, match="duplicate_model_id"):
        load(tmp_path, model(), model())
    with pytest.raises(RegistryError, match="unreadable_registry"):
        Registry.load(tmp_path / "absent.json")


def test_artifact_integrity(tmp_path):
    entry = load(tmp_path, model()).get("fictif")
    root = tmp_path / "cache"
    target = root / "poids" / "model.safetensors"
    target.parent.mkdir(parents=True)
    with pytest.raises(RegistryError, match="unsafe_or_missing_file"):
        verify_artifacts(entry, root)
    target.write_bytes(CONTENT)
    verify_artifacts(entry, root)
    target.write_bytes(CONTENT[::-1])
    with pytest.raises(RegistryError, match="sha256_mismatch"):
        verify_artifacts(entry, root)
    target.write_bytes(CONTENT + b"x")
    with pytest.raises(RegistryError, match="size_mismatch"):
        verify_artifacts(entry, root)


def test_symlink_is_refused_even_with_the_right_content(tmp_path):
    entry = load(tmp_path, model()).get("fictif")
    outside = tmp_path / "dehors"
    outside.mkdir()
    (outside / "model.safetensors").write_bytes(CONTENT)
    root = tmp_path / "cache"
    root.mkdir()
    (root / "poids").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RegistryError, match="unsafe_or_missing_file"):
        verify_artifacts(entry, root)


@pytest.mark.parametrize("raw", ["", "..", "a/../b", "a\x00b"])
def test_safe_relative_rejects(raw):
    with pytest.raises(RegistryError):
        safe_relative(raw)


def test_shipped_registry_allows_nothing_today():
    """Etat du 01/01/2027. Ce test doit changer dans la PR qui apporte une approbation prouvee."""
    registry = Registry.load()
    assert len(list(registry)) == 10
    for entry in registry:
        for stage in Stage:
            for locale in registry.locales:
                assert registry.reasons(entry.model_id, stage, locale), entry.model_id


def test_shipped_languages_cover_the_six_targets_without_claiming_confirmation():
    languages = json.loads((DATA / "languages.json").read_text(encoding="utf-8"))["languages"]
    assert {item["locale"] for item in languages} == {
        "fra-Latn", "sus-Latn", "fuf-Latn", "emk-Latn", "kqs-Latn", "gkp-Latn", "tod-Latn"}
    assert not any(item["confirmed_by_linguist"] for item in languages)


def test_language_registry_is_not_reachable_from_the_gateway():
    root = DATA.parents[2]
    assert all("language_ai" not in p.read_text(encoding="utf-8") for p in (root / "app").rglob("*.py"))
