import os
import json
import urllib.request
import urllib.error
import pytest

SKIP_REASON = "Set ORBITJAR_LIVE=1 to run live smoke tests"

pytestmark = pytest.mark.skipif(
    os.environ.get("ORBITJAR_LIVE") != "1",
    reason=SKIP_REASON
)

HORIZON_TESTNET = "https://horizon-testnet.stellar.org/"


def test_horizon_testnet_reachable():
    """Verify the Stellar testnet Horizon endpoint is reachable and returns valid info."""
    req = urllib.request.Request(HORIZON_TESTNET, headers={"User-Agent": "OrbitJarSmokeTest/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            assert resp.status == 200
    except urllib.error.URLError as e:
        pytest.fail(f"Horizon testnet unreachable: {e}")

    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    assert "horizon_version" in data or "network_passphrase" in data, \
        f"Unexpected Horizon response: {list(data.keys())}"

    if "network_passphrase" in data:
        assert "Test" in data["network_passphrase"] or "test" in data["network_passphrase"].lower(), \
            f"Network passphrase doesn't mention testnet: {data['network_passphrase']}"
