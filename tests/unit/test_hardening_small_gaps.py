"""Petits écarts de durcissement : limites de corps, fichier de clés, bloc Caddy."""
from pathlib import Path

import pytest
from gateway.auth import AuthError, KeyStore
from gateway.main import body_limit

ROOT = Path(__file__).resolve().parents[2]


def test_body_limit_prefix_requires_segment_boundary():
    overrides = {"/v1/documents": 10, "/v1/rag/documents": 20}
    assert body_limit("/v1/documents", overrides, 1) == 10
    assert body_limit("/v1/documents/extract", overrides, 1) == 10
    assert body_limit("/v1/rag/documents", overrides, 1) == 20
    assert body_limit("/v1/documentsX", overrides, 1) == 1
    assert body_limit("/v1/rag/documents-evil", overrides, 1) == 1
    assert body_limit("/v1/chat", overrides, 1) == 1


def test_body_limits_are_not_shared_global_state():
    import gateway.main as main

    assert not hasattr(main, "BODY_LIMIT_OVERRIDES")


def test_keystore_read_race_is_auth_error(tmp_path, monkeypatch):
    path = tmp_path / "keys.json"
    path.write_text("{}")
    store = KeyStore(path)

    def vanish(*_args, **_kwargs):
        raise FileNotFoundError(path)

    monkeypatch.setattr(Path, "read_text", vanish)
    with pytest.raises(AuthError):
        store.authenticate("Bearer x" * 8)


def test_caddy_hides_versioned_openapi():
    caddy = (ROOT / "deploy/caddy/dsig-ai-gateway.caddy").read_text("utf-8")
    line = next(li for li in caddy.splitlines() if "@internal path" in li)
    assert {"/metrics", "/openapi.json", "/v1/openapi.json"} <= set(line.split())
