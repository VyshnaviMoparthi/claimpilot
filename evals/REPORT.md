# Eval report: keyword baseline vs google_genai:gemini-3.5-flash-lite

Generated 2026-12-20 18:09 UTC on the **hard set**: claim descriptions written like real customers write (implied facts, misleading keywords, typos). See `scripts/hard_cases.py`.

## Intake agent: vehicle-use extraction (component eval)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Accuracy | 2/37 (5%) | 36/37 (97%) |
| Avg confidence when right | 0.9 | 0.96 |
| Avg confidence when wrong | 0.9 | 0.9 |
| Wrong but flagged low-confidence | 0/35 | 0/1 |
| Errors (API/parse) | 0 | 0 |
| Tokens | 0 | 16800 |
| distractor | 0/12 | 12/12 |
| implicit | 0/15 | 15/15 |
| messy | 1/6 | 6/6 |
| parked | 1/4 | 3/4 |

## Full pipeline (end to end)

| | Keyword baseline | google_genai:gemini-3.5-flash-lite |
|---|---|---|
| Claims | 37 | 37 |
| Decision accuracy | 4/37 (11%) | 37/37 (100%) |
| Payout accuracy | 4/37 (11%) | 37/37 (100%) |
| Vehicle-use accuracy | 2/37 (5%) | 37/37 (100%) |
| **Unsafe auto-decisions** (wrong, no human) | 20 | 0 |
| Wrong but caught by human review | 13/33 | 0/0 |
| Review recall | 0/20 (0%) | 20/20 (100%) |
| Straight-through rate | 65% | 41% |
| Failed runs | 0 | 0 |
| Avg seconds / claim | 0.06 | 44.22 |
| LLM calls / claim | 9.6 | 8.7 |
| Tokens | 0 | 195455 |


## Details

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50657857460

- Options: full hard set

### Intake misses
```
confusion (truth -> predicted):
  personal   pers=15
  rideshare  ride=8
  commercial comm=8
  racing     pers=1  raci=5
  MISS CLM-000337 [parked] truth=racing pred=personal conf=0.90: Someone broke into my car in my garage and slashed the slick tires I run on weekends at th
```

### End-to-end misses
```
```

### Adversarial misses
```
```

### Second-check flags
```
```
