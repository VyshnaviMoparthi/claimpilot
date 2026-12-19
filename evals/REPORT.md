# Eval report: keyword baseline vs google_genai:gemini-3.5-flash-lite

Generated 2026-12-19 17:01 UTC on the **hard set**: claim descriptions written like real customers write (implied facts, misleading keywords, typos). See `scripts/hard_cases.py`.

## Intake agent: vehicle-use extraction (component eval)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Accuracy | 2/37 (5%) | 36/37 (97%) |
| Avg confidence when right | 0.9 | 0.97 |
| Avg confidence when wrong | 0.9 | 0.9 |
| Wrong but flagged low-confidence | 0/35 | 0/1 |
| Errors (API/parse) | 0 | 0 |
| Tokens | 0 | 12839 |
| distractor | 0/12 | 12/12 |
| implicit | 0/15 | 15/15 |
| messy | 1/6 | 6/6 |
| parked | 1/4 | 3/4 |

## Full pipeline (end to end)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Claims | 37 | 37 |
| Decision accuracy | 4/37 (11%) | 36/37 (97%) |
| Payout accuracy | 4/37 (11%) | 36/37 (97%) |
| Vehicle-use accuracy | 2/37 (5%) | 36/37 (97%) |
| **Unsafe auto-decisions** (wrong, no human) | 20 | 1 |
| Wrong but caught by human review | 13/33 | 0/1 |
| Review recall | 0/20 (0%) | 19/20 (95%) |
| Straight-through rate | 65% | 41% |
| Failed runs | 0 | 0 |
| Avg seconds / claim | 0.03 | 42.38 |
| LLM calls / claim | 8.9 | 8.3 |
| Tokens | 0 | 183683 |


## Details

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50511365286

### Intake misses
```
  request = self._build_request_config(
confusion (truth -> predicted):
  personal   pers=15
  rideshare  ride=8
  commercial comm=8
  racing     pers=1  raci=5
  MISS CLM-000337 [parked] truth=racing pred=personal conf=0.90: Someone broke into my car in my garage and slashed the slick tires I run on weekends at th
```

### End-to-end misses
```
  MISS CLM-000337 hard_parked: use racing->personal UNSAFE (no human)
```
