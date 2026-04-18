"""
generate_dataset.py
-------------------
Generates a realistic synthetic DEX swap dataset (Uniswap V3 style).
Includes normal swaps + injected attack patterns (sandwich, pump&dump, wash trading).

Run: python generate_dataset.py
Output: swaps.csv  +  labels.csv (ground truth for evaluation)
"""

import pandas as pd
import numpy as np
import random
import string
from datetime import datetime, timedelta

random.seed(42)
np.random.seed(42)

# ── helpers ──────────────────────────────────────────────────────────────────

def rand_wallet(prefix="0x"):
    return prefix + ''.join(random.choices(string.hexdigits[:16], k=40))

def rand_hash():
    return "0x" + ''.join(random.choices(string.hexdigits[:16], k=64))

# Pre-generate a pool of wallets so some appear repeatedly (realistic)
NORMAL_WALLETS  = [rand_wallet() for _ in range(300)]
SEARCHER_BOTS   = [rand_wallet("0xBOT") for _ in range(5)]
WASH_PAIRS      = [(rand_wallet("0xWA"), rand_wallet("0xWB")) for _ in range(4)]
PUMP_WHALES     = [rand_wallet("0xWHALE") for _ in range(3)]

BASE_GAS        = 45          # Gwei — typical network median
ETH_PRICE_USD   = 3_200       # approximate

# ── normal swap factory ───────────────────────────────────────────────────────

def make_normal_swap(block_num, timestamp):
    amount_eth = round(random.uniform(0.05, 5.0), 4)
    direction  = random.choice(["buy", "sell"])
    return {
        "tx_hash":      rand_hash(),
        "block_number": block_num,
        "timestamp":    timestamp,
        "sender":       random.choice(NORMAL_WALLETS),
        "token_in":     "ETH"  if direction == "buy" else "USDC",
        "amount_in":    amount_eth if direction == "buy" else round(amount_eth * ETH_PRICE_USD, 2),
        "token_out":    "USDC" if direction == "buy" else "ETH",
        "amount_out":   round(amount_eth * ETH_PRICE_USD * random.uniform(0.995, 1.005), 2) if direction == "buy" else round(amount_eth * random.uniform(0.995, 1.005), 4),
        "gas_price_gwei": round(random.gauss(BASE_GAS, 8), 1),
        "label":        "normal",
        "attack_group": None,
    }

# ── sandwich attack factory ───────────────────────────────────────────────────

def make_sandwich(block_num, timestamp, group_id):
    searcher  = random.choice(SEARCHER_BOTS)
    victim    = random.choice(NORMAL_WALLETS)
    victim_eth = round(random.uniform(1.0, 10.0), 4)
    high_gas   = round(BASE_GAS * random.uniform(2.5, 4.5), 1)   # bot pays more gas
    victim_gas = round(BASE_GAS * random.uniform(0.9, 1.3), 1)

    frontrun = {
        "tx_hash":      rand_hash(),
        "block_number": block_num,
        "timestamp":    timestamp,
        "sender":       searcher,
        "token_in":     "ETH",
        "amount_in":    round(victim_eth * random.uniform(3, 8), 4),   # bot buys MORE
        "token_out":    "USDC",
        "amount_out":   0,   # filled below
        "gas_price_gwei": high_gas,
        "label":        "sandwich_frontrun",
        "attack_group": group_id,
    }
    frontrun["amount_out"] = round(frontrun["amount_in"] * ETH_PRICE_USD * 0.998, 2)

    victim_tx = {
        "tx_hash":      rand_hash(),
        "block_number": block_num,
        "timestamp":    timestamp + timedelta(seconds=1),
        "sender":       victim,
        "token_in":     "ETH",
        "amount_in":    victim_eth,
        "token_out":    "USDC",
        "amount_out":   round(victim_eth * ETH_PRICE_USD * 0.978, 2),  # victim gets ~2% less
        "gas_price_gwei": victim_gas,
        "label":        "sandwich_victim",
        "attack_group": group_id,
    }

    backrun = {
        "tx_hash":      rand_hash(),
        "block_number": block_num,
        "timestamp":    timestamp + timedelta(seconds=2),
        "sender":       searcher,
        "token_in":     "USDC",
        "amount_in":    frontrun["amount_out"],
        "token_out":    "ETH",
        "amount_out":   round(frontrun["amount_in"] * 1.018, 4),  # bot profits ~1.8%
        "gas_price_gwei": high_gas,
        "label":        "sandwich_backrun",
        "attack_group": group_id,
    }
    return [frontrun, victim_tx, backrun]

# ── pump & dump factory ───────────────────────────────────────────────────────

def make_pump_dump(block_num, timestamp, group_id):
    whale   = random.choice(PUMP_WHALES)
    retails = random.sample(NORMAL_WALLETS, k=random.randint(3, 7))
    rows    = []

    # 1. Whale accumulates over a few blocks
    whale_amount = round(random.uniform(500_000, 2_000_000), 0)  # SHIB-like token
    rows.append({
        "tx_hash": rand_hash(), "block_number": block_num,
        "timestamp": timestamp, "sender": whale,
        "token_in": "USDC", "amount_in": round(whale_amount * 0.001, 2),
        "token_out": "SHIB", "amount_out": whale_amount,
        "gas_price_gwei": round(BASE_GAS * 1.2, 1),
        "label": "pump_accumulate", "attack_group": group_id,
    })

    # 2. Retail follows (pump phase)
    for i, r in enumerate(retails):
        retail_amount = round(random.uniform(10_000, 100_000), 0)
        rows.append({
            "tx_hash": rand_hash(), "block_number": block_num + i + 1,
            "timestamp": timestamp + timedelta(seconds=(i+1)*15), "sender": r,
            "token_in": "USDC", "amount_in": round(retail_amount * 0.0015, 2),  # price already up
            "token_out": "SHIB", "amount_out": retail_amount,
            "gas_price_gwei": round(BASE_GAS * random.uniform(0.9, 1.1), 1),
            "label": "pump_retail_buy", "attack_group": group_id,
        })

    # 3. Whale dumps everything
    rows.append({
        "tx_hash": rand_hash(), "block_number": block_num + len(retails) + 2,
        "timestamp": timestamp + timedelta(minutes=random.uniform(5, 30)), "sender": whale,
        "token_in": "SHIB", "amount_in": whale_amount,
        "token_out": "USDC", "amount_out": round(whale_amount * 0.0019, 2),  # sold at premium
        "gas_price_gwei": round(BASE_GAS * 2.0, 1),   # urgency → higher gas
        "label": "pump_dump", "attack_group": group_id,
    })
    return rows

# ── wash trading factory ──────────────────────────────────────────────────────

def make_wash_trade(block_num, timestamp, group_id):
    wallet_a, wallet_b = random.choice(WASH_PAIRS)
    rows = []
    amount = round(random.uniform(50_000, 300_000), 0)

    for i in range(random.randint(3, 6)):   # repeat the cycle
        sender, receiver = (wallet_a, wallet_b) if i % 2 == 0 else (wallet_b, wallet_a)
        rows.append({
            "tx_hash": rand_hash(),
            "block_number": block_num + i,
            "timestamp": timestamp + timedelta(seconds=i * random.randint(5, 30)),
            "sender": sender,
            "token_in": "TOKEN",
            "amount_in": amount,
            "token_out": "USDC",
            "amount_out": round(amount * 0.001 * random.uniform(0.995, 1.005), 2),
            "gas_price_gwei": round(BASE_GAS * random.uniform(0.95, 1.05), 1),
            "label": "wash_trade",
            "attack_group": group_id,
        })
    return rows

# ── assemble dataset ──────────────────────────────────────────────────────────

def generate(n_normal=2000, n_sandwich=40, n_pump=20, n_wash=30):
    rows = []
    block = 19_800_000
    ts    = datetime(2024, 6, 1, 0, 0, 0)
    group = 0

    # Normal swaps spread across the timeline
    for i in range(n_normal):
        block += random.randint(1, 3)
        ts    += timedelta(seconds=random.randint(12, 60))
        rows.append(make_normal_swap(block, ts))

    # Inject sandwich attacks
    for _ in range(n_sandwich):
        block += random.randint(5, 20)
        ts    += timedelta(minutes=random.randint(1, 10))
        rows.extend(make_sandwich(block, ts, f"sandwich_{group}"))
        group += 1

    # Inject pump & dump
    for _ in range(n_pump):
        block += random.randint(20, 80)
        ts    += timedelta(minutes=random.randint(10, 60))
        rows.extend(make_pump_dump(block, ts, f"pump_{group}"))
        group += 1

    # Inject wash trading
    for _ in range(n_wash):
        block += random.randint(5, 30)
        ts    += timedelta(minutes=random.randint(2, 15))
        rows.extend(make_wash_trade(block, ts, f"wash_{group}"))
        group += 1

    df = pd.DataFrame(rows)
    df = df.sort_values("timestamp").reset_index(drop=True)

    # Save full dataset
    df.to_csv("swaps.csv", index=False)
    print(f"✅ swaps.csv saved — {len(df)} transactions")

    # Save ground truth labels separately (for evaluation)
    labels = df[["tx_hash", "label", "attack_group"]].copy()
    labels.to_csv("labels_ground_truth.csv", index=False)
    print(f"✅ labels_ground_truth.csv saved")

    # Print summary
    print("\n── Dataset summary ──────────────────")
    print(df["label"].value_counts().to_string())
    return df

if __name__ == "__main__":
    generate()
