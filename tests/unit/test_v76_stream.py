import httpx
import pytest
from gateway.llm import ModelUnavailable, OllamaClient


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{"message": None}, {"message": []}, {"done": "true"}, {"eval_count": -1}])
async def test_invalid_terminal_text_never_forwarded_and_next_call_recovers(bad):
    frame = {"done": True, "message": {"content": "synthetic"}, "eval_count": 1}
    replies = iter([frame | bad, frame])
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=next(replies)))
    client = OllamaClient("http://localhost", 2, 1024, transport=transport)
    try:
        with pytest.raises(ModelUnavailable):
            async for _ in client.stream_chat("local", [], 10):
                pytest.fail("invalid frame escaped")
        chunks = [item async for item in client.stream_chat("local", [], 10)]
        assert len(chunks) == 2 and chunks[0].text == "synthetic"
        assert chunks[1].completion.completion_tokens == 1
    finally:
        await client.aclose()
