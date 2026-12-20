from unittest.mock import Mock

import pytest

from gateway.queue.cache import TenantCache


@pytest.mark.parametrize("tenant", ["", " ", "a:b", "*", "x?", "[ab]", "x\\"])
def test_invalid_scope_never_reaches_valkey(tenant):
    redis = Mock()
    cache = TenantCache(redis, b"x" * 32)
    with pytest.raises(ValueError):
        cache.purge_tenant(tenant)
    with pytest.raises(ValueError):
        cache.get(tenant, "chat", "input")
    assert not redis.mock_calls


def test_binary_corruption_is_a_miss():
    redis = Mock()
    redis.get.return_value = b"\xff.{}"
    assert TenantCache(redis, b"x" * 32).get("school-1", "chat", "input") is None
