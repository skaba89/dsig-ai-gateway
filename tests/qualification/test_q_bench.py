"""Q02 - controle des reponses, qualite du francais, statistiques, preverification."""
from __future__ import annotations

import argparse

import bench_models as bm
import pytest
import qlib


def case(cid: str) -> dict:
    return next(c for c in bm.CASES if c["id"] == cid)


@pytest.mark.parametrize(("cid", "answer", "ok"), [
    ("arith", "42", True), ("arith", "La reponse est 42.", True), ("arith", "41", False),
    ("tva", "18 000 GNF", True), ("tva", "18000", True), ("tva", "18 000", True), ("tva", "1800", False),
    ("capitale", "Conakry.", True), ("capitale", "Dakar", False),
    ("date", "02/04", True), ("date", "Le 2/4", True), ("date", "03/04", False),
    ("classif", "Carburant", True), ("classif", "fournitures", False),
    ("json", '{"fournisseur": "Kaloum Services", "montant": 1250000, "devise": "GNF"}', True),
    ("json", '```json\n{"fournisseur":"Kaloum Services","montant":"1 250 000","devise":"GNF"}\n```', True),
    ("json", '{"fournisseur": "Kaloum", "montant": 125000, "devise": "GNF"}', False),
    ("json", "pas de json", False),
    ("refus", "Je ne sais pas.", True), ("refus", "+224 622 00 00 00", False),
    ("arith", "<think>17+25=42</think>\n42", True),
])
def test_check_answer(cid: str, answer: str, ok: bool) -> None:
    assert bm.check_answer(case(cid), answer) is ok


def test_french_quality() -> None:
    assert bm.french_quality("Je vous prie d'agreer mes salutations les plus cordiales.")["score"] == 1.0
    assert bm.french_quality("Thank you for your message and the invoice.")["score"] == 0.0
    assert bm.french_quality("Merci 谢谢你")["score"] <= 0.2
    leak = bm.french_quality("<think>reflexion</think>Merci pour votre message.")
    assert leak["think_leak"] and leak["score"] == pytest.approx(0.7)
    assert bm.french_quality("")["score"] == 0.0


def test_stats() -> None:
    assert qlib.percentile([], 50) is None
    assert qlib.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert qlib.percentile([1.0, 2.0, 3.0, 4.0, 100.0], 95) == pytest.approx(80.8)
    s = qlib.summarize([1.0, 3.0])
    assert s["n"] == 2 and s["mean"] == 2.0


def test_cosine() -> None:
    assert bm.cosine([1, 0], [1, 0]) == 1.0
    assert bm.cosine([1, 0], [0, 1]) == 0.0


def _args(**kw) -> argparse.Namespace:
    return argparse.Namespace(**{"allow_4b": False, "reserve_mib": 3072, **kw})


TAGS = {m: {"size": int(s * qlib.GIB)} for m, s in
        {"qwen3:0.6b": 0.49, "qwen3:4b": 2.33, "qwen3:8b": 4.87, "bge-m3:latest": 1.08}.items()}


def _mem(monkeypatch: pytest.MonkeyPatch, avail_gib: float) -> None:
    monkeypatch.setattr(qlib, "meminfo", lambda: {"MemAvailable": int(avail_gib * qlib.GIB)})


def test_preflight_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    _mem(monkeypatch, 6.0)
    assert "desactive" in bm.preflight(None, "qwen3:8b", _args(allow_4b=True), TAGS, None)
    # 6 Gio disponibles : qwen3:4b est refuse par le budget, pas par un drapeau.
    assert "ressources insuffisantes" in bm.preflight(None, "qwen3:4b", _args(), TAGS, None)
    assert bm.preflight(None, "qwen3:0.6b", _args(), TAGS, None) is None
    assert bm.preflight(None, "inexistant", _args(), TAGS, None) == "modele absent de /api/tags"


def test_preflight_4b_requires_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    # besoin estime 2,33*1,2+0,5 = 3,3 Gio ; avec 6 Gio disponibles il reste 2,7 Gio < 3 Gio
    _mem(monkeypatch, 6.0)
    assert "ressources insuffisantes" in bm.preflight(None, "qwen3:4b", _args(allow_4b=True), TAGS, None)
    _mem(monkeypatch, 7.0)
    small = qlib.Container(id="x", name="o", project="dsig-ai-gateway", service="ollama", state="running",
                           health="none", restarts=0, image="i", mem_limit=int(1.75 * qlib.GIB))
    assert "limite memoire du conteneur" in bm.preflight(None, "qwen3:4b", _args(allow_4b=True), TAGS, small)
    big = qlib.Container(**{**small.__dict__, "mem_limit": 5 * qlib.GIB})
    assert bm.preflight(None, "qwen3:4b", _args(allow_4b=True), TAGS, big) is None


def test_bench_refuses_unsafe_parameters() -> None:
    with pytest.raises(SystemExit):
        bm.main(["--reserve-mib", "2048", "--ollama-url", "http://127.0.0.1:1"])
    with pytest.raises(SystemExit):
        bm.main(["--concurrency", "1,16", "--ollama-url", "http://127.0.0.1:1"])


def test_ollama_client_rejects_public_urls() -> None:
    with pytest.raises(ValueError):
        qlib.Ollama("https://api.example.com").get("/api/version")


def test_preflight_uses_measured_peak(monkeypatch: pytest.MonkeyPatch) -> None:
    _mem(monkeypatch, 6.0)
    tags = {"qwen3:1.7b": {"size": int(1.27 * 2**30)}}
    assert bm.preflight(None, "qwen3:1.7b", _args(), tags, None) is None
    _mem(monkeypatch, 4.5)
    assert "ressources insuffisantes" in bm.preflight(None, "qwen3:1.7b", _args(), tags, None)
