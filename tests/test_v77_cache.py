import time
from dataclasses import replace

import fakeredis
from gateway.queue.cache import TenantCache
from gateway.queue.semantic import Candidate, Scope
from redis.exceptions import ConnectionError

from scripts.v77_cache import PublicFAQ


def test_public_only(monkeypatch):
    s = Scope("demo", "faq", "role", "v1", "bge", "prompt-doc-acl-v1", "1")
    r = fakeredis.FakeRedis()
    c = TenantCache(r, b"x" * 32)
    faq = PublicFAQ(c, (Candidate(s, "a", (1.0, 0.0), time.time() + 60),))

    def put(q, text, ttl=30):
        c.set("demo", "v77_public", faq.key(s, q), dict(id="1", text=text, expires=time.time() + ttl), 60)

    def get(scope=s, enabled=True, other="1"):
        return faq.lookup(scope, "b", (1.0, 0.0), {"a": other, "b": "1"}, semantic=enabled)

    put("a", "public")
    assert get(enabled=False) is None
    assert get() == "public"
    assert get(other="2") is None
    assert faq.lookup(s, "b", (1.0, 0.0), {}, semantic=True) is None
    for field in vars(s):
        assert get(replace(s, **{field: "new"})) is None
    put("b", "exact")
    assert get() == "exact"
    put("a", "old", -1)
    put("b", "old", -1)
    assert get() is None
    for key in r.keys():
        r.set(key, b"fake.payload")
    assert get() is None

    def offline(*args):
        raise ConnectionError

    monkeypatch.setattr(r, "get", offline)
    assert get() is None
