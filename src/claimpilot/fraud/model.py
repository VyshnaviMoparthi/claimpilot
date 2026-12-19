"""ML fraud model trained on the Kaggle "Vehicle Insurance Claim Fraud Detection" dataset
(fraud_oracle.csv, ~15k claims, ~6% fraud).

The Kaggle data uses binned categorical columns. We train only on columns we can also derive
for our own claims, and map our claims into the same bins at inference time. Unknown bins
are ignored by the one-hot encoder, so imperfect mapping degrades gracefully.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from ..domain.models import Claim, PlanCode, Policy, Vehicle

MODEL_DIR = Path(__file__).resolve().parents[3] / "models"
MODEL_PATH = MODEL_DIR / "fraud_model.joblib"
META_PATH = MODEL_DIR / "fraud_model.json"

CATEGORICAL = ["Days_Policy_Accident", "PastNumberOfClaims", "PoliceReportFiled", "VehiclePrice",
               "AgeOfVehicle", "BasePolicy", "AgeOfPolicyHolder"]
NUMERIC = ["Deductible"]
TARGET = "FraudFound_P"
FEATURES = CATEGORICAL + NUMERIC


# ---------- mapping our claims into Kaggle's bins ----------

def _days_bin(d: int) -> str:
    if d <= 0:
        return "none"
    if d <= 7:
        return "1 to 7"
    if d <= 15:
        return "8 to 15"
    if d <= 30:
        return "15 to 30"
    return "more than 30"


def _past_claims_bin(n: int) -> str:
    return "none" if n == 0 else "1" if n == 1 else "2 to 4" if n <= 4 else "more than 4"


def _price_bin(v: float) -> str:
    for upper, label in [(20000, "less than 20000"), (30000, "20000 to 29000"), (40000, "30000 to 39000"),
                         (60000, "40000 to 59000"), (70000, "60000 to 69000")]:
        if v < upper:
            return label
    return "more than 69000"


def _vehicle_age_bin(years: int) -> str:
    if years <= 0:
        return "new"
    if years >= 8:
        return "more than 7"
    return f"{years} years" if years > 1 else "2 years"


def _holder_age_bin(age: int) -> str:
    for upper, label in [(18, "16 to 17"), (21, "18 to 20"), (26, "21 to 25"), (31, "26 to 30"),
                         (36, "31 to 35"), (41, "36 to 40"), (51, "41 to 50"), (66, "51 to 65")]:
        if age < upper:
            return label
    return "over 65"


BASE_POLICY = {PlanCode.BASIC: "Liability", PlanCode.STANDARD: "Collision", PlanCode.PREMIUM: "All Perils"}


def claim_features(claim: Claim, policy: Policy, vehicle: Vehicle, prior_claims: int, holder_age: int) -> dict:
    ded = policy.collision_deductible or policy.comprehensive_deductible or 0
    return {
        "Days_Policy_Accident": _days_bin((claim.incident_date - policy.effective_date).days),
        "PastNumberOfClaims": _past_claims_bin(prior_claims),
        "PoliceReportFiled": "Yes" if claim.police_report else "No",
        "VehiclePrice": _price_bin(float(vehicle.market_value)),
        "AgeOfVehicle": _vehicle_age_bin(claim.incident_date.year - vehicle.year),
        "BasePolicy": BASE_POLICY[policy.plan_code],
        "AgeOfPolicyHolder": _holder_age_bin(holder_age),
        "Deductible": float(ded),
    }


# ---------- training ----------

def train(csv_path: Path, seed: int = 42, model_dir: Path = MODEL_DIR) -> dict:
    # Heavy ML imports stay inside functions: the API never pays their memory cost unless a model is used.
    import joblib
    import pandas as pd
    from sklearn.compose import ColumnTransformer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, roc_auc_score
    from sklearn.model_selection import train_test_split
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder

    df = pd.read_csv(csv_path)
    missing = [c for c in FEATURES + [TARGET] if c not in df.columns]
    if missing:
        raise ValueError(f"{csv_path} is missing columns {missing}. Expected the Kaggle fraud_oracle.csv file.")
    X, y = df[FEATURES].copy(), df[TARGET].astype(int)
    for c in CATEGORICAL:
        X[c] = X[c].astype(str)
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, stratify=y, random_state=seed)

    pipe = Pipeline([
        ("prep", ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL)],
                                   remainder="passthrough")),
        # class_weight handles the ~6% fraud rate; logistic regression keeps it explainable
        ("clf", LogisticRegression(max_iter=2000, class_weight="balanced", C=0.5)),
    ])
    pipe.fit(X_tr, y_tr)
    p = pipe.predict_proba(X_te)[:, 1]
    meta = {
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": str(csv_path.name), "rows": len(df), "fraud_rate": round(float(y.mean()), 4),
        "features": FEATURES, "test_roc_auc": round(float(roc_auc_score(y_te, p)), 4),
        "test_pr_auc": round(float(average_precision_score(y_te, p)), 4),
    }
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipe, model_dir / MODEL_PATH.name)
    (model_dir / META_PATH.name).write_text(json.dumps(meta, indent=2))
    return meta


# ---------- inference ----------

class FraudModel:
    _instance: FraudModel | None = None

    def __init__(self, pipe, meta: dict):
        self.pipe, self.meta = pipe, meta

    @classmethod
    def load(cls) -> FraudModel | None:
        """Cached load. Returns None if no model is trained yet (scorer falls back to rules only)."""
        if cls._instance is None and MODEL_PATH.exists():
            import joblib
            meta = json.loads(META_PATH.read_text()) if META_PATH.exists() else {}
            cls._instance = cls(joblib.load(MODEL_PATH), meta)
        return cls._instance

    def predict(self, features: dict) -> float:
        import pandas as pd
        row = pd.DataFrame([features])[FEATURES]
        for c in CATEGORICAL:
            row[c] = row[c].astype(str)
        return round(float(self.pipe.predict_proba(row)[0, 1]), 3)
