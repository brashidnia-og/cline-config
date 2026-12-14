#!/usr/bin/env bash
# Shared helpers for install-full.sh / install-lite.sh
# Installs a profile's .clinerules + .cline/skills into Cline's and OpenCode's global locations.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Default base URL of the local OpenAI-compatible model server, used to
# refresh the OpenCode opencode.jsonc model list (override with $LLM_URL).
LLM_URL_DEFAULT="http://localhost:8000/v1"

die() {
  echo "error: $*" >&2
  exit 1
}

info() {
  echo "$*"
}

# Detect OS. Returns: macos | linux | unsupported
detect_os() {
  case "$(uname -s)" in
    Darwin) echo "macos" ;;
    Linux)  echo "linux" ;;
    *)      echo "unsupported" ;;
  esac
}

# Resolve the user Documents directory (OS-aware).
# macOS: ~/Documents
# Linux: xdg-user-dir DOCUMENTS when available, else ~/Documents
resolve_documents_dir() {
  local os="$1"
  local docs=""

  case "$os" in
    macos)
      docs="${HOME}/Documents"
      ;;
    linux)
      if command -v xdg-user-dir >/dev/null 2>&1; then
        docs="$(xdg-user-dir DOCUMENTS 2>/dev/null || true)"
      fi
      if [[ -z "${docs:-}" ]]; then
        docs="${HOME}/Documents"
      fi
      ;;
    *)
      die "unsupported operating system (need macOS or Linux)"
      ;;
  esac

  printf '%s' "$docs"
}

# Global rules directory (IDE / docs "Global Rules" location).
# Prefer Documents/Cline/Rules; on Linux fall back to ~/Cline/Rules when
# Documents is missing (matches Cline docs for some WSL/Linux setups).
#
# Only one rules destination is used so Cline does not load the same files
# twice from both Documents/Cline/Rules and ~/.cline/rules.
resolve_global_rules_dir() {
  local os="$1"
  local docs
  docs="$(resolve_documents_dir "$os")"

  if [[ -d "$docs" ]]; then
    printf '%s' "${docs}/Cline/Rules"
    return
  fi

  if [[ "$os" == "linux" ]]; then
    printf '%s' "${HOME}/Cline/Rules"
    return
  fi

  # macOS: still target ~/Documents/Cline/Rules (created on install)
  printf '%s' "${docs}/Cline/Rules"
}

resolve_global_skills_dir() {
  # Same path on macOS and Linux (Cline docs / disk.ts getClineSkillsDirectoryPath)
  printf '%s' "${HOME}/.cline/skills"
}

# OS-aware install hints for a missing tool (prints commands for the detected OS).
# Used by the MCP pre-flight gate (check_required_prerequisites) and the
# read-only checker (report_prerequisites). macOS leads with Homebrew when
# available, otherwise points at the official installer.
install_hint() {
  local tool="$1"
  local os
  os="$(detect_os 2>/dev/null || echo unsupported)"
  case "$tool" in
    node)
      case "$os" in
        macos)
          if command -v brew >/dev/null 2>&1; then
            printf '%s\n' "brew install node" \
                         "# or the official installer: curl -fsSL https://nodejs.org/install.sh | bash"
          else
            printf '%s\n' "Install Node.js LTS: https://nodejs.org  (pkg, or via your package manager)"
          fi
          ;;
        linux)
          printf '%s\n' "sudo apt install nodejs npm   # Debian/Ubuntu; otherwise use your distro's package manager"
          ;;
        *)
          printf '%s\n' "Install Node.js LTS: https://nodejs.org"
          ;;
      esac
      ;;
    python3)
      case "$os" in
        macos)
          if command -v brew >/dev/null 2>&1; then
            printf '%s\n' "brew install python" \
                         "# or the system one: xcode-select --install   (provides /usr/bin/python3)"
          else
            printf '%s\n' "xcode-select --install   # provides python3" \
                         "# or: brew install python"
          fi
          ;;
        linux)
          printf '%s\n' "sudo apt install python3   # Debian/Ubuntu"
          ;;
        *)
          printf '%s\n' "Install python3 via your package manager"
          ;;
      esac
      ;;
    bun)
      case "$os" in
        macos)
          if command -v brew >/dev/null 2>&1; then
            printf '%s\n' "brew install oven-sh/bun/bun" \
                         "# or the official installer: curl -fsSL https://bun.sh/install | bash"
          else
            printf '%s\n' "curl -fsSL https://bun.sh/install | bash" \
                         "# or: brew install oven-sh/bun/bun"
          fi
          ;;
        *)
          printf '%s\n' "curl -fsSL https://bun.sh/install | bash"
          ;;
      esac
      ;;
    *)
      printf '%s\n' "Install '$tool' via your package manager"
      ;;
  esac
}

# Hard gate: refuse to run a real MCP merge when required tools are missing,
# printing OS-aware install hints. python3 (merge/validate) and npx/Node
# (stdio servers) are required. Bun is only needed by local-precision-math, so a
# missing Bun is a warning, not a failure. Safe to call from install-mcp.sh.
check_required_prerequisites() {
  local os
  os="$(detect_os)"
  if [[ "$os" == "unsupported" ]]; then
    die "unsupported OS '$(uname -s)'; only macOS and Linux are supported"
  fi

  local -a missing=()
  command -v python3 >/dev/null 2>&1 || missing+=("python3")
  command -v npx     >/dev/null 2>&1 || missing+=("npx")

  if (( ${#missing[@]} > 0 )); then
    info "Missing required tools for the MCP merge: ${missing[*]}"
    local m
    for m in "${missing[@]}"; do
      case "$m" in
        python3) info "  python3:"; install_hint python3 ;;
        npx)     info "  npx (Node.js):"; install_hint node ;;
      esac
      info ""
    done
    die "install the missing tools above, then re-run this command"
  fi

  if ! command -v bun >/dev/null 2>&1 && [[ ! -x "${HOME}/.bun/bin/bun" ]]; then
    info "note: 'bun' is not on PATH. local-precision-math requires Bun (its entrypoint is 'bun', not node)."
    install_hint bun
    info "      Install it to enable that server, or leave local-precision-math disabled."
    info ""
  fi
}

usage_common() {
  local script_name="$1"
  local profile="$2"
  cat <<EOF
Usage: ${script_name} [options]

Install the ${profile}/ profile into your user (global) Cline, OpenCode,
Cursor, Codex, Claude Code, and Hermes directories.

Options:
  -h, --help          Show this help
  -n, --dry-run       Print destinations and actions without copying
  --project DIR       Install project-scoped rules, skills, agents and Codex/Claude MCP
                       (Cline: copies .clinerules/ + .cline/ into DIR;
                        OpenCode: generates AGENTS.md + .opencode/skills/ + .opencode/agents/;
                        Cursor: writes .cursor/agents/;
                        Codex: writes AGENTS.md + .agents/skills + .codex/agents;
                        Claude: writes CLAUDE.md + .claude/rules, skills, agents;
                        Hermes: reads AGENTS.md and installs profile skills)
  --skip-mcp          Do not merge MCP servers into any tool settings
  --skip-opencode     Do not generate/install OpenCode AGENTS.md + skills + agents, or
                      refresh the opencode.jsonc model list (other tools still install)
  --skip-codex        Skip Codex rules, skills, agents, and MCP
  --skip-claude       Skip Claude Code rules, skills, agents, and MCP
  --skip-hermes       Skip Hermes skills, role guide, and MCP
  --hermes-profile ID Install Hermes skills/MCP into an existing profile
  --with-git-task-tracker
                       Install the optional git-task-tracker skill into the
                       Cline, Cursor, OpenCode, Codex, Claude Code, and
                       Hermes skill directories (global and project scopes).
                       Without this flag an installer-owned copy is removed
                       instead; an unmanaged same-name skill is never
                       overwritten or removed. Re-run with the flag to
                       install or refresh it. See optional/git-task-tracker/.
  --force             Deprecated; rule installs always preserve content outside our block

Global destinations (auto-detected):
  Cline rules:     macOS  ~/Documents/Cline/Rules
                    Linux  \$XDG Documents/Cline/Rules  (or ~/Cline/Rules if Documents is absent)
  Cline skills:    ~/.cline/skills   (macOS and Linux)
  OpenCode rules:  ~/.config/opencode/AGENTS.md   (generated from the profile's .clinerules/)
  OpenCode skills: ~/.config/opencode/skills
  OpenCode agents: ~/.config/opencode/agents   (from agents/catalog + agents/${profile}.list)
  Cursor agents:   ~/.cursor/agents            (same catalog; Cursor frontmatter)
  Cursor skills:   ~/.cursor/skills            (game and review/test skills in full; shared design, planning, requirements and integration skills in both profiles)
  Codex skills:    ~/.agents/skills            (all profile skills)
  Codex agents:    ~/.codex/agents            (profile agent catalog)
  Claude rules:    ~/.claude/CLAUDE.md + ~/.claude/rules
  Claude skills:   ~/.claude/skills            (all profile skills)
  Claude agents:   ~/.claude/agents            (profile agent catalog)
  Hermes skills:   ~/.hermes/skills/cline-config (all profile skills)
  OpenCode models: ~/.config/opencode/opencode.jsonc   (provider.local-llm block
                    refreshed best-effort from the local LLM server's /models
                    endpoint, default ${LLM_URL_DEFAULT}; per-model context
                    limits discovered when the server reports them; override
                    the server URL with the LLM_URL environment variable)
  Hermes model config: ~/.hermes/config.yaml  (per-model context limits for the
                    endpoint in model.base_url, refreshed best-effort from
                    \${LLM_URL}; the stale global model.context_length is
                    removed in favour of them)

MCP: merges mcp/cline_mcp_settings.template.json into Cline, Codex,
Claude Code, and Hermes settings. See mcp/SECURITY.md and mcp/env.example.sh.
Or run: ./bin/install-mcp.sh

Optional OpenCode V2 model-bound worker aliases (run separately):
  python3 bin/sync-opencode-model-agents.py --list
  python3 bin/sync-opencode-model-agents.py --profile full --role scout --model PROVIDER/MODEL
Use --all-models sparingly: each binding is a visible selectable agent.
Aliases apply only to OpenCode, not Hermes.

Model configs (both refreshed best-effort from the local LLM server,
\${LLM_URL}; a failure there only prints a warning):
  ./bin/install-opencode-config.sh     merges the live model list into
    opencode.jsonc (other settings preserved); per-model context limits are
    discovered from the server (its /models fields, or - for routers such as
    LiteLLM - the upstream backends it forwards to, smallest limit wins) and
    written as limit.context/limit.output; LLM_OUTPUT_LIMIT (or
    --output-limit) sets the output default (32768). --skip-opencode skips.
  ./bin/install-hermes-model-config.sh writes per-model context_length values
    into the custom_providers entry matching model.base_url in
    ~/.hermes/config.yaml and removes the global model.context_length (which
    would otherwise pin every model to one stale value); the rest of the file
    is preserved. Skipped with --skip-hermes.
Run either script directly for a hard-failing refresh.

EOF
}

# Best-effort refresh of the global OpenCode model config (opencode.jsonc)
# from the local LLM server. Runs install-opencode-config.sh as a subprocess
# so the refresh stays a fully standalone tool; a failure there (LLM server
# down, an editor has the file open, ...) is downgraded to a warning so the
# rest of the install completes. Run the script directly for a hard-failing
# refresh. (Only called when --skip-opencode was not passed.)
refresh_opencode_config_best_effort() {
  local dry_run="${1:-0}"
  local oc_script
  oc_script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../install-opencode-config.sh"
  if [[ ! -f "$oc_script" ]]; then
    info "warning: ${oc_script} not found - skipping the opencode.jsonc model refresh."
    return 0
  fi
  if [[ "$dry_run" == "1" ]]; then
    bash "$oc_script" -n \
      || info "warning: could not refresh the OpenCode model config (opencode.jsonc) - the rest of the install completed; run ./bin/install-opencode-config.sh later to retry."
    return 0
  fi
  bash "$oc_script" \
    || info "warning: could not refresh the OpenCode model config (opencode.jsonc) - the rest of the install completed; run ./bin/install-opencode-config.sh later to retry."
  return 0
}

# Best-effort refresh of the per-model context limits in the global Hermes
# config (~/.hermes/config.yaml). Runs install-hermes-model-config.sh as a
# subprocess (see that script for what it changes); a failure there (LLM
# server down, missing PyYAML, ...) is downgraded to a warning so the rest
# of the install completes. Only called when --skip-hermes was not passed,
# with the selected --hermes-profile (empty for the default home).
refresh_hermes_model_config_best_effort() {
  local dry_run="${1:-0}"
  local hermes_profile="${2:-}"
  local hs
  hs="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../install-hermes-model-config.sh"
  if [[ ! -f "$hs" ]]; then
    info "warning: ${hs} not found - skipping the Hermes model config refresh."
    return 0
  fi
  # bash 3.2 + set -u: expand the array only when non-empty.
  local -a hs_args=()
  [[ "$dry_run" == "1" ]] && hs_args+=(-n)
  [[ -n "$hermes_profile" ]] && hs_args+=(--hermes-profile "$hermes_profile")
  if ! bash "$hs" ${hs_args[@]+"${hs_args[@]}"}; then
    info "warning: could not refresh the Hermes model config - the rest of the install completed; run ./bin/install-hermes-model-config.sh later to retry."
  fi
  return 0
}

# Replace DEST with a full copy of SRC tree contents.
# Optional trailing arguments are top-level basenames to preserve in DEST: the
# bulk cleanup skips them (everything else is removed). Used to shield the
# optional git-task-tracker skill - and the project skills/ dir during a
# .cline ancestor sync - from being pruned on reinstall or profile switch.
sync_tree() {
  local src="$1"
  local dest="$2"
  local dry_run="$3"
  shift 3
  local -a preserve=("$@")

  [[ -d "$src" ]] || die "source missing: $src"

  if [[ "$dry_run" == "1" ]]; then
    info "  [dry-run] sync ${src}/ -> ${dest}/"
    return
  fi

  mkdir -p "$dest"
  # Drop existing entries so switching full <-> lite leaves no stale files,
  # except any basenames the caller asked to preserve.
  if [[ "${#preserve[@]}" -gt 0 ]]; then
    local -a find_excludes=()
    local p
    for p in "${preserve[@]}"; do
      find_excludes+=('!' -name "$p")
    done
    find "$dest" -mindepth 1 -maxdepth 1 \
      "${find_excludes[@]}" -exec rm -rf {} +
  else
    find "$dest" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  fi
  cp -a "${src}/." "$dest/"
}

sync_profile_rules() {
  local tool="$1" profile="$2" destination="$3" dry_run="$4"
  local -a args=()
  [[ "$dry_run" != "1" ]] || args+=(--dry-run)
  python3 "${REPO_ROOT}/bin/lib/rule_files.py" "$tool" "$profile" "$destination" ${args[@]+"${args[@]}"}
}

# Reconcile the optional git-task-tracker skill through optional_skill.py.
# Usage: reconcile_optional_skill ENABLED DEST TOOL [helper-args...]
#   ENABLED      1 = install/refresh the skill; 0 = remove an installer-owned copy.
#   DEST         Parent skill directory to install into / remove from.
#   TOOL         Target tool id (only "opencode" triggers the helper's project
#                global-namesake logic).
#   helper-args  Forwarded to optional_skill.py, e.g. --dry-run and
#                --global-destination DIR (repeatable).
# The helper owns ownership/conflict detection and never modifies a global
# destination passed via --global-destination; this wrapper only maps the 0/1
# flag to --enabled and forwards the remaining arguments.
reconcile_optional_skill() {
  local enabled="$1"; shift
  local -a helper_args=("$@")
  if [[ "$enabled" == "1" ]]; then
    helper_args+=(--enabled)
  fi
  python3 "${REPO_ROOT}/bin/lib/optional_skill.py" "${helper_args[@]}"
}

install_profile() {
  local profile="$1"
  shift

  local dry_run=0
  local project_dir=""
  local skip_mcp=0
  local skip_opencode=0
  local hermes_profile=""
  local skip_codex=0 skip_claude=0 skip_hermes=0
  local with_git_task_tracker=0

  while [[ $# -gt 0 ]]; do
    case "$1" in
      -h|--help)
        usage_common "$(basename "$0")" "$profile"
        exit 0
        ;;
      -n|--dry-run)
        dry_run=1
        shift
        ;;
      --project)
        [[ $# -ge 2 ]] || die "--project requires a directory"
        project_dir="$2"
        shift 2
        ;;
      --skip-mcp)
        skip_mcp=1
        shift
        ;;
      --skip-opencode)
        skip_opencode=1
        shift
        ;;
      --skip-codex) skip_codex=1; shift ;;
      --skip-claude) skip_claude=1; shift ;;
      --skip-hermes) skip_hermes=1; shift ;;
      --with-git-task-tracker) with_git_task_tracker=1; shift ;;
      --hermes-profile)
        [[ $# -ge 2 ]] || die "--hermes-profile requires an ID"
        hermes_profile="$2"
        shift 2
        ;;
      --force)
        info "--force is deprecated; rule installs preserve content outside the cline-config block."
        shift
        ;;
      *)
        die "unknown option: $1 (try --help)"
        ;;
    esac
  done

  # Extra arguments for the optional-skill reconciliation below: forward
  # --dry-run to the helper when previewing (Cline/Cursor scopes; the OpenCode
  # helpers build their own argument list).
  local -a tracker_dry_arg=()
  [[ "$dry_run" == "1" ]] && tracker_dry_arg+=(--dry-run)

  local profile_root="${REPO_ROOT}/${profile}"
  local rules_src="${profile_root}/.clinerules"
  local skills_src="${profile_root}/.cline/skills"

  [[ -d "$profile_root" ]] || die "profile not found: ${profile_root}"
  [[ -d "$rules_src" ]] || die "missing ${rules_src}"
  [[ -d "$skills_src" ]] || die "missing ${skills_src}"

  # shellcheck source=mcp-common.sh
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/mcp-common.sh"
  # shellcheck source=agents-common.sh
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/agents-common.sh"
  # shellcheck source=game-skills-common.sh
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/game-skills-common.sh"
  # shellcheck source=opencode-common.sh
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/opencode-common.sh"

  local -a multitool_args=(--profile "$profile")
  [[ "$dry_run" == "1" ]] && multitool_args+=(--dry-run)
  [[ "$skip_codex" == "1" ]] && multitool_args+=(--skip-codex)
  [[ "$skip_claude" == "1" ]] && multitool_args+=(--skip-claude)
  [[ "$skip_hermes" == "1" ]] && multitool_args+=(--skip-hermes)
  [[ -n "$hermes_profile" ]] && multitool_args+=(--hermes-profile "$hermes_profile")
  [[ "$with_git_task_tracker" == "1" ]] && multitool_args+=(--with-git-task-tracker)
  local multitool_script="${REPO_ROOT}/bin/lib/multitool.py"

  if [[ -n "$project_dir" ]]; then
    [[ -z "$hermes_profile" ]] || die "--hermes-profile requires a global install (omit --project)"
    [[ -d "$project_dir" ]] || die "project dir not found: $project_dir"
    project_dir="$(cd "$project_dir" && pwd)"
    info "Installing ${profile} into project: ${project_dir}"
    sync_profile_rules cline "$profile" "${project_dir}/.clinerules" "$dry_run"
    if [[ "$dry_run" == "1" ]]; then
      info "  [dry-run] sync ${profile_root}/.cline/ -> ${project_dir}/.cline/"
      info "  [dry-run] note: MCP settings are global; run ./bin/install-mcp.sh separately"
    else
      mkdir -p "${project_dir}/.cline"
      # Sync the .cline ancestor directory without pruning the skills/
      # subdirectory; the skills sync below owns it and shields
      # git-task-tracker from the bulk cleanup.
      sync_tree "${profile_root}/.cline" "${project_dir}/.cline" 0 skills
      # Sync the Cline project skills, preserving git-task-tracker.
      sync_tree "${profile_root}/.cline/skills" "${project_dir}/.cline/skills" 0 git-task-tracker
    fi
    # Reconcile the optional git-task-tracker skill in the Cline project
    # skills directory (dry-run reports the disposition without writing).
    reconcile_optional_skill "$with_git_task_tracker" "${project_dir}/.cline/skills" cline ${tracker_dry_arg[@]+"${tracker_dry_arg[@]}"}
    if [[ "$skip_opencode" -eq 0 ]]; then
      # Codex (or Hermes without Codex) renders the shared file via multitool.py.
      local opencode_writes_rules=0
      if [[ "$skip_codex" == "1" && "$skip_hermes" == "1" ]]; then
        opencode_writes_rules=1
      fi
      install_opencode_project "$profile_root" "$project_dir" "$dry_run" "$opencode_writes_rules" "$with_git_task_tracker"
      refresh_opencode_config_best_effort "$dry_run"
    else
      info "Skipping OpenCode install (--skip-opencode)."
    fi
    install_cursor_agents "$profile" "${project_dir}/.cursor/agents" "$dry_run"
    install_game_skills_project "$profile" "$project_dir" "$dry_run"
    # Reconcile the optional git-task-tracker skill in the Cursor project skills.
    reconcile_optional_skill "$with_git_task_tracker" "${project_dir}/.cursor/skills" cursor ${tracker_dry_arg[@]+"${tracker_dry_arg[@]}"}
    python3 "$multitool_script" install "${multitool_args[@]}" --project "$project_dir"
    if [[ "$skip_mcp" -eq 0 ]]; then
      python3 "$multitool_script" mcp "${multitool_args[@]}" --project "$project_dir"
    fi
    if [[ "$dry_run" == "1" ]]; then
      info "Dry run complete."
      return
    fi
    info "Done."
    info "  ${project_dir}/.clinerules     (Cline project rules)"
    info "  ${project_dir}/.cline/skills    (Cline project skills)"
    if [[ "$skip_opencode" -eq 0 ]]; then
      info "  ${project_dir}/AGENTS.md       (shared project rules)"
      info "  ${project_dir}/.opencode/skills (OpenCode project skills)"
      info "  ${project_dir}/.opencode/agents (OpenCode project agents)"
    fi
    info "  ${project_dir}/.cursor/agents  (Cursor project agents)"
    info "Note: Cline MCP config is global (not project-local). Run ./bin/install-mcp.sh to merge MCP servers."
    return
  fi

  local os
  os="$(detect_os)"
  [[ "$os" != "unsupported" ]] || die "unsupported OS '$(uname -s)'; only macOS and Linux are supported"

  local rules_dest skills_dest cursor_agents_dest
  rules_dest="$(resolve_global_rules_dir "$os")"
  skills_dest="$(resolve_global_skills_dir)"
  cursor_agents_dest="$(resolve_cursor_global_agents_dir)"

  info "Detected OS: ${os}"
  info "Installing profile: ${profile}"
  info "  Rules:  ${rules_dest}"
  info "  Skills: ${skills_dest}"
  info "  Cursor agents: ${cursor_agents_dest}"

  sync_profile_rules cline "$profile" "$rules_dest" "$dry_run"
  sync_tree "$skills_src" "$skills_dest" "$dry_run" git-task-tracker
  # Reconcile the optional git-task-tracker skill in the Cline global skills
  # directory (dry-run reports the disposition without writing).
  reconcile_optional_skill "$with_git_task_tracker" "$skills_dest" cline ${tracker_dry_arg[@]+"${tracker_dry_arg[@]}"}

  if [[ "$skip_opencode" -eq 0 ]]; then
    install_opencode_global "$profile_root" "$dry_run" "$with_git_task_tracker"
    refresh_opencode_config_best_effort "$dry_run"
  else
    info "Skipping OpenCode install (--skip-opencode)."
  fi

  install_cursor_agents "$profile" "$cursor_agents_dest" "$dry_run"
  install_game_skills_global "$profile" "$dry_run" "$hermes_profile"
  # Reconcile the optional git-task-tracker skill in the Cursor global skills.
  reconcile_optional_skill "$with_git_task_tracker" "${HOME}/.cursor/skills" cursor ${tracker_dry_arg[@]+"${tracker_dry_arg[@]}"}
  python3 "$multitool_script" install "${multitool_args[@]}"

  if [[ "$skip_mcp" -eq 0 ]]; then
    info "Merging MCP servers (use --skip-mcp to skip)..."
    install_mcp_settings "$dry_run"
    local -a multitool_mcp=(--profile "$profile")
    [[ "$dry_run" == "1" ]] && multitool_mcp+=(--dry-run)
    [[ "$skip_codex" == "1" ]] && multitool_mcp+=(--skip-codex)
    [[ "$skip_claude" == "1" ]] && multitool_mcp+=(--skip-claude)
    [[ "$skip_hermes" == "1" ]] && multitool_mcp+=(--skip-hermes)
    [[ -n "$hermes_profile" ]] && multitool_mcp+=(--hermes-profile "$hermes_profile")
    python3 "$multitool_script" mcp "${multitool_mcp[@]}"
  else
    info "Skipping MCP merge (--skip-mcp)."
  fi

  if [[ "$skip_hermes" -eq 0 ]]; then
    refresh_hermes_model_config_best_effort "$dry_run" "$hermes_profile"
  else
    info "Skipping Hermes model config refresh (--skip-hermes)."
  fi

  if [[ "$dry_run" == "1" ]]; then
    info "Dry run complete."
    return
  fi

  if [[ "$skip_opencode" -eq 0 ]]; then
    info "Done. Restart Cline / OpenCode / Cursor / Codex / Hermes (or reload) if rules, skills, or agents do not appear."
  else
    info "Done. Restart Cline / Cursor / Codex / Hermes (or reload) if rules, skills, or agents do not appear."
  fi
}
