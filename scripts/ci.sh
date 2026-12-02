#!/usr/bin/env bash
# Deterministic local CI: lint, offline core tests, pinned-upstream adapter tests, CPU acceptance demo.
# Requires: uv, git. Network is needed only if the upstream checkouts are missing (ro upstream sync).
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --locked
uv run ruff check src tests scripts
uv run ro upstream sync            # no-op when checkouts are already at the locked commits
uv run ro upstream status
echo "== level 1: offline core tests (no upstream scripts, no upstream fixtures)"
uv run pytest -q -m "not upstream and not adapter and not acceptance"
echo "== level 2: adapter tests against pinned upstream scripts and constructed schema fixtures"
uv run pytest -q -m "upstream or adapter"
echo "== acceptance: synthetic CPU demonstration"
uv run pytest -q -m "acceptance"
