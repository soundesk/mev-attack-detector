# MEV Attack Detector 🔍

> Detecting economic attacks on decentralized exchanges using sequential rule-based analysis.

**Authors:** Lina Djeradi · Benyaa Hayem · Kohil Soundes · Serghini Hadil  
**Course:** Algorithmic & Data Analysis — 2024/2025

---

## What this project does

Crypto markets on decentralized exchanges (DEX, like Uniswap) are fully public — every transaction is recorded on the blockchain. But that transparency can be exploited. This project builds a detector that reads a stream of swap transactions and automatically flags three types of economic attacks:

| Attack | What happens | How we detect it |
|---|---|---|
| **Sandwich MEV** | A bot wraps a victim's transaction with a buy + sell in the same block | Same wallet, same block, gas > 2× median |
| **Pump & Dump** | A whale accumulates a token, price rises, whale dumps everything | One wallet holds >20% of window volume, sells within 500 blocks at +10% profit |
| **Wash Trading** | Same entity trades with itself to fake volume | Two wallets alternating same token at same amounts within 20 blocks |

---

## Results (on 9,920 realistic transactions — Jan to Mar 2024)

| Metric | Score |
|---|---|
| **Precision** | 99.0% |
| **Recall** | 83.5% |
| **F1-score** | 90.6% |
| **False alarms** | 8 out of 9,920 |

| Attack Type | Precision | Recall | F1 | Alerts |
|---|---|---|---|---|
| Sandwich MEV | 97.3% | 97.3% | 97.3% | 300 |
| Pump & Dump | 100% | 64.4% | 78.3% | 260 |
| Wash Trading | 100% | 100% | 100% | 216 |

---

## Project structure

```
mev_detector/
│
├── data/
│   ├── generate_realistic_dataset.py  ← creates the dataset
│   ├── swaps_realistic.csv            ← 9,920 transactions (Jan–Mar 2024)
│   └── labels_realistic.csv          ← ground truth labels for evaluation
│
├── src/
│   ├── detector.py                    ← the 3 detectors + MEVDetector pipeline
│   └── evaluate.py                   ← precision, recall, F1, confusion matrix
│
├── notebooks/
│   └── mev_detection_pipeline.ipynb  ← full analysis notebook (run this!)
│
├── results/
│   ├── alerts_realistic.csv          ← detected attacks (776 alerts)
│   ├── evaluation_realistic.json     ← full metrics in JSON
│   ├── eda_overview.png              ← data exploration charts
│   ├── confusion_matrix.png          ← confusion matrix
│   ├── per_class_metrics.png         ← per-attack precision/recall/F1
│   ├── sandwich_sequence.png         ← sandwich attack diagram
│   ├── confidence_distribution.png   ← confidence scores
│   └── timeline.png                  ← attack activity over time
│
├── requirements.txt
└── README.md
```

---

## How to run

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Generate the dataset

```bash
cd data
python generate_realistic_dataset.py
```

This creates `swaps_realistic.csv` (9,920 transactions across Jan–Mar 2024) and `labels_realistic.csv` (ground truth, used for evaluation).

### 3. Open the notebook

```bash
cd notebooks
jupyter notebook mev_detection_pipeline.ipynb
```

Run all cells top to bottom. You will see:
- Data exploration charts
- All 3 detectors running with flagged transactions
- Confusion matrix + precision/recall/F1
- Timeline of attack activity over 3 months

### 4. Or run directly from Python

```python
import sys
sys.path.insert(0, 'src')
import pandas as pd
from detector import MEVDetector
from evaluate import evaluate, print_report

df = pd.read_csv('data/swaps_realistic.csv')
df['timestamp'] = pd.to_datetime(df['timestamp'])

alerts = MEVDetector().run(df)
print(alerts[['tx_hash', 'attack_type', 'role', 'confidence']].head(10))

results = evaluate('data/swaps_realistic.csv', 'data/labels_realistic.csv', alerts)
print_report(results)
```

---

## Dataset

We use a **synthetic dataset** generated to match real Uniswap V3 / Dune Analytics data structure.

**Why synthetic?** Real Uniswap data from Dune Analytics requires a paid subscription to download CSVs. The generator replicates the exact same columns, block numbers (starting at real Ethereum block 18,908,895), token pairs (WETH, USDC, USDT, WBTC, INJ, IOTX, WMT, RIO, TRB), wallet address format, and gas price distributions observed in real data.

**Dataset statistics:**
- **9,920 transactions** across 90 days (Jan 1 – Mar 31 2024)
- **834 unique wallet addresses**
- **Blocks:** 18,908,945 → 19,564,022 (real Ethereum mainnet range)
- **9 token types:** WETH, USDC, USDT, WBTC, INJ, IOTX, WMT, RIO, TRB
- **Attack breakdown:** 300 sandwich txs + 404 pump&dump txs + 216 wash trade txs + 9,000 normal

**Want real data?** Use this SQL on [Dune Analytics](https://dune.com) (free account, no download needed to run):

```sql
SELECT
    tx_hash,
    block_number,
    block_time    AS timestamp,
    taker         AS sender,
    token_sold_symbol   AS token_in,
    token_sold_amount   AS amount_in,
    token_bought_symbol AS token_out,
    token_bought_amount AS amount_out
FROM dex.trades
WHERE blockchain = 'ethereum'
  AND project    = 'uniswap'
  AND version    = '3'
  AND block_time >= TIMESTAMP '2024-01-01'
  AND block_time <  TIMESTAMP '2024-04-01'
ORDER BY block_time
LIMIT 10000
```

---

## How the detectors work

### Sandwich Detector — rule summary

```
For each block in the dataset:
  1. Find txs where gas_price > 2× network median  → bot candidate
  2. Check if bot candidate is buying WETH/ETH      → frontrun
  3. Check if same wallet also SELLS WETH in same block (after) → backrun
  4. Check if a DIFFERENT wallet buys WETH BETWEEN frontrun and backrun → victim
  → All 4 conditions true = SANDWICH ALERT
```

### Pump & Dump Detector — rule summary

```
For each altcoin token (INJ, TRB, RIO, WMT, IOTX):
  1. Find all wallets that both BUY and SELL this token
  2. For each such wallet:
     a. Measure its share of total buy volume in the window [buy_block → sell_block]
     b. If share > 20%   → whale candidate
     c. If sell block > buy block  → dump follows accumulation
     d. If block gap < 500         → within time window
     e. If sell price > buy price × 1.10  → at least 10% profit
  → All conditions true = PUMP & DUMP ALERT
```

### Wash Trade Detector — rule summary

```
For each altcoin token:
  For each pair of wallets (A, B):
    1. Find A transactions matching B transactions:
       - Within 20 blocks of each other
       - Same amount ± 5%
    2. Count matching cycles
    3. If cycles ≥ 2 → WASH TRADE ALERT
```

---

## Limitations & future work

- **Pump & dump recall (64%):** Multi-whale coordinated pumps split volume below the threshold. A graph-based wallet clustering approach would improve this.
- **Gas column in real Dune data:** The `dex.trades` table doesn't include gas price. A join with `ethereum.transactions` on `tx_hash` would recover it for better sandwich detection.
- **Machine learning extension:** The rule-based confidence scores can be used as features for an XGBoost classifier to further improve recall without losing precision.

---

## References

- [Flash Boys 2.0 — Daian et al. (2019)](https://arxiv.org/abs/1904.05234) — foundational MEV paper
- [Uniswap V3 whitepaper](https://uniswap.org/whitepaper-v3.pdf)
- [EigenPhi MEV dashboard](https://eigenphi.io) — real-world MEV visualization
- [Dune Analytics — dex.trades](https://dune.com/docs/data-catalog/evm/dex/) — real DEX swap data
