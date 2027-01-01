"""P04: interface TTS locale avec validation PCM; aucun moteur public ni reseau."""
from __future__ import annotations

import io
import math
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .metrics import inspect_wav
from .registry import Model, Registry, RegistryError, Stage, verify_artifacts

MAX_TEXT = 2000
MAX_SECONDS = 30
MAX_RATE = 48000
MAX_WAV_BYTES = MAX_SECONDS * MAX_RATE * 2 + 4096
SpeechBackend = Callable[[Model, Path, str, str, float], bytes]


class SpeechError(ValueError):
    """Erreur stable sans texte ni donnees du moteur."""


@dataclass(frozen=True)
class SpeechResult:
    wav: bytes
    model_id: str
    revision: str
    locale: str
    elapsed_s: float
    duration_s: float
    sample_rate: int
    linguistic_review_required: bool = True


def synthesize_local(
    registry: Registry,
    model_id: str,
    artifact_root: Path,
    text: str,
    locale: str,
    backend: SpeechBackend,
    *,
    timeout_s: float = 60,
) -> SpeechResult:
    """Produit un candidat WAV mono PCM16. Pas de publication ni de repli vocal.

    Le backend de confiance doit respecter le delai et etre isole hors reseau
    par son lanceur; ce module ne fournit aucun lanceur de modele.
    """
    if (not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT
            or any(ord(ch) < 32 and ch not in "\n\t" or 0xD800 <= ord(ch) <= 0xDFFF for ch in text)):
        raise SpeechError("invalid_text")
    if not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 300:
        raise SpeechError("invalid_timeout")
    if registry.get(model_id).task != "tts":
        raise RegistryError("task_mismatch")
    model = registry.require(model_id, Stage.LOAD, locale)
    root = artifact_root.resolve(strict=True)
    verify_artifacts(model, root)
    registry.require(model_id, Stage.RUN, locale)
    start = time.monotonic()
    try:
        audio = backend(model, root, text, locale, timeout_s)
    except Exception:  # noqa: BLE001
        raise SpeechError("backend_failure") from None
    elapsed = time.monotonic() - start
    if elapsed > timeout_s:
        raise SpeechError("timeout")
    if not isinstance(audio, bytes) or not 44 <= len(audio) <= MAX_WAV_BYTES:
        raise SpeechError("invalid_audio_size")
    try:
        with wave.open(io.BytesIO(audio), "rb") as stream:
            if stream.getframerate() > MAX_RATE:
                raise SpeechError("sample_rate_too_high")
    except (EOFError, wave.Error):
        raise SpeechError("undecodable_audio") from None
    # Reuse le controle existant (L05a), dans un repertoire temporaire prive.
    with tempfile.TemporaryDirectory(prefix="dsig-tts-check-") as directory:
        candidate = Path(directory) / "candidate.wav"
        candidate.write_bytes(audio)
        metrics = inspect_wav(candidate, MAX_SECONDS)
    if metrics["errors"]:
        raise SpeechError(",".join(metrics["errors"]))
    return SpeechResult(audio, model_id, model.revision, locale, elapsed,
                        metrics["duration_s"], metrics["sample_rate"])
