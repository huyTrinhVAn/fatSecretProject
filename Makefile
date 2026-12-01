ifeq ($(OS),Windows_NT)
PY := .venv/Scripts/python
else
PY := .venv/bin/python
endif

.PHONY: venv install test test-live ask trace eval gate lint

venv:
	python -m venv .venv

install:
	$(PY) -m pip install -e ".[dev]"

test:
	$(PY) -m pytest -q

test-live:
	$(PY) -m pytest -q -m live

# make ask Q="How much protein is in 200g Greek yogurt and a banana?"
ask:
	$(PY) -m nutriguard ask "$(Q)"

# make trace            (last run)   make trace N=5
trace:
	$(PY) -m nutriguard trace --last $(or $(N),1)

# make eval   |   make eval ARGS="--model claude-sonnet-5-5 --ids g001,g002"
eval:
	$(PY) -m evals.run_eval $(ARGS)

# offline CI gate (same as GitHub Actions): guard regression, latency, result thresholds
gate:
	$(PY) -m evals.gate

lint:
	$(PY) -m ruff check nutriguard tests evals service
