"""P03: interface de traduction locale, hors passerelle et sans moteur par defaut."""
from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .metrics import critical_errors
from .registry import Model, Registry, RegistryError, Stage, verify_artifacts

MAX_TEXT = 4000
SOURCE_LOCALE = "fra-Latn"

# Programme de confiance fourni par l'operateur; jamais charge depuis les poids.
TranslationBackend = Callable[[Model, Path, str, str, str, float], str]


class TranslationError(ValueError):
    """Code stable, jamais de texte soumis ni d'erreur brute du moteur."""


@dataclass(frozen=True)
class TranslationResult:
    text: str
    model_id: str
    revision: str
    source_locale: str
    target_locale: str
    elapsed_s: float
    linguistic_review_required: bool = True


def _valid_text(text: str, limit: int) -> bool:
    return (isinstance(text, str) and 0 < len(text) <= limit and bool(text.strip())
            and not any(ord(ch) < 32 and ch not in "\n\t" or 0xD800 <= ord(ch) <= 0xDFFF
                        for ch in text))


def translate_local(
    registry: Registry,
    model_id: str,
    artifact_root: Path,
    text: str,
    target_locale: str,
    backend: TranslationBackend,
    *,
    source_locale: str = SOURCE_LOCALE,
    timeout_s: float = 60,
    required_terms: tuple[str, ...] = (),
    forbidden_terms: tuple[str, ...] = (),
) -> TranslationResult:
    """Renvoie une traduction candidate; ne publie rien, ne telecharge rien.

    Le backend respecte le delai, ne dispose ni d'acces reseau ni d'identifiants,
    et ouvre seulement les artefacts verifies. L'isolation et l'interruption
    forcee relevent du futur lanceur de modele; ici un resultat tardif est refuse.
    Les listes terminologiques proviennent d'une reference approuvee.
    """
    if source_locale != SOURCE_LOCALE or target_locale == SOURCE_LOCALE:
        raise TranslationError("unsupported_translation_direction")
    if not _valid_text(text, MAX_TEXT):
        raise TranslationError("invalid_text")
    if not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 300:
        raise TranslationError("invalid_timeout")
    if any(not _valid_text(term, 200) for term in (*required_terms, *forbidden_terms)):
        raise TranslationError("invalid_term")
    if registry.get(model_id).task != "translate":
        raise RegistryError("task_mismatch")
    model = registry.require(model_id, Stage.LOAD, target_locale)
    root = artifact_root.resolve(strict=True)
    verify_artifacts(model, root)
    registry.require(model_id, Stage.RUN, target_locale)
    start = time.monotonic()
    try:
        output = backend(model, root, text, source_locale, target_locale, timeout_s)
    except Exception:  # noqa: BLE001 - ne pas transmettre de texte ou de chemin prive
        raise TranslationError("backend_failure") from None
    elapsed = time.monotonic() - start
    if elapsed > timeout_s:
        raise TranslationError("timeout")
    if not _valid_text(output, MAX_TEXT * 2):
        raise TranslationError("invalid_output")
    errors = critical_errors(text, output, list(required_terms), list(forbidden_terms))
    if errors:
        raise TranslationError(",".join(errors))
    return TranslationResult(output, model_id, model.revision, source_locale, target_locale, elapsed)
