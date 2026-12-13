#!/usr/bin/env python3
"""On-chain attestation for OrbitCheck reports (Stellar testnet).

A dedicated testnet burner account records each report's SHA-256 hash
in a manage_data entry (key ``oc:<CODE>:<hash-prefix>``, value = raw
hash bytes) with a matching text memo. Judges can verify the account,
its data entries and every attestation transaction on Horizon /
stellar.expert. The burner key lives OUTSIDE the repo in
~/.orbitcheck-burner/wallet.json (dir 700, file 600) and is never
printed. Testnet only — no real funds, ever.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import requests
from stellar_sdk import Keypair, Network, Server, TransactionBuilder

HORIZON_TESTNET = "https://horizon-testnet.stellar.org"
WALLET_DIR = Path.home() / ".orbitcheck-burner"
WALLET_FILE = WALLET_DIR / "wallet.json"


def load_or_create_burner() -> Keypair:
    if WALLET_FILE.exists():
        return Keypair.from_secret(json.loads(WALLET_FILE.read_text())["secret"])
    WALLET_DIR.mkdir(mode=0o700, exist_ok=True)
    os.chmod(WALLET_DIR, 0o700)
    kp = Keypair.random()
    WALLET_FILE.write_text(json.dumps(
        {"public": kp.public_key, "secret": kp.secret}))
    os.chmod(WALLET_FILE, stat.S_IRUSR | stat.S_IWUSR)
    # Fund via friendbot (testnet only).
    r = requests.get("https://friendbot.stellar.org",
                     params={"addr": kp.public_key}, timeout=30)
    r.raise_for_status()
    return kp


def attest_report(report) -> dict:
    kp = load_or_create_burner()
    digest = report.sha256()
    server = Server(HORIZON_TESTNET)
    account = server.load_account(kp.public_key)
    key = f"oc:{report.asset_code}:{digest[:16]}"[:64]
    tx = (
        TransactionBuilder(account, Network.TESTNET_NETWORK_PASSPHRASE,
                           base_fee=1000)
        .append_manage_data_op(data_name=key,
                               data_value=bytes.fromhex(digest))
        .add_text_memo(f"orbitcheck:{digest[:16]}")
        .set_timeout(120)
        .build()
    )
    tx.sign(kp)
    resp = server.submit_transaction(tx)
    return {
        "attester_account": kp.public_key,
        "report_sha256": digest,
        "data_key": key,
        "tx_hash": resp["hash"],
        "ledger": resp["ledger"],
        "explorer": f"https://stellar.expert/explorer/testnet/tx/{resp['hash']}",
        "horizon": f"{HORIZON_TESTNET}/transactions/{resp['hash']}",
    }


if __name__ == "__main__":
    kp = load_or_create_burner()
    print(json.dumps({"attester_account": kp.public_key,
                      "horizon": f"{HORIZON_TESTNET}/accounts/{kp.public_key}"},
                     indent=2))
