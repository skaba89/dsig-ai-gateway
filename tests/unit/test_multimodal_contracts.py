from __future__ import annotations

import pytest
from gateway.contracts import JobType
from gateway.contracts.multimodal import SttRequest, TtsRequest, VisionRequest
from gateway.routers.jobs import DISABLED_TYPES
from pydantic import ValidationError


def test_heavy_services_disabled_on_current_vps():
    assert {JobType.STT, JobType.TTS, JobType.VISION} <= DISABLED_TYPES


def test_contracts_validate_bounds():
    assert SttRequest(document_id="d1").language == "fr"
    with pytest.raises(ValidationError):
        SttRequest(document_id="d1", max_seconds=99999)
    with pytest.raises(ValidationError):
        TtsRequest(text="bonjour", voice="../../etc/passwd")
    assert TtsRequest(text="bonjour", voice="fr_FR-siwis-medium").format == "ogg"
    with pytest.raises(ValidationError):
        VisionRequest(document_id="d", task="describe", unexpected=1)
