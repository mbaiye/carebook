.PHONY: setup test run
setup: ## Create virtualenvs for the api and the worker, and install their dependencies
	cd services/api && python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
	cd services/worker && python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
test: ## Run every unit test
	cd services/api && .venv/bin/python -m pytest -q
	cd services/worker && .venv/bin/python -m pytest -q tests
run: ## Run the api on its own, with no dependencies
	cd services/api && .venv/bin/uvicorn app.main:app --reload
