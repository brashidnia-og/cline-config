#!/usr/bin/env bash
# Refresh the per-model context limits in the global Hermes config
# (~/.hermes/config.yaml) from the local OpenAI-compatible model server.
#
# Hermes resolution puts an explicit global model.context_length ahead of
# every detection path, so a stale global value pins every model the
# endpoint serves. Instead this script writes per-model context_length
# values into the custom_providers entry matching the config's
# model.base_url and removes the stale global value. Everything else in
# the file (api_key, default, base_url, ...) is preserved and the file is
# backed up to config.yaml.bak-<timestamp> before the first in-place
# change.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/install-common.sh
source "${SCRIPT_DIR}/lib/install-common.sh"

usage_hermes_model_config() {
  cat <<EOF
Usage: install-hermes-model-config.sh [options]

Refresh the per-model context limits of the global Hermes config
(\${HERMES_HOME:-~/.hermes}/config.yaml) from the local OpenAI-compatible
model server.

Contexts are discovered from \$LLM_URL (default: ${LLM_URL_DEFAULT}): the
server's /models context fields, or - for routers such as LiteLLM - the
upstream backends it forwards to (a model served by several upstreams
gets the smallest of their limits). Models without a discoverable
context are left to Hermes' own detection.

The values go into the custom_providers entry matching the config's
model.base_url (created when absent; named "cline-config-local-llm").
The global model.context_length is removed, because Hermes would let it
pin every model to one stale value; the rest of the file (api_key,
default, base_url, ...) is preserved and the file is backed up before
the first in-place change.

Options:
  -h, --help          Show this help
  -n, --dry-run       Discover and print what would change without writing
      --url URL       Use URL as LLM_URL for this run (overrides the environment)
      --hermes-profile ID  Target \${HERMES_HOME:-~/.hermes}/profiles/<ID>/config.yaml

Environment:
  LLM_URL             Base URL of the OpenAI-compatible server
                      (default: ${LLM_URL_DEFAULT})
  HERMES_HOME         Hermes home directory (default: ~/.hermes)

Notes:
  * The config is only touched when its model.base_url matches \$LLM_URL
    (a trailing /v1 is ignored when comparing).
  * Re-runs update the same managed entry in place; no new backup is
    made while the file is unchanged.
  * install-full.sh / install-lite.sh run this script as a best-effort
    step (skipped with --skip-hermes); if the LLM server is unreachable
    they warn and continue. Run this script directly for a hard-failing
    refresh.
EOF
}

dry_run=0
LLM_URL="${LLM_URL:-${LLM_URL_DEFAULT}}"
hermes_profile=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage_hermes_model_config
      exit 0
      ;;
    -n|--dry-run)
      dry_run=1
      shift
      ;;
    --url)
      [[ $# -ge 2 ]] || die "--url requires a value"
      LLM_URL="$2"
      shift 2
      ;;
    --hermes-profile)
      [[ $# -ge 2 ]] || die "--hermes-profile requires an ID"
      hermes_profile="$2"
      shift 2
      ;;
    *)
      die "unknown option: $1 (try --help)"
      ;;
  esac
done

args=(model-config --url "$LLM_URL")
[[ "$dry_run" == "1" ]] && args+=(--dry-run)
[[ -n "$hermes_profile" ]] && args+=(--hermes-profile "$hermes_profile")
python3 "${SCRIPT_DIR}/lib/multitool.py" "${args[@]}"
