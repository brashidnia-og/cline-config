#!/usr/bin/env python3
"""Discover per-model token limits from an OpenAI-compatible model server.

Answers one question for install-opencode-config.sh and
install-hermes-model-config.sh: "what is the max context of each model the
server at $LLM_URL actually serves?" The answer is written as JSON on
stdout:

  {"models": {
      "<model-id>": {"context": <int|null>, "output": <int|null>,
                     "source": "direct"|"upstream"|"none"}, ...}}

Two server shapes are handled:

1. Direct servers (vLLM, xenithium, llama.cpp, LM Studio, ...): their
   /models entries carry the limit themselves (vLLM and xenithium report
   "max_model_len"; other servers use "context_length", "context_window",
   ...). The value is used as-is (source "direct").

2. Routers (LiteLLM): the forwarded /models carries only model ids. We
   then query the router's /model/info endpoint, which maps each public
   model name to its upstream (litellm_params.api_base + litellm_params
   .model), and ask those upstreams' /models endpoints for the limit.
   A public model with several upstreams (load balancing or fallback)
   gets the MINIMUM of their limits: a client must not believe a window
   that any serving backend would reject (source "upstream").

Stdlib only. Exit codes:
  0  /models reachable (limits may still be null — the caller decides)
  2  endpoint unreachable or HTTP error, or a usage error
  3  response shape unparseable

Every per-backend failure is swallowed: this is best-effort discovery,
and a missing value must never break an install.
"""

import json
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

# Ordered by specificity: when a server reports several of these, the
# first match wins. Mirrors (a subset of) the keys Hermes'
# agent/model_metadata.py accepts from endpoint metadata.
CONTEXT_KEYS = (
    "max_model_len",
    "max_context_length",
    "context_length",
    "context_window",
    "context_size",
    "max_sequence_length",
    "max_seq_len",
    "n_ctx",
    "max_input_tokens",
)
OUTPUT_KEYS = (
    "max_output_tokens",
    "max_output_len",
    "max_completion_tokens",
)
# Plausibility window for a model context (Hermes uses the same bounds).
MIN_CTX = 1024
MAX_CTX = 10_000_000


def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _as_positive_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value > 0 else None
    if isinstance(value, str):
        if re.fullmatch(r"\d+", value.strip()):
            ivalue = int(value.strip())
            return ivalue if ivalue > 0 else None
    return None


def context_of(entry):
    """First plausible context-length value on a /models entry, else None."""
    if not isinstance(entry, dict):
        return None
    for key in CONTEXT_KEYS:
        value = _as_positive_int(entry.get(key))
        if value is not None and MIN_CTX <= value <= MAX_CTX:
            return value
    return None


def output_of(entry):
    """First output-cap value on a /models entry, else None."""
    if not isinstance(entry, dict):
        return None
    for key in OUTPUT_KEYS:
        value = _as_positive_int(entry.get(key))
        if value is not None:
            return value
    return None


def model_list(payload):
    """Accept the OpenAI shape ({"data": [...]}) or a bare list."""
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return payload["data"]
    if isinstance(payload, list):
        return payload
    raise ValueError("expected a list, or an object with a 'data' list")


def model_id(entry):
    if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
        return entry["id"]
    return None


def _upstream_catalog(api_base, timeout):
    """{served-id: (context, output)} from one upstream backend, else {}."""
    result = {}
    try:
        payload = _get_json(api_base + "/models", timeout)
    except Exception:
        return result
    try:
        entries = model_list(payload)
    except ValueError:
        return result
    for entry in entries:
        mid = model_id(entry)
        if mid is None:
            continue
        ctx = context_of(entry)
        if ctx is not None:
            result[mid] = (ctx, output_of(entry))
    return result


def _litellm_upstream_limits(base, timeout):
    """{public-model: [(context, output), ...]} via a LiteLLM router.

    Tries <base>/model/info and (when base ends in /v1) the bare server
    root. Returns {} for non-LiteLLM routers (404) or any failure.
    """
    roots = [base]
    if base.endswith("/v1"):
        roots.insert(0, base[: -len("/v1")])
    for root in roots:
        try:
            payload = _get_json(root + "/model/info", timeout)
        except Exception:
            continue
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            continue
        refs = {}  # public model -> set of (api_base, served id)
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("model_name")
            params = item.get("litellm_params")
            params = params if isinstance(params, dict) else {}
            api_base = params.get("api_base")
            model = params.get("model")
            if not (
                isinstance(name, str) and name
                and isinstance(api_base, str) and api_base
                and isinstance(model, str) and model
            ):
                continue
            served = model.split("/", 1)[1] if "/" in model else model
            refs.setdefault(name, set()).add((api_base.rstrip("/"), served))
        if not refs:
            continue  # this root is a router with an empty catalog; try the next

        upstream_cache = {}

        def upstream_models(api_base):
            if api_base not in upstream_cache:
                upstream_cache[api_base] = _upstream_catalog(api_base, timeout)
            return upstream_cache[api_base]

        found = {}
        for name, ref_set in refs.items():
            values = []
            for api_base, served in sorted(ref_set):
                hit = upstream_models(api_base).get(served)
                if hit is not None:
                    values.append(hit)
            # Publish only when EVERY upstream of the alias resolved: a min
            # over a subset could exceed the window of a backend that could
            # not be inspected (which might still serve the alias).
            if values and len(values) == len(ref_set):
                found[name] = values
        return found
    return {}


def main():
    url = ""
    timeout = 10.0
    i = 0
    args = sys.argv[1:]
    while i < len(args):
        arg = args[i]
        if arg == "--url":
            i += 1
            if i >= len(args):
                sys.stderr.write("error: --url requires a value\n")
                return 2
            url = args[i]
        elif arg == "--timeout":
            i += 1
            if i >= len(args):
                return 2
            try:
                timeout = float(args[i])
            except ValueError:
                timeout = 10.0
        else:
            sys.stderr.write("error: unknown option: %s (try --help)\n" % arg)
            return 2
        i += 1
    if not url:
        sys.stderr.write("error: --url is required\n")
        return 2
    base = url.rstrip("/")

    try:
        payload = _get_json(base + "/models", timeout)
    except urllib.error.HTTPError as e:
        sys.stderr.write("error: HTTP %s from %s/models\n" % (e.code, base))
        return 2
    except Exception as e:
        sys.stderr.write("error: cannot reach %s/models (%s: %s)\n" % (base, e.__class__.__name__, e))
        return 2
    try:
        entries = model_list(payload)
    except ValueError as e:
        sys.stderr.write("error: unexpected response shape from %s/models (%s)\n" % (base, e))
        return 3

    models = {}
    for entry in entries:
        mid = model_id(entry)
        if mid is None or mid in models:
            continue
        ctx = context_of(entry)
        models[mid] = {
            "context": ctx,
            "output": output_of(entry),
            "source": "direct" if ctx is not None else "none",
        }

    if models and any(m["context"] is None for m in models.values()):
        # At least one model carries no direct limit: this may be a router
        # (LiteLLM's /models often lists bare ids). Ask the router where each
        # model is served, then ask those backends. A mixed catalog (some
        # models self-reporting, some not) also resolves the unreported ones
        # this way; direct values already found are kept as-is.
        upstream = _litellm_upstream_limits(base, timeout)
        for mid, entry in models.items():
            values = upstream.get(mid)
            if not values:
                continue
            entry["context"] = min(v[0] for v in values)
            outputs = [v[1] for v in values if v[1] is not None]
            if outputs:
                entry["output"] = min(outputs)
            entry["source"] = "upstream"

    print(json.dumps({"models": models}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
