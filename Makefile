SERVICES := api worker web gateway
TAG ?= dev
.PHONY: setup test run up down smoke images scan
setup: ## Create a virtualenv for the API and install dependencies
	cd services/api && python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
test: ## Run the API tests
	cd services/api && .venv/bin/python -m pytest -q
run: ## Run the API on its own, with no dependencies
	cd services/api && .venv/bin/uvicorn app.main:app --reload
up: ## Build and start the whole app
	docker compose up -d --build --wait
down: ## Stop everything and keep the data
	docker compose --profile monitoring down
smoke: ## Test the whole app through the gateway
	scripts/smoke.sh
images: ## Build every image
	docker compose build
scan: images ## Scan every image for fixable high and critical vulnerabilities
	@for s in $(SERVICES); do echo "== $$s"; docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.76.1 image -q --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 carebook/carebook-$$s:$(TAG) || exit 1; done
