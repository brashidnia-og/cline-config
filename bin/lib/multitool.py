#!/usr/bin/env python3
"""Install cline-config profiles into Codex, Claude Code, and Hermes."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

from optional_skill import NAME as TRACKER_NAME, sync_tracker
from rule_files import sync_rule_block

ROOT = Path(__file__).resolve().parents[2]
MARKER = "cline-config:managed"
SKILL_MARKER = ".cline-config-managed"
BEGIN = "# cline-config:begin mcp"
END = "# cline-config:end mcp"


def note(message):
    print(f"  {message}")


def backup(path):
    target = path.with_name(path.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, target)
    note(f"backed up {path} -> {target}")


def write(path, content, dry):
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        note(f"unchanged {path}")
        return
    note(("[dry-run] write " if dry else "wrote ") + str(path))
    if dry:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cline-config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def managed_file(path):
    return path.is_file() and (MARKER in path.read_text(encoding="utf-8")[:500]
                               or "cline-config:generated" in path.read_text(encoding="utf-8")[:500])


def sync_skills(source, destination, dry, tool):
    names = {p.name for p in source.iterdir() if (p / "SKILL.md").is_file()}
    if destination.exists():
        for existing in destination.iterdir():
            # The optional-skill helper owns git-task-tracker; never treat it
            # as a stale profile skill.
            if existing.name == TRACKER_NAME:
                continue
            if existing.is_dir() and (existing / SKILL_MARKER).is_file() and existing.name not in names:
                note(("[dry-run] remove stale " if dry else "removed stale ") + str(existing))
                if not dry:
                    shutil.rmtree(existing)
    for skill in sorted(names):
        src, target = source / skill, destination / skill
        if target.exists() and not (target / SKILL_MARKER).is_file():
            note(f"preserved personal skill {target}")
            continue
        note(("[dry-run] sync " if dry else "synced ") + f"{src} -> {target}")
        if dry:
            continue
        destination.mkdir(parents=True, exist_ok=True)
        staged = Path(tempfile.mkdtemp(prefix=f".{skill}-", dir=destination))
        shutil.copytree(src, staged, dirs_exist_ok=True)
        skill_file = staged / "SKILL.md"
        skill_text = skill_file.read_text(encoding="utf-8")
        guide = ("\nTool adaptation: Follow the installed tool-specific core instructions when this skill says "
                 "`00-core-global`. Use named custom agents for `@role` references when available; "
                 "otherwise perform that step on the primary.\n")
        if tool == "Hermes":
            guide = ("\nHermes adaptation: `00-core-global` refers to project `AGENTS.md` when present. "
                     "For `@role` references, read `cline-config-delegation` and pass the named role's "
                     "instructions as context to `delegate_task`; perform the step yourself if delegation "
                     "is unavailable.\n")
        split = skill_text.find("\n---", 4)
        if split >= 0:
            skill_text = skill_text[:split + 4] + "\n" + guide + skill_text[split + 4:]
            skill_file.write_text(skill_text, encoding="utf-8")
        (staged / SKILL_MARKER).write_text("Managed by cline-config.\n")
        if target.exists():
            shutil.rmtree(target)
        staged.rename(target)


def split_agent(path):
    raw = path.read_text(encoding="utf-8")
    front, body = raw.split("---", 2)[1:]
    meta = {}
    for line in front.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip()
    return meta, body.strip()


def sync_agents(profile, destination, kind, dry):
    ids = [line.strip() for line in (ROOT / "agents" / f"{profile}.list").read_text().splitlines()
           if line.strip() and not line.lstrip().startswith("#")]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate agent in {profile}.list")
    ext = ".toml" if kind == "codex" else ".md"
    if destination.exists():
        for old in destination.glob("*" + ext):
            if managed_file(old) and old.stem not in ids:
                note(("[dry-run] remove stale " if dry else "removed stale ") + str(old))
                if not dry:
                    old.unlink()
    for agent_id in ids:
        meta, body = split_agent(ROOT / "agents" / "catalog" / f"{agent_id}.md")
        readonly = meta.get("readonly", "true").lower() == "true"
        shell = meta.get("shell", "false").lower() == "true"
        description = meta.get("description", agent_id)
        if kind == "codex":
            if not shell:
                body = "Do not run shell commands.\n\n" + body
            content = (f"# {MARKER}\nname = {json.dumps(agent_id)}\n"
                       f"description = {json.dumps(description)}\n"
                       + ("sandbox_mode = \"read-only\"\n" if readonly and not shell else "")
                       + f"developer_instructions = {json.dumps(body + chr(10))}\n")
        else:
            # Claude's tools field is an allowlist; Bash is omitted for shell=false.
            tools = "Read, Glob, Grep" + (", Bash" if shell else "")
            if not readonly:
                tools += ", Edit, Write"
            content = (f"---\nname: {agent_id}\ndescription: {json.dumps(description)}\n"
                       f"tools: {tools}\nmodel: inherit\n---\n\n<!-- {MARKER} -->\n\n{body}\n")
        target = destination / (agent_id + ext)
        if target.exists() and not managed_file(target):
            note(f"preserved personal agent {target}")
            continue
        write(target, content, dry)


def render_rules(profile, tool):
    rules = ROOT / profile / ".clinerules"
    core = (rules / "00-core-global.md").read_text(encoding="utf-8")
    start = core.index("## Skill execution (subagents)")
    following = core.index("\n## ", start + 3)
    intro = core[:start].replace("You are running through Cline with a local model.",
                                 f"You are running through {tool}.")
    intro = intro.replace("Assume the model is capable but more context-limited and less reliable than a frontier hosted model. ", "")
    cli_children = ("When you launch a sub-agent as a CLI child (`hermes chat`, test runners, build tools) "
                    "instead of a native sub-agent tool, follow the `cli-subagent-progress-logging` skill: "
                    "mirror the child's combined stdout and stderr to a per-run log (`2>&1 | tee`) with "
                    "`set -o pipefail`, and report its exit status and log path.")
    ownership = ("Keep decisions, final verification, and canonical durable state (plans, task state, "
                 "analysis stores) on the primary; workers return short digests, proposed content, or diffs. "
                 "Parallelize only independent read-only work — implementation writers are serial by default. "
                 "An explicitly selected model or reasoning effort for a worker wins; if this harness cannot "
                 "honor it, report the limitation and keep the work on the primary rather than silently "
                 "substituting a different model. If a referenced role is unavailable, perform that step "
                 "yourself.")
    if tool == "Hermes":
        delegation = ("## Skill execution (subagents)\n\nSkills run on the primary. "
                      "When useful, use `delegate_task` with a specific goal, context, and role from "
                      "the `cline-config-delegation` skill. " + ownership + " "
                      "If delegation is unavailable or the user says solo, perform the steps yourself.\n\n" + cli_children + "\n")
    else:
        delegation = ("## Skill execution (subagents)\n\nSkills run on the primary. "
                      "Use the installed named agents for focused tasks when useful; give each an explicit scope. " + ownership + " "
                      "If agents are unavailable or the user says solo, perform the steps yourself.\n\n" + cli_children + "\n")
    core = intro + delegation + core[following:]
    pieces = [core]
    for rule in sorted(rules.rglob("*.md")):
        if rule.name == "00-core-global.md":
            continue
        raw = rule.read_text(encoding="utf-8")
        paths = []
        if raw.startswith("---\n"):
            _, front, raw = raw.split("---", 2)
            paths = re.findall(r"^\s*-\s+([^\n]+)", front, re.M)
        if paths and tool == "Claude Code":
            continue
        if paths:
            pieces.append("Apply this section only when work matches: " + ", ".join(paths) + ".\n")
        pieces.append(raw.strip())
    return f"<!-- {MARKER} profile={profile} tool={tool} -->\n\n" + "\n\n".join(pieces) + "\n"


def sync_rules(profile, root, tool, dry):
    target = (root / "CLAUDE.md") if tool == "Claude Code" else (root / "AGENTS.md")
    sync_rule_block(target, render_rules(profile, tool), dry)
    if tool == "Claude Code":
        source = ROOT / profile / ".clinerules"
        destination = root / ".claude" / "rules" if root.name != ".claude" else root / "rules"
        selected = set()
        for rule in sorted(source.rglob("*.md")):
            raw = rule.read_text(encoding="utf-8")
            if not raw.startswith("---\n"):
                continue
            _, front, body = raw.split("---", 2)
            if not re.search(r"^paths:", front, re.M):
                continue
            name = "cline-config-" + rule.stem + ".md"
            selected.add(name)
            output = "---" + front + "---\n\n<!-- " + MARKER + " -->\n\n" + body.lstrip()
            dest = destination / name
            if dest.exists() and not managed_file(dest):
                note(f"preserved personal rule {dest}")
            else:
                write(dest, output, dry)
        if destination.exists():
            for old in destination.glob("cline-config-*.md"):
                if old.name not in selected and managed_file(old):
                    note(("[dry-run] remove stale " if dry else "removed stale ") + str(old))
                    if not dry:
                        old.unlink()


def hermes_role_skill(profile, root, dry):
    ids = [x.strip() for x in (ROOT / "agents" / f"{profile}.list").read_text().splitlines() if x.strip()]
    lines = ["---", "name: cline-config-delegation", "description: Use the cline-config specialist role catalog when delegating work with Hermes delegate_task.", "---", "", "# Specialist roles", "", "When delegating, include the appropriate role instructions below in the task context. These are task roles, not Hermes profiles.", ""]
    for agent_id in ids:
        meta, body = split_agent(ROOT / "agents" / "catalog" / f"{agent_id}.md")
        lines += [f"## {agent_id}", "", meta.get("description", ""), "", body, ""]
    target = root / "skills" / "cline-config-delegation"
    if target.exists() and not (target / SKILL_MARKER).is_file():
        note(f"preserved personal skill {target}")
        return
    write(target / "SKILL.md", "\n".join(lines), dry)
    write(target / SKILL_MARKER, "Managed by cline-config.\n", dry)


def hermes_core_skill(profile, root, dry):
    target = root / "skills" / "cline-config-core"
    if target.exists() and not (target / SKILL_MARKER).is_file():
        note(f"preserved personal skill {target}")
        return
    content = ("---\nname: cline-config-core\n"
               "description: Apply the selected cline-config engineering rules and MCP routing in Hermes sessions.\n"
               "---\n\n" + render_rules(profile, "Hermes"))
    write(target / "SKILL.md", content, dry)
    write(target / SKILL_MARKER, "Managed by cline-config.\n", dry)


def remove_legacy_game_skills(parent, dry):
    if not parent.is_dir():
        return
    for target in parent.iterdir():
        # git-task-tracker belongs to the optional-skill helper, not this cleanup.
        if target.name == TRACKER_NAME:
            continue
        if target.is_dir() and (target / SKILL_MARKER).is_file():
            note(("[dry-run] remove legacy managed " if dry else "removed legacy managed ") + str(target))
            if not dry:
                shutil.rmtree(target)


def install(args):
    if args.force:
        note("--force is deprecated; rule installs preserve content outside the cline-config block.")
    src = ROOT / args.profile / ".cline" / "skills"
    home = Path.home()
    project = Path(args.project).resolve() if args.project else None
    if not args.skip_codex:
        base = project or home / ".codex"
        skills_parent = (project / ".agents" / "skills") if project else home / ".agents" / "skills"
        sync_rules(args.profile, base, "Codex", args.dry_run)
        sync_skills(src, skills_parent, args.dry_run, "Codex")
        sync_agents(args.profile, base / ".codex" / "agents" if project else base / "agents", "codex", args.dry_run)
        remove_legacy_game_skills((project / ".codex" / "skills") if project else home / ".codex" / "skills", args.dry_run)
        sync_tracker(skills_parent, args.with_git_task_tracker, args.dry_run, "codex")
    if not args.skip_claude:
        base = project or home / ".claude"
        skills_parent = base / ".claude" / "skills" if project else base / "skills"
        sync_rules(args.profile, base, "Claude Code", args.dry_run)
        sync_skills(src, skills_parent, args.dry_run, "Claude Code")
        sync_agents(args.profile, base / ".claude" / "agents" if project else base / "agents", "claude", args.dry_run)
        sync_tracker(skills_parent, args.with_git_task_tracker, args.dry_run, "claude")
    if not args.skip_hermes:
        hroot = home / ".hermes"
        if args.hermes_profile:
            hroot = hroot / "profiles" / args.hermes_profile
            if not hroot.is_dir():
                raise ValueError(f"Hermes profile does not exist: {hroot}")
        if project:
            # AGENTS.md is shared with Codex/OpenCode; avoid competing generators.
            if args.skip_codex:
                sync_rules(args.profile, project, "Hermes", args.dry_run)
            else:
                note("Hermes reads the project AGENTS.md generated for Codex")
        skills_parent = hroot / "skills" / "cline-config"
        sync_skills(src, skills_parent, args.dry_run, "Hermes")
        hermes_core_skill(args.profile, hroot, args.dry_run)
        hermes_role_skill(args.profile, hroot, args.dry_run)
        remove_legacy_game_skills(hroot / "skills" / "game-development", args.dry_run)
        sync_tracker(skills_parent, args.with_git_task_tracker, args.dry_run, "hermes")


def server_entries():
    data = json.loads((ROOT / "mcp" / "cline_mcp_settings.template.json").read_text())
    return data["mcpServers"]


def converted(server, kind):
    cfg = {key: value for key, value in server.items() if key in ("command", "args", "env", "url")}
    if "env" in cfg:
        cfg["env"] = {k: v.replace("__CLINE_CONFIG_BUN_PATH__", str(Path.home() / ".bun" / "bin") + ":" + os.environ.get("PATH", "")) for k, v in cfg["env"].items()}
    if kind == "claude" and "url" in cfg:
        cfg["type"] = "http"
    if kind == "hermes":
        cfg["enabled"] = not server.get("disabled", False)
    if kind == "codex":
        cfg["enabled"] = not server.get("disabled", False)
    return cfg


def toml_scalar(value):
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return "[" + ", ".join(toml_scalar(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {toml_scalar(v)}" for k, v in value.items()) + " }"
    return json.dumps(value)


def merge_codex_mcp(path, servers, dry):
    original = path.read_text() if path.exists() else ""
    if (BEGIN in original) != (END in original):
        raise ValueError(f"broken managed MCP markers in {path}")
    outside = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), "", original, flags=re.S)
    known = tomllib.loads(outside).get("mcp_servers", {}) if outside.strip() else {}
    blocks = []
    for name, server in servers.items():
        if name in known:
            note(f"preserved personal Codex MCP server {name}")
            continue
        cfg = converted(server, "codex")
        blocks.append(f"[mcp_servers.{json.dumps(name)}]\n" + "\n".join(f"{k} = {toml_scalar(v)}" for k, v in cfg.items()))
    merged = outside.rstrip() + "\n\n" + BEGIN + "\n" + "\n\n".join(blocks) + "\n" + END + "\n"
    tomllib.loads(merged)
    write(path, merged, dry)


def merge_claude_mcp(path, servers, dry, project=False):
    data = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError(f"invalid Claude config root: {path}")
    entries = data.setdefault("mcpServers", {})
    for name, server in servers.items():
        if server.get("disabled"):
            continue  # Claude has no portable disabled field; opt-in is documented.
        if name in entries:
            note(f"preserved existing Claude MCP server {name}")
        else:
            entries[name] = converted(server, "claude")
    merged = json.dumps(data, indent=2) + "\n"
    if path.exists() and path.read_text() != merged and not dry:
        backup(path)
    write(path, merged, dry)


def merge_hermes_mcp(path, servers, dry):
    try:
        import yaml
    except ImportError as exc:
        raise ValueError("PyYAML is required to merge Hermes config.yaml") from exc
    data = yaml.safe_load(path.read_text()) if path.exists() else {}
    data = data or {}
    if not isinstance(data, dict):
        raise ValueError(f"invalid Hermes config root: {path}")
    entries = data.setdefault("mcp_servers", {})
    for name, server in servers.items():
        if name in entries:
            note(f"preserved existing Hermes MCP server {name}")
        else:
            entries[name] = converted(server, "hermes")
    merged = yaml.safe_dump(data, sort_keys=False)
    if path.exists() and path.read_text() != merged and not dry:
        backup(path)
    write(path, merged, dry)


def hermes_home(profile=None):
    """The Hermes home directory: $HERMES_HOME (as Hermes itself resolves it)
    or ~/.hermes, plus the profile subdirectory when given."""
    env_home = os.environ.get("HERMES_HOME", "").strip()
    root = Path(os.path.expanduser(env_home)) if env_home else Path.home() / ".hermes"
    if profile:
        root = root / "profiles" / profile
    return root


def mcp(args):
    servers = server_entries()
    home = Path.home()
    project = Path(args.project).resolve() if args.project else None
    if not args.skip_codex:
        merge_codex_mcp((project / ".codex" / "config.toml") if project else home / ".codex" / "config.toml", servers, args.dry_run)
    if not args.skip_claude:
        merge_claude_mcp((project / ".mcp.json") if project else home / ".claude.json", servers, args.dry_run, bool(project))
    if not args.skip_hermes and not project:
        merge_hermes_mcp(hermes_home(args.hermes_profile) / "config.yaml", servers, args.dry_run)


# Name of the managed custom_providers entry this pack writes per-model
# context limits into (Hermes route-matches on base_url; the name is only
# so re-runs and users can recognise the managed entry).
HERMES_MANAGED_PROVIDER_NAME = "cline-config-local-llm"
# Worst-case budget for the discovery subprocess: one request per distinct
# upstream backend (each bounded by --timeout) plus the main /models call.
DISCOVERY_SUBPROCESS_TIMEOUT = 120.0


def discover_model_limits(url, timeout=10.0):
    """Run model-discovery.py against *url*; {model: {context, output, source}}."""
    script = Path(__file__).resolve().parent / "model-discovery.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--url", url, "--timeout", str(timeout)],
            capture_output=True, text=True, timeout=DISCOVERY_SUBPROCESS_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(
            f"model discovery timed out after {DISCOVERY_SUBPROCESS_TIMEOUT:.0f}s: {exc}"
        ) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or f"exit {proc.returncode}"
        raise ValueError(f"model discovery failed: {detail}")
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"model discovery output unparseable: {exc}") from exc
    models = payload.get("models")
    return models if isinstance(models, dict) else {}


def normalize_route_base_url(base_url):
    """Faithful port of Hermes' hermes_cli/route_identity.normalize_route_base_url
    (verified against the installed Hermes, 2026-11): canonicalizes only
    proven-equivalent URL components — lowercases scheme and hostname, keeps
    the path (case and any /v1 prefix) intact, drops one trailing slash,
    omits default ports. Routes that differ in any other way are different
    routes, exactly as Hermes' _entries_for_route compares them. We re-
    implement instead of import so the pack stays Hermes-version-independent;
    if Hermes changes this function, re-port it (tests pin the semantics).
    """
    from urllib.parse import urlsplit, urlunsplit

    raw = str(base_url or "")
    if not raw:
        return ""
    if any(ord(char) <= 0x20 for char in raw):
        return raw
    had_query_delimiter = "?" in raw.split("#", 1)[0]
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname
        if not parsed.scheme or not hostname:
            return raw
        scheme = parsed.scheme.lower()
        if "%" in hostname:
            address, zone = hostname.split("%", 1)
            host = f"{address.lower()}%{zone}"
        else:
            host = hostname.lower()
        port = parsed.port
    except (TypeError, ValueError):
        return raw
    route_host = parsed.netloc.rsplit("@", 1)[-1]
    if route_host.startswith("[") or ":" in host:
        host = f"[{host}]"
    if port is not None and (scheme, port) not in {("http", 80), ("https", 443)}:
        host = f"{host}:{port}"
    if "@" in parsed.netloc:
        host = f"{parsed.netloc.rsplit('@', 1)[0]}@{host}"
    path = parsed.path
    if path.endswith("/") and not had_query_delimiter:
        path = path[:-1]
    normalized = urlunsplit((scheme, host, path, parsed.query, ""))
    if had_query_delimiter and not parsed.query:
        normalized += "?"
    return normalized


def merge_hermes_model_config(path, url, dry, timeout=10.0):
    """Refresh per-model context limits for the Hermes custom endpoint in *path*.

    Hermes resolution puts an explicit global model.context_length ahead of
    every detection path, so a stale global value pins every model the
    endpoint serves. This merge instead writes models.<id>.context_length
    into the custom_providers entry whose base_url matches the config's
    model.base_url (creating the entry when absent; the managed entry is
    named HERMES_MANAGED_PROVIDER_NAME) and removes the global override.
    Route identity follows Hermes' own normalization exactly: a trailing
    slash or a differently-cased host are equivalent, but /v1 vs bare root
    and path case are NOT. The rest of the file (api_key, default,
    base_url, mcp_servers, ...) is preserved; the file is backed up before
    an in-place change, like the MCP merge. The config is left untouched
    when its model.base_url does not match *url*, nothing is discoverable,
    or the file is malformed in a way we must not paper over (invalid YAML,
    a non-list custom_providers).
    """
    try:
        import yaml
    except ImportError as exc:
        raise ValueError("PyYAML is required to merge Hermes config.yaml") from exc
    with_ctx = {
        m: v["context"]
        for m, v in discover_model_limits(url, timeout).items()
        if isinstance(v, dict) and isinstance(v.get("context"), int) and v["context"] > 0
    }
    if not with_ctx:
        note(f"no per-model context discovered from {url} - {path} left untouched")
        return
    if path.exists():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            # PyYAML's exception text quotes the offending line, which can be
            # the api_key line - report only the position, never the content.
            line = exc.problem_mark.line + 1 if exc.problem_mark else None
            where = f" near line {line}" if line else ""
            raise ValueError(
                f"{path} is not parseable YAML{where} - left untouched"
            ) from None
    else:
        data = {}
    data = data or {}
    if not isinstance(data, dict):
        raise ValueError(f"invalid Hermes config root: {path}")
    model = data.get("model")
    model = model if isinstance(model, dict) else {}
    base_url = model.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        note(f"no model.base_url in {path} - leaving it untouched")
        return
    if normalize_route_base_url(base_url) != normalize_route_base_url(url):
        note(f"model.base_url ({base_url}) does not match {url} - leaving {path} untouched")
        return

    new_models = {m: {"context_length": ctx} for m, ctx in sorted(with_ctx.items())}
    entries = data.get("custom_providers")
    if entries is not None and not isinstance(entries, list):
        # A malformed value the user (or an old tool) left here: refusing to
        # touch the file is safer than silently replacing their data.
        raise ValueError(
            f"{path}: custom_providers is not a list - left untouched (fix the value manually)"
        )
    if entries is None:
        entries = []
        data["custom_providers"] = entries
    # A route entry is mergeable only when its models is a dict (or absent):
    # Hermes reads per-model overrides from entry.models.<id> dicts, and a
    # user's list-shaped models field means something else and is preserved.
    # The managed entry is installer-owned by contract, so a broken shape on
    # it is rebuilt rather than worked around.
    target = None
    target_is_managed = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if normalize_route_base_url(entry.get("base_url")) != normalize_route_base_url(base_url):
            continue
        if entry.get("name") != HERMES_MANAGED_PROVIDER_NAME:
            models = entry.get("models")
            if models is not None and not isinstance(models, dict):
                continue
        target = entry
        target_is_managed = entry.get("name") == HERMES_MANAGED_PROVIDER_NAME
        break
    if target is None:
        target = {
            "name": HERMES_MANAGED_PROVIDER_NAME,
            "base_url": base_url,
            "models": new_models,
        }
        entries.append(target)
        note(f"added managed custom_providers entry '{HERMES_MANAGED_PROVIDER_NAME}' for {base_url}")
    else:
        models = target.get("models")
        if not isinstance(models, dict):
            models = {}
            target["models"] = models
        for mid, mcfg in new_models.items():
            existing = models.get(mid)
            if isinstance(existing, dict):
                existing["context_length"] = mcfg["context_length"]
            else:
                models[mid] = mcfg
        if target_is_managed:
            # The managed entry mirrors this run's discovery: a model that no
            # longer resolves must not keep a stale installer-written
            # context_length (Hermes would prefer it over its own detection).
            # Installer-shaped rows are exactly {context_length: int}; rows a
            # user enriched with extra keys are kept as they are.
            for mid in [m for m in models if m not in new_models]:
                existing = models[mid]
                if isinstance(existing, dict) and set(existing) == {"context_length"}:
                    del models[mid]
                    note(f"dropped {mid} from the managed entry (no longer discoverable)")
        # A route entry without a name is dropped by Hermes' normalizer;
        # give one only when missing.
        if not target.get("name"):
            target["name"] = HERMES_MANAGED_PROVIDER_NAME

    # The global override wins over per-model values in Hermes, so it must
    # go once per-model values are in place.
    if "context_length" in model:
        del model["context_length"]
        note("removed global model.context_length (per-model values take over)")
    note("per-model context_length: "
         + ", ".join(f"{m}={c}" for m, c in sorted(with_ctx.items())))

    merged = yaml.safe_dump(data, sort_keys=False)
    if path.exists() and path.read_text(encoding="utf-8") != merged and not dry:
        backup(path)
    write(path, merged, dry)


def model_config(args):
    merge_hermes_model_config(
        hermes_home(args.hermes_profile) / "config.yaml",
        args.url, args.dry_run, timeout=args.timeout,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "mcp", "model-config"))
    parser.add_argument("--profile", choices=("full", "lite"), default="full")
    parser.add_argument("--project")
    parser.add_argument("--hermes-profile")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--skip-codex", action="store_true")
    parser.add_argument("--skip-claude", action="store_true")
    parser.add_argument("--skip-hermes", action="store_true")
    # Opt-in for the optional git-task-tracker skill (optional_skill.py owns
    # the target; without the flag an installer-owned copy is removed).
    parser.add_argument("--with-git-task-tracker", action="store_true")
    # model-config only; mirrors LLM_URL_DEFAULT in lib/install-common.sh.
    parser.add_argument("--url", default=os.environ.get("LLM_URL", "http://localhost:8000/v1"))
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()
    try:
        if args.action == "install":
            install(args)
        elif args.action == "mcp":
            mcp(args)
        else:
            model_config(args)
    except (ValueError, OSError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
