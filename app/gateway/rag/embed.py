"""Vectorisation (V06). Modeles locaux uniquement.

- ``OllamaEmbedder`` : BGE-M3 (MIT, 1024 dim, ~1,2 Go RAM) ou une alternative
  legere declaree dans la table ``models``. Non qualifie sur le VPS.
- ``HashingEmbedder`` : double de test deterministe (sac de mots hache). Il
  prouve le fonctionnement de la chaine, PAS la qualite semantique.
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from typing import Protocol

import httpx


class Embedder(Protocol):
    model: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class EmbeddingUnavailable(ValueError):
    """Invalid or unavailable upstream embedding response."""


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str, dimensions: int, ollama_name: str | None = None,
                 timeout_s: float = 120, transport: httpx.BaseTransport | None = None,
                 keep_alive: str | None = None, clock=time.monotonic, sleep=time.sleep) -> None:
        self.model = model
        self.dimensions = dimensions
        self._name = ollama_name or model
        # "0" : Ollama décharge le modèle après chaque appel (profil à modèles séquentiels).
        self.keep_alive = keep_alive
        self._clock, self._sleep = clock, sleep
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, trust_env=False, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _resident(self, timeout_s: float) -> bool:
        res = self._http.get("/api/ps", timeout=timeout_s)
        res.raise_for_status()
        names = {m.get("name") for m in res.json().get("models") or []}
        return self._name in names or f"{self._name}:latest" in names

    def release(self, timeout_s: float = 10.0) -> bool:
        """Décharge le modèle d'embedding et attend sa sortie de mémoire (borné).

        Renvoie True si Ollama ne le liste plus comme résident. Sinon False : la
        génération reste soumise au contrôle mémoire du routeur, qui refusera
        proprement (503) si la place manque. Rien n'est contourné.
        """
        if timeout_s <= 0:
            return False
        deadline = self._clock() + timeout_s
        try:
            if not self._resident(min(2.0, timeout_s)):
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._http.post("/api/generate", json={"model": self._name, "keep_alive": 0}, timeout=remaining)
            while (remaining := deadline - self._clock()) > 0:
                if not self._resident(min(2.0, remaining)):
                    return True
                self._sleep(min(0.2, max(0.0, deadline - self._clock())))
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
        return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):  # lots bornes : RAM du VPS
            payload: dict = {"model": self._name, "input": texts[i:i + 16]}
            if self.keep_alive is not None:
                payload["keep_alive"] = self.keep_alive
            try:
                res = self._http.post("/api/embed", json=payload)
                res.raise_for_status()
                body = res.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise EmbeddingUnavailable("embedding upstream unavailable") from exc
            if not isinstance(body, dict) or "embeddings" not in body:
                raise EmbeddingUnavailable("missing embedding response")
            vecs = body["embeddings"]
            if not isinstance(vecs, list) or len(vecs) != len(payload["input"]):
                raise EmbeddingUnavailable("unexpected embedding count")
            if any(not isinstance(v, list) or len(v) != self.dimensions for v in vecs):
                raise EmbeddingUnavailable("unexpected embedding dimensions")
            if any(type(x) not in (int, float) or not math.isfinite(x) for v in vecs for x in v):
                raise EmbeddingUnavailable("invalid embedding values")
            if any(not any(x != 0 for x in v) for v in vecs):
                raise EmbeddingUnavailable("zero embedding vector")
            out.extend(vecs)
        return out


_WORD = re.compile(r"[a-z0-9àâäçéèêëîïôöùûüÿœæ]+")
_STOP = frozenset("le la les de des du un une et en a au aux est sont pour par sur dans que qui quel quelle "
                  "quels quelles ce cette ces il elle on ne pas the of and to is in what".split())


class HashingEmbedder:
    model = "dsig-hash-384"
    dimensions = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        vecs = []
        for text in texts:
            v = [0.0] * self.dimensions
            for w in _WORD.findall(text.lower()):
                if w in _STOP or len(w) < 2:
                    continue
                h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=4).digest(), "big")
                v[h % self.dimensions] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vecs.append([x / norm for x in v])
        return vecs
