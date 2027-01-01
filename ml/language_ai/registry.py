"""Registre des modeles de langue et controle des licences (L01).

Separe du registre actif ``app/gateway/router/models.json`` : rien ici ne rend un
modele appelable par la passerelle. Tout est refuse par defaut. Le statut d'usage est
CALCULE a partir des composants (poids, base, donnees, voix...), jamais declare dans le
fichier : une fiche ne peut donc pas s'auto-autoriser.

Bibliotheque standard uniquement, aucun acces reseau.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

DATA = Path(__file__).resolve().parent / "data"

# Licences admises pour un usage commercial, sous reserve de revue humaine.
PERMISSIVE = frozenset({"Apache-2.0", "MIT", "BSD-3-Clause", "CC0-1.0", "CC-BY-4.0", "ODC-By-1.0"})
# Partage a l'identique : admissible seulement si la revue juridique traite ce point.
SHARE_ALIKE = frozenset({"CC-BY-SA-4.0"})

COMPONENT_KINDS = frozenset({"weights", "base_model", "training_data", "code", "outputs", "voice"})
TASKS = frozenset({"translate", "tts", "asr"})
REVIEWS = ("legal", "technical", "linguistic")

_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,79}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_REVISION = re.compile(r"[0-9a-f]{40}")
_SOURCE = re.compile(r"https://huggingface\.co/[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_LOCALE = re.compile(r"[a-z]{3}-[A-Z][a-z]{3}")


class RegistryError(ValueError):
    """Registre mal forme : le chargement entier echoue."""


class Status(StrEnum):
    COMMERCIAL_ALLOWED_VERIFIED = "COMMERCIAL_ALLOWED_VERIFIED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"  # licences declarees admissibles, revue juridique absente
    RESEARCH_RESTRICTED = "RESEARCH_RESTRICTED"  # au moins un composant non commercial
    UNKNOWN_BLOCKED = "UNKNOWN_BLOCKED"  # au moins un composant inconnu ou contradictoire
    REVOKED = "REVOKED"
    UNAVAILABLE = "UNAVAILABLE"


class Stage(StrEnum):
    ACQUIRE = "acquire"
    LOAD = "load"
    RUN = "run"
    PUBLISH = "publish"


class GateRefused(PermissionError):
    """Refus explicite ; ``reasons`` contient des codes stables, sans donnee utilisateur."""

    def __init__(self, model_id: str, stage: Stage, reasons: list[str]) -> None:
        super().__init__(f"{model_id}:{stage.value}:{','.join(reasons)}")
        self.model_id, self.stage, self.reasons = model_id, stage, reasons


@dataclass(frozen=True)
class Component:
    kind: str
    name: str
    licence: str
    evidence_url: str
    checked_on: str


@dataclass(frozen=True)
class Artifact:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Review:
    status: str
    reviewer: str
    date: str
    evidence: str

    @property
    def approved(self) -> bool:
        return self.status == "approved"


@dataclass(frozen=True)
class Model:
    model_id: str
    task: str
    source_url: str
    revision: str
    locales: tuple[str, ...]
    generic_codes: tuple[str, ...]
    artifacts: tuple[Artifact, ...]
    components: tuple[Component, ...]
    reviews: dict[str, Review]
    availability: str
    notes: str

    @property
    def status(self) -> Status:
        if self.availability == "revoked":
            return Status.REVOKED
        if self.availability == "unavailable":
            return Status.UNAVAILABLE
        licences = {c.licence for c in self.components}
        if any("-NC" in licence for licence in licences):
            return Status.RESEARCH_RESTRICTED
        if not licences <= PERMISSIVE | SHARE_ALIKE:
            return Status.UNKNOWN_BLOCKED
        if not self.reviews["legal"].approved:
            return Status.REVIEW_REQUIRED
        return Status.COMMERCIAL_ALLOWED_VERIFIED


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise RegistryError("duplicate_json_key")
        out[key] = value
    return out


def _fields(raw: Any, expected: set[str], where: str) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != expected:
        raise RegistryError(f"invalid_fields:{where}")
    return raw


def _text(value: Any, where: str, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str) or not value.strip() or (pattern and not pattern.fullmatch(value)):
        raise RegistryError(f"invalid_value:{where}")
    return value


def safe_relative(raw: str) -> PurePosixPath:
    """Chemin POSIX relatif sans remontee, lecteur Windows ni antislash."""
    path = PurePosixPath(raw)
    if not raw or "\\" in raw or ":" in raw or "\x00" in raw or path.is_absolute() or ".." in path.parts:
        raise RegistryError("unsafe_path")
    return path


def _artifact(raw: Any, where: str) -> Artifact:
    item = _fields(raw, {"path", "sha256", "size"}, where)
    path = _text(item["path"], where)
    safe_relative(path)
    # Ni pickle (.bin, .pt, .pkl) ni code : seulement des formats de donnees inertes.
    if PurePosixPath(path).suffix not in {".safetensors", ".gguf", ".onnx", ".json", ".model"}:
        raise RegistryError(f"forbidden_format:{where}")
    if type(item["size"]) is not int or item["size"] <= 0:
        raise RegistryError(f"invalid_value:{where}")
    return Artifact(path, _text(item["sha256"], where, _SHA256), item["size"])


def _component(raw: Any, where: str) -> Component:
    item = _fields(raw, {"kind", "name", "licence", "evidence_url", "checked_on"}, where)
    if item["kind"] not in COMPONENT_KINDS:
        raise RegistryError(f"invalid_component_kind:{where}")
    url = _text(item["evidence_url"], where)
    if not url.startswith("https://"):
        raise RegistryError(f"invalid_value:{where}")
    return Component(item["kind"], _text(item["name"], where), _text(item["licence"], where), url,
                     _text(item["checked_on"], where, _DATE))


def _review(raw: Any, where: str) -> Review:
    item = _fields(raw, {"status", "reviewer", "date", "evidence"}, where)
    if item["status"] not in {"pending", "approved", "rejected"}:
        raise RegistryError(f"invalid_review:{where}")
    if not all(isinstance(item[key], str) for key in ("reviewer", "date", "evidence")):
        raise RegistryError(f"invalid_review:{where}")
    if item["status"] == "approved":
        # Une approbation sans auteur, date et preuve n'en est pas une.
        for key in ("reviewer", "evidence"):
            _text(item[key], where)
        _text(item["date"], where, _DATE)
    return Review(**item)


_MODEL_FIELDS = {"model_id", "task", "source_url", "revision", "locales", "generic_codes", "artifacts",
                 "components", "reviews", "availability", "notes"}


def _model(raw: Any, index: int) -> Model:
    where = f"models[{index}]"
    item = _fields(raw, _MODEL_FIELDS, where)
    if item["task"] not in TASKS or item["availability"] not in {"available", "revoked", "unavailable"}:
        raise RegistryError(f"invalid_value:{where}")
    for key in ("locales", "generic_codes", "artifacts", "components"):
        if not isinstance(item[key], list):
            raise RegistryError(f"invalid_value:{where}")
    artifacts = tuple(_artifact(a, where) for a in item["artifacts"])
    if len({a.path for a in artifacts}) != len(artifacts):
        raise RegistryError(f"duplicate_artifact:{where}")
    components = tuple(_component(c, where) for c in item["components"])
    if "weights" not in {c.kind for c in components}:
        raise RegistryError(f"missing_weights_licence:{where}")
    reviews = _fields(item["reviews"], set(REVIEWS), where)
    return Model(
        model_id=_text(item["model_id"], where, _ID),
        task=item["task"],
        source_url=_text(item["source_url"], where, _SOURCE),
        revision=_text(item["revision"], where, _REVISION),
        locales=tuple(_text(v, where, _LOCALE) for v in item["locales"]),
        generic_codes=tuple(_text(v, where) for v in item["generic_codes"]),
        artifacts=artifacts,
        components=components,
        reviews={name: _review(reviews[name], where) for name in REVIEWS},
        availability=item["availability"],
        notes=item["notes"] if isinstance(item["notes"], str) else "",
    )


def _read(path: Path, key: str) -> list[Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RegistryError("unreadable_registry") from exc
    document = _fields(document, {"schema_version", key}, "root")
    if document["schema_version"] != 1 or not isinstance(document[key], list):
        raise RegistryError("invalid_schema")
    return document[key]


class Registry:
    def __init__(self, models: list[Model], supported_locales: frozenset[str]) -> None:
        self._models = {m.model_id: m for m in models}
        if len(self._models) != len(models):
            raise RegistryError("duplicate_model_id")
        self.locales = supported_locales

    @classmethod
    def load(cls, models: Path = DATA / "models.json", languages: Path = DATA / "languages.json") -> Registry:
        locales = frozenset(
            _text(item.get("locale") if isinstance(item, dict) else None, "languages", _LOCALE)
            for item in _read(languages, "languages"))
        return cls([_model(raw, i) for i, raw in enumerate(_read(models, "models"))], locales)

    def __iter__(self):
        return iter(self._models.values())

    def get(self, model_id: str) -> Model:
        try:
            return self._models[model_id]
        except KeyError:
            raise RegistryError("unknown_model") from None

    def reasons(self, model_id: str, stage: Stage, locale: str) -> list[str]:
        """Motifs de refus pour un usage commercial ; liste vide = autorise."""
        stage = Stage(stage)
        model = self.get(model_id)
        out: list[str] = []
        if model.status is not Status.COMMERCIAL_ALLOWED_VERIFIED:
            out.append(f"status:{model.status.value}")
        if locale not in self.locales:
            out.append("unsupported_locale")
        elif locale not in model.locales:
            # Un code generique ou voisin (ful, mnk, kss...) ne vaut jamais la variante demandee.
            out.append("locale_not_exact")
        if not model.artifacts:
            out.append("no_pinned_artifact")
        if model.task == "tts" and "voice" not in {c.kind for c in model.components}:
            out.append("voice_rights_missing")
        if stage is Stage.PUBLISH:
            if "outputs" not in {c.kind for c in model.components}:
                out.append("output_rights_missing")
            out += [f"review_missing:{name}" for name in ("technical", "linguistic")
                    if not model.reviews[name].approved]
        return out

    def require(self, model_id: str, stage: Stage, locale: str) -> Model:
        reasons = self.reasons(model_id, stage, locale)
        if reasons:
            raise GateRefused(model_id, Stage(stage), reasons)
        return self.get(model_id)


def verify_artifacts(model: Model, root: Path) -> None:
    """Verifie que chaque fichier fige est present, regulier et intact. Ne charge rien."""
    root = root.resolve(strict=True)
    if not model.artifacts:
        raise RegistryError("no_pinned_artifact")
    for artifact in model.artifacts:
        parts = safe_relative(artifact.path).parts
        steps = [root.joinpath(*parts[:n]) for n in range(1, len(parts) + 1)]
        if any(step.is_symlink() for step in steps) or not steps[-1].is_file():
            raise RegistryError("unsafe_or_missing_file")
        if steps[-1].stat().st_size != artifact.size:
            raise RegistryError("size_mismatch")
        with steps[-1].open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != artifact.sha256:
                raise RegistryError("sha256_mismatch")
