#!/usr/bin/env bash

# Specular setup script (agent skills + MCP tools + TLA+ jars)

set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  specular setup

Install Specular's TLA+ tools, Python environments, agent skills, and MCP integrations.

This interactive command may download dependencies, build local tools, and
update agent configuration.

Options:
  -h, --help  Show this help and exit
EOF
}

if (( $# == 0 )); then
  :
elif (( $# == 1 )) && [[ "$1" == "-h" || "$1" == "--help" ]]; then
  usage
  exit 0
else
  unexpected="$1"
  if [[ "$unexpected" == "-h" || "$unexpected" == "--help" ]]; then
    unexpected="$2"
  fi
  printf "specular setup: unexpected argument '%s'\n\n" "$unexpected" >&2
  usage >&2
  exit 2
fi

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'
SKILL_SETUP_INCOMPLETE=false

print_status() {
  echo -e "${BLUE}[INFO]${NC} $1"
}

print_success() {
  echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
  echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
  echo -e "${RED}[ERROR]${NC} $1"
}

command_exists() {
  command -v "$1" >/dev/null 2>&1
}

# Prompt user with a yes/no question. Returns 0 for yes, 1 for no.
ask_yn() {
  local prompt="$1"
  local answer
  while true; do
    read -rp "$(echo -e "${BLUE}[?]${NC} ${prompt} (y/n): ")" answer
    case "$answer" in
      [Yy]|[Yy][Ee][Ss]) return 0 ;;
      [Nn]|[Nn][Oo]) return 1 ;;
      *) echo "  Please answer y or n." ;;
    esac
  done
}

# Prompt user to choose global or local install. Prints "global" or "local".
ask_scope() {
  local agent_name="$1"
  local answer
  while true; do
    read -rp "$(echo -e "${BLUE}[?]${NC} Install ${agent_name} skills globally (all projects) or locally (this Specular checkout only)? (global/local): ")" answer
    case "$answer" in
      [Gg]|[Gg][Ll][Oo][Bb][Aa][Ll]) echo "global"; return 0 ;;
      [Ll]|[Ll][Oo][Cc][Aa][Ll]) echo "local"; return 0 ;;
      *) echo "  Please answer global or local." ;;
    esac
  done
}

ask_codex_install() {
  local answer
  echo "  y: install skills and register MCP servers separately." >&2
  echo "  plugin: bundle skills and MCP tools as specular-codex@specular for cleaner namespacing and easier removal." >&2
  echo "          Codex installs plugins for the current profile, making them available across projects." >&2
  echo "          Rerun specular setup and choose plugin again to update it." >&2
  while true; do
    read -rp "$(echo -e "${BLUE}[?]${NC} Install Specular for Codex? (y/n/plugin): ")" answer
    case "$answer" in
      [Yy]|[Yy][Ee][Ss]) echo "separate"; return 0 ;;
      [Nn]|[Nn][Oo]) echo "skip"; return 0 ;;
      [Pp]|[Pp][Ll][Uu][Gg][Ii][Nn]) echo "plugin"; return 0 ;;
      *) echo "  Please answer y, n, or plugin." >&2 ;;
    esac
  done
}

setup_skills() {
  local target_dir="$1"
  local skills_source="$2"
  shift 2
  local -a install_args=(
    --source "$skills_source"
    --target "$target_dir"
  )

  install_args+=("$@")

  print_status "Installing Specular skills into $target_dir..."
  # Isolated mode keeps the caller's CWD and PYTHONPATH from shadowing trusted setup code.
  if python3 -I "$PROJECT_ROOT/src/specular/skill_install.py" "${install_args[@]}"; then
    print_success "Skills configured in $target_dir"
  else
    SKILL_SETUP_INCOMPLETE=true
    print_warning "Specular skill installation is incomplete in $target_dir"
  fi
}

warn_local_skills_scope() {
  print_warning "Local skills are discoverable only when the agent starts in $PROJECT_ROOT or one of its subdirectories."
}

setup_claude_mcp() {
  local project_root="$1"
  local mcp_name="$2"
  local python_path="$3"
  local server_path="$4"
  local scope="$5"

  print_status "Configuring $mcp_name MCP for Claude Code (scope: $scope)..."
  set +e
  CLAUDE_CONFIG_DIR="$CLAUDE_USER_CONFIG_DIR" claude mcp add --transport stdio --scope "$scope" \
    "$mcp_name" \
    --env "SPECULAR_ROOT=$project_root" \
    -- \
    "$python_path" \
    "$server_path"
  local rc=$?
  set -e

  if [[ $rc -eq 0 ]]; then
    print_success "Claude MCP configured: $mcp_name (scope: $scope)"
  else
    print_warning "Claude MCP auto-config failed. Run manually:"
    echo "  CLAUDE_CONFIG_DIR=$CLAUDE_USER_CONFIG_DIR claude mcp add --transport stdio --scope $scope --env SPECULAR_ROOT=$project_root $mcp_name -- $python_path $server_path"
  fi
}

setup_codex_mcp() {
  local project_root="$1"
  local mcp_name="$2"
  local python_path="$3"
  local server_path="$4"

  print_status "Configuring $mcp_name MCP for Codex..."
  set +e
  codex mcp add "$mcp_name" \
    --env "SPECULAR_ROOT=$project_root" -- \
    "$python_path" \
    "$server_path"
  local rc=$?
  set -e

  if [[ $rc -eq 0 ]]; then
    print_success "Codex MCP configured: $mcp_name"
  else
    print_warning "Codex MCP auto-config failed. Run manually:"
    echo "  codex mcp add $mcp_name --env SPECULAR_ROOT=$project_root -- $python_path $server_path"
  fi
}

setup_agy_mcp() {
  local project_root="$1"
  local mcp_name="$2"
  local python_path="$3"
  local server_path="$4"

  print_status "Configuring $mcp_name MCP for Antigravity CLI (agy)..."
  set +e
  agy mcp add \
    --env "SPECULAR_ROOT=$project_root" \
    "$mcp_name" \
    "$python_path" \
    "$server_path"
  local rc=$?
  set -e

  if [[ $rc -eq 0 ]]; then
    print_success "agy MCP configured: $mcp_name"
  else
    print_warning "agy MCP auto-config failed. Run manually:"
    echo "  agy mcp add --env SPECULAR_ROOT=$project_root $mcp_name $python_path $server_path"
  fi
}

setup_codex_plugin() {
  local project_root="$1"
  local plugin_root="$2"

  print_status "Generating Specular Codex plugin..."
  python3 -I "$SCRIPT_DIR/setup_codex_plugin.py" \
    --project-root "$project_root" \
    --plugin-root "$plugin_root"
  print_success "Codex plugin configured: specular-codex@specular"
  print_status "Rerun specular setup and choose 'plugin' again to update the Codex plugin."
}

setup_python_tool_env() {
  local tool_name="$1"
  local tool_dir="$2"
  local venv_dir="$3"
  local python_path="$4"
  local requirements_file="${5:-}"

  if [[ ! -d "$tool_dir" ]]; then
    print_error "$tool_name directory not found: $tool_dir"
    exit 1
  fi

  print_status "Setting up $tool_name Python environment..."
  python3 -I -m venv "$venv_dir"
  "$python_path" -I -m pip install --upgrade pip

  if [[ -n "$requirements_file" && -f "$requirements_file" ]]; then
    "$python_path" -I -m pip install -r "$requirements_file"
  else
    "$python_path" -I -m pip install "mcp<2"
  fi

  print_success "$tool_name dependencies installed"
}

TLX_GIT_URL="https://github.com/tlaplus-x/tlx"
TLX_GIT_REV="5adc0d9a630c568cd4ad2f0b3e44ff109f6c23a8"
NATIVE_RELEASE_TAG="native-${TLX_GIT_REV:0:7}"
NATIVE_RELEASE_BASE="${SPECULAR_NATIVE_RELEASE_BASE:-https://github.com/specular-org/Specular/releases/download/$NATIVE_RELEASE_TAG}"

detect_native_platform() {
  local os_name arch_name
  case "$(uname -s)" in
    Linux) os_name="linux" ;;
    Darwin) os_name="mac" ;;
    *) return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64) arch_name="x64" ;;
    aarch64|arm64) arch_name="aarch64" ;;
    *) return 1 ;;
  esac
  printf '%s-%s\n' "$os_name" "$arch_name"
}

download_file() {
  local url="$1"
  local dest="$2"
  if command_exists curl; then
    curl -fsSL -o "$dest" "$url"
  elif command_exists wget; then
    wget -qO "$dest" "$url"
  else
    return 1
  fi
}

try_download_prebuilt_native() {
  local native_root="$1"
  local platform archive_name archive_url sums_url tmp_dir expected actual

  platform="$(detect_native_platform)" || return 1
  archive_name="specular-native-${platform}.tar.gz"
  archive_url="${SPECULAR_NATIVE_BUNDLE_URL:-${NATIVE_RELEASE_BASE}/${archive_name}}"
  sums_url="${NATIVE_RELEASE_BASE}/SHA256SUMS.txt"

  tmp_dir="$(mktemp -d)"
  if ! download_file "$archive_url" "$tmp_dir/$archive_name" 2>/dev/null; then
    rm -rf "$tmp_dir"
    return 1
  fi

  expected="${SPECULAR_NATIVE_BUNDLE_SHA256:-}"
  if [[ -z "$expected" && -z "${SPECULAR_NATIVE_BUNDLE_URL:-}" ]]; then
    if download_file "$sums_url" "$tmp_dir/SHA256SUMS.txt" 2>/dev/null; then
      expected="$(awk -v name="$archive_name" '{f=$2; sub(/^\*/, "", f); if (f == name) print $1}' "$tmp_dir/SHA256SUMS.txt" | head -n1)"
    fi
  fi
  if [[ -n "$expected" ]]; then
    if command_exists sha256sum; then
      actual="$(sha256sum "$tmp_dir/$archive_name" | awk '{print $1}')"
    elif command_exists shasum; then
      actual="$(shasum -a 256 "$tmp_dir/$archive_name" | awk '{print $1}')"
    else
      actual=""
    fi
    if [[ -n "$actual" && "$actual" != "$expected" ]]; then
      print_error "Checksum mismatch for $archive_name (expected $expected, got $actual)"
      rm -rf "$tmp_dir"
      return 1
    fi
  fi

  mkdir -p "$native_root"
  if ! tar -xzf "$tmp_dir/$archive_name" -C "$native_root" 2>/dev/null; then
    rm -rf "$tmp_dir"
    return 1
  fi
  rm -rf "$tmp_dir"
  [[ -x "$native_root/bin/tlx" ]]
}

verify_native_backend() {
  local project_root="$1"
  local native_root="$project_root/_build/native"
  local tlx_bin=""
  local sema_bin=""

  if [[ -n "${SPECULAR_NATIVE_BIN:-}" && -x "$SPECULAR_NATIVE_BIN/tlx" ]]; then
    tlx_bin="$SPECULAR_NATIVE_BIN/tlx"
    [[ -x "$SPECULAR_NATIVE_BIN/specular-sema" ]] && sema_bin="$SPECULAR_NATIVE_BIN/specular-sema"
  elif [[ -x "$native_root/bin/tlx" ]]; then
    tlx_bin="$native_root/bin/tlx"
    [[ -x "$native_root/bin/specular-sema" ]] && sema_bin="$native_root/bin/specular-sema"
  elif command_exists tlx; then
    tlx_bin="$(command -v tlx)"
    command_exists specular-sema && sema_bin="$(command -v specular-sema)"
  fi

  if [[ -z "$tlx_bin" ]]; then
    print_status "Trying prebuilt native bundle ($NATIVE_RELEASE_TAG)..."
    if try_download_prebuilt_native "$native_root"; then
      tlx_bin="$native_root/bin/tlx"
      [[ -x "$native_root/bin/specular-sema" ]] && sema_bin="$native_root/bin/specular-sema"
      print_success "Installed prebuilt native binaries into $native_root/bin"
    elif command_exists cargo; then
      print_status "Prebuilt bundle unavailable; installing native tlx ($TLX_GIT_REV) via cargo..."
      cargo install --locked --git "$TLX_GIT_URL" --rev "$TLX_GIT_REV" --root "$native_root" tlx-cli
      tlx_bin="$native_root/bin/tlx"
    else
      print_error "Native tlx not found, prebuilt download failed, and 'cargo' is not installed."
      print_error "Install Rust (https://rustup.rs) and re-run setup, or set SPECULAR_NATIVE_BIN."
      exit 1
    fi
  fi

  if [[ -z "$sema_bin" && -f "$project_root/tools/native-check/Cargo.toml" ]]; then
    if command_exists cargo; then
      print_status "Building native specular-sema into $native_root..."
      cargo install --locked --path "$project_root/tools/native-check" --root "$native_root"
      sema_bin="$native_root/bin/specular-sema"
    else
      print_warning "Native specular-sema not found and 'cargo' is not installed; syntax/semantic checks need specular-sema."
    fi
  fi

  if [[ -x "$tlx_bin" ]] && "$tlx_bin" --help >/dev/null 2>&1; then
    print_success "Native tlx backend verified: $tlx_bin"
  else
    print_warning "Native tlx found at $tlx_bin but --help failed"
  fi

  if [[ -n "$sema_bin" && -x "$sema_bin" ]]; then
    print_success "Native specular-sema verified: $sema_bin"
  fi
}

# ─── Main ────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$SCRIPT_DIR/copilot_mcp.sh"
# Run the remaining setup from the trusted checkout rather than the caller's directory.
cd "$PROJECT_ROOT"
TRACE_DEBUGGER_DIR="$PROJECT_ROOT/tools/trace_debugger"
TRACE_DEBUGGER_VENV="$TRACE_DEBUGGER_DIR/.venv"
TRACE_DEBUGGER_PYTHON="$TRACE_DEBUGGER_VENV/bin/python"
TRACE_DEBUGGER_SERVER="$TRACE_DEBUGGER_DIR/mcp_server.py"
SPEC_ANALYZER_DIR="$PROJECT_ROOT/tools/spec_analyzer"
SPEC_ANALYZER_VENV="$SPEC_ANALYZER_DIR/.venv"
SPEC_ANALYZER_PYTHON="$SPEC_ANALYZER_VENV/bin/python"
SPEC_ANALYZER_SERVER="$SPEC_ANALYZER_DIR/mcp_server.py"
INV_CHECKING_TOOL_DIR="$PROJECT_ROOT/tools/inv_checking_tool"
INV_CHECKING_TOOL_VENV="$INV_CHECKING_TOOL_DIR/.venv"
INV_CHECKING_TOOL_PYTHON="$INV_CHECKING_TOOL_VENV/bin/python"
INV_CHECKING_TOOL_SERVER="$INV_CHECKING_TOOL_DIR/mcp_server.py"
SKILLS_SOURCE="$PROJECT_ROOT/skills"
CODEX_PLUGIN_ROOT="$PROJECT_ROOT/.specular-codex"
# Match the launcher's --claude-alias contract exactly: NAME uses ~/.NAME.
CLAUDE_USER_CONFIG_DIR="$HOME/.${CLAUDE_ALIAS:-claude}"
COPILOT_USER_CONFIG_DIR="${COPILOT_HOME:-$HOME/.copilot}"

print_status "Project root: $PROJECT_ROOT"

# ─── Prerequisites ───────────────────────────────────────────────────────────

if ! command_exists python3; then
  print_error "Python 3 is required but not found"
  exit 1
fi
print_success "Python found: $(python3 --version 2>&1)"

if ! command_exists pip3; then
  print_error "pip3 is required but not found"
  exit 1
fi
print_success "pip3 found"

# ─── Native TLA+ backend (no JVM required) ───────────────────────────────────

verify_native_backend "$PROJECT_ROOT"

# ─── Python tool environments ────────────────────────────────────────────────

setup_python_tool_env \
  "trace debugger" \
  "$TRACE_DEBUGGER_DIR" \
  "$TRACE_DEBUGGER_VENV" \
  "$TRACE_DEBUGGER_PYTHON" \
  "$TRACE_DEBUGGER_DIR/requirements.txt"

setup_python_tool_env \
  "spec analyzer" \
  "$SPEC_ANALYZER_DIR" \
  "$SPEC_ANALYZER_VENV" \
  "$SPEC_ANALYZER_PYTHON" \
  "$SPEC_ANALYZER_DIR/requirements.txt"

setup_python_tool_env \
  "invariant checking tool" \
  "$INV_CHECKING_TOOL_DIR" \
  "$INV_CHECKING_TOOL_VENV" \
  "$INV_CHECKING_TOOL_PYTHON"

# Registered per CI invocation, not in the user's global Agent configuration.
setup_python_tool_env \
  "CI context control" \
  "$PROJECT_ROOT/tools/context_control" \
  "$PROJECT_ROOT/tools/context_control/.venv" \
  "$PROJECT_ROOT/tools/context_control/.venv/bin/python" \
  "$PROJECT_ROOT/tools/context_control/requirements.txt"

# ─── Skills directory check ──────────────────────────────────────────────────

# Registered per invocation for both ordinary and incremental runs.
setup_python_tool_env \
  "TLC task tools" \
  "$PROJECT_ROOT/tools/tlc_tools" \
  "$PROJECT_ROOT/tools/tlc_tools/.venv" \
  "$PROJECT_ROOT/tools/tlc_tools/.venv/bin/python" \
  "$PROJECT_ROOT/tools/tlc_tools/requirements.txt"

if [[ ! -d "$SKILLS_SOURCE" ]]; then
  print_error "Skills directory not found: $SKILLS_SOURCE"
  exit 1
fi

# ─── Agent setup (interactive) ───────────────────────────────────────────────

echo ""
print_status "Agent configuration"
echo ""

# MCP server list (name, python path, server path)
MCP_SERVERS=(
  "tracedebugger|$TRACE_DEBUGGER_PYTHON|$TRACE_DEBUGGER_SERVER"
  "spec_analyzer|$SPEC_ANALYZER_PYTHON|$SPEC_ANALYZER_SERVER"
  "inv_checking_tool|$INV_CHECKING_TOOL_PYTHON|$INV_CHECKING_TOOL_SERVER"
)

# --- Claude Code ---
echo -e "${BLUE}[1/3] Claude Code${NC}"
if ! command_exists claude; then
  print_status "Claude Code CLI not found on PATH; skipping."
elif ask_yn "Install Specular for Claude Code?"; then
  scope="$(ask_scope "Claude Code")"
  if [[ "$scope" == "global" ]]; then
    setup_skills "$CLAUDE_USER_CONFIG_DIR/skills" "$SKILLS_SOURCE"
    for entry in "${MCP_SERVERS[@]}"; do
      IFS='|' read -r mcp_name mcp_python mcp_server <<< "$entry"
      setup_claude_mcp "$PROJECT_ROOT" "$mcp_name" "$mcp_python" "$mcp_server" "user"
    done
  else
    setup_skills \
      "$PROJECT_ROOT/.claude/skills" \
      "$SKILLS_SOURCE" \
      --shadow-root "$CLAUDE_USER_CONFIG_DIR/skills"
    warn_local_skills_scope
    for entry in "${MCP_SERVERS[@]}"; do
      IFS='|' read -r mcp_name mcp_python mcp_server <<< "$entry"
      setup_claude_mcp "$PROJECT_ROOT" "$mcp_name" "$mcp_python" "$mcp_server" "project"
    done
  fi
else
  print_status "Skipped Claude Code."
fi
echo ""

# --- Codex ---
echo -e "${BLUE}[2/3] Codex${NC}"
if command_exists codex; then
  codex_install="$(ask_codex_install)"
else
  codex_install="missing"
fi
case "$codex_install" in
  separate)
    scope="$(ask_scope "Codex")"
    if [[ "$scope" == "global" ]]; then
      setup_skills "$HOME/.agents/skills" "$SKILLS_SOURCE" --legacy-root "$HOME/.codex/skills"
    else
      setup_skills "$PROJECT_ROOT/.agents/skills" "$SKILLS_SOURCE"
      warn_local_skills_scope
    fi
    for entry in "${MCP_SERVERS[@]}"; do
      IFS='|' read -r mcp_name mcp_python mcp_server <<< "$entry"
      setup_codex_mcp "$PROJECT_ROOT" "$mcp_name" "$mcp_python" "$mcp_server"
    done
    ;;
  plugin)
    print_warning "Codex does not currently support project-scoped plugin installation."
    if ask_yn "Continue with profile-wide Codex plugin installation?"; then
      setup_codex_plugin "$PROJECT_ROOT" "$CODEX_PLUGIN_ROOT"
    else
      print_status "Skipped Codex plugin installation."
      print_status "For project-local skills, rerun specular setup, choose 'y', then choose 'local'."
    fi
    ;;
  skip)
    print_status "Skipped Codex."
    ;;
  missing)
    print_status "Codex CLI not found on PATH; skipping."
    ;;
esac
echo ""

# --- Copilot CLI ---
echo -e "${BLUE}[3/3] GitHub Copilot CLI${NC}"
if ! command_exists copilot; then
  print_status "GitHub Copilot CLI not found on PATH; skipping."
elif ask_yn "Install Specular for GitHub Copilot CLI?"; then
  scope="$(ask_scope "Copilot CLI")"
  if [[ "$scope" == "global" ]]; then
    setup_skills \
      "$HOME/.agents/skills" \
      "$SKILLS_SOURCE" \
      --legacy-root "$HOME/.github/skills" \
      --shadow-root "$COPILOT_USER_CONFIG_DIR/skills"
  else
    setup_skills "$PROJECT_ROOT/.github/skills" "$SKILLS_SOURCE"
    warn_local_skills_scope
  fi
  setup_copilot_mcp_servers \
    "$COPILOT_USER_CONFIG_DIR" \
    "$PROJECT_ROOT" \
    "${MCP_SERVERS[@]}"
else
  print_status "Skipped Copilot CLI."
fi
echo ""

# ─── Done ────────────────────────────────────────────────────────────────────

for agent in opencode pi agy; do
  if command_exists "$agent" && ask_yn "Install Specular skills for $agent?"; then
    case "$agent" in
      opencode) setup_skills "${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills" "$SKILLS_SOURCE" ;;
      pi) setup_skills "${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/skills" "$SKILLS_SOURCE" ;;
      agy)
        setup_skills "$PROJECT_ROOT/.agents/skills" "$SKILLS_SOURCE"
        for entry in "${MCP_SERVERS[@]}"; do
          IFS='|' read -r mcp_name mcp_python mcp_server <<< "$entry"
          setup_agy_mcp "$PROJECT_ROOT" "$mcp_name" "$mcp_python" "$mcp_server"
        done
        ;;
    esac
  fi
done
print_status "CI context tools are registered automatically for incremental runs."
print_status "TLC task tools are registered automatically for Specular runs."
if command_exists copilot && ! "$PROJECT_ROOT/tools/context_control/.venv/bin/python" -c 'import copilot' >/dev/null 2>&1; then
  print_warning "Copilot context compaction needs Python 3.11+; other CI functionality remains available."
fi

if [[ "$SKILL_SETUP_INCOMPLETE" == true ]]; then
  print_warning "Setup completed with an incomplete Specular skill installation."
  setup_rc=1
else
  print_success "Setup completed."
  setup_rc=0
fi
print_status "Trace debugger Python: $TRACE_DEBUGGER_PYTHON"
print_status "Trace debugger server: $TRACE_DEBUGGER_SERVER"
print_status "Spec analyzer Python: $SPEC_ANALYZER_PYTHON"
print_status "Spec analyzer server: $SPEC_ANALYZER_SERVER"
print_status "Invariant checking tool Python: $INV_CHECKING_TOOL_PYTHON"
print_status "Invariant checking tool server: $INV_CHECKING_TOOL_SERVER"
exit "$setup_rc"
