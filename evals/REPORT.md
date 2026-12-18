# Eval report: keyword baseline vs google_genai:gemini-3.5-flash-lite

Generated 2026-12-18 23:23 UTC on the **hard set**: claim descriptions written like real customers write (implied facts, misleading keywords, typos). See `scripts/hard_cases.py`.

## Intake agent: vehicle-use extraction (component eval)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Accuracy | 2/37 (5%) | 37/37 (100%) |
| Avg confidence when right | 0.9 | 0.97 |
| Avg confidence when wrong | 0.9 | None |
| Wrong but flagged low-confidence | 0/35 | 0/0 |
| Errors (API/parse) | 0 | 0 |
| Tokens | 0 | 12841 |
| distractor | 0/12 | 12/12 |
| implicit | 0/15 | 15/15 |
| messy | 1/6 | 6/6 |
| parked | 1/4 | 4/4 |

## Full pipeline (end to end)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Claims | 37 | 37 |
| Decision accuracy | 4/37 (11%) | 22/22 (100%) |
| Payout accuracy | 4/37 (11%) | 22/22 (100%) |
| Vehicle-use accuracy | 2/37 (5%) | 22/22 (100%) |
| **Unsafe auto-decisions** (wrong, no human) | 20 | 0 |
| Wrong but caught by human review | 13/33 | 0/0 |
| Review recall | 0/20 (0%) | 14/14 (100%) |
| Straight-through rate | 65% | 18% |
| Failed runs | 0 | 15 |
| Avg seconds / claim | 0.05 | 55.0 |
| Tokens | 0 | 144938 |


## Details

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50406124117

### Intake misses
```
  request = self._build_request_config(
confusion (truth -> predicted):
  personal   pers=15
  rideshare  ride=8
  commercial comm=8
  racing     raci=6
```

### End-to-end misses
```
  FAILED CLM-000322: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemin
  FAILED CLM-000323: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemin
  FAILED CLM-000324: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemin
  FAILED CLM-000325: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemin
  FAILED CLM-000326: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemin
```
