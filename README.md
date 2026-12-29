# OrbitJar

**Verifiable multi-member tip jar on Stellar testnet.**

OrbitJar runs the whole life of a custom asset on Stellar testnet — issue it, open trustlines, hand it out, tip with it — in one Python file, and then checks its own work. Every transaction is recorded with its hash, and a standalone verifier can re-check those hashes against Horizon whenever you want.

No Soroban contract — this project uses classic Stellar operations only.

**Hackathon:** Stellar Hacks: Full Orbit (DoraHacks)

---

## What It Does

A single run of `app.py` performs the following, then verifies its own work:

| Step | Operation |
|------|-----------|
| 1 | Creates an issuer, 1–5 member accounts, and a jar account locally |
| 2 | Funds each account via friendbot (testnet only) |
| 3 | Issues a custom asset (default code: `ORBIT`) from the issuer |
| 4 | Opens trustlines so members and the jar can hold the asset |
| 5 | Distributes a fixed amount (default: 100) from the issuer to each member |
| 6 | Each member tips a set amount (default: 25) into the jar |
| 7 | Re-fetches every transaction from Horizon, confirms each succeeded, checks that the jar balance increased by exactly `tip × members` |
| 8 | Writes `results.json` with all transaction hashes and verification status |

No real money is used. The network is testnet-only, enforced in code.

---

## Quick Start

```bash
pip install -r requirements.txt
python3 app.py
```

One command. No database, no server, no environment setup beyond Python and pip.

**Custom run example:**

```bash
python3 app.py --members 3 --tip 10
```

**Verify a recorded run at any time:**

```bash
python3 verify.py results.json
```

**Run tests (no network required):**

```bash
python3 -m pytest tests/   # requires: pip install pytest
```

Live smoke test (hits testnet, opt-in):

```bash
ORBITJAR_LIVE=1 python3 -m pytest tests/
```

---

## Configuration

| Flag | Default | Range / Rule |
|------|---------|--------------|
| `--members` | 1 | 1–5 |
| `--asset-code` | `ORBIT` | 1–12 chars, alphanumeric |
| `--distribute` | `100` | positive Decimal, max 7 decimal places |
| `--tip` | `25` | positive Decimal ≤ distribute |

All flags can also be set via environment variables with the `ORBITJAR_` prefix:

```bash
ORBITJAR_MEMBERS=4 ORBITJAR_TIP=50 python3 app.py
```

Strict input validation runs before any network call. Invalid input exits with code 2 and a clear message.

---

## Architecture

```
┌────────────┐
│   Issuer   │──── distribute ────┐
└────────────┘                    │
┌──────────┐  ┌──────────┐  ┌─────▼─────┐  ┌──────────┐
│ Member 1 │  │ Member 2 │…│ Member N  │──▶│   Jar    │
└──────────┘  └──────────┘  └───────────┘  │(holds ORBIT)│
     │             │             │         └────────────┘
     └─────────────┴─────────────┘               │
                     │                           │
               tips (asset)               balance check
                     │                           │
              ┌──────▼───────────────────────────▼──────┐
              │       Stellar Testnet Horizon API        │
              └──────────────────────────────────────────┘
```

### File Map

| File | Purpose |
|------|---------|
| `app.py` | Main application — single file, all Stellar operations |
| `verify.py` | Standalone verifier — stdlib only, no stellar-sdk dependency |
| `tests/` | pytest suite — unit tests (offline) and live smoke tests (opt-in) |
| `requirements.txt` | Python dependency (stellar-sdk); tests additionally need `pytest` |
| `DEPLOYMENT.md` | Recorded testnet runs with real transaction hashes |
| `DEMO-SCRIPT.md` | Suggested walkthrough for judges |
| `LICENSE` | MIT license |

---

## Testnet Enforcement

The program refuses to run against mainnet:

- The network passphrase is hardcoded to the testnet value. The mainnet passphrase string never appears in the codebase.
- A custom Horizon URL (via environment variable) must contain the substring `testnet` or the program exits with an error.
- Friendbot is used for funding — it only funds testnet accounts.

There is no setting that turns this off. The code refuses to run any other way.

---

## Reliability

| Concern | Approach |
|---------|----------|
| Transient Horizon / friendbot errors | Retries with exponential backoff |
| Account existence check | HTTP 404 only (no false negatives from timeouts) |
| Atomic output | `results.json` written via atomic rename |
| Key file security | `keys.json` created with `0600` permissions, listed in `.gitignore` |
| Exit codes | `0` = success, `1` = runtime error, `2` = usage error |
| Error messages | Human-readable, one line, includes the failing operation |

---

## Recorded Deployment

`DEPLOYMENT.md` contains completed runs with real Stellar testnet transaction hashes. Here's one to verify right now:

**Run A (2026-12-25, defaults, 1 member):** tip transaction `afa2521ab0623228d30f54ad1ae6a5448de386fad01a112aa9c3b80c16cb6ed2` — jar went from 25 to 50 ORBIT, verified on-chain.

Check any hash at:

```
https://horizon-testnet.stellar.org/transactions/<hash>
```

`verify.py` re-checks all recorded transactions and balances against the live Horizon API and prints `PASS` or `FAIL` per check — no stellar-sdk required, only Python's standard library.

---

## Why It Matters

Anyone who runs a tip jar or a community reward pool eventually gets asked the same question: did the money actually arrive? OrbitJar's answer is that you don't have to take the app's word for it — every step is on-chain and re-checkable:

**Issuance → Trustlines → Distribution → Tipping → On-chain Verification**

The code stays in one file on purpose, so you can clone it, run it, and read the whole flow in a few minutes. If you're building a payment system where several parties need to prove what moved, this is the shape of it — small enough to audit, complete enough to copy.

---

## Status

**Finished and working:**

- Complete Stellar asset lifecycle (issue, trust, distribute, tip)
- Self-verification after every run
- Standalone re-verifier (`verify.py`) for recorded runs
- Configurable members, amounts, asset code
- Input validation with strict rules
- Retry logic for network reliability
- Test suite (offline unit tests + opt-in live smoke tests)
- Recorded deployment with verifiable transaction hashes

**Out of scope by design:**

- No mainnet support (testnet-only by design)
- No web UI
- No multi-user server or persistent backend
- No Soroban smart contract (uses classic Stellar operations deliberately)

---

## Security

- Stellar key pairs are generated locally using `stellar-sdk`.
- Keys are written to `keys.json` with restrictive permissions (`0600`) and are git-ignored.
- Keys are never printed to stdout or logs.
- These patterns are for **testnet use only**. For real funds, add proper key management (HSM, encrypted storage, environment injection) and mainnet passphrase handling.

---

## License

MIT — see `LICENSE` file.
