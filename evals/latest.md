# LLM eval results

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50387413398
- Model: google_genai:gemini-3.5-flash-lite
- Claims: 5
- Time (UTC): 2026-12-18T21:08:33Z

## One claim: CLM-000006
```
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py:5671: UserWarning: Model 'gemini-3.5-flash-lite' uses fixed sampling defaults; the sampling parameter(s) temperature will be ignored.
  request = self._build_request_config(

CLM-000006  (google_genai:gemini-3.5-flash-lite)  run 2fa9e39d-1eb7-4ddb-b8e8-ec52c65fa963
  "Someone stole my car from the mall parking lot."

INTAKE     use=personal (95%) evidence: no mention
SUPERVISOR round 1: ['coverage', 'fraud'] (llm) - Run coverage, fraud, and estimate specialists in parallel for initial claim processing.  [guardrails: deferred estimate until fraud finishes (needs duplicate flag)]
SUPERVISOR round 2: decide (llm) - Coverage has already found the loss is not covered, so estimate is not needed.
COVERAGE   covered=False Although theft is normally covered under comprehensive coverage, the claim is not covered because the insured failed to report the theft to the police as required by the policy. Specifically, the policy states that it will not pay for a theft loss that was not reported to the police.
           cites: STANDARD policy > Duties After a Loss (p.2)
FRAUD      risk=high flagged=True This claim was flagged by the scoring tool due to a high-value theft occurring shortly after policy inception without an accompanying police report. While a new policy alone does not indicate fraud, the combination of a missing police report and a delayed reporting date warrants a thorough manual review.

DECISION   DENY $0  reasons=['THEFT_WITHOUT_POLICE_REPORT']
STATUS     awaiting_approval  -> human review: all denials are reviewed by an adjuster; fraud signals; incident within 30 days of policy start
```

## Golden-set eval
```
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py:5671: UserWarning: Model 'gemini-3.5-flash-lite' uses fixed sampling defaults; the sampling parameter(s) temperature will be ignored.
  request = self._build_request_config(

4/5supervisor LLM failed, using default plan: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}

{
  "model": "google_genai:gemini-3.5-flash-lite",
  "claims": 5,
  "failed_runs": 0,
  "decision_accuracy": "5/5 (100%)",
  "payout_accuracy": "5/5 (100%)",
  "vehicle_use_accuracy": "5/5 (100%)",
  "review_recall": "2/2 (100%)",
  "straight_through_rate": "40%",
  "fraud_recall": "0/0 (0%)",
  "avg_seconds_per_claim": 72.25,
  "total_tokens": 42656,
  "total_cost_usd": 0.0
}
```
