PYTHON ?= python3

.PHONY: check format lint test
check: lint test

format:
	$(PYTHON) -m ruff format services scripts tests evaluation deploy

lint:
	$(PYTHON) -m ruff check services scripts tests evaluation deploy
	$(PYTHON) -m ruff format --check services scripts tests evaluation deploy
	$(PYTHON) scripts/check-repository.py

test:
	$(PYTHON) tests/run.py
