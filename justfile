# Recipes are silent on success and announce only on failure. `set quiet`
# stops just from echoing each recipe line; a failing recipe still prints
# just's `error: Recipe ... failed` line plus the underlying tool's stderr.
set quiet

# Run a command via the shell, printing its combined output only when it
# fails. Agent-facing gates route through this so a green run costs zero
# output tokens while a red one replays the full log with its exit code.
[private]
quietly command:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ "${V:-0}" != "0" ]; then
        exec bash -c '{{command}}'
    fi
    out="$(mktemp)"
    set +e
    bash -c '{{command}}' >"$out" 2>&1
    status=$?
    set -e
    if [ "$status" -ne 0 ]; then
        cat "$out"
        rm -f "$out"
        exit "$status"
    fi
    rm -f "$out"

# Default recipe: list what is available.
default:
    just --list

# The full gate: format check, lint, tests. Run once per module at its
# checkpoint, and once before a change outside any module counts as done.
check:
    just quietly "uv run ruff format --check src tests"
    just quietly "uv run ruff check src tests"
    just quietly "uv run pytest -q"

# The tests of what a task touched, and nothing wider. A path under src/
# selects its module through --filter (src/memory_of_you/settings.py runs the
# settings tests only; several are OR-ed). A path under tests/, file or
# directory, runs as given. A plain word goes to pytest as a substring filter.
# No argument runs the whole suite.
test *args='':
    #!/usr/bin/env bash
    set -euo pipefail
    filter=""
    for a in {{args}}; do
        case "$a" in
            src/*.py)
                # src/memory_of_you/a/b.py becomes --filter memory_of_you.a.b
                # (several are OR-ed).
                mod=$(printf '%s' "$a" | sed -e 's#^src/##' -e 's#\.py$##' -e 's#/#.#g')
                filter="$filter --filter $mod" ;;
            */*)
                # tests/test_x.py and tests/memory_of_you/x run as given.
                filter="$filter $a" ;;
            *) filter="$filter -k $a" ;;
        esac
    done
    exec uv run pytest -q $filter

# Lint only (ruff check), no tests.
lint *args='':
    just quietly "uv run ruff check src tests {{args}}"

# Format what changed: `just fmt <path>` on each file the task touched.
# With no path, ruff formats all source (the module's closing run).
fmt *args='':
    just quietly "uv run ruff format {{args}} src tests"

# Sync dependencies into .venv (uv).
sync:
    just quietly "uv sync"

# Web UI in web/. Install always disables dependency scripts.
web-install:
    just quietly "cd web && npm ci --ignore-scripts"

web-dev:
    cd web && npm run dev

web-test *args='':
    just quietly "cd web && npm run test -- {{args}}"

web-lint:
    just quietly "cd web && npm run lint"

web-build:
    just quietly "cd web && npm run build"

# The web module's gate: install, lint, test, build.
web-check: web-install web-lint web-test web-build

# Import a Telegram Desktop export (a folder holding result.json).
ingest *args:
    uv run moy-ingest {{args}}

# Serve the app, on loopback by default (requires Ollama running for full
# behavior). `just serve 0.0.0.0` lets the owner's own devices reach it, over
# the network and unencrypted; any other host is refused, as `just open` and
# `just link` need the server on loopback.
serve host='127.0.0.1' port='8000':
    case "{{host}}" in 127.0.0.1|localhost|::1|0.0.0.0) ;; *) echo "just serve: '{{host}}' is not one of 127.0.0.1, localhost, ::1 and 0.0.0.0 (just open and just link need the server on loopback)." >&2; exit 1 ;; esac
    MOY_SERVE_HOST={{host}} uv run uvicorn memory_of_you.api.app:app --host {{host}} --port {{port}}

# Open the app in the default browser (requires the server running).
open host='127.0.0.1' port='8000':
    uv run moy-open --host {{host}} --port {{port}}

# Print a one-time address for another device, to open there within a minute
# (requires the server started as `just serve 0.0.0.0` and its data directory
# the same). `address` is this machine's on the network, IPv4 or IPv6. Opens
# no browser.
link address port='8000':
    uv run moy-open --link {{address}} --port {{port}}

# Back up the whole data directory into a new directory.
backup *args:
    uv run moy-backup {{args}}

# Restore a backup into a new directory (a second argument names it; none means the data directory).
restore *args:
    uv run moy-restore {{args}}

# The MCP server on stdio (requires the server running). An MCP client starts it.
mcp:
    uv run moy-mcp
