"""Registre de modeles versionnes (V07).

Chaque version enregistre : artefact (joblib), empreinte SHA-256 de
l'artefact, empreinte du jeu de donnees, parametres, metriques, versions des
bibliotheques et ORIGINE DES DONNEES. Une version entrainee sur des donnees
synthetiques est marquee ``qualified_for_business = false`` : elle ne vaut
pas qualification metier.

Securite : joblib charge du pickle (execution de code arbitraire). Avant
tout chargement : (1) la signature HMAC-SHA256 du manifeste est verifiee avec
une cle conservee HORS du repertoire des modeles (ML_REGISTRY_KEY) ; (2) le
SHA-256 de l'artefact doit correspondre au manifeste signe. Quelqu'un qui
peut ecrire dans le registre sans connaitre la cle ne peut donc pas faire
charger un artefact pique. Les artefacts ne viennent jamais d'un client.
"""
from __future__ import annotations

import hashlib
import hmac
import importlib.metadata as md
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import joblib
import pandas as pd

Origin = Literal["synthetic", "client_sample", "client_production"]
_SAFE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def dataset_fingerprint(df: pd.DataFrame) -> str:
    canon = df.sort_index(axis=1).to_csv(index=False, float_format="%.10g").encode()
    return hashlib.sha256(canon).hexdigest()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class Manifest:
    tenant: str
    task: str
    version: str
    algorithm: str
    data_origin: Origin
    dataset_sha256: str
    dataset_rows: int
    artifact_sha256: str
    params: dict[str, Any]
    metrics: dict[str, float]
    created_at: int
    libraries: dict[str, str] = field(default_factory=dict)

    @property
    def qualified_for_business(self) -> bool:
        return self.data_origin != "synthetic"


class ModelRegistry:
    def __init__(self, root: Path | str, signing_key: bytes) -> None:
        if len(signing_key) < 32:
            raise ValueError("signing key must be >= 32 bytes")
        self.root = Path(root)
        self._key = signing_key

    def _sign(self, body: bytes) -> str:
        return hmac.new(self._key, body, hashlib.sha256).hexdigest()

    def _dir(self, tenant: str, task: str) -> Path:
        if not (_SAFE.match(tenant) and _SAFE.match(task)):
            raise ValueError("invalid tenant/task identifier")
        return self.root / tenant / task

    def save(self, tenant: str, task: str, model: Any, data: pd.DataFrame, *, algorithm: str,
             data_origin: Origin, params: dict[str, Any], metrics: dict[str, float]) -> Manifest:
        ds = dataset_fingerprint(data)
        version = time.strftime("%Y%m%dT%H%M%S") + "-" + ds[:8]
        d = self._dir(tenant, task) / version
        d.mkdir(parents=True, exist_ok=False)
        artifact = d / "model.joblib"
        joblib.dump(model, artifact)
        libs = {}
        for name in ("scikit-learn", "statsmodels", "xgboost", "lightgbm", "ortools", "numpy", "pandas"):
            try:
                libs[name] = md.version(name)
            except md.PackageNotFoundError:
                pass
        m = Manifest(tenant=tenant, task=task, version=version, algorithm=algorithm, data_origin=data_origin,
                     dataset_sha256=ds, dataset_rows=len(data), artifact_sha256=_sha256(artifact),
                     params=params, metrics={k: round(float(v), 6) for k, v in metrics.items()},
                     created_at=int(time.time()), libraries=libs)
        body = json.dumps({**asdict(m), "qualified_for_business": m.qualified_for_business},
                          indent=1, sort_keys=True).encode()
        (d / "manifest.json").write_bytes(body)
        (d / "manifest.sig").write_text(self._sign(body))
        os.chmod(artifact, 0o600)
        return m

    def versions(self, tenant: str, task: str) -> list[str]:
        d = self._dir(tenant, task)
        return sorted(p.name for p in d.iterdir() if (p / "manifest.json").exists()) if d.exists() else []

    def load(self, tenant: str, task: str, version: str | None = None) -> tuple[Any, Manifest]:
        version = version or (self.versions(tenant, task) or [None])[-1]
        if version is None or not _SAFE.match(version.lower()):
            raise FileNotFoundError("no model")
        d = self._dir(tenant, task) / version
        body = (d / "manifest.json").read_bytes()
        sig = (d / "manifest.sig").read_text().strip() if (d / "manifest.sig").exists() else ""
        if not hmac.compare_digest(sig, self._sign(body)):
            raise PermissionError("manifest signature invalid")
        raw = json.loads(body)
        raw.pop("qualified_for_business", None)
        m = Manifest(**raw)
        if m.tenant != tenant or _sha256(d / "model.joblib") != m.artifact_sha256:
            raise PermissionError("artifact integrity check failed")
        return joblib.load(d / "model.joblib"), m  # noqa: S301 - artefact verifie ci-dessus
