# 🛰️ OrbitCheck — Stellar Asset Due-Diligence Agent

**Stellar Hacks: Full Orbit** entry. Anyone can issue an asset called
`USDC` on Stellar in under a minute — and impersonator assets are a
real, ongoing scam vector. OrbitCheck answers, in one command:
*"Is this asset what it claims to be, who controls it, and can I
actually sell it?"*

Give it an asset code + issuer. It inspects the asset live via
Horizon, verifies the issuer's `stellar.toml`, measures Stellar DEX
liquidity, and produces a scored risk report (0–100, grade A–F).
Each report can be **attested on Stellar testnet**: its SHA-256 hash
is written to a dedicated attester account via `manage_data` + memo,
so anyone can verify the report existed at that ledger, unchanged.

## What it checks

| Check | Why it matters |
|---|---|
| Supply, trustline/holder count, AMM pools | Dead or astroturfed assets have no holder base |
| Issuer flags: `auth_clawback_enabled`, `auth_revocable`, `auth_required` | Can the issuer seize or freeze your balance? |
| `home_domain` + `stellar.toml` listing | Is this asset actually listed by the org it claims to be? Impersonators fail here |
| DEX orderbook bid depth + spread vs XLM | Can you exit, and at what cost? |
| Recent DEX trade activity | Is anyone actually trading it? |

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# Circle USDC on mainnet (read-only Horizon queries)
.venv/bin/python orbitcheck.py check USDC:GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN

# AQUA
.venv/bin/python orbitcheck.py check AQUA:GBNZILSTVQZ4R7IKQDGHYGY2QXL5QOFJYQMXPKWRRM5PAV7Y4M67AQUA

# An impersonator "USDC" (99.9B supply, 423 holders, no liquidity)
.venv/bin/python orbitcheck.py check USDC:GDZQBLR2WK27FPGFJP3AU54AV4RFWEGWIGQNVXUNEKNVEPJXDBCVWXLM

# JSON output, and attest the report hash on testnet
.venv/bin/python orbitcheck.py check USDC:GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN --json --attest
```

`--attest` creates a testnet burner on first use (friendbot-funded,
key stored locked at `~/.orbitcheck-burner/wallet.json`, never in the
repo) and submits one testnet transaction per report. Testnet only —
no real funds are ever touched. Checks default to mainnet Horizon
(read-only); `--network testnet` checks testnet assets instead.

## Verified on-chain (Stellar testnet)

Attester account:
[`GD3RMDZRY6JWSXR2XAIIFHLJWAL22553NBGWMGU6SAZ2O5WCQIRFPE2T`](https://stellar.expert/explorer/testnet/account/GD3RMDZRY6JWSXR2XAIIFHLJWAL22553NBGWMGU6SAZ2O5WCQIRFPE2T)
— its `data` entries hold the report hashes.

| Report | Score | Attestation tx |
|---|---|---|
| USDC (Circle) | 85/100 A | [`1df4a22c…`](https://stellar.expert/explorer/testnet/tx/1df4a22cd29efd19da48389d5095a91725099b56cca34008fbbf40bde2f6b3ff) |
| AQUA (Aquarius) | 90/100 A | [`29bcc2a1…`](https://stellar.expert/explorer/testnet/tx/29bcc2a1bb52da063d72ff9e064afacced81d2ca2688c80e4f6f1ec3143fcad2) |
| USDC impersonator | 40/100 D | [`65ff3169…`](https://stellar.expert/explorer/testnet/tx/65ff31690ecad0e497e37ecb817f7e293fb3482ac73fa26b747ad842830fff38) |

Full sample outputs in [`samples/`](samples/).

## Sample output (abridged)

```
🛰️  OrbitCheck report — USDC:GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN
    SCORE 85/100  GRADE A
  holders: 2644672
  home_domain: circle.com
  ✅ Large holder base: 2,644,672 trustlines.
  ⚠️ Issuer can revoke trustline authorization (auth_revocable) — your balance can be frozen.
  ✅ Asset listed in circle.com stellar.toml (org: Circle Internet Financial, LLC).
  ✅ DEX bid depth ~660,145 XLM (top 20 levels).
```

## Architecture

- `orbitcheck.py` — checks + scoring + CLI (Horizon REST, `stellar.toml` via stdlib `tomllib`)
- `attest.py` — testnet attestation via `stellar-sdk` (`manage_data` + memo)
- `samples/` — real reports generated 2026-12-13 with attestation receipts

Scoring starts at 100 and deducts per finding (clawback −25,
toml impersonation −20, no DEX bids −20, revocable −15, …). It is a
due-diligence aid, not financial advice.

## Roadmap

- Soroban attestation registry contract (hash → timestamp/score) replacing `manage_data`
- Liquidity-pool depth + path-payment exit simulation
- Issuer account age / signer analysis, SEP-24 anchor checks
- Watch mode: re-check + alert when flags or toml change

MIT licensed.
