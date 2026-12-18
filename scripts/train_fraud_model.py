"""Train the fraud model.

1. Download fraud_oracle.csv from Kaggle ("Vehicle Insurance Claim Fraud Detection")
2. Put it at data/fraud/fraud_oracle.csv
3. python scripts/train_fraud_model.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from claimpilot.fraud.model import train

if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "fraud" / "fraud_oracle.csv"
    if not path.exists():
        sys.exit(f"{path} not found. Download fraud_oracle.csv from Kaggle first.")
    print(json.dumps(train(path), indent=2))
