#!/usr/bin/env bash
# Shared OpenCode install helpers for install-full.sh / install-lite.sh.
#
# OpenCode reads its global rules from a single AGENTS.md file
# (~/.config/opencode/AGENTS.md, falling back to ~/.claude/CLAUDE.md),
# while Cline reads a directory of per-file toggleable rule files. This
# library therefore generates AGENTS.md from the profile's .clinerules/
# at install time. Skills use the same SKILL.md format in both tools, so
# skill folders are copied verbatim into OpenCode's skills locations:
#
#   global:  ~/.config/opencode/AGENTS.md  +  ~/.config/opencode/skills/
#   project: <project>/AGENTS.md           +  <project>/.opencode/skills/
#
# Requires REPO_ROOT, die, info, sync_tree, install_hint from
# install-common.sh (sourced together by install_profile). Agents come from
# agents-common.sh (sourced by install_profile before these helpers run).

set -euo pipefail

# OpenCode's global config dir. Defaults to ~/.config/opencode (honoring
# XDG_CONFIG_HOME when it is set); override with OPENCODE_CONFIG_DIR for
# non-standard setups.
resolve_opencode_global_dir() {
  printf '%s' "${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-${HOME}/.config}/opencode}"
}

# Validate skill folders against OpenCode's discovery rules (stricter than
# Cline's): frontmatter must have name (== directory name,
# ^[a-z0-9]+(-[a-z0-9]+)*$, <=64 chars) and description (<=1024 chars).
# Prints a report; exits 1 (aborting the install) on any violation.
validate_opencode_skills() {
  local skills_src="$1"
  python3 - "$skills_src" <<'PY'
import re
import sys
from pathlib import Path

skills_src = Path(sys.argv[1])
if not skills_src.is_dir():
    raise SystemExit(f"skills directory missing: {skills_src}")

name_re = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
BLOCK_SCALARS = {"|", "|-", "|+", ">", ">-", ">+"}
skills = sorted(p for p in skills_src.iterdir() if p.is_dir())

errors = []
for skill_dir in skills:
    name = skill_dir.name
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        errors.append(f"{name}: missing SKILL.md")
        continue
    lines = skill_md.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        errors.append(f"{name}: SKILL.md must start with a '---' YAML frontmatter block")
        continue
    close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if close is None:
        errors.append(f"{name}: SKILL.md frontmatter is not closed (no second '---')")
        continue
    fm = lines[1:close]
    fm_name = None
    desc_parts = []
    in_desc = False
    for line in fm:
        if line[:1] in (" ", "\t"):
            if in_desc:
                desc_parts.append(line.strip())
            continue
        s = line.strip()
        if s.startswith("name:"):
            fm_name = s.split(":", 1)[1].strip().strip("'\"")
            in_desc = False
        elif s.startswith("description:"):
            in_desc = True
            val = s.split(":", 1)[1].strip()
            if val and val not in BLOCK_SCALARS:
                desc_parts.append(val)
        elif s:
            in_desc = False
    if fm_name is None:
        errors.append(f"{name}: frontmatter is missing 'name'")
    else:
        if fm_name != name:
            errors.append(f"{name}: frontmatter name '{fm_name}' does not match the directory name")
        if len(fm_name) > 64 or not name_re.match(fm_name):
            errors.append(f"{name}: name must match ^[a-z0-9]+(-[a-z0-9]+)*$ and be at most 64 chars (got '{fm_name}')")
    desc = " ".join(desc_parts)
    if not desc:
        errors.append(f"{name}: frontmatter is missing 'description'")
    elif len(desc) > 1024:
        errors.append(f"{name}: description is {len(desc)} chars (OpenCode limit is 1024)")

if errors:
    print("OpenCode skill validation failed:", file=sys.stderr)
    for e in errors:
        print(f"  - {e}", file=sys.stderr)
    raise SystemExit(1)
if skills:
    print(f"  {len(skills)} skill(s) valid for OpenCode discovery")
else:
    print("  no skill folders found (nothing to validate)")
PY
}

# OpenCode requires skill names to be unique across ALL discovery locations
# (unlike Cline, where a same-named global skill simply wins over a project
# one). Warn when a name we are installing also exists in the
# Claude-compatible locations OpenCode checks.
warn_claude_compatible_collisions() {
  local skills_src="$1"
  local compat_dir d name
  for compat_dir in "${HOME}/.claude/skills" "${HOME}/.agents/skills"; do
    [[ -d "$compat_dir" ]] || continue
    for d in "$skills_src"/*/; do
      [[ -d "$d" ]] || continue
      name="$(basename "$d")"
      if [[ -d "${compat_dir}/${name}" ]]; then
        info "  note: skill '${name}' also exists in ${compat_dir}. OpenCode requires unique skill names across locations; if it fails to load, remove one copy or set OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1."
      fi
    done
  done
}

# Install the OpenCode global targets: a managed AGENTS.md block plus the
# profile's skills tree. The skills directory is replaced
# wholesale (same safety posture as the Cline side: switching full <-> lite
# must not leave stale skills behind).
install_opencode_global() {
  local profile_root="$1"
  local dry_run="${2:-0}"
  local with_git_task_tracker="${3:-0}"

  local oc_dir agents_dest skills_dest skills_src
  oc_dir="$(resolve_opencode_global_dir)"
  agents_dest="${oc_dir}/AGENTS.md"
  skills_dest="${oc_dir}/skills"
  skills_src="${profile_root}/.cline/skills"

  local profile_name agents_dir
  profile_name="$(basename "$profile_root")"
  agents_dir="${oc_dir}/agents"

  info "OpenCode global destinations:"
  info "  AGENTS.md: ${agents_dest} (managed block from .clinerules/)"
  info "  Skills:    ${skills_dest}"
  info "  Agents:    ${agents_dir}"

  # Generating AGENTS.md needs python3. If it is missing we skip this step
  # (with a hint) so a Cline-only install still completes; a full install
  # will also fail later in the MCP gate, which has the same requirement.
  if ! command -v python3 >/dev/null 2>&1; then
    if [[ "$dry_run" == "1" ]]; then
      info "  note: python3 not found — AGENTS.md generation would be skipped (pass --skip-opencode to silence)"
      return
    fi
    info "python3 not found — skipping OpenCode install (Cline destinations above are unaffected)."
    install_hint python3
    info "Install python3 and re-run, or pass --skip-opencode."
    return
  fi

  # Validate before writing anything (this check is read-only).
  validate_opencode_skills "$skills_src"

  sync_profile_rules opencode "$profile_name" "$agents_dest" "$dry_run"
  if [[ "$dry_run" == "1" ]]; then
    info "  [dry-run] replace skills in ${skills_dest}/"
    # Reconcile the optional git-task-tracker skill (reports the disposition).
    reconcile_optional_skill "$with_git_task_tracker" "$skills_dest" opencode --dry-run
    install_opencode_agents "$profile_name" "$agents_dir" 1
    return
  fi

  sync_tree "$skills_src" "$skills_dest" 0 git-task-tracker
  # Reconcile the optional git-task-tracker skill in the global skills dir;
  # the bulk cleanup above preserved git-task-tracker.
  reconcile_optional_skill "$with_git_task_tracker" "$skills_dest" opencode

  warn_claude_compatible_collisions "$skills_src"

  install_opencode_agents "$profile_name" "$agents_dir" 0

  info "OpenCode global install done."
}

# Install the OpenCode project targets and write the shared AGENTS.md block
# only when the caller selects OpenCode as its renderer. Project
# skills are skipped (with a note) when the same name already exists in the
# user's global OpenCode skills directory, because duplicate names break
# OpenCode skill discovery. When the global copy exists but DIFFERS from
# the profile source (a stale global install, or a personal global skill
# shadowing the project one), the mismatch is reported and the global copy
# is left untouched — a project install never overwrites global content.
install_opencode_project() {
  local profile_root="$1"
  local project_dir="$2"
  local dry_run="${3:-0}"
  local write_rules="$4"
  local with_git_task_tracker="${5:-0}"

  local oc_dir agents_dest skills_dest skills_src global_skills profile_name agents_dir
  oc_dir="$(resolve_opencode_global_dir)"
  agents_dest="${project_dir}/AGENTS.md"
  skills_dest="${project_dir}/.opencode/skills"
  skills_src="${profile_root}/.cline/skills"
  global_skills="${oc_dir}/skills"
  profile_name="$(basename "$profile_root")"
  agents_dir="${project_dir}/.opencode/agents"

  info "OpenCode project destinations:"
  info "  AGENTS.md: ${agents_dest}"
  info "  Skills:    ${skills_dest}"
  info "  Agents:    ${agents_dir}"

  if ! command -v python3 >/dev/null 2>&1; then
    if [[ "$dry_run" == "1" ]]; then
      info "  note: python3 not found — AGENTS.md generation would be skipped (pass --skip-opencode to silence)"
      return
    fi
    info "python3 not found — skipping OpenCode project install."
    install_hint python3
    info "Install python3 and re-run, or pass --skip-opencode."
    return
  fi

  validate_opencode_skills "$skills_src"

  if [[ "$write_rules" == "1" ]]; then
    sync_profile_rules opencode "$profile_name" "$agents_dest" "$dry_run"
  fi

  # Guard: if the project skills directory resolves (directly or through a
  # symlink) to a global skills location that OpenCode also discovers, never
  # bulk-clean/copy into it or reconcile the optional skill there — that
  # would touch the global skills. OpenCode discovers skills in its global
  # config dir plus the Claude-compatible ${HOME}/.claude and ${HOME}/.agents
  # locations, so all three destinations are guarded and preview and live
  # runs report the same skip. -ef is false when either path is missing, so
  # this is safe pre-mkdir.
  local aliased_to="" global_dest
  for global_dest in "$global_skills" "${HOME}/.claude/skills" "${HOME}/.agents/skills"; do
    if [[ "$skills_dest" -ef "$global_dest" ]]; then
      aliased_to="$global_dest"
      break
    fi
  done

  if [[ "$dry_run" == "1" ]]; then
    if [[ -n "$aliased_to" ]]; then
      info "  skills: ${skills_dest} resolves to the global skills directory ${aliased_to}; leaving it untouched (project skills install skipped)"
    else
      info "  [dry-run] replace skills in ${skills_dest}/"
      # Reconcile the optional git-task-tracker skill (reports the disposition).
      # Pass the global skills locations so the helper's OpenCode namesake logic
      # is exercised; they are only read, never modified.
      reconcile_optional_skill "$with_git_task_tracker" "$skills_dest" opencode \
        --global-destination "$global_skills" \
        --global-destination "${HOME}/.claude/skills" \
        --global-destination "${HOME}/.agents/skills" \
        --dry-run
    fi
    install_opencode_agents "$profile_name" "$agents_dir" 1
    return
  fi

  if [[ -n "$aliased_to" ]]; then
    info "  skills: ${skills_dest} resolves to the global skills directory ${aliased_to}; leaving it untouched (project skills install skipped)"
  else
    mkdir -p "$skills_dest"
    # Drop existing entries so switching full <-> lite leaves no stale skills,
    # except git-task-tracker (reconciled separately below).
    local e base
    for e in "$skills_dest"/*; do
      [[ -e "$e" || -L "$e" ]] || continue
      base="$(basename "$e")"
      if [[ "$base" == "git-task-tracker" ]]; then
        continue
      fi
      rm -rf "$e"
    done

    local d name
    for d in "$skills_src"/*/; do
      [[ -d "$d" ]] || continue
      name="$(basename "$d")"
      if [[ -d "${global_skills}/${name}" ]]; then
        if diff -rq "${d%/}" "${global_skills}/${name}" >/dev/null 2>&1; then
          info "  skills: skipped '${name}' (identical copy already in ${global_skills}; duplicate names break OpenCode discovery)"
        else
          info "  skills: MISMATCH '${name}' in ${global_skills} differs from this profile's source — the global copy was left untouched and the project copy was skipped (duplicate names break OpenCode discovery)."
          info "    If that global copy is cline-config-managed, re-run the global installer to refresh it; if it is your own personal skill, it shadows the project copy — rename or move the global copy, or use the inline/Solo fallback."
        fi
        continue
      fi
      cp -a "$d" "${skills_dest}/"
      info "  skills: copied ${name} -> ${skills_dest}/${name}"
    done

    # Reconcile the optional git-task-tracker skill; pass the global skills
    # locations (never modified) so the helper's OpenCode namesake logic runs.
    reconcile_optional_skill "$with_git_task_tracker" "$skills_dest" opencode \
      --global-destination "$global_skills" \
      --global-destination "${HOME}/.claude/skills" \
      --global-destination "${HOME}/.agents/skills"

    warn_claude_compatible_collisions "$skills_src"
  fi

  install_opencode_agents "$profile_name" "$agents_dir" 0

  info "OpenCode project install done."
}
