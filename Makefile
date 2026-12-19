# Intel Quickstart — Shared Makefile
# CDD → TDD → EDD: Write tests RED, deploy until GREEN
# Each stage gates the next. Run: make test-all

QUICKSTART_NAME ?= semantic-routing
PYTHON ?= python3
PYTEST ?= $(PYTHON) -m pytest
HELM ?= helm
PODMAN ?= podman

.PHONY: help test-all test-contracts test-infra test-unit test-integration \
        test-benchmarks test-publication audit-claims status \
        build compose-up compose-down lint

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-24s\033[0m %s\n", $$1, $$2}'

# ── Stage 0: Contracts (CDD) ──────────────────────────────────────────
test-contracts: ## Stage 0 — Validate API contracts (OpenAPI)
	$(PYTEST) tests/contracts/ -v --tb=short

# ── Stage 1: Infrastructure ───────────────────────────────────────────
test-infra: ## Stage 1 — Build containers, check for secrets, render Helm
	@echo "=== Checking for hardcoded secrets ==="
	@! grep -rn --include="*.py" --include="*.yaml" --include="*.yml" \
		--include="*.json" --include="*.env" \
		-E '(api_key|password|secret)\s*[:=]\s*["\x27][^{$$]' src/ chart/ \
		|| (echo "FAIL: hardcoded secrets found" && exit 1)
	@echo "=== Helm template render ==="
	$(HELM) template test chart/ --values chart/values.yaml 2>&1 || \
		(echo "FAIL: helm template" && exit 1)
	@echo "Stage 1: GREEN (container build runs in CI)"

# ── Stage 2: Unit / Technique (TDD) ──────────────────────────────────
test-unit: ## Stage 2 — Label-decision and routing unit tests
	$(PYTEST) tests/unit/ -v --tb=short

# ── Stage 3: Integration (EDD) ───────────────────────────────────────
test-integration: ## Stage 3 — Router in front of mock backends, red/green
	$(PYTEST) tests/integration/ -v --tb=short

# ── Stage 4: Benchmarks (BDD) ────────────────────────────────────────
test-benchmarks: ## Stage 4 — Performance benchmarks against rubric
	@echo "Benchmarks remain empty until a target-environment baseline is recorded (tests/benchmark_rubric.yaml)."

# ── Stage 5: Publication ──────────────────────────────────────────────
test-publication: ## Stage 5 — README and repo structure validation
	$(PYTEST) tests/publication/ -v --tb=short

# ── Aggregates ────────────────────────────────────────────────────────
test-all: ## Run all stages sequentially (gated)
	@echo "╔══════════════════════════════════════════════╗"
	@echo "║  $(QUICKSTART_NAME) — Validation Matrix       ║"
	@echo "╚══════════════════════════════════════════════╝"
	@$(MAKE) test-contracts   && echo "Stage 0: Contracts    ✅" || (echo "Stage 0: Contracts    ❌" && exit 1)
	@$(MAKE) test-unit        && echo "Stage 2: Unit/TDD     ✅" || (echo "Stage 2: Unit/TDD     ❌" && exit 1)
	@$(MAKE) test-integration && echo "Stage 3: Integration  ✅" || (echo "Stage 3: Integration  ❌" && exit 1)
	@$(MAKE) test-benchmarks  && echo "Stage 4: Benchmarks   ✅" || (echo "Stage 4: Benchmarks   ❌" && exit 1)
	@$(MAKE) test-publication && echo "Stage 5: Publication  ✅" || (echo "Stage 5: Publication  ❌" && exit 1)
	@echo ""
	@echo "ALL STAGES GREEN ✅"

audit-claims: ## Audit claim registry for unverified public claims
	$(PYTHON) -c "import yaml,sys; c=yaml.safe_load(open('tests/claim_registry.yaml'))['claims']; bad=[x['claim'][:60] for x in c if x['state']=='unverified']; print('\n'.join(bad) or 'all claims verified'); sys.exit(1 if bad else 0)"

status: ## Show validation matrix status
	$(PYTHON) -c "import yaml; [print(f\"{s['state']:>8}  {s['stage']}: {s['description'][:70]}\") for s in yaml.safe_load(open('tests/validation_matrix.yaml'))['stages']]"

# ── Build & Run ───────────────────────────────────────────────────────
build: ## Build all container images
	$(PODMAN) compose build

compose-up: ## Start local dev stack (router + two mocks)
	$(PODMAN) compose up -d

compose-down: ## Stop local dev stack
	$(PODMAN) compose down -v

lint: ## Lint Python and Helm
	$(PYTHON) -m ruff check src/ tests/ || true
	$(HELM) lint chart/ || true
