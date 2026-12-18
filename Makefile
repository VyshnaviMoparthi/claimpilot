.PHONY: install up data seed ingest train eval eval-graph run test reset

install:
	pip install -e ".[data,dev,google,openai]"

up:
	docker compose up -d

data:
	python scripts/generate_policies.py
	python scripts/generate_claims.py

seed:
	python scripts/seed_db.py

ingest:
	python scripts/ingest_policies.py

train:
	python scripts/train_fraud_model.py

eval:
	python scripts/eval_tools.py

eval-graph:
	python scripts/eval_graph.py

run:
	python scripts/run_claim.py $(CLAIM)

reset:
	python scripts/seed_db.py --reset

test:
	pytest -q
