"""Install cline-config rules without replacing unrelated instructions."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BEGIN = b"<!-- cline-config:begin rules -->"
END = b"<!-- cline-config:end rules -->"
NATIVE_MARKER = b"<!-- cline-config:managed rule -->\n"
BLOCK_MARKER = re.compile(rb"(?m)^[ \t]*<!--[ \t]*cline-config:(?:begin|end)[ \t]+rules\b[^\r\n]*")
LEGACY_HEADER = re.compile(rb"(?m)^<!-- cline-config:(?:generated|managed) profile=")
FRONTMATTER = re.compile(rb"\A---\r?\n.*?^---\r?\n", re.M | re.S)

# Exact rule outputs from b202463, the last whole-file installer. The OpenCode
# hashes omit the generation date from the first line. Older or edited
# outputs cannot be distinguished from mixed-ownership files by their header.
LEGACY_BLOCK_DIGESTS = {
    "735cc625beef8054656471982a984047ca9e00bd613f80e7fe9558767a1211e4",  # full Claude Code
    "3c76618d641eea47aa628c34c86945540de32452982085d60d588811f8c7627d",  # full Codex
    "171df0197e7a88004a9b11ad7213917385cb5405da63058c6a9551e4ca4c9e08",  # full Hermes
    "ebd6a24adc1032322485a3e10ef4ab53b52044844f97c90245165a45df24df1c",  # full OpenCode
    "34192e83a81193e193e41d8e5cc641cf6607b7f982cf64a26ace4caa53cb4feb",  # lite Claude Code
    "154a170fbc722b4270f2d61464e11efa98a4ab3d598ad5ba28c1104bb414dcba",  # lite Codex
    "7209fe16b4df70f77600e3fb9a1362b1404575cc7d0713575a08dcb2194263f6",  # lite Hermes
    "abf650905e56699fa2df15a0133d83c41854524d059d9202e14244b413392f3a",  # lite OpenCode
}
LEGACY_NATIVE_DIGESTS = {
    Path("50-code-style-architecture.md"): {
        "37be28d6536d23606aa280ca3fb33afd3577c75ea677d586e07060c5076dd9a4",
    },
    Path("00-core-global.md"): {
        "14aac35c8e64190f990d13aeb1a4f402570c91e871c62ec7fc32dd41dd9a2f90",
    },
}


def note(message):
    print(f"  {message}")


@contextmanager
def rule_directory(path, dry):
    if dry:
        yield
        return
    path.mkdir(parents=True, exist_ok=True)
    # Serialize cooperating installers without creating a lock file among rules.
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def write_rule(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    fd, temp = tempfile.mkstemp(prefix=".cline-config-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents)
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def matches_legacy_block(contents):
    header, sep, body = contents.partition(b"\n")
    if header.startswith(b"<!-- cline-config:generated profile="):
        header = re.sub(rb" on \d{4}-\d{2}-\d{2} -->$", b" -->", header)
    return hashlib.sha256(header + sep + body).hexdigest() in LEGACY_BLOCK_DIGESTS


def sync_rule_block(path, content, dry):
    """Append or replace a single block; keep all other bytes in place."""
    with rule_directory(path.parent, dry):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            note(f"{path}: not a regular rule file; left untouched")
            return
        original = path.read_bytes() if path.exists() else b""
        # A byte-order mark, if present, belongs to the file rather than the block.
        bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
        existing = original[len(bom):]
        markers = list(BLOCK_MARKER.finditer(existing))
        legacy = False
        if markers:
            if [marker.group() for marker in markers] != [BEGIN, END]:
                note(f"{path}: malformed or duplicate cline-config rule markers; left untouched")
                return
            start, finish = markers
            newline = b"\r\n" if existing[start.end():].startswith(b"\r\n") else b"\n"
            prefix, suffix = existing[:start.start()], existing[finish.end():]
            action = "update cline-config rule block in"
        elif LEGACY_HEADER.search(existing):
            if not matches_legacy_block(existing):
                note(f"{path}: legacy cline-config rule boundary is unknown; left untouched "
                     "(mark only the generated section with the begin/end rules comments, then reinstall)")
                return
            prefix, suffix, newline = b"", b"\n", b"\n"
            legacy = True
            action = "back up and migrate legacy cline-config rules in"
        else:
            newline = b"\r\n" if existing.partition(b"\n")[0].endswith(b"\r") else b"\n"
            prefix, suffix = existing, newline
            if prefix and not prefix.endswith(newline * 2):
                prefix += newline if prefix.endswith(newline) else newline * 2
            action = "append cline-config rule block to" if existing else "create"

        body = content.encode("utf-8").rstrip(b"\n").replace(b"\n", newline)
        updated = bom + prefix + newline.join((BEGIN, body, END)) + suffix
        if updated == original:
            note(f"unchanged {path}")
            return
        note(("[dry-run] " if dry else "") + f"{action} {path}")
        if dry:
            return
        if legacy:
            fd, backup = tempfile.mkstemp(prefix=path.name + ".bak-", dir=path.parent)
            os.close(fd)
            shutil.copy2(path, backup)
            note(f"backed up {path} -> {backup}")
        write_rule(path, updated)


def native_rule_sources(root):
    return {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and path.suffix in (".md", ".txt")
    }


def native_marker_offset(contents):
    frontmatter = FRONTMATTER.match(contents)
    return frontmatter.end() if frontmatter else 0


def sync_cline_rules(profile, destination, dry):
    """Mark each native rule individually so profile changes prune only our files."""
    sources = {name: native_rule_sources(ROOT / name / ".clinerules") for name in ("full", "lite")}
    selected = sources[profile]
    legacy_digests = {path: set(digests) for path, digests in LEGACY_NATIVE_DIGESTS.items()}
    for rules in sources.values():
        for path, contents in rules.items():
            legacy_digests.setdefault(path, set()).add(hashlib.sha256(contents).hexdigest())

    def owns(relative, contents):
        return (contents.startswith(NATIVE_MARKER, native_marker_offset(contents))
                or hashlib.sha256(contents).hexdigest() in legacy_digests.get(relative, ()))

    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        note(f"{destination}: not a regular Cline rules directory; left untouched")
        return
    with rule_directory(destination, dry):
        for relative, contents in sorted(selected.items()):
            target = destination / relative
            parents = list(relative.parents)[:-1]  # do not include the rules root
            if (target.is_symlink()
                    or any((destination / parent).is_symlink() for parent in parents)
                    or any((destination / parent).is_file() for parent in parents)
                    or (target.exists() and not target.is_file())):
                note(f"preserved unowned Cline rule path {target}")
                continue
            existing = target.read_bytes() if target.is_file() else None
            if existing is not None and not owns(relative, existing):
                note(f"preserved unowned Cline rule {target}")
                continue
            offset = native_marker_offset(contents)
            updated = contents[:offset] + NATIVE_MARKER + contents[offset:]
            if existing != updated:
                note(("[dry-run] " if dry else "") + f"install Cline rule {target}")
                if not dry:
                    write_rule(target, updated)

        for target in sorted(destination.rglob("*")):
            if target.is_symlink() or not target.is_file() or target.suffix not in (".md", ".txt"):
                continue
            relative = target.relative_to(destination)
            if relative not in selected and owns(relative, target.read_bytes()):
                note(("[dry-run] " if dry else "") + f"remove stale cline-config rule {target}")
                if not dry:
                    target.unlink()


def render_opencode(profile):
    rules = ROOT / profile / ".clinerules"
    files = sorted(p for p in rules.iterdir() if p.is_file() and p.suffix in (".md", ".txt"))
    for directory in sorted(p for p in rules.iterdir() if p.is_dir()):
        files.extend(sorted(p for p in directory.iterdir() if p.is_file() and p.suffix in (".md", ".txt")))
    if not files:
        raise ValueError(f"no rule files found under {rules}")

    parts = [
        f"<!-- cline-config:managed profile={profile} tool=OpenCode -->",
        f"# Global rules — cline-config profile `{profile}`",
        "This section is generated from the profile's `.clinerules/` directory. "
        "Edit the profile source and reinstall to change these rules.",
    ]
    for rule in files:
        relative = rule.relative_to(rules).as_posix()
        raw = rule.read_bytes()
        frontmatter = FRONTMATTER.match(raw)
        body = raw
        if frontmatter:
            header = raw[:frontmatter.end()].decode("utf-8")
            paths = []
            in_paths = False
            for line in header.splitlines():
                text = line.strip()
                if text.startswith("paths:"):
                    in_paths = True
                    inline = text.split(":", 1)[1].strip()
                    if inline:
                        paths.append(inline.strip("'\""))
                elif in_paths and text.startswith("- "):
                    paths.append(text[2:].strip().strip("'\""))
                elif in_paths and (text.startswith("#") or ":" in text):
                    in_paths = False
            body = raw[frontmatter.end():].lstrip(b"\r\n")
            if paths:
                parts.append(f"<!-- source: {relative} — path-gated in Cline -->")
                parts.append("> **Context-dependent section.** Apply the rules below only when the current "
                             "work touches files, paths, or topics matching: "
                             + ", ".join(f"`{path}`" for path in paths) + ".")
            else:
                parts.append(f"<!-- source: {relative} (Cline frontmatter stripped) -->")
        else:
            parts.append(f"<!-- source: {relative} -->")
        parts.append(body.decode("utf-8").rstrip("\r\n"))
    return "\n\n".join(parts) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tool", choices=("cline", "opencode"))
    parser.add_argument("profile", choices=("full", "lite"))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.tool == "cline":
        sync_cline_rules(args.profile, args.destination, args.dry_run)
    else:
        sync_rule_block(args.destination, render_opencode(args.profile), args.dry_run)


if __name__ == "__main__":
    main()
