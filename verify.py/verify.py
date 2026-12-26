#!/usr/bin/env python3
"""Standalone verifier for OrbitJar (Stellar testnet). Uses only stdlib (urllib)."""

import sys
import json
import urllib.request
import urllib.error

HORIZON_BASE = "https://horizon-testnet.stellar.org"


def load_results(path):
    """Load results.json from the given path."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        print(f"FAIL: results file not found: {path}")
        sys.exit(2)
    except json.JSONDecodeError as e:
        print(f"FAIL: invalid JSON in {path}: {e}")
        sys.exit(2)


def horizon_get(url):
    """Fetch a URL and return parsed JSON. Handles HTTP errors gracefully."""
    req = urllib.request.Request(url, headers={"User-Agent": "OrbitJarVerifier/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"_error": True, "_status": e.code, "_url": url}
    except urllib.error.URLError as e:
        return {"_error": True, "_reason": str(e.reason), "_url": url}
    except Exception as e:
        return {"_error": True, "_reason": str(e), "_url": url}


def find_asset_balance(balances_list, asset_code, asset_issuer=None):
    """Find balance for a given asset in Horizon balances array."""
    for b in balances_list:
        if b.get("asset_code") == asset_code and (
            asset_issuer is None or b.get("asset_issuer") == asset_issuer
        ):
            return b.get("balance", "0")
    return None


def check_transaction_success(tx_hash, horizon):
    """Verify a transaction was successful."""
    data = horizon_get(f"{horizon}/transactions/{tx_hash}")
    if data.get("_error"):
        return False, f"HTTP error fetching tx {tx_hash[:8]}…: {data.get('_status') or data.get('_reason')}"
    successful = data.get("successful")
    if successful is True:
        return True, f"TX {tx_hash[:16]}… successful=True"
    return False, f"TX {tx_hash[:16]}… successful={successful}"


def check_account_balance(account, horizon, asset_code, expected_balance, label, asset_issuer=None):
    """Verify an account holds the expected asset balance (Decimal compare)."""
    from decimal import Decimal, InvalidOperation

    data = horizon_get(f"{horizon}/accounts/{account}")
    if data.get("_error"):
        return False, f"HTTP error fetching account {label}: {data.get('_status') or data.get('_reason')}"
    balances = data.get("balances", [])
    actual = find_asset_balance(balances, asset_code, asset_issuer)
    if actual is None:
        return False, f"Account {label}: no balance found for asset '{asset_code}'"
    try:
        matches = Decimal(str(actual)) == Decimal(str(expected_balance))
    except InvalidOperation:
        matches = str(actual) == str(expected_balance)
    if matches:
        return True, f"Account {label}: {asset_code} balance = {actual} (matches recorded {expected_balance})"
    return False, f"Account {label}: expected {expected_balance}, got {actual}"


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("Usage: python verify.py [results.json]")
        sys.exit(0)

    results_path = sys.argv[1] if len(sys.argv) > 1 else "results.json"
    results = load_results(results_path)

    horizon = results.get("horizon", HORIZON_BASE).rstrip("/")
    accounts = results.get("accounts", {})
    jar_account = accounts.get("jar") or results.get("jar_account")
    asset = results.get("asset", {})
    asset_code = asset.get("code") or results.get("asset_code", "ORBIT")
    asset_issuer = asset.get("issuer")
    tx_map = results.get("transactions", {})
    transactions = list(tx_map.values()) if isinstance(tx_map, dict) else list(tx_map)
    balances_after = results.get("balances_after", {})
    jar_orbit_expected = balances_after.get("jar_orbit")
    member_orbit_each = balances_after.get("member_orbit_each")
    member_accounts = accounts.get("members") or results.get("member_accounts", [])
    if isinstance(member_orbit_each, str) and member_accounts:
        member_orbit_each = [member_orbit_each] * len(member_accounts)

    all_passed = True

    for tx_hash in transactions:
        ok, msg = check_transaction_success(tx_hash, horizon)
        status = "PASS" if ok else "FAIL"
        print(f"{status}: {msg}")
        if not ok:
            all_passed = False

    if jar_account and jar_orbit_expected is not None:
        ok, msg = check_account_balance(jar_account, horizon, asset_code, jar_orbit_expected, "jar", asset_issuer)
        status = "PASS" if ok else "FAIL"
        print(f"{status}: {msg}")
        if not ok:
            all_passed = False
    else:
        print("FAIL: Missing jar account or jar_orbit balance in results")
        all_passed = False

    if member_accounts and member_orbit_each is not None:
        for idx, acct in enumerate(member_accounts):
            expected = member_orbit_each[idx] if idx < len(member_orbit_each) else None
            if expected is None:
                continue
            ok, msg = check_account_balance(acct, horizon, asset_code, expected, f"member{idx + 1}", asset_issuer)
            status = "PASS" if ok else "FAIL"
            print(f"{status}: {msg}")
            if not ok:
                all_passed = False

    print()
    if all_passed:
        print("VERDICT: ALL CHECKS PASSED")
        sys.exit(0)
    else:
        print("VERDICT: SOME CHECKS FAILED")
        sys.exit(1)


if __name__ == "__main__":
    main()
