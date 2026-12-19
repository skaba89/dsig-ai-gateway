"""Client benchmark: faked HTTP for deterministic protocol tests, not VPS measurements."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import performance_engine_benchmark as bench  # noqa: E402

DONE = b'event: done\ndata: {"model":"qwen3:8b","usage":{"completion_tokens":5}}\n\n'
DELTA_1 = b': ping\n\nevent: delta\ndata: {"text":"premier"}\n\n'
DELTA_2 = b'event: delta\ndata: {"text":" second"}\n\n'


class FakeStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], delay: float = 0):
        self.chunks, self.delay, self.closed, self.sent = chunks, delay, False, 0

    async def __aiter__(self):
        for chunk in self.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            self.sent += 1
            yield chunk

    async def aclose(self):
        self.closed = True


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, stream, *, timeout=1.0, cancel=False, status=200,
                      content_type="text/event-stream", protocol="sse"):
        async def handler(request):
            self.assertEqual(request.headers["authorization"], "Bearer test-key-must-not-leak")
            self.assertEqual(request.url.path, "/v1/chat/stream" if protocol == "sse" else "/v1/chat")
            self.assertNotIn("tenant", json.loads(request.content))
            return httpx.Response(status, headers={"Content-Type": content_type}, stream=stream)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            row = await bench.measure_one(client, base="http://127.0.0.1:19000", protocol=protocol,
                                          key="test-key-must-not-leak", case="short", model="qwen3:8b",
                                          timeout=timeout, cancel=cancel)
        self.assertNotIn("test-key-must-not-leak", json.dumps(row))
        return row

    async def test_real_progress_observed_by_client(self):
        stream = FakeStream([DELTA_1, DELTA_2, DONE], delay=0.01)
        row = await self.request(stream)
        self.assertEqual(row["outcome"], "ok")
        self.assertEqual(row["delta_events"], 2)
        self.assertEqual(row["completion_tokens"], 5)
        self.assertGreater(row["last_delta_s"], row["ttft_s"])
        self.assertGreater(row["latency_s"], row["ttft_s"])
        self.assertNotIn("premier", json.dumps(row))
        self.assertTrue(stream.closed)

    async def test_cancel_closes_stream_without_reading_remaining_chunks(self):
        stream = FakeStream([DELTA_1, DELTA_2, DONE])
        row = await self.request(stream, cancel=True)
        self.assertEqual(row["outcome"], "client_cancelled")
        self.assertEqual(stream.sent, 1)
        self.assertTrue(stream.closed)

    async def test_timeout_closes_stream(self):
        stream = FakeStream([DELTA_1, DONE], delay=0.1)
        row = await self.request(stream, timeout=0.01)
        self.assertEqual(row["outcome"], "client_timeout")
        self.assertTrue(stream.closed)

    async def test_truncated_and_missing_done_rejected(self):
        for chunks in ([DELTA_1], [DELTA_1, DONE[:-1]], [DONE]):
            row = await self.request(FakeStream(chunks))
            self.assertEqual(row["outcome"], "protocol_error")

    async def test_error_content_never_logged(self):
        stream = FakeStream([b'event: error\ndata: {"code":"secret-error"}\n\n'])
        row = await self.request(stream)
        self.assertEqual(row["outcome"], "sse_error")
        self.assertNotIn("secret-error", json.dumps(row))

    async def test_http429_preserved_without_retry(self):
        stream = FakeStream([DONE])
        row = await self.request(stream, status=429)
        self.assertEqual(row["outcome"], "http_error")
        self.assertEqual(row["http_status"], 429)
        self.assertEqual(stream.sent, 0)

    async def test_legacy_is_comparable_but_has_no_ttft(self):
        stream = FakeStream([b'{"model":"qwen3:8b","text":"secret-answer",'
                             b'"usage":{"completion_tokens":5}}'])
        row = await self.request(stream, protocol="legacy", content_type="application/json")
        self.assertEqual(row["outcome"], "ok")
        self.assertIsNone(row["ttft_s"])
        self.assertNotIn("secret-answer", json.dumps(row))

    async def test_wrong_content_type_not_counted_as_stream(self):
        row = await self.request(FakeStream([DELTA_1, DONE]), content_type="application/json")
        self.assertEqual(row["outcome"], "protocol_error")


class SafetyTests(unittest.TestCase):
    def test_explicit_tunnel_target_only(self):
        self.assertEqual(bench.loopback_target("http://127.0.0.1:18080/"), "http://127.0.0.1:18080")
        self.assertEqual(bench.loopback_target("http://[::1]:18080"), "http://[::1]:18080")
        for bad in ("http://localhost:80", "http://127.0.0.1", "https://example.com:443",
                    "http://user:pass@127.0.0.1:18080", "http://127.0.0.1:18080/path",
                    "http://127.0.0.1:18080?secret=1"):
            with self.assertRaises(argparse.ArgumentTypeError):
                bench.loopback_target(bad)

    def test_nearest_rank_and_sample_count(self):
        self.assertEqual(bench.quantiles([5, 1, 3, 4, 2]), {"p50": 3, "p95": 5, "n": 5})
        self.assertEqual(bench.quantiles([]), {"p50": None, "p95": None, "n": 0})


class RealLoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_http_tcp_delayed_frames_and_concurrency(self):
        """Real network transport to synthetic server, never Ollama nor production."""
        import uuid
        from argparse import Namespace

        async def handler(reader, writer):
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(int(line.split(b":")[1]) for line in headers.split(b"\r\n")
                          if line.lower().startswith(b"content-length:"))
            await reader.readexactly(length)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n" + DELTA_1)
            await writer.drain()
            await asyncio.sleep(.075)
            writer.write(DELTA_2)
            await writer.drain()
            await asyncio.sleep(.075)
            writer.write(DONE)
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        a = Namespace(target=f"http://127.0.0.1:{port}", protocol="sse", model="qwen3:8b", timeout=3,
                      cancel_after_first_token=False, case="short", concurrency=[1, 2, 5], repeat=1,
                      pause=0, phase="warm", run_id=str(uuid.uuid4()))
        async with server:
            report = await bench.run(a, [f"opaque-key-{i}" for i in range(5)])
        self.assertEqual(report["verdict"], "SAMPLES_OK")
        self.assertEqual(report["run_id"], a.run_id)
        self.assertEqual(len(report["samples"]), 8)
        self.assertNotIn("opaque-key", json.dumps(report))
        for row in report["samples"]:
            self.assertEqual(row["delta_events"], 2)
            self.assertGreater(row["last_delta_s"] - row["ttft_s"], 0.04)
            self.assertGreater(row["latency_s"] - row["ttft_s"], 0.1)


if __name__ == "__main__":
    unittest.main()
