test"""
OrbitJar v2 - Stellar TESTNET demo application.

Flow:
  1. Creates (or loads) an issuer account, N member accounts, and a jar account.
  2. Funds them via the testnet Friendbot.
  3. Issues a custom asset (default code "ORBIT") from the issuer.
  4. Opens trustlines for members and the jar.
  5. Distributes tokens from issuer to each member.
  6. Each member tips tokens into the jar.
  7. Verifies transactions and jar balance delta.
  8. Writes results atomically to a JSON file.

This application is TESTNET ONLY. It uses Network.TESTNET_NETWORK_PASSPHRASE
and never references the public/mainnet passphrase.
"""

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from stellar_sdk import (
    Asset,
    Keypair,
    Network,
    Server,
    TransactionBuilder,
    ChangeTrust,
    Payment,
)
from stellar_sdk.exceptions import (
    NotFoundError,
    BadRequestError,
    ConnectionError as SdkConnectionError,
)

HORIZON_DEFAULT = "https://horizon-testnet.stellar.org"
NETWORK_PASSPHRASE = Network.TESTNET_NETWORK_PASSPHRASE
MAX_AMOUNT = Decimal("922337203685.4775807")
BASE_FEE = 100
TX_TIMEOUT = 60

class OrbitJarError(ValueError):
    """Application-specific error for OrbitJar operations.

    Subclasses ValueError so validation failures can be caught as either.
    """
    pass

def log(msg: str) -> None:
    """Print a message with a UTC timestamp prefix. No secrets are ever printed."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{ts}] {msg}")

def validate_asset_code(code: str) -> str:
    """Validate Stellar asset code: 1-12 chars, alphanumeric only.

    Returns the code unchanged if valid, raises ValueError otherwise.
    """
    if not code:
        raise OrbitJarError("Asset code must not be empty")
    if len(code) < 1 or len(code) > 12:
        raise OrbitJarError(f"Asset code must be 1-12 characters, got {len(code)}")
    if not code.isalnum():
        raise OrbitJarError(f"Asset code must be alphanumeric only, got '{code}'")
    return code

def validate_amount(value, field: str = "amount") -> str:
    """Validate a Stellar amount string.

    Must be > 0, at most 7 decimal places, at most 922337203685.4775807.
    Returns a normalized string (trailing zeros trimmed but at least 1 decimal
    place kept for Stellar compatibility).
    """
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise OrbitJarError(f"'{field}' value '{value}' is not a valid decimal number")
    if d <= 0:
        raise OrbitJarError(f"'{field}' value must be > 0, got {d}")
    d = d.normalize()
    decimal_places = max(0, -d.as_tuple().exponent)
    if decimal_places > 7:
        raise OrbitJarError(f"'{field}' value '{value}' has more than 7 decimal places")
    if d > MAX_AMOUNT:
        raise OrbitJarError(f"'{field}' value '{value}' exceeds maximum {MAX_AMOUNT}")
    fmt = f"{d:f}"
    if "." in fmt:
        fmt = fmt.rstrip("0")
        if fmt.endswith("."):
            fmt += "0"
    else:
        fmt += ".0"
    return fmt

def validate_members(n: int) -> int:
    """Validate member count is between 1 and 5 inclusive."""
    if not isinstance(n, int):
        raise OrbitJarError(f"Members must be an integer, got {type(n).__name__}")
    if n < 1 or n > 5:
        raise OrbitJarError(f"Members must be between 1 and 5, got {n}")
    return n

def expected_balances(distribute: str, tip: str, members: int) -> dict:
    """Compute expected per-member and jar totals using Decimal arithmetic.

    Returns dict with 'member_each' (Decimal) and 'jar_total' (Decimal).
    """
    dist = Decimal(distribute)
    t = Decimal(tip)
    member_each = dist - t
    jar_total = t * Decimal(members)
    return {"member_each": member_each, "jar_total": jar_total}

def call_with_retry(fn, description: str, attempts: int = 4, base_delay: float = 1.0):
    """Retry a callable on transient errors with exponential backoff.

    Retries on: SdkConnectionError, urllib.error.URLError, TimeoutError,
    and HTTP 429 or 5xx (checked via exception .status attribute).
    Re-raises the last exception after all attempts are exhausted.
    """
    last_exc = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            retryable = False
            if isinstance(exc, (SdkConnectionError, urllib.error.URLError, TimeoutError)):
                retryable = True
            else:
                status = getattr(exc, "status", None)
                if status is not None:
                    if status == 429 or (500 <= status < 600):
                        retryable = True
            if not retryable:
                raise
            last_exc = exc
            if attempt < attempts - 1:
                delay = base_delay * (2 ** attempt)
                log(f"  Retry {attempt + 1}/{attempts} for {description} "
                    f"(waiting {delay:.1f}s): {exc}")
                time.sleep(delay)
    log(f"  All {attempts} attempts failed for {description}")
    raise last_exc

def account_exists(server: Server, account_id: str) -> bool:
    """Check if a Stellar account exists.

    Returns False ONLY on NotFoundError (404). Propagates/retries other errors.
    """
    def _check():
        return server.accounts().account_id(account_id).call()
    try:
        call_with_retry(_check, f"account_exists({account_id})")
        return True
    except NotFoundError:
        return False

def fetch_account(server: Server, account_id: str) -> dict:
    """Fetch the raw Horizon account record (dict) with retry."""
    return call_with_retry(
        lambda: server.accounts().account_id(account_id).call(),
        f"fetch_account({account_id})",
    )

def balance_of(account_record: dict, asset: Asset) -> Decimal:
    """Return the balance of `asset` in a Horizon account record (0 if none)."""
    for b in account_record.get("balances", []):
        if b.get("asset_code") == asset.code and b.get("asset_issuer") == asset.issuer:
            return Decimal(b["balance"])
    return Decimal("0")

def has_trustline(account_record: dict, asset: Asset) -> bool:
    """True if the account record holds a trustline for `asset`."""
    return any(
        b.get("asset_code") == asset.code and b.get("asset_issuer") == asset.issuer
        for b in account_record.get("balances", [])
    )

def validate_horizon(url: str) -> str:
    """Ensure horizon URL contains 'testnet'. Exits with error if not."""
    if "testnet" not in url.lower():
        print(
            f"ERROR: ORBITJAR_HORIZON must contain 'testnet' (got '{url}'). "
            "OrbitJar is testnet-only.",
            file=sys.stderr,
        )
        sys.exit(1)
    return url

def load_or_create_keys(path: str, members: int) -> dict:
    """Load or create Stellar keypairs for issuer, jar, and members.

    Stored as JSON {name: secret}. File written with 0o600 permissions.
    If file exists but is missing a needed member, generates and appends.
    Returns dict of {name: Keypair}.
    """
    needed = ["issuer", "jar"] + [f"member{i}" for i in range(1, members + 1)]
    data = {}
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            raise OrbitJarError(f"Failed to read keys file '{path}': {e}")
    new_keys = {}
    for name in needed:
        if name in data and data[name]:
            try:
                kp = Keypair.from_secret(data[name])
                new_keys[name] = kp
            except Exception:
                new_keys[name] = Keypair.random()
                data[name] = new_keys[name].secret
        else:
            new_keys[name] = Keypair.random()
            data[name] = new_keys[name].secret
    dir_name = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".json")
    try:
        os.write(fd, json.dumps(data, indent=2).encode("utf-8"))
        os.close(fd)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except OSError:
        os.close(fd) if not os.path.exists(tmp_path) else None
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise OrbitJarError(f"Failed to write keys file '{path}'")
    result = {}
    for name in needed:
        result[name] = Keypair.from_secret(data[name])
    return result

def submit(server: Server, source_keypair: Keypair, operations: list,
           memo_text: str = "") -> str:
    """Build, sign, and submit a transaction.

    Returns the transaction hash. Wraps SDK errors into OrbitJarError.
    """
    try:
        source_account = server.load_account(source_keypair.public_key)
        builder = TransactionBuilder(
            source_account=source_account,
            network_passphrase=NETWORK_PASSPHRASE,
            base_fee=BASE_FEE,
        )
        if memo_text:
            builder = builder.add_text_memo(memo_text[:28])
        builder = builder.set_timeout(TX_TIMEOUT)
        for op in operations:
            builder.append_operation(op)
        tx = builder.build()
        tx.sign(source_keypair)
        resp = server.submit_transaction(tx)
        return resp["hash"]
    except OrbitJarError:
        raise
    except BadRequestError as e:
        codes = ""
        try:
            codes = f" result_codes={e.extras.get('result_codes')}"
        except Exception:
            pass
        raise OrbitJarError(f"Transaction submission failed: {e}{codes}")
    except Exception as e:
        raise OrbitJarError(f"Transaction submission failed: {e}")

def make_server(horizon_url: str) -> Server:
    """Create a Stellar SDK Server instance for the given Horizon URL."""
    return Server(horizon_url)

FRIENDBOT_URL = "https://friendbot.stellar.org/?addr={}"

def friendbot_fund(public_key: str) -> None:
    """Fund a testnet account via friendbot (stdlib HTTP, retried by caller)."""
    req = urllib.request.Request(
        FRIENDBOT_URL.format(public_key),
        headers={"User-Agent": "orbitjar/2.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()

def run(args) -> int:
    """Execute the OrbitJar flow. Returns 0 on success, raises on failure."""
    horizon = args.horizon
    asset_code = args.asset_code
    distribute = args.distribute
    tip = args.tip
    members = args.members
    keys_file = args.keys_file
    results_file = args.results_file
    asset_code = validate_asset_code(asset_code)
    distribute = validate_amount(distribute, "distribute")
    tip = validate_amount(tip, "tip")
    members = validate_members(members)
    if Decimal(tip) > Decimal(distribute):
        print(f"ERROR: tip ({tip}) must be <= distribute ({distribute})", file=sys.stderr)
        return 2
    expected = expected_balances(distribute, tip, members)
    log(f"Config: asset={asset_code}, distribute={distribute}, tip={tip}, members={members}")
    server = make_server(horizon)
    log("Loading/creating keys...")
    keypairs = load_or_create_keys(keys_file, members)
    issuer_kp = keypairs["issuer"]
    jar_kp = keypairs["jar"]
    member_kps = [keypairs[f"member{i}"] for i in range(1, members + 1)]
    log(f"Issuer public key: {issuer_kp.public_key}")
    log(f"Jar public key:    {jar_kp.public_key}")
    for i, mkp in enumerate(member_kps, 1):
        log(f"Member{i} public key: {mkp.public_key}")
    all_kps = [issuer_kp, jar_kp] + member_kps
    for kp in all_kps:
        pub = kp.public_key
        if account_exists(server, pub):
            log(f"Account {pub} already funded")
        else:
            log(f"Funding account {pub} via Friendbot...")
            try:
                call_with_retry(lambda: friendbot_fund(pub), f"friendbot({pub})")
            except Exception as e:
                raise OrbitJarError(f"Friendbot funding failed for {pub}: {e}")
            if not account_exists(server, pub):
                raise OrbitJarError(f"Account {pub} not found after funding")
            log(f"Account {pub} funded successfully")
    asset = Asset(asset_code, issuer_kp.public_key)
    log(f"Asset: {asset_code} issued by {issuer_kp.public_key}")
    tx_hashes = {}
    all_trustlines = member_kps + [jar_kp]
    for i, kp in enumerate(all_trustlines):
        name = f"member{i + 1}" if i < len(member_kps) else "jar"
        pub = kp.public_key
        has_trust = has_trustline(fetch_account(server, pub), asset)
        if has_trust:
            log(f"Trustline already open for {name}")
        else:
            log(f"Opening trustline for {name}...")
            op = ChangeTrust(asset=asset, limit="1000000")
            try:
                tx_hash = submit(server, kp, [op], memo_text=f"orbitjar trust {name}")
                tx_hashes[f"trustline_{name}"] = tx_hash
                log(f"Trustline opened for {name}: {tx_hash}")
            except OrbitJarError as e:
                raise OrbitJarError(f"Failed to open trustline for {name}: {e}")
    jar_balance_before = balance_of(fetch_account(server, jar_kp.public_key), asset)
    log(f"Jar balance before tips: {jar_balance_before} {asset_code}")
    for i, mkp in enumerate(member_kps, 1):
        log(f"Distributing {distribute} {asset_code} to member{i}...")
        op = Payment(destination=mkp.public_key, asset=asset, amount=distribute)
        tx_hash = submit(server, issuer_kp, [op], memo_text=f"distribute-m{i}")
        tx_hashes[f"distribution_member{i}"] = tx_hash
        log(f"Distribution to member{i} submitted: {tx_hash}")
    first_tip_hash = None
    for i, mkp in enumerate(member_kps, 1):
        log(f"Member{i} tipping {tip} {asset_code} to jar...")
        op = Payment(destination=jar_kp.public_key, asset=asset, amount=tip)
        tx_hash = submit(server, mkp, [op], memo_text=f"tip-m{i}")
        tx_hashes[f"tip_member{i}"] = tx_hash
        if first_tip_hash is None:
            first_tip_hash = tx_hash
        log(f"Tip from member{i} submitted: {tx_hash}")
    transactions_successful = True
    for key, tx_hash in tx_hashes.items():
        def _fetch_tx(h=tx_hash):
            return server.transactions().transaction(h).call()
        try:
            tx_result = call_with_retry(_fetch_tx, f"fetch_tx({key})")
            if not tx_result.get("successful"):
                transactions_successful = False
                log(f"WARNING: Transaction {key} ({tx_hash}) was NOT successful")
            else:
                log(f"Verified: {key} ({tx_hash}) successful")
        except Exception as e:
            transactions_successful = False
            log(f"WARNING: Could not verify {key} ({tx_hash}): {e}")
    jar_balance_after = balance_of(fetch_account(server, jar_kp.public_key), asset)
    log(f"Jar balance after tips: {jar_balance_after} {asset_code}")
    expected_delta = Decimal(tip) * Decimal(members)
    actual_delta = jar_balance_after - jar_balance_before
    jar_delta_matches = actual_delta == expected_delta
    if jar_delta_matches:
        log(f"Verification PASSED: jar delta {actual_delta} == expected {expected_delta}")
    else:
        log(f"Verification FAILED: jar delta {actual_delta} != expected {expected_delta}")
    member_balances = []
    for mkp in member_kps:
        member_balances.append(format(balance_of(fetch_account(server, mkp.public_key), asset), "f"))
    results = {
        "network": "Stellar testnet",
        "network_passphrase": NETWORK_PASSPHRASE,
        "horizon": horizon,
        "asset": {"code": asset_code, "issuer": issuer_kp.public_key},
        "accounts": {"issuer": issuer_kp.public_key, "jar": jar_kp.public_key, "members": [kp.public_key for kp in member_kps]},
        "amounts": {"distribute": distribute, "tip": tip, "members": members},
        "transactions": tx_hashes,
        "balances_after": {"jar_orbit": str(jar_balance_after), "member_orbit_each": member_balances},
        "verification": {"transactions_successful": transactions_successful, "jar_delta_matches": jar_delta_matches, "jar_before": str(jar_balance_before), "jar_after": str(jar_balance_after)},
        "verify": {"jar_account": f"{horizon}/accounts/{jar_kp.public_key}", "tip_transaction": f"{horizon}/transactions/{first_tip_hash}" if first_tip_hash else None},
    }
    _write_json_atomic(results_file, results)
    log(f"Results written to {results_file}")
    return 0

def _write_json_atomic(path: str, data: dict) -> None:
    """Write JSON data atomically using a temp file + os.replace."""
    dir_name = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".json")
    try:
        os.write(fd, json.dumps(data, indent=2).encode("utf-8"))
        os.close(fd)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except OSError as e:
        try:
            os.close(fd)
        except OSError:
            pass
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise OrbitJarError(f"Failed to write results file '{path}': {e}")

def parse_args(argv=None) -> argparse.Namespace:
    """Parse command-line arguments with environment variable fallbacks."""
    parser = argparse.ArgumentParser(description="OrbitJar v2 - Stellar Testnet asset demo")
    parser.add_argument("--asset-code", default=os.environ.get("ORBITJAR_ASSET_CODE", "ORBIT"), help="Custom asset code (default: ORBIT)")
    parser.add_argument("--distribute", default=os.environ.get("ORBITJAR_DISTRIBUTE", "100"), help="Amount to distribute per member (default: 100)")
    parser.add_argument("--tip", default=os.environ.get("ORBITJAR_TIP", "25"), help="Amount each member tips into the jar (default: 25)")
    parser.add_argument("--members", type=int, default=int(os.environ.get("ORBITJAR_MEMBERS", "1")), help="Number of member accounts, 1-5 (default: 1)")
    here = os.path.dirname(os.path.abspath(__file__))
    parser.add_argument("--keys-file", default=os.path.join(here, "keys.json"), help="Path to JSON file storing keypairs (default: keys.json next to app.py)")
    parser.add_argument("--results-file", default=os.path.join(here, "results.json"), help="Path to JSON file for results (default: results.json next to app.py)")
    args = parser.parse_args(argv)
    args.horizon = os.environ.get("ORBITJAR_HORIZON", HORIZON_DEFAULT)
    args.horizon = validate_horizon(args.horizon)
    try:
        validate_members(args.members)
    except ValueError as e:
        parser.error(str(e))
    return args

def main(argv=None) -> int:
    """Main entry point. Returns exit code: 0=success, 1=error, 2=arg error."""
    args = parse_args(argv)
    try:
        return run(args)
    except OrbitJarError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except (SdkConnectionError, BadRequestError, NotFoundError) as e:
        print(f"ERROR: Stellar SDK error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"ERROR: Validation error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("ERROR: Interrupted by user", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"ERROR: Unexpected error: {e}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
