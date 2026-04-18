"""
evaluate.py
-----------
Measures detector accuracy against ground-truth labels.

Metrics computed:
  - Precision  = of all alerts raised, how many were real attacks?
  - Recall     = of all real attacks, how many did we catch?
  - F1-score   = harmonic mean of precision and recall
  - Confusion matrix
  - Per-attack-type breakdown
"""

import pandas as pd
import numpy as np
from sklearn.metrics import (
    precision_score, recall_score, f1_score,
    confusion_matrix, classification_report
)


def map_label_to_class(label: str) -> str:
    """
    Maps granular ground-truth labels to three top-level classes.
    """
    if label in ("sandwich_frontrun", "sandwich_victim", "sandwich_backrun"):
        return "sandwich"
    elif label in ("pump_accumulate", "pump_retail_buy", "pump_dump"):
        return "pump_dump"
    elif label == "wash_trade":
        return "wash_trade"
    else:
        return "normal"


def evaluate(swaps_path: str, ground_truth_path: str, alerts: pd.DataFrame) -> dict:
    """
    Parameters
    ----------
    swaps_path        : path to full swaps CSV
    ground_truth_path : path to labels_ground_truth.csv
    alerts            : DataFrame returned by MEVDetector.run()

    Returns
    -------
    Dictionary of all evaluation metrics.
    """

    # Load data
    df     = pd.read_csv(swaps_path)
    labels = pd.read_csv(ground_truth_path)

    # Merge ground truth onto full dataset
    # swaps.csv already has a 'label' column — use it directly
    if "label" not in df.columns:
        df = df.merge(labels[["tx_hash", "label"]], on="tx_hash", how="left")
    df["true_class"] = df["label"].fillna("normal").apply(map_label_to_class)

    # Build predicted class for every transaction
    # Default = "normal", override with detector result if flagged
    if not alerts.empty:
        flagged = alerts[["tx_hash", "attack_type"]].drop_duplicates("tx_hash")
        df = df.merge(flagged, on="tx_hash", how="left")
        df["pred_class"] = df["attack_type"].fillna("normal")
    else:
        df["pred_class"] = "normal"

    y_true = df["true_class"]
    y_pred = df["pred_class"]

    classes = ["sandwich", "pump_dump", "wash_trade"]

    # Binary: is it an attack or not?
    y_true_bin = (y_true != "normal").astype(int)
    y_pred_bin = (y_pred != "normal").astype(int)

    prec_bin  = precision_score(y_true_bin, y_pred_bin, zero_division=0)
    rec_bin   = recall_score(y_true_bin, y_pred_bin, zero_division=0)
    f1_bin    = f1_score(y_true_bin, y_pred_bin, zero_division=0)

    # Per-class metrics
    report = classification_report(
        y_true, y_pred,
        labels=classes,
        target_names=classes,
        zero_division=0,
        output_dict=True
    )

    # Confusion matrix (binary)
    cm = confusion_matrix(y_true_bin, y_pred_bin)
    tn, fp, fn, tp = cm.ravel() if cm.shape == (2,2) else (0,0,0,0)

    results = {
        "overall": {
            "precision": round(prec_bin, 4),
            "recall":    round(rec_bin,  4),
            "f1_score":  round(f1_bin,   4),
        },
        "confusion_matrix": {
            "true_positive":  int(tp),
            "false_positive": int(fp),
            "true_negative":  int(tn),
            "false_negative": int(fn),
        },
        "per_class": {
            cls: {
                "precision": round(report.get(cls, {}).get("precision", 0), 4),
                "recall":    round(report.get(cls, {}).get("recall",    0), 4),
                "f1_score":  round(report.get(cls, {}).get("f1-score",  0), 4),
                "support":   int(report.get(cls, {}).get("support",     0)),
            }
            for cls in classes
        },
        "dataset_info": {
            "total_transactions": len(df),
            "total_attacks_real": int(y_true_bin.sum()),
            "total_alerts_raised": int(y_pred_bin.sum()),
        }
    }

    return results


def print_report(results: dict):
    print("\n" + "="*50)
    print("  EVALUATION REPORT")
    print("="*50)

    info = results["dataset_info"]
    print(f"\n  Dataset:  {info['total_transactions']} transactions")
    print(f"  Real attacks:    {info['total_attacks_real']}")
    print(f"  Alerts raised:   {info['total_alerts_raised']}")

    overall = results["overall"]
    print(f"\n  ── Overall (binary: attack vs normal) ──")
    print(f"  Precision : {overall['precision']*100:.1f}%")
    print(f"  Recall    : {overall['recall']*100:.1f}%")
    print(f"  F1-score  : {overall['f1_score']*100:.1f}%")

    cm = results["confusion_matrix"]
    print(f"\n  ── Confusion Matrix ──")
    print(f"  True Positives  (caught real attacks) : {cm['true_positive']}")
    print(f"  False Positives (false alarms)        : {cm['false_positive']}")
    print(f"  True Negatives  (correct normal)      : {cm['true_negative']}")
    print(f"  False Negatives (missed attacks)      : {cm['false_negative']}")

    print(f"\n  ── Per Attack Type ──")
    for cls, m in results["per_class"].items():
        print(f"  {cls:<12}  P={m['precision']*100:.1f}%  R={m['recall']*100:.1f}%  F1={m['f1_score']*100:.1f}%  (support={m['support']})")

    print("="*50 + "\n")
