# LLM eval results

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50383758080
- Model: google_genai:gemini-3.5-flash-lite
- Claims: 5
- Time (UTC): 2026-12-18T20:46:08Z

## One claim: CLM-000006
```
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py:5671: UserWarning: Model 'gemini-3.5-flash-lite' uses fixed sampling defaults; the sampling parameter(s) temperature will be ignored.
  request = self._build_request_config(
WARNING:claimpilot.nodes:supervisor LLM failed, using default plan: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}

CLM-000006  (google_genai:gemini-3.5-flash-lite)  run 4f9ab919-bc86-4ad7-ac6b-09922f77f6b6
  "Someone stole my car from the mall parking lot."

INTAKE     use=personal (80%) evidence: no mention
SUPERVISOR round 1: ['coverage', 'fraud'] (fallback) - fallback plan (GoogleAPIError)
SUPERVISOR round 2: decide (llm) - Coverage already found the loss is not covered, so the estimate specialist is not needed.
COVERAGE   covered=False Although theft is covered under Comprehensive Coverage, the claim is not covered because the insured failed to report the theft to the police as required by the policy duties after a loss.
           cites: STANDARD policy > Duties After a Loss (p.2)
           cites: STANDARD policy > Part D - Comprehensive Coverage (p.1)
FRAUD      risk=high flagged=True The scoring tool correctly flagged this claim due to multiple risk indicators, including a high-value theft occurring just six days after the policy started, a delayed reporting timeline, and the absence of a police report. While a new policy alone is not proof of fraud, the combination of these factors warrants a thorough investigation by the adjuster.

DECISION   DENY $0  reasons=['THEFT_WITHOUT_POLICE_REPORT']
STATUS     awaiting_approval  -> human review: all denials are reviewed by an adjuster; fraud signals; incident within 30 days of policy start
```

## Golden-set eval
```
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py:5671: UserWarning: Model 'gemini-3.5-flash-lite' uses fixed sampling defaults; the sampling parameter(s) temperature will be ignored.
  request = self._build_request_config(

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
  "avg_seconds_per_claim": 53.6,
  "total_tokens": 38186,
  "total_cost_usd": 0.0
}
```
