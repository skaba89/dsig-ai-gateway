"""P05: interface ASR locale, variante exacte, rejet des langues incertaines."""
from __future__ import annotations

import io
import math
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .registry import Model, Registry, RegistryError, Stage, verify_artifacts

MAX_SECONDS = 30
MAX_RATE = 48000
MAX_WAV_BYTES = MAX_SECONDS * MAX_RATE * 2 + 4096
MAX_TRANSCRIPT = 8000


class RecognitionError(ValueError):
    """Erreur stable sans contenu vocal ni texte confidentiel."""


@dataclass(frozen=True)
class RecognitionHypothesis:
    text: str
    observed_locale: str
    language_confidence: float


RecognitionBackend = Callable[[Model, Path, bytes, str, float], RecognitionHypothesis]


@dataclass(frozen=True)
class RecognitionResult:
    text: str
    observed_locale: str
    language_confidence: float
    model_id: str
    revision: str
    elapsed_s: float
    linguistic_review_required: bool = True


def _validate_wav(audio: bytes) -> None:
    if not isinstance(audio, bytes) or not 44 <= len(audio) <= MAX_WAV_BYTES:
        raise RecognitionError("invalid_audio_size")
    try:
        with wave.open(io.BytesIO(audio), "rb") as stream:
            rate, count = stream.getframerate(), stream.getnframes()
            if not 16000 <= rate <= MAX_RATE or stream.getnchannels() != 1 or stream.getsampwidth() != 2:
                raise RecognitionError("unsupported_audio_format")
            if not 0 < count / rate <= MAX_SECONDS:
                raise RecognitionError("invalid_duration")
            if len(stream.readframes(count)) != count * 2:
                raise RecognitionError("truncated_audio")
    except (EOFError, wave.Error):
        raise RecognitionError("undecodable_audio") from None


def transcribe_local(
    registry: Registry,
    model_id: str,
    artifact_root: Path,
    audio: bytes,
    locale: str,
    backend: RecognitionBackend,
    *,
    timeout_s: float = 60,
    min_language_confidence: float = 0.8,
) -> RecognitionResult:
    """Exige que la langue detectee corresponde exactement a la variante demandee.

    Le score de langue provient du moteur : ce n'est pas une preuve linguistique.
    Pas de reconnaissance sans score fourni; aucun repli vers une langue proche.
    Le moteur de confiance doit etre isole hors reseau et respecter le delai.
    """
    if not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 300:
        raise RecognitionError("invalid_timeout")
    if (not isinstance(min_language_confidence, (int, float))
            or not math.isfinite(min_language_confidence) or not 0 < min_language_confidence <= 1):
        raise RecognitionError("invalid_confidence_threshold")
    if registry.get(model_id).task != "asr":
        raise RegistryError("task_mismatch")
    model = registry.require(model_id, Stage.LOAD, locale)
    root = artifact_root.resolve(strict=True)
    verify_artifacts(model, root)
    _validate_wav(audio)
    registry.require(model_id, Stage.RUN, locale)
    start = time.monotonic()
    try:
        result = backend(model, root, audio, locale, timeout_s)
    except Exception:  # noqa: BLE001
        raise RecognitionError("backend_failure") from None
    elapsed = time.monotonic() - start
    if elapsed > timeout_s:
        raise RecognitionError("timeout")
    if not isinstance(result, RecognitionHypothesis):
        raise RecognitionError("invalid_hypothesis")
    if result.observed_locale != locale:
        raise RecognitionError("locale_not_exact")
    confidence = result.language_confidence
    if (not isinstance(confidence, (int, float)) or not math.isfinite(confidence)
            or not min_language_confidence <= confidence <= 1):
        raise RecognitionError("uncertain_language")
    text = result.text
    if (not isinstance(text, str) or not text.strip() or len(text) > MAX_TRANSCRIPT
            or any(ord(ch) < 32 and ch not in "\n\t" or 0xD800 <= ord(ch) <= 0xDFFF for ch in text)):
        raise RecognitionError("invalid_transcript")
    return RecognitionResult(text, locale, confidence, model_id, model.revision, elapsed)
