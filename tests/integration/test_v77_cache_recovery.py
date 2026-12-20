"""Isolated random keys with short TTL, no database-wide operations."""

import os
import secrets
import time
import uuid

import pytest
from gateway.queue.cache import TenantCache
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from test_g21_endurance import ValkeyLink

pytestmark = pytest.mark.integration
URL = os.getenv("TEST_REDIS_URL")
if not URL:
    pytest.skip("TEST_REDIS_URL absent", allow_module_level=True)


def test_tenant_cache_during_link_loss():
    link = ValkeyLink(URL)
    client = Redis.from_url(link.url, socket_timeout=1, socket_connect_timeout=1,
                            retry=Retry(NoBackoff(), 0), decode_responses=False)
    tenant = uuid.uuid4().hex
    cache = TenantCache(client, secrets.token_bytes(32))
    try:
        assert cache.set(tenant, "demo", "same", {"value": "A"}, 2)
        assert cache.set(tenant + "b", "demo", "same", {"value": "B"}, 60)
        assert cache.get(tenant, "demo", "same") == {"value": "A"}
        link.break_link()
        with pytest.raises(RedisError):
            cache.get(tenant, "demo", "same")
        with pytest.raises(RedisError):
            cache.set(tenant + "b", "demo", "same", {"value": "bad"}, 60)
        time.sleep(2.1)
        link.cut = False
        assert cache.get(tenant, "demo", "same") is None
        assert cache.get(tenant + "b", "demo", "same") == {"value": "B"}
        assert cache.set(tenant, "demo", "same", {"value": "new"}, 30)
        assert cache.get(tenant, "demo", "same") == {"value": "new"}
        assert cache.get(tenant + "b", "demo", "same") == {"value": "B"}
    finally:
        client.close()
        link.break_link()
        link.listener.close()
