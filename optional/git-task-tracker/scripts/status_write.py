"""Frontmatter delivery-status writer for the git task tracker.

Pure renderer: record bytes with the tracking section updated via
``tracking.render_update`` (one row: previous ``record.delivery_raw``
-> ``transition.persisted``), the top frontmatter ``delivery_status``
scalar replaced in place (spacing/quotes/ending preserved, ASCII only),
and on a differing ``transition.schema_version`` (v1 -> v2) schema 2 +
``release_required: true|false`` inserted before the closing ``---``.

``split_lines``/``replace_value`` are the shared flat-line scalar-editing
helpers (lossless line tails; in-place scalar swap keeping spacing and
quotes), also used by ``author_lifecycle``.
"""

import re
import records
import tracking
from workspace import TrackerError

_LINE_RE = re.compile(r"([^\n]*)(\r?\n|$)")


def split_lines(text):
    """[(logical, tail)]: tail is the exact line ending; join is lossless."""
    out = []
    for logical, tail in _LINE_RE.findall(text):
        if logical.endswith("\r"):
            logical, tail = logical[:-1], "\r" + tail
        out.append((logical, tail))
    return out


def replace_value(entry, new):
    """Swap a flat ``key: value`` scalar, keeping spacing and quotes."""
    logical, tail = entry
    key, _, rest = logical.partition(":")
    lead = rest[:len(rest) - len(rest.lstrip(" \t"))]
    core, trail = rest.strip(" \t"), rest[len(rest.rstrip(" \t")):]
    if len(core) >= 2 and core[0] == core[-1] and core[0] in ("'", '"'):
        new = core[0] + new + core[0]
    return key + ":" + lead + new + trail, tail


def render_status(record, transition, fields, *, timestamp, actor, reason):
    """Render the record bytes for one approved transition."""
    path = record.path
    if not transition.persisted.isascii():
        raise TrackerError(f"{path}: delivery status must be ASCII")
    upgraded = transition.schema_version != record.schema_version
    data = tracking.render_update(
        record, fields, timestamp=timestamp, previous=record.delivery_raw,
        target=transition.persisted, actor=actor, reason=reason)
    entries = split_lines(data.decode("utf-8"))
    end = next((i for i in range(1, len(entries))
                if entries[i][0] == "---"), None)
    if end is None:
        raise TrackerError(f"{path}: malformed YAML frontmatter block")
    hits = [i for i in range(1, end)
            if entries[i][0].startswith("delivery_status:")]
    if len(hits) != 1:
        raise TrackerError(f"{path}: expected one frontmatter "
                           "'delivery_status' line")
    entries[hits[0]] = replace_value(entries[hits[0]], transition.persisted)
    if upgraded:
        hits = [i for i in range(1, end)
                if entries[i][0].startswith("requirements_schema_version:")]
        if (len(hits) != 1
                or entries[hits[0]][0].split(":", 1)[1].strip() != "1"):
            raise TrackerError(f"{path}: frontmatter must declare bare "
                               "'requirements_schema_version: 1'")
        entries[hits[0]] = replace_value(entries[hits[0]], "2")
        flag = transition.release_required
        if flag is None:
            raise TrackerError(f"{path}: upgrade requires release_required")
        eol = entries[end][1] or (entries[end - 1][1] if end > 1 else "\n")
        entries.insert(end, ("release_required: " + str(flag).lower(), eol))
    data = "".join(logical + tail for logical, tail in entries).encode("utf-8")
    result = records.parse_record(record.path, data)
    expected = (transition.release_required if upgraded
                else record.release_required)
    if (any(getattr(result, key) != getattr(record, key) for key in
            ("path kind record_id requirements_status parent depends_on "
             "tracker_number title").split())
            or result.schema_version != transition.schema_version
            or result.release_required is not expected
            or result.delivery_normalized != transition.target):
        raise TrackerError(f"{path}: rendered record does not match the "
                           "approved transition")
    return data
