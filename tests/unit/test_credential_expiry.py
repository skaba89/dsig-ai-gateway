import json

import pytest

from gateway.auth import AuthError, KeyStore, digest


@pytest.mark.parametrize("expiry", [0, 0.0, "0", -1, None])
def test_epoch_is_not_an_unlimited_credential(tmp_path, expiry):
    path = tmp_path / "keys.json"
    entry = {"id": "test", "tenant": "demo", "sha256": digest("example"), "expires_at": expiry}
    path.write_text(json.dumps({"version": 2, "credentials": [entry]}))
    keys = KeyStore(path)
    if expiry is None:
        assert keys.authenticate("Bearer example").tenant == "demo"
    else:
        assert keys.check() == 0
        with pytest.raises(AuthError):
            keys.authenticate("Bearer example")
