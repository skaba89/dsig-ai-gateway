import io

import pytest
from gateway.contracts.multimodal import SttRequest, SttResult
from PIL import Image, ImageDraw, ImageFont

from scripts.v77_media import invoice_table, preview


@pytest.mark.parametrize("language,phrase", [("fr", "ouvrir aide"), ("en", "open help")])
def test_voice_preview(language, phrase):
    request = SttRequest(document_id="synthetic", language=language, max_seconds=2)
    result = SttResult(
        language=language,
        duration_s=2,
        model="simulation",
        segments=[{"start_s": i, "end_s": i + 1, "text": word} for i, word in enumerate(phrase.split())],
    )
    assert preview(request, result) == "help_preview"
    for field, value in [("duration_s", float("nan")), ("duration_s", 3), ("language", "auto")]:
        with pytest.raises(ValueError):
            preview(request, result.model_copy(update={field: value}))
    for field, value in [("start_s", 0), ("end_s", 3), ("text", "help and delete"), ("text", "\n")]:
        broken = result.model_copy(deep=True)
        setattr(broken.segments[1], field, value)
        with pytest.raises(ValueError):
            preview(request, broken)


@pytest.mark.parametrize("tail", ["TOTAL 501", "TOTAL 0500", "TOTAL 500\nDELETE", "FER 500\nTOTAL 1000", ""])
def test_untrusted_table(tail):
    with pytest.raises(ValueError):
        invoice_table("ARTICLE GNF\nFER 500\n" + tail)


@pytest.mark.integration
def test_synthetic_invoice_pixels():
    from gateway.documents.isolate import extract_isolated
    from gateway.documents.validate import MAX_BYTES

    image = Image.new("L", (850, 400), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 46)
    for i, (name, amount) in enumerate(
        [("ARTICLE", "GNF"), ("CIMENT", "25000"), ("SABLE", "12000"), ("TOTAL", "37000")]
    ):
        draw.text((40, 35 + 85 * i), name, font=font, fill=0)
        draw.text((320, 35 + 85 * i), amount, font=font, fill=0)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    page = extract_isolated(buf.getvalue(), "fixture.png", MAX_BYTES).pages[0]
    assert page.method == "tesseract"
    assert invoice_table(page.text) == {"CIMENT": 25000, "SABLE": 12000}
