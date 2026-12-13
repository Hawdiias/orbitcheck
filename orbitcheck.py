#!/usr/bin/env python3
"""OrbitCheck — Stellar asset due-diligence agent.

Given an asset code + issuer, OrbitCheck inspects the asset on Horizon
(mainnet by default), verifies the issuer's stellar.toml, measures DEX
liquidity, and produces a scored risk report. Reports can be attested
on Stellar testnet (manage_data + memo carrying the report hash) so
anyone can verify a report existed at a point in time.

Usage:
    python orbitcheck.py check USDC:GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN
    python orbitcheck.py check AQUA:GBNZILSTVQZ4R7IKQDGHYGY2QXL5QOFDZQMXPKWRRM5PAV7Y4M67AQUA --json
    python orbitcheck.py check USDC:GA5Z... --attest   # write hash to testnet
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

import requests

HORIZON = {
    "public": "https://horizon.stellar.org",
    "testnet": "https://horizon-testnet.stellar.org",
}
TIMEOUT = 20


def get_json(url: str, params: dict | None = None) -> dict | None:
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT,
                         headers={"User-Agent": "OrbitCheck/1.0"})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    except requests.RequestException:
        return None


@dataclass
class Finding:
    severity: str  # info | warn | danger
    points: int    # deduction from 100
    message: str


@dataclass
class Report:
    asset_code: str
    issuer: str
    network: str
    generated_at: str
    score: int = 100
    grade: str = "A"
    facts: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)

    def add(self, severity: str, points: int, message: str) -> None:
        self.findings.append(Finding(severity, points, message))
        self.score = max(0, self.score - points)

    def finalize(self) -> "Report":
        self.grade = ("A" if self.score >= 85 else "B" if self.score >= 70
                      else "C" if self.score >= 50 else "D" if self.score >= 30 else "F")
        return self

    def canonical(self) -> str:
        d = asdict(self)
        d.pop("generated_at", None)  # hash must be reproducible
        return json.dumps(d, sort_keys=True, separators=(",", ":"))

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()


def asset_params(code: str, issuer: str, prefix: str = "") -> dict:
    kind = "credit_alphanum4" if len(code) <= 4 else "credit_alphanum12"
    return {f"{prefix}asset_type": kind,
            f"{prefix}asset_code": code,
            f"{prefix}asset_issuer": issuer}


def check_asset(code: str, issuer: str, network: str = "public") -> Report:
    base = HORIZON[network]
    rep = Report(code, issuer, network,
                 datetime.now(timezone.utc).isoformat(timespec="seconds"))

    # --- asset record: supply, trustlines, pools -------------------------
    data = get_json(f"{base}/assets",
                    {"asset_code": code, "asset_issuer": issuer, "limit": 1})
    records = (data or {}).get("_embedded", {}).get("records", [])
    if not records:
        rep.add("danger", 100, "Asset not found on Horizon — no supply, "
                               "no trustlines. Either it does not exist or "
                               "the issuer/code pair is wrong.")
        return rep.finalize()
    a = records[0]
    balances = a.get("balances", {})
    supply = float(balances.get("authorized", 0))
    accounts = a.get("accounts", {})
    holders = int(accounts.get("authorized", 0))
    pools = int(a.get("num_liquidity_pools", 0))
    rep.facts.update(supply=supply, holders=holders, liquidity_pools=pools,
                     contract_id=a.get("contract_id"),
                     claimable_balances=a.get("num_claimable_balances"))
    if holders < 10:
        rep.add("danger", 30, f"Only {holders} authorized trustlines — "
                              "effectively no holder base.")
    elif holders < 1_000:
        rep.add("warn", 15, f"Small holder base: {holders:,} trustlines.")
    elif holders < 10_000:
        rep.add("warn", 5, f"Modest holder base: {holders:,} trustlines.")
    else:
        rep.add("info", 0, f"Large holder base: {holders:,} trustlines.")
    if pools == 0:
        rep.add("warn", 10, "No AMM liquidity pools for this asset.")

    # --- issuer account: flags, home domain ------------------------------
    acct = get_json(f"{base}/accounts/{issuer}")
    if acct is None:
        rep.add("danger", 40, "Issuer account does not exist / is unfunded.")
        return rep.finalize()
    flags = acct.get("flags", {})
    rep.facts["issuer_flags"] = flags
    rep.facts["home_domain"] = acct.get("home_domain")
    xlm = next((float(b["balance"]) for b in acct.get("balances", [])
                if b["asset_type"] == "native"), 0.0)
    rep.facts["issuer_xlm_balance"] = xlm
    if flags.get("auth_clawback_enabled"):
        rep.add("danger", 25, "Issuer has CLAWBACK enabled — balances can "
                              "be seized back by the issuer.")
    if flags.get("auth_revocable"):
        rep.add("warn", 15, "Issuer can revoke trustline authorization "
                            "(auth_revocable) — your balance can be frozen.")
    if flags.get("auth_required"):
        rep.add("warn", 5, "Trustlines require issuer approval "
                           "(auth_required) — permissioned asset.")
    if not any(flags.values()):
        rep.add("info", 0, "No issuer control flags set (no clawback, "
                           "no revocable, no auth-required).")
    if xlm < 10:
        rep.add("warn", 5, f"Issuer holds only {xlm} XLM — thinly funded "
                           "issuer account.")

    # --- stellar.toml verification ---------------------------------------
    domain = acct.get("home_domain")
    if not domain:
        rep.add("warn", 15, "Issuer has no home_domain — no stellar.toml "
                            "identity to verify against.")
    else:
        rep.facts["toml_url"] = f"https://{domain}/.well-known/stellar.toml"
        toml = fetch_toml(domain)
        if toml is None:
            rep.add("warn", 15, f"home_domain {domain} set but stellar.toml "
                                "could not be fetched/parsed.")
        else:
            listed = [c for c in toml.get("CURRENCIES", [])
                      if c.get("code") == code and c.get("issuer") == issuer]
            org = toml.get("DOCUMENTATION", {}).get("ORG_NAME")
            rep.facts["toml_org"] = org
            if listed:
                rep.add("info", 0, f"Asset listed in {domain} stellar.toml"
                                   + (f" (org: {org})" if org else "") + ".")
                if listed[0].get("is_asset_anchored"):
                    rep.facts["anchored"] = True
            else:
                rep.add("danger", 20, f"Asset NOT listed in {domain} "
                                      "stellar.toml — possible impersonation "
                                      "of a known asset code.")

    # --- DEX orderbook liquidity vs XLM ----------------------------------
    book = get_json(f"{base}/order_book",
                    {**asset_params(code, issuer, "selling_"),
                     "buying_asset_type": "native", "limit": 20})
    if book:
        bids, asks = book.get("bids", []), book.get("asks", [])
        bid_depth = sum(float(b["amount"]) * float(b["price"]) for b in bids)
        ask_depth = sum(float(x["amount"]) for x in asks)
        rep.facts["dex_bid_depth_xlm_top20"] = round(bid_depth, 2)
        rep.facts["dex_ask_depth_asset_top20"] = round(ask_depth, 2)
        if not bids:
            rep.add("danger", 20, "No bids on the Stellar DEX orderbook — "
                                  "you may not be able to sell at all.")
        elif bid_depth < 1_000:
            rep.add("warn", 10, f"Thin DEX bids: ~{bid_depth:,.0f} XLM "
                                "across top 20 levels.")
        else:
            rep.add("info", 0, f"DEX bid depth ~{bid_depth:,.0f} XLM "
                               "(top 20 levels).")
        if bids and asks:
            spread = (float(asks[0]["price"]) - float(bids[0]["price"])) \
                / float(asks[0]["price"]) * 100
            rep.facts["dex_spread_pct"] = round(spread, 3)
            if spread > 10:
                rep.add("warn", 10, f"Wide DEX spread: {spread:.1f}%.")

    # --- recent trade activity -------------------------------------------
    trades = get_json(f"{base}/trades",
                      {**asset_params(code, issuer, "base_"),
                       "counter_asset_type": "native",
                       "limit": 50, "order": "desc"})
    recs = (trades or {}).get("_embedded", {}).get("records", [])
    rep.facts["recent_trades_sampled"] = len(recs)
    if recs:
        rep.facts["last_trade_at"] = recs[0].get("ledger_close_time")
    else:
        rep.add("warn", 10, "No recent DEX trades against XLM found.")
    return rep.finalize()


def fetch_toml(domain: str) -> dict | None:
    try:
        r = requests.get(f"https://{domain}/.well-known/stellar.toml",
                         timeout=TIMEOUT,
                         headers={"User-Agent": "OrbitCheck/1.0"})
        r.raise_for_status()
        return tomllib.loads(r.text)
    except Exception:
        return None


def render(rep: Report) -> str:
    icon = {"info": "✅", "warn": "⚠️", "danger": "🚨"}
    lines = [
        f"🛰️  OrbitCheck report — {rep.asset_code}:{rep.issuer}",
        f"    network={rep.network}  generated={rep.generated_at}",
        f"    SCORE {rep.score}/100  GRADE {rep.grade}",
        "",
        "Facts:",
    ]
    for k, v in rep.facts.items():
        lines.append(f"  {k}: {v}")
    lines.append("\nFindings:")
    for f in rep.findings:
        lines.append(f"  {icon[f.severity]} [{f.severity}"
                     + (f" -{f.points}" if f.points else "") + f"] {f.message}")
    lines.append(f"\nReport SHA-256: {rep.sha256()}")
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orbitcheck", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check CODE:ISSUER")
    c.add_argument("asset", help="e.g. USDC:GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN")
    c.add_argument("--network", choices=HORIZON, default="public")
    c.add_argument("--json", action="store_true")
    c.add_argument("--attest", action="store_true",
                   help="write report hash to Stellar testnet")
    args = p.parse_args(argv)

    if ":" not in args.asset:
        print("asset must be CODE:ISSUER", file=sys.stderr)
        return 2
    code, issuer = args.asset.split(":", 1)
    rep = check_asset(code.strip().upper(), issuer.strip(), args.network)
    if args.json:
        out = asdict(rep)
        out["sha256"] = rep.sha256()
        print(json.dumps(out, indent=2))
    else:
        print(render(rep))
    if args.attest:
        from attest import attest_report
        print(json.dumps(attest_report(rep), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
