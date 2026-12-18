"""Training/inference pipeline test on a fake CSV with the Kaggle fraud_oracle.csv columns."""
import random
from datetime import date
from decimal import Decimal as D

import pandas as pd
import pytest

from claimpilot.domain.models import Claim, IncidentType, PlanCode, Policy, Vehicle
from claimpilot.fraud import model as fm

BINS = {
    "Days_Policy_Accident": ["none", "1 to 7", "8 to 15", "15 to 30", "more than 30"],
    "PastNumberOfClaims": ["none", "1", "2 to 4", "more than 4"],
    "PoliceReportFiled": ["Yes", "No"],
    "VehiclePrice": ["less than 20000", "20000 to 29000", "30000 to 39000", "40000 to 59000", "more than 69000"],
    "AgeOfVehicle": ["new", "2 years", "3 years", "5 years", "more than 7"],
    "BasePolicy": ["Liability", "Collision", "All Perils"],
    "AgeOfPolicyHolder": ["21 to 25", "31 to 35", "41 to 50", "over 65"],
}


@pytest.fixture
def fake_csv(tmp_path):
    r = random.Random(0)
    rows = []
    for _ in range(2000):
        row = {c: r.choice(v) for c, v in BINS.items()}
        row["Deductible"] = r.choice([300, 400, 500, 700])
        risky = row["PoliceReportFiled"] == "No" and row["Days_Policy_Accident"] in ("none", "1 to 7")
        row["FraudFound_P"] = int(r.random() < (0.5 if risky else 0.04))
        rows.append(row)
    path = tmp_path / "fraud_oracle.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_train_and_predict(fake_csv, tmp_path, monkeypatch):
    meta = fm.train(fake_csv, model_dir=tmp_path / "models")
    assert meta["test_roc_auc"] > 0.7      # it learns the planted pattern
    monkeypatch.setattr(fm, "MODEL_PATH", tmp_path / "models" / "fraud_model.joblib")
    monkeypatch.setattr(fm, "META_PATH", tmp_path / "models" / "fraud_model.json")
    monkeypatch.setattr(fm.FraudModel, "_instance", None)
    model = fm.FraudModel.load()

    policy = Policy(policy_number="P", customer_id="C", vin="V", plan_code=PlanCode.STANDARD,
                    effective_date=date(2026, 6, 1), expiration_date=date(2027, 6, 1), status="active",
                    collision_deductible=D(500), comprehensive_deductible=D(500),
                    liability_limit=D(100000), annual_premium=D(1500))
    veh = Vehicle(vin="V", customer_id="C", make="BMW", model="X5", year=2024, market_value=D(55000))

    def claim(days, police):
        return Claim(claim_id="X", policy_number="P", incident_date=date(2026, 6, 1 + days),
                     reported_date=date(2026, 6, 1 + days), incident_type=IncidentType.THEFT,
                     incident_state="TX", description="", police_report=police, claimed_amount=D(55000))

    risky = model.predict(fm.claim_features(claim(3, False), policy, veh, 0, 30))
    safe = model.predict(fm.claim_features(claim(25, True), policy, veh, 0, 45))
    assert risky > safe


def test_missing_columns_gives_clear_error(tmp_path):
    p = tmp_path / "bad.csv"
    pd.DataFrame({"a": [1]}).to_csv(p, index=False)
    with pytest.raises(ValueError, match="missing columns"):
        fm.train(p, model_dir=tmp_path)


def test_bins():
    assert fm._days_bin(0) == "none" and fm._days_bin(31) == "more than 30"
    assert fm._price_bin(25000) == "20000 to 29000"
    assert fm._holder_age_bin(70) == "over 65"
