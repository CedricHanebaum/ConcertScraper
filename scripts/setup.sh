#!/usr/bin/env bash
# setup.sh — Full deployment for ConcertScraper with Ollama enrichment.
#
# What this does:
#   1. Checks prerequisites (Python 3.10+, curl)
#   2. Creates a virtual environment and installs Python dependencies
#   3. Installs Ollama (if not present) via the official installer
#   4. Starts the Ollama service and waits for readiness
#   5. Pulls the required LLM model
#   6. Runs the three-stage test pipeline to verify the deployment:
#        Stage 1 — Unit tests (mocked HTTP, no Ollama needed): HARD REQUIREMENT
#        Stage 2 — Smoke test (Ollama health check):           HARD REQUIREMENT
#        Stage 3 — Quality evaluation (usefulness vs labels):  ADVISORY
#
# On any failure in stages 1-2, teardown.sh is called automatically so
# the environment is clean for a retry.
#
# Usage:
#   bash scripts/setup.sh
#   bash scripts/setup.sh --skip-eval   # skip quality eval (faster CI)
#   bash scripts/setup.sh --dev         # install requirements-dev.txt (adds pytest)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_DIR="$PROJECT_ROOT/.venv"
OLLAMA_MODEL="llama3.2:1b"
OLLAMA_PID_FILE="/tmp/concertscraper_ollama.pid"
OLLAMA_LOG="/tmp/concertscraper_ollama.log"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

log()  { echo -e "${GREEN}[setup]${NC} $*"; }
warn() { echo -e "${YELLOW}[setup] WARN:${NC} $*"; }
step() { echo -e "\n${CYAN}${BOLD}── $* ──${NC}"; }
fail() { echo -e "${RED}[setup] FAIL:${NC} $*" >&2; }

SKIP_EVAL=false
INSTALL_DEV=false
for arg in "$@"; do
    case "$arg" in
        --skip-eval) SKIP_EVAL=true ;;
        --dev)       INSTALL_DEV=true ;;
        *) warn "Unknown flag: $arg (ignored)" ;;
    esac
done

# ── Cleanup trap: auto-teardown on unexpected error ───────────────────────────
# Disabled before Stage 3 (quality eval) since that's advisory, not a blocker.
TRAP_ACTIVE=true
cleanup_on_error() {
    if $TRAP_ACTIVE; then
        fail "Setup failed at line ${BASH_LINENO[0]}. Running teardown for clean retry ..."
        bash "$SCRIPT_DIR/teardown.sh" || true
        echo ""
        fail "Environment cleaned. Fix the issue above then re-run: bash scripts/setup.sh"
    fi
}
trap cleanup_on_error ERR

# ── Step 1: Prerequisites ──────────────────────────────────────────────────────
step "Step 1: Checking prerequisites"

log "Python version:"
python3 --version
python3 -c "
import sys
if sys.version_info < (3, 10):
    print(f'ERROR: Python 3.10+ required, found {sys.version}', file=sys.stderr)
    sys.exit(1)
"
log "Python OK"

for cmd in curl zstd; do
    if ! command -v "$cmd" &>/dev/null; then
        fail "'$cmd' is required but not installed."
        case "$cmd" in
            zstd) fail "Install with: sudo apt install zstd  |  sudo pacman -S zstd  |  sudo dnf install zstd" ;;
            curl) fail "Install with: sudo apt install curl  |  sudo pacman -S curl   |  sudo dnf install curl" ;;
        esac
        exit 1
    fi
done
log "curl OK, zstd OK"

# Ensure python3-venv is functional; install via the native package manager if not.
install_system_package() {
    # Usage: install_system_package <apt-pkg> <pacman-pkg> <dnf-pkg> <zypper-pkg>
    local apt_pkg="$1" pacman_pkg="$2" dnf_pkg="$3" zypper_pkg="$4"
    if command -v apt-get &>/dev/null; then
        sudo apt-get install -y "$apt_pkg"
    elif command -v pacman &>/dev/null; then
        sudo pacman -S --noconfirm "$pacman_pkg"
    elif command -v dnf &>/dev/null; then
        sudo dnf install -y "$dnf_pkg"
    elif command -v yum &>/dev/null; then
        sudo yum install -y "$dnf_pkg"
    elif command -v zypper &>/dev/null; then
        sudo zypper install -y "$zypper_pkg"
    else
        fail "Cannot install $apt_pkg: no supported package manager found (apt/pacman/dnf/yum/zypper)."
        fail "Please install Python venv support manually, then re-run setup."
        exit 1
    fi
}

if ! python3 -c "import venv, ensurepip" &>/dev/null; then
    PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    warn "python3 venv module not available — installing via system package manager ..."
    # Debian/Ubuntu needs the versioned package; others bundle venv with python
    install_system_package "python${PY_VER}-venv" "python" "python3" "python3"
    log "venv package installed"
fi
log "python3 venv OK"

# ── Step 2: Virtual environment ───────────────────────────────────────────────
step "Step 2: Virtual environment"

if [ -d "$VENV_DIR" ]; then
    log "Virtual environment already exists at $VENV_DIR"
else
    log "Creating virtual environment at $VENV_DIR ..."
    python3 -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"
log "Activated: $(which python3)"

# ── Step 3: Python dependencies ───────────────────────────────────────────────
step "Step 3: Python dependencies"

log "Upgrading pip ..."
pip install --quiet --upgrade pip

if $INSTALL_DEV; then
    log "Installing requirements-dev.txt ..."
    pip install --quiet -r "$PROJECT_ROOT/requirements-dev.txt"
else
    log "Installing requirements.txt ..."
    pip install --quiet -r "$PROJECT_ROOT/requirements.txt"
fi

log "Installed:"
pip list | grep -E "Flask|requests|beautifulsoup4|pytest" || true

# ── Step 4: Ollama installation ───────────────────────────────────────────────
step "Step 4: Ollama"

if command -v ollama &>/dev/null; then
    log "Ollama already installed: $(ollama --version 2>/dev/null || echo 'version unknown')"
else
    log "Installing Ollama via official installer ..."
    curl -fsSL https://ollama.com/install.sh | sh
    log "Ollama installed: $(ollama --version 2>/dev/null || echo 'ok')"
fi

# ── Step 5: Start Ollama service ──────────────────────────────────────────────
step "Step 5: Starting Ollama service"

ollama_ready() {
    curl -sf http://localhost:11434/api/tags &>/dev/null
}

if ollama_ready; then
    log "Ollama already responding on :11434"
elif systemctl is-active --quiet ollama 2>/dev/null; then
    log "Ollama systemd service is active — waiting for port ..."
    for i in $(seq 1 20); do
        ollama_ready && { log "Ollama ready"; break; }
        [ "$i" -eq 20 ] && { fail "Ollama systemd service active but :11434 not responding after 20s"; exit 1; }
        sleep 1
    done
else
    log "Starting Ollama manually (ollama serve) ..."
    # Run outside the venv so it uses the system ollama binary path cleanly
    deactivate 2>/dev/null || true
    nohup ollama serve > "$OLLAMA_LOG" 2>&1 &
    OLLAMA_PID=$!
    echo "$OLLAMA_PID" > "$OLLAMA_PID_FILE"
    log "Ollama started (PID $OLLAMA_PID, log: $OLLAMA_LOG)"
    # shellcheck disable=SC1091
    source "$VENV_DIR/bin/activate"

    log "Waiting for Ollama to be ready ..."
    for i in $(seq 1 30); do
        ollama_ready && { log "Ollama ready after ${i}s"; break; }
        if [ "$i" -eq 30 ]; then
            fail "Ollama did not become ready in 30s. Check log: $OLLAMA_LOG"
            exit 1
        fi
        sleep 1
    done
fi

# ── Step 6: Pull model ────────────────────────────────────────────────────────
step "Step 6: Pulling model $OLLAMA_MODEL"

if ollama list 2>/dev/null | grep -q "^${OLLAMA_MODEL}"; then
    log "Model $OLLAMA_MODEL already present"
else
    log "Pulling $OLLAMA_MODEL (this may take several minutes) ..."
    ollama pull "$OLLAMA_MODEL"
    log "Model pull complete"
fi

# ── Step 7: Test pipeline ─────────────────────────────────────────────────────
step "Step 7: Test pipeline"

TESTS_DIR="$PROJECT_ROOT/tests"
PYTHON="$VENV_DIR/bin/python3"
export PYTHONPATH="$PROJECT_ROOT/src"

# Stage 1: Unit tests (structural, mocked HTTP) — HARD REQUIREMENT
echo ""
log "Stage 1/3 — Unit tests (structural, mocked HTTP) ..."
if "$PYTHON" "$TESTS_DIR/test_ollama.py" -v 2>&1; then
    log "Stage 1: PASS"
else
    fail "Stage 1 FAILED: structural unit tests did not pass"
    exit 1
fi

# Stage 2: Smoke test (Ollama health) — HARD REQUIREMENT
echo ""
log "Stage 2/3 — Smoke test (Ollama health check) ..."
if "$PYTHON" "$TESTS_DIR/smoke_test_ollama.py" 2>&1; then
    log "Stage 2: PASS"
else
    fail "Stage 2 FAILED: Ollama smoke test did not pass"
    exit 1
fi

# Disable error trap before quality eval — advisory failure should not auto-teardown
TRAP_ACTIVE=false
trap - ERR

# Stage 3: Quality evaluation — ADVISORY
EVAL_EXIT=0
if $SKIP_EVAL; then
    warn "Stage 3/3 — Quality evaluation skipped (--skip-eval)"
else
    echo ""
    log "Stage 3/3 — Quality evaluation (LLM usefulness vs ground truth) ..."
    if "$PYTHON" "$TESTS_DIR/eval_ollama.py" 2>&1; then
        log "Stage 3: PASS"
    else
        EVAL_EXIT=$?
        warn "Stage 3: ADVISORY FAIL — answers did not meet quality thresholds."
        warn "Expected on first run with a small model. Tune prompts in"
        warn "src/enrichment/ollama.py, then re-run: python tests/eval_ollama.py"
    fi
fi

# ── Summary ───────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}══════════════════════════════════════════${NC}"
echo -e "${BOLD}${GREEN}  Deployment complete${NC}"
echo -e "${BOLD}${GREEN}══════════════════════════════════════════${NC}"
echo ""
echo "  Venv            : $VENV_DIR"
echo "  Activate        : source .venv/bin/activate"
echo "  Run app         : cd src && python main.py"
echo "  Re-run smoke    : python tests/smoke_test_ollama.py"
echo "  Re-run eval     : python tests/eval_ollama.py"
echo "  Teardown/retry  : bash scripts/teardown.sh"
echo ""

if [ "$EVAL_EXIT" -ne 0 ]; then
    echo -e "${YELLOW}Note: quality eval advisory fail (see Stage 3). Hard requirements met.${NC}"
    exit 2
fi

exit 0
