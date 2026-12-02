import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_servers import FakeServer, ShiftingModelsServer

ROOT = Path(__file__).resolve().parents[1]
MULTITOOL = ROOT / "bin" / "lib" / "multitool.py"
MANAGED_NAME = "cline-config-local-llm"


def run_multitool(env, *args):
    return subprocess.run(
        [sys.executable, str(MULTITOOL), *args],
        env=env, capture_output=True, text=True, timeout=90,
    )


class HermesModelConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hermes_home = Path(self.temp.name) / ".hermes"
        self.hermes_home.mkdir()
        self.config = self.hermes_home / "config.yaml"
        self.env = dict(os.environ, HOME=str(Path(self.temp.name)),
                        HERMES_HOME=str(self.hermes_home))
        self.env.pop("LLM_URL", None)  # the action takes an explicit --url
        # Direct server reporting two model contexts.
        self.srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "q-a", "max_model_len": 327680},
                {"id": "q-b", "max_model_len": 200000},
            ]},
        })
        self.addCleanup(self.srv.close)
        self.url = self.srv.v1

    def write_config(self, text):
        self.config.write_text(text)
        return text

    def load(self):
        return yaml.safe_load(self.config.read_text(encoding="utf-8"))

    def invoke(self, *extra):
        return run_multitool(self.env, "model-config", "--url", self.url, *extra)

    def test_per_model_limits_written_and_global_removed(self):
        self.write_config(f"""
_config_version: 54
model:
  default: q-a
  provider: custom
  base_url: {self.url}
  api_key: sk-test-secret-123
  context_length: 200000
mcp_servers:
  local-playwright:
    command: custom
""")
        original = self.config.read_text()
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = self.load()
        # The rest of the file survives, secret included.
        self.assertEqual("q-a", data["model"]["default"])
        self.assertEqual("custom", data["model"]["provider"])
        self.assertEqual(self.url, data["model"]["base_url"])
        self.assertEqual("sk-test-secret-123", data["model"]["api_key"])
        self.assertEqual({"command": "custom"}, data["mcp_servers"]["local-playwright"])
        # The stale global override is gone; per-model values take over.
        self.assertNotIn("context_length", data["model"])
        entries = data["custom_providers"]
        self.assertEqual(1, len(entries))
        entry = entries[0]
        self.assertEqual(MANAGED_NAME, entry["name"])
        self.assertEqual(self.url, entry["base_url"])
        self.assertEqual(
            {"q-a": {"context_length": 327680},
             "q-b": {"context_length": 200000}},
            entry["models"],
        )
        # Backed up before the in-place change.
        backups = list(self.hermes_home.glob("config.yaml.bak-*"))
        self.assertEqual(1, len(backups))
        self.assertEqual(original, backups[0].read_text())

    def test_rerun_is_idempotent_without_new_backup(self):
        self.write_config(f"model:\n  base_url: {self.url}\n  context_length: 200000\n")
        self.invoke()
        first = self.config.read_text()
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("unchanged", proc.stdout)
        self.assertEqual(first, self.config.read_text())
        self.assertEqual(1, len(list(self.hermes_home.glob("config.yaml.bak-*"))))

    def test_base_url_mismatch_leaves_config_untouched(self):
        other = FakeServer({
            "/v1/models": {"data": [{"id": "q-a", "max_model_len": 327680}]},
        })
        self.addCleanup(other.close)
        original = self.write_config(f"""
model:
  default: q-a
  base_url: {other.v1}
  api_key: sk-keep-me
  context_length: 200000
""")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("does not match", proc.stdout)
        self.assertEqual(original, self.config.read_text())
        self.assertEqual(0, len(list(self.hermes_home.glob("config.yaml.bak-*"))))

    def test_no_model_block_leaves_config_untouched(self):
        original = self.write_config("terminal:\n  timeout: 180\n")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("no model.base_url", proc.stdout)
        self.assertEqual(original, self.config.read_text())

    def test_trailing_slash_is_the_same_route(self):
        # One trailing slash is normalized away, like Hermes does.
        self.write_config(f"model:\n  default: q-a\n  base_url: {self.url}/\n  context_length: 200000\n")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = self.load()
        self.assertNotIn("context_length", data["model"])
        self.assertEqual(327680, data["custom_providers"][0]["models"]["q-a"]["context_length"])

    def test_bare_root_and_v1_are_distinct_routes(self):
        # Hermes' route identity keeps the path (incl. /v1) intact: a config
        # whose model talks to the bare root must NOT be refreshed from a
        # /v1 discovery URL - different routes, possibly different servers.
        self.write_config(f"model:\n  default: q-a\n  base_url: {self.srv.root}\n  context_length: 200000\n")
        original = self.config.read_text()
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("does not match", proc.stdout)
        self.assertEqual(original, self.config.read_text())

    def test_path_case_is_part_of_the_route(self):
        # An entry whose path differs only in case is a different route for
        # Hermes (paths are case-sensitive) and must not be merged into.
        self.write_config(f"""
model:
  default: q-a
  base_url: {self.url}
  context_length: 200000
custom_providers:
  - name: v1-uppercase
    base_url: {self.srv.root}/V1
""")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = self.load()
        entries = data["custom_providers"]
        self.assertEqual(2, len(entries))
        by_name = {e["name"]: e for e in entries}
        self.assertNotIn("models", by_name["v1-uppercase"])
        self.assertEqual(MANAGED_NAME, by_name[MANAGED_NAME]["name"])
        self.assertEqual(327680, by_name[MANAGED_NAME]["models"]["q-a"]["context_length"])
        self.assertNotIn("context_length", data["model"])

    def test_user_list_models_are_preserved(self):
        # A user entry whose models is a LIST (a different Hermes shape) is
        # left exactly as is; the per-model values go to the managed entry.
        self.write_config(f"""
model:
  default: q-a
  base_url: {self.url}
  context_length: 200000
custom_providers:
  - name: my-filter
    base_url: {self.url}
    models:
      - q-a
      - other-model
""")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = self.load()
        entries = data["custom_providers"]
        self.assertEqual(2, len(entries))
        by_name = {e["name"]: e for e in entries}
        self.assertEqual(["q-a", "other-model"], by_name["my-filter"]["models"])
        self.assertEqual(327680, by_name[MANAGED_NAME]["models"]["q-a"]["context_length"])
        self.assertNotIn("context_length", data["model"])

    def test_non_list_custom_providers_is_refused(self):
        original = self.write_config(f"model:\n  base_url: {self.url}\n  context_length: 200000\ncustom_providers: not-a-list\n")
        proc = self.invoke()
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("not a list", proc.stderr)
        self.assertEqual(original, self.config.read_text())
        self.assertEqual(0, len(list(self.hermes_home.glob("config.yaml.bak-*"))))

    def test_invalid_yaml_error_does_not_leak_api_key(self):
        # A hand-edit that breaks YAML near the secret (a tab in indentation
        # is a classic): PyYAML's own error quotes the offending line, and an
        # uncaught traceback would put the key on stderr. The merge must
        # report only the position.
        secret = "sk-super-secret-456"
        self.write_config(
            f"model:\n  base_url: {self.url}\n  context_length: 200000\n"
            f"\tapi_key: {secret}\n"
        )
        original = self.config.read_text()
        proc = self.invoke()
        self.assertNotEqual(0, proc.returncode)
        self.assertNotIn(secret, proc.stderr)
        self.assertNotIn(secret, proc.stdout)
        self.assertIn("not parseable YAML", proc.stderr)
        self.assertEqual(original, self.config.read_text())

    def test_user_entry_for_same_route_is_merged_not_duplicated(self):
        self.write_config(f"""
model:
  default: q-a
  base_url: {self.url}
  api_key: sk-from-model-block
  context_length: 200000
custom_providers:
  - name: my-proxy
    base_url: {self.url}
    api_key: sk-user-secret
    models:
      q-a: {{}}
      other-model:
        context_length: 1111
""")
        proc = self.invoke()
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = self.load()
        entries = data["custom_providers"]
        self.assertEqual(1, len(entries), "no duplicate entry for the same route")
        entry = entries[0]
        self.assertEqual("my-proxy", entry["name"])
        self.assertEqual("sk-user-secret", entry["api_key"])
        self.assertEqual(327680, entry["models"]["q-a"]["context_length"])
        self.assertEqual(1111, entry["models"]["other-model"]["context_length"])
        self.assertNotIn("context_length", data["model"])
        self.assertEqual("sk-from-model-block", data["model"]["api_key"])

    def test_dry_run_writes_nothing(self):
        original = self.write_config(f"model:\n  base_url: {self.url}\n  context_length: 200000\n")
        proc = self.invoke("--dry-run")
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertEqual(original, self.config.read_text())
        self.assertEqual(0, len(list(self.hermes_home.glob("config.yaml.bak-*"))))

    def test_nothing_discoverable_leaves_config_untouched(self):
        # Router-like server: no context fields, no /model/info.
        router = FakeServer({
            "/v1/models": {"data": [{"id": "q-a"}, {"id": "q-b"}]},
        })
        self.addCleanup(router.close)
        original = self.write_config(
            f"model:\n  base_url: {router.v1}\n  context_length: 200000\n"
        )
        proc = run_multitool(self.env, "model-config", "--url", router.v1)
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertIn("left untouched", proc.stdout)
        self.assertEqual(original, self.config.read_text())

    def test_profile_path_is_used_when_given(self):
        # Profiles live inside the Hermes home, mirroring Hermes itself.
        profile_home = self.hermes_home / "profiles" / "grok"
        profile_home.mkdir(parents=True)
        profile_config = profile_home / "config.yaml"
        profile_config.write_text(f"model:\n  base_url: {self.url}\n  context_length: 200000\n")
        proc = run_multitool(self.env, "model-config", "--url", self.url,
                             "--hermes-profile", "grok")
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = yaml.safe_load(profile_config.read_text())
        self.assertNotIn("context_length", data["model"])
        self.assertFalse(self.config.exists())

    def test_unreachable_server_fails_hard(self):
        self.write_config(f"model:\n  base_url: {self.url}\n  context_length: 200000\n")
        original = self.config.read_text()
        env = dict(self.env)
        proc = run_multitool(env, "model-config", "--url", "http://127.0.0.1:1/v1",
                             "--timeout", "2")
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("model discovery failed", proc.stderr)
        self.assertEqual(original, self.config.read_text())

    def test_stale_managed_model_is_pruned_on_next_run(self):
        # The managed entry mirrors discovery: a model that stops resolving
        # must not keep a stale installer-written context_length (Hermes
        # would prefer it over its own detection), and a model that keeps
        # resolving gets its refreshed value.
        shifting = ShiftingModelsServer([
            {"data": [
                {"id": "q-a", "max_model_len": 327680},
                {"id": "q-b", "max_model_len": 200000},
            ]},
            {"data": [
                {"id": "q-a", "max_model_len": 300000},
            ]},
        ])
        self.addCleanup(shifting.close)
        env = dict(self.env)
        self.write_config(
            f"model:\n  default: q-a\n  base_url: {shifting.v1}\n  context_length: 200000\n"
        )
        proc = run_multitool(env, "model-config", "--url", shifting.v1)
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        entry = self.load()["custom_providers"][0]
        self.assertEqual(
            {"q-a": {"context_length": 327680},
             "q-b": {"context_length": 200000}},
            entry["models"],
        )
        proc = run_multitool(env, "model-config", "--url", shifting.v1)
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        entry = self.load()["custom_providers"][0]
        self.assertEqual({"q-a": {"context_length": 300000}}, entry["models"])
        self.assertIn("dropped q-b", proc.stdout)

    def test_best_effort_refresh_targets_the_selected_profile(self):
        # install-full/lite with --hermes-profile must refresh that
        # profile's config, not the default one. Drives the real
        # refresh_hermes_model_config_best_effort() from install-common.sh.
        profile_dir = self.hermes_home / "profiles" / "grok"
        profile_dir.mkdir(parents=True)
        (profile_dir / "config.yaml").write_text(
            f"model:\n  base_url: {self.url}\n  context_length: 200000\n"
        )
        default_original = self.write_config(
            f"model:\n  base_url: {self.url}\n  context_length: 200000\n"
        )
        env = dict(self.env, LLM_URL=self.url, HERMES_HOME=str(self.hermes_home))
        proc = subprocess.run(
            ["bash", "-c",
             "source bin/lib/install-common.sh; refresh_hermes_model_config_best_effort 0 grok"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        data = yaml.safe_load((profile_dir / "config.yaml").read_text())
        self.assertNotIn("context_length", data["model"])
        self.assertEqual(327680, data["custom_providers"][0]["models"]["q-a"]["context_length"])
        # The default config is untouched.
        self.assertEqual(default_original, self.config.read_text())


if __name__ == "__main__":
    unittest.main()
