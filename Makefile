# WaxPrep Makefile — Stage 07 Quality Gate
# `make check` runs the local code/test checks; hosted CI also requires live
# PostgreSQL 18/19, smoke, exploration, artifacts and independent acceptance.
# One command. Deterministic. No paid APIs. Usable by humans and AI agents.

.PHONY: check lint format type import-linter contracts semgrep detector lockfile-check supply-chain pip-audit sbom trust ci-audit docs-check inventory impact protection-check protection-apply test coverage vulture pyright help

# Default target
default: check

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Local checks — useful parity, not a substitute for the complete hosted gate
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

check: lint format type import-linter contracts semgrep detector lockfile-check supply-chain ci-audit docs-check inventory coverage

lint: ## Run ruff linting
	uv run ruff check src/ tests/ migrations/

format: ## Run ruff format check
	uv run ruff format --check src/ tests/ migrations/

type: ## Run mypy strict type checker
	uv run mypy src/ migrations/

import-linter: ## Run import-linter architecture contracts
	uv run import-linter lint

contracts: ## Verify schemas and compatibility (Stage 17)
	uv run python -m waxprep.contracts.cli check --schemas contracts/schemas
	uv run python -m waxprep.contracts.cli enforce --baseline contracts/baseline --decisions contracts/compatibility-decisions.toml --report artifacts/contract-compatibility.json

semgrep: ## Run semgrep security scan
	uv run semgrep --config .semgrep --error --exclude src/waxprep/detector src/

detector: ## Run the Stage 08 hardcoding detector
	uv run python -m waxprep.detector.cli --format summary

lockfile-check: ## Verify uv.lock matches pyproject.toml
	uv lock --check

supply-chain: ## Run dependency + supply-chain gate (Stage 09)
	# pip-audit runs inside this gate. Exceptions are scoped per advisory,
	# package and version in security/dependency-policy/vulnerability-exceptions.toml
	# and expire automatically; no blanket --ignore-vuln is passed.
	uv run python -m waxprep.supplychain.cli check --format summary

pip-audit: supply-chain ## Alias for the Stage 09 dependency gate

sbom: ## Generate the CycloneDX SBOM for runtime dependencies
	uv run python -m waxprep.supplychain.cli sbom

trust: ## Generate the Dependency Trust Intelligence report
	uv run python -m waxprep.supplychain.cli trust --output artifacts/dependency-trust.md

ci-audit: ## Audit workflow integrity (Stage 10: pinning, permissions, jobs, matrix, evidence)
	uv run python -m waxprep.ci.cli audit

docs-check: ## Verify local Markdown links and the documentation index
	uv run python scripts/check_documentation.py

inventory: ## Inventory tracked files and verification methods (Phase 2)
	uv run python -m waxprep.ci.cli inventory --output artifacts/repository-inventory.json

impact: ## Analyze changed-code impact; provide BASE and HEAD full commit SHAs
	@test -n "$(BASE)" -a -n "$(HEAD)" || (echo 'Usage: make impact BASE=<full-sha> HEAD=<full-sha>' >&2; exit 2)
	uv run python -m waxprep.ci.cli impact --base "$(BASE)" --head "$(HEAD)" --output artifacts/impact-report.json

protection-check: ## Verify live main-branch protection matches the committed policy
	uv run python -m waxprep.ci.cli protection --repository "$(REPOSITORY)"

protection-apply: ## Apply the committed branch protection (needs admin token)
	uv run python -m waxprep.ci.cli protection --repository "$(REPOSITORY)" --apply

test: ## Run all tests
	uv run pytest

coverage: ## Run tests with coverage (enforces fail_under=100)
	uv run pytest --cov=waxprep --cov-fail-under=100

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Advisory — run but do not fail the gate
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

vulture: ## Run vulture dead code detection (advisory)
	uv run vulture src/waxprep/

pyright: ## Run pyright type checker (advisory)
	uv run pyright src/

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Help
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-22s\033[0m %s\n", $$1, $$2}'