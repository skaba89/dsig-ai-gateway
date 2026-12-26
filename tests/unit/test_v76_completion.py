"""Verify failure classification before routing commits a success."""
import httpx
import pytest
from gateway.llm import ModelUnavailable, OllamaClient


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [
    {"error": "internal details"},
    {"done": False},
    {"done": None},
    {"done": 1},
    {"done": "true"},
    {"message": {"content": 123}},
    {"eval_count": -1},
    {"prompt_eval_count": True},
    {"eval_count": "2"},
])
async def test_invalid_completion_and_recovery(invalid):
    valid = {"message": {"content": "OK"}, "done": True, "eval_count": 2}
    replies = iter([valid | invalid, valid])
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=next(replies)))
    client = OllamaClient("http://localhost", 2, 1024, transport=transport)
    try:
        with pytest.raises(ModelUnavailable, match="^invalid_(completion|usage)$"):
            await client.chat("local", [], 10)
        result = await client.chat("local", [], 10)
        assert result.text == "OK"
        assert result.completion_tokens == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("schema", [None, {"type": "object"}])
async def test_missing_terminal_marker_is_not_a_completion(schema):
    partial = {"message": {"content": "{}"}, "done_reason": "stop", "eval_count": 1}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=partial))
    client = OllamaClient("http://localhost", 2, 1024, transport=transport)
    try:
        with pytest.raises(ModelUnavailable, match="^invalid_completion$"):
            await client.chat("local", [], 10, json_schema=schema)
    finally:
        await client.aclose()
