"""Combine rule signals and the ML model into one fraud assessment."""
from __future__ import annotations

from pydantic import BaseModel

from .. import repository as repo
from .model import FraudModel, claim_features
from .signals import Signal, age_on, compute_signals, rule_score

FLAG_THRESHOLD = 0.5
RULE_WEIGHT, MODEL_WEIGHT = 0.75, 0.25   # rules dominate: they are explainable and tuned to our policy


class FraudAssessment(BaseModel):
    claim_id: str
    rule_score: float
    model_score: float | None
    combined_score: float
    flagged: bool
    signals: list[Signal]
    duplicate_of: list[str]
    model_version: str | None = None


def score_claim(claim_id: str) -> FraudAssessment:
    claim = repo.get_claim(claim_id)
    policy = repo.get_policy(claim.policy_number)
    vehicle = repo.get_vehicle(policy.vin)
    customer = repo.get_customer(policy.customer_id)
    prior = repo.prior_claims(claim.policy_number, claim.reported_date, claim.claim_id)
    dups = repo.find_duplicates(claim)

    signals = compute_signals(claim, policy, vehicle, prior, dups)
    rs = rule_score(signals)

    model = FraudModel.load()
    ms = None
    if model is not None:
        feats = claim_features(claim, policy, vehicle, len(prior), age_on(customer["date_of_birth"], claim.incident_date))
        ms = model.predict(feats)
    combined = rs if ms is None else round(RULE_WEIGHT * rs + MODEL_WEIGHT * ms, 3)

    return FraudAssessment(
        claim_id=claim_id, rule_score=rs, model_score=ms, combined_score=combined,
        flagged=combined >= FLAG_THRESHOLD or any(s.hard for s in signals),
        signals=signals, duplicate_of=dups,
        model_version=model.meta.get("trained_at") if model else None,
    )
