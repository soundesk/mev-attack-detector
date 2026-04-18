"""
detector.py
-----------
MEV / Economic Attack Detector
Applies sequential rules to a DEX swap dataset.

Three detectors:
  1. SandwichDetector  — same-block frontrun/backrun pattern
  2. PumpDumpDetector  — large wallet accumulates then dumps
  3. WashTradeDetector — same wallet pair trading back and forth

Each detector returns a DataFrame of flagged transactions with:
  - attack_type
  - role (frontrun / victim / backrun / accumulate / dump / wash)
  - confidence score (0-1)
  - detected_group id
"""

import pandas as pd
import numpy as np

# ── Thresholds (you can tune these) ──────────────────────────────────────────
SANDWICH_GAS_MULTIPLIER = 2.0   # bot gas must be > 2x network median
PUMP_WHALE_BUY_RATIO    = 0.20  # whale holds > 20% of token volume
PUMP_DUMP_WINDOW_BLOCKS = 500   # dump must happen within 500 blocks of buy
PUMP_PRICE_INCREASE     = 0.10  # price must rise at least 10%
WASH_BLOCK_WINDOW       = 20    # back-and-forth within 20 blocks
WASH_AMOUNT_TOLERANCE   = 0.05  # amounts within 5% of each other
WASH_MIN_CYCLES         = 2     # at least 2 round-trips


class SandwichDetector:
    """
    Pattern:
      [Bot BUYs ETH/WETH, high gas]  ← frontrun
      [Victim BUYs ETH/WETH]         ← victim (worse price)
      [Bot SELLs ETH/WETH]           ← backrun (same block, profits)

    Key signals:
      - Same wallet appears as buyer AND seller in same block
      - Gas price >> network median
      - A different wallet buys same token between the two bot txs
    """

    def __init__(self, gas_multiplier=SANDWICH_GAS_MULTIPLIER):
        self.gas_multiplier = gas_multiplier

    def detect(self, df: pd.DataFrame) -> pd.DataFrame:
        alerts     = []
        median_gas = df["gas_price_gwei"].median()

        # ETH/WETH = most sandwiched assets on Uniswap
        ETH_TOKENS = {"ETH", "WETH"}

        for block, group in df.groupby("block_number"):
            group = group.sort_values("timestamp").reset_index(drop=True)

            # Step 1: find high-gas buys of ETH/WETH (potential frontruns)
            high_gas = group[
                (group["gas_price_gwei"] > median_gas * self.gas_multiplier) &
                (group["token_out"].isin(ETH_TOKENS))
            ]

            for _, bot_buy in high_gas.iterrows():
                bot_buy_idx = group[group["tx_hash"] == bot_buy["tx_hash"]].index[0]
                token_bought = bot_buy["token_out"]   # e.g. WETH

                # Step 2: find a backrun — same bot, now SELLING the token (token_in == WETH)
                backruns = group[
                    (group["sender"]    == bot_buy["sender"]) &
                    (group["token_in"]  == token_bought) &    # bot sells what it bought
                    (group.index        >  bot_buy_idx)
                ]
                if backruns.empty:
                    continue

                bot_sell     = backruns.iloc[0]
                bot_sell_idx = group[group["tx_hash"] == bot_sell["tx_hash"]].index[0]

                # Step 3: victim = different wallet buying same token BETWEEN frontrun & backrun
                between = group.iloc[bot_buy_idx + 1 : bot_sell_idx]
                victims = between[
                    (between["sender"]    != bot_buy["sender"]) &
                    (between["token_out"] == token_bought)
                ]
                if victims.empty:
                    continue

                victim = victims.iloc[0]

                # Confidence = how much gas exceeds threshold + how large bot amount is vs victim
                gas_score    = min(bot_buy["gas_price_gwei"] / (median_gas * self.gas_multiplier), 1.0)
                amount_score = min(bot_buy["amount_in"] / max(victim["amount_in"], 1e-9) / 2.0, 1.0)
                confidence   = round(gas_score * 0.6 + amount_score * 0.4, 3)
                group_id     = f"sandwich_{block}_{bot_buy['tx_hash'][:8]}"

                for tx, role in [(bot_buy, "frontrun"), (victim, "victim"), (bot_sell, "backrun")]:
                    alerts.append({**tx.to_dict(),
                                   "attack_type": "sandwich",
                                   "role": role,
                                   "confidence": confidence,
                                   "detected_group": group_id})

        return pd.DataFrame(alerts).drop_duplicates("tx_hash") if alerts else pd.DataFrame()


class PumpDumpDetector:
    """
    Pattern:
      1. Whale buys a large share of an altcoin (accumulate)
      2. Other wallets follow (retail), price rises
      3. Whale sells everything (dump) at higher price

    Key signals:
      - One wallet holds > 20% of total token buy volume
      - Same wallet sells within 500 blocks
      - Sell price > buy price * 1.10
    """

    def __init__(self,
                 whale_ratio    = PUMP_WHALE_BUY_RATIO,
                 window         = PUMP_DUMP_WINDOW_BLOCKS,
                 price_increase = PUMP_PRICE_INCREASE):
        self.whale_ratio    = whale_ratio
        self.window         = window
        self.price_increase = price_increase

    def detect(self, df: pd.DataFrame) -> pd.DataFrame:
        alerts = []

        BASE_TOKENS = {"ETH", "WETH", "USDC", "USDT", "DAI", "WBTC"}
        bought_tokens = set(df["token_out"].unique())
        sold_tokens   = set(df["token_in"].unique())
        alt_tokens    = (bought_tokens & sold_tokens) - BASE_TOKENS

        if not alt_tokens:
            return pd.DataFrame()

        for token in alt_tokens:
            buys  = df[df["token_out"] == token].copy()
            sells = df[df["token_in"]  == token].copy()

            if buys.empty or sells.empty:
                continue

            buys["price"]  = buys["amount_in"]  / buys["amount_out"].replace(0, np.nan)
            sells["price"] = sells["amount_out"] / sells["amount_in"].replace(0, np.nan)

            # Check every wallet that also sells this token
            potential_whales = set(buys["sender"]) & set(sells["sender"])

            for whale_wallet in potential_whales:
                whale_buys  = buys[buys["sender"]  == whale_wallet]
                whale_sells = sells[sells["sender"] == whale_wallet]

                first_buy_block  = whale_buys["block_number"].min()
                first_sell_block = whale_sells["block_number"].min()

                if first_sell_block <= first_buy_block:
                    continue
                if first_sell_block - first_buy_block > self.window:
                    continue

                # Key fix: measure whale dominance within the pump window only
                window_buys = buys[
                    (buys["block_number"] >= first_buy_block) &
                    (buys["block_number"] <= first_sell_block)
                ]
                window_total  = window_buys["amount_out"].sum()
                whale_amount  = window_buys[window_buys["sender"] == whale_wallet]["amount_out"].sum()

                if window_total == 0:
                    continue
                dominance = whale_amount / window_total
                if dominance < self.whale_ratio:
                    continue

                buy_price  = whale_buys["price"].mean()
                sell_price = whale_sells["price"].mean()
                if pd.isna(buy_price) or pd.isna(sell_price):
                    continue
                if sell_price < buy_price * (1 + self.price_increase):
                    continue

                price_gain = (sell_price - buy_price) / buy_price
                confidence = min(round(dominance * 0.5 + min(price_gain, 1.0) * 0.5, 3), 1.0)
                group_id   = f"pump_{whale_wallet[:12]}_{token}"

                for _, tx in whale_buys.iterrows():
                    alerts.append({**tx.to_dict(), "attack_type": "pump_dump",
                                   "role": "accumulate", "confidence": confidence,
                                   "detected_group": group_id})
                for _, tx in whale_sells.iterrows():
                    alerts.append({**tx.to_dict(), "attack_type": "pump_dump",
                                   "role": "dump", "confidence": confidence,
                                   "detected_group": group_id})

                retail = buys[
                    (buys["sender"]       != whale_wallet) &
                    (buys["block_number"] >  first_buy_block) &
                    (buys["block_number"] <  first_sell_block)
                ]
                for _, tx in retail.iterrows():
                    alerts.append({**tx.to_dict(), "attack_type": "pump_dump",
                                   "role": "retail_victim",
                                   "confidence": round(confidence * 0.7, 3),
                                   "detected_group": group_id})

        return pd.DataFrame(alerts).drop_duplicates("tx_hash") if alerts else pd.DataFrame()


class WashTradeDetector:
    """
    Pattern:
      Wallet A and Wallet B trade the SAME token back and forth
      at nearly identical amounts, within a short block window, repeatedly.

    Key signals:
      - Two wallets alternate trading the same token
      - Amounts within 5% of each other
      - Happens at least 2 times within 20 blocks
    """

    def __init__(self,
                 block_window     = WASH_BLOCK_WINDOW,
                 amount_tolerance = WASH_AMOUNT_TOLERANCE,
                 min_cycles       = WASH_MIN_CYCLES):
        self.block_window     = block_window
        self.amount_tolerance = amount_tolerance
        self.min_cycles       = min_cycles

    def detect(self, df: pd.DataFrame) -> pd.DataFrame:
        alerts = []

        # Skip base tokens — wash trading targets niche altcoins
        SKIP = {"ETH", "WETH", "USDC", "USDT", "DAI", "WBTC"}

        for token in df["token_in"].unique():
            if token in SKIP:
                continue

            token_txs = df[df["token_in"] == token].copy()
            if len(token_txs) < self.min_cycles * 2:
                continue

            sender_groups = token_txs.groupby("sender")
            senders       = list(sender_groups.groups.keys())

            for i, wallet_a in enumerate(senders):
                a_df = sender_groups.get_group(wallet_a)[
                    ["block_number", "amount_in", "tx_hash"]
                ]

                for wallet_b in senders[i + 1:]:
                    b_df = sender_groups.get_group(wallet_b)[
                        ["block_number", "amount_in", "tx_hash"]
                    ]

                    matched_a, matched_b = [], []

                    for _, row_a in a_df.iterrows():
                        # Find B tx: close in block number + similar amount
                        close_b = b_df[
                            (abs(b_df["block_number"] - row_a["block_number"]) <= self.block_window) &
                            (abs(b_df["amount_in"] - row_a["amount_in"]) /
                             max(row_a["amount_in"], 1e-9) <= self.amount_tolerance)
                        ]
                        if not close_b.empty:
                            matched_a.append(row_a["tx_hash"])
                            matched_b.extend(close_b["tx_hash"].tolist())

                    if len(matched_a) >= self.min_cycles:
                        confidence = min(round(len(matched_a) / 5, 3), 1.0)
                        group_id   = f"wash_{wallet_a[:10]}_{wallet_b[:10]}"
                        all_hashes = set(matched_a) | set(matched_b)

                        for _, tx in df[df["tx_hash"].isin(all_hashes)].iterrows():
                            alerts.append({**tx.to_dict(), "attack_type": "wash_trade",
                                           "role": "wash", "confidence": confidence,
                                           "detected_group": group_id})

        return pd.DataFrame(alerts).drop_duplicates("tx_hash") if alerts else pd.DataFrame()


# ── Main pipeline ─────────────────────────────────────────────────────────────

class MEVDetector:
    """Runs all three detectors and combines results."""

    def __init__(self):
        self.detectors = {
            "sandwich":   SandwichDetector(),
            "pump_dump":  PumpDumpDetector(),
            "wash_trade": WashTradeDetector(),
        }

    def run(self, df: pd.DataFrame) -> pd.DataFrame:
        all_alerts = []

        for name, detector in self.detectors.items():
            print(f"  → Running {name} detector...")
            result = detector.detect(df)
            if not result.empty:
                print(f"     Found {len(result)} flagged transactions")
                all_alerts.append(result)
            else:
                print(f"     No alerts")

        if not all_alerts:
            return pd.DataFrame()

        combined = pd.concat(all_alerts, ignore_index=True)
        return combined.drop_duplicates("tx_hash")
