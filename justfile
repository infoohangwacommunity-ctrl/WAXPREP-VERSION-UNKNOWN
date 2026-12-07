# Justfile — WaxPrep development tasks
# Usage: just <recipe> [args...]
# See https://just.systems/man/en/

# Default recipe
default: check

# ── Static Analysis ──────────────────────────────────────────────────────────

# Local checks; hosted CI additionally requires live PostgreSQL, smoke, exploration and evidence jobs.
check: lint format type import-linter contracts semgrep detector lockfile-check supply-chain ci-audit docs-check inventory coverage

# Run ruff linting (expanded rules)
lint:
	uv run ruff check src/ tests/ migrations/

# Run ruff format check
format:
	uv run ruff format --check src/ tests/ migrations/

# Run mypy strict type checker
type:
	uv run mypy src/ migrations/

# Run import linter (architecture contracts)
import-linter:
	uv run import-linter lint

# Verify published contract schemas (Stage 17)
contracts:
	uv run python -m waxprep.contracts.cli check --schemas contracts/schemas
	uv run python -m waxprep.contracts.cli enforce --baseline contracts/baseline --decisions contracts/compatibility-decisions.toml --report artifacts/contract-compatibility.json

# Run semgrep security scan
semgrep:
	uv run semgrep --config .semgrep --error --exclude src/waxprep/detector src/

detector:
	uv run python -m waxprep.detector.cli --format summary

# Verify lockfile integrity (uv.lock matches pyproject.toml)
lockfile-check:
	uv lock --check

# Run the Stage 09 dependency + supply-chain gate
supply-chain:
	# pip-audit runs inside this gate. Exceptions are scoped per advisory,
	# package and version in security/dependency-policy/vulnerability-exceptions.toml
	# and expire automatically; no blanket --ignore-vuln is passed.
	uv run python -m waxprep.supplychain.cli check --format summary

# Alias for the Stage 09 dependency gate
pip-audit: supply-chain

# Generate the CycloneDX SBOM for runtime dependencies
sbom:
	uv run python -m waxprep.supplychain.cli sbom

# Generate the Dependency Trust Intelligence report
trust:
	uv run python -m waxprep.supplychain.cli trust --output artifacts/dependency-trust.md

# Audit workflow integrity (Stage 10: pinning, permissions, jobs, matrix, evidence)
ci-audit:
	uv run python -m waxprep.ci.cli audit

# Verify local Markdown links and the complete documentation index
docs-check:
	uv run python scripts/check_documentation.py

# Inventory tracked files and verification methods (Phase 2)
inventory:
	uv run python -m waxprep.ci.cli inventory --output artifacts/repository-inventory.json

# Verify live main-branch protection matches the committed policy
protection-check repository:
	uv run python -m waxprep.ci.cli protection --repository "{{repository}}"

# Apply the committed branch protection (needs a token with admin on the repo)
protection-apply repository:
	uv run python -m waxprep.ci.cli protection --repository "{{repository}}" --apply

# Run all tests
test:
	uv run pytest

# Run tests with coverage (enforces fail_under=100)
coverage:
	uv run pytest --cov=waxprep --cov-fail-under=100

# Run vulture (advisory — does not affect exit code)
vulture:
	uv run vulture src/waxprep/

# Run pyright (advisory — does not affect exit code)
pyright:
	uv run pyright src/

# ── Testing ─────────────────────────────────────────────────────────────────

# Run unit tests only
unit:
	uv run pytest tests/unit/ -v

# Run integration tests only
integration:
	uv run pytest tests/integration/ -v

# ── Setup ───────────────────────────────────────────────────────────────────

# Install dependencies
install:
	uv sync --extra dev

# ── Help ────────────────────────────────────────────────────────────────────

# Show available recipes
help:
	@just --list
