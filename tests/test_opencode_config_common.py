import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_servers import FakeServer, FlakyModelsServer

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "install-opencode-config.sh"

USER_FILE = """// a personal comment that must survive
{
  "$schema": "https://opencode.ai/config.json",
  "theme": "dark",
  "provider": {
    "local-llm": {
      "name": "old name",
      "options": {
        "baseURL": "http://stale:9999/v1"
      }
    },
    "anthropic": {
      "npm": "@ai-sdk/anthropic"
    }
  }
}
"""


def parse_jsonc(path):
    """Parse the generated/opencode config: this script only ever writes
    whole-line // comments, so a line filter is sufficient for tests."""
    text = path.read_text(encoding="utf-8")
    lines = [l for l in text.splitlines() if not l.strip().startswith("//")]
    return json.loads("\n".join(lines))


class OpencodeConfigScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.oc_dir = Path(self.temp.name) / "oc"
        self.config = self.oc_dir / "opencode.jsonc"
        self.env = dict(os.environ, OPENCODE_CONFIG_DIR=str(self.oc_dir))
        # Direct server: two models report a context, one does not.
        self.srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "q-intel", "max_model_len": 327680},
                {"id": "q-nvidia", "max_model_len": 200000},
                {"id": "q-plain"},
            ]},
        })
        self.addCleanup(self.srv.close)
        self.url = self.srv.v1

    def invoke(self, *extra):
        # (Not named `run`: that would shadow unittest.TestCase.run.)
        return subprocess.run(
            ["bash", str(SCRIPT), *extra],
            env=self.env, capture_output=True, text=True, timeout=60,
        )

    def test_dry_run_writes_nothing_and_reports_limits(self):
        proc = self.invoke("-n", "--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertFalse(self.config.exists())
        self.assertIn("[dry-run] limits:", proc.stdout)
        self.assertIn("2 of 3", proc.stdout)
        self.assertIn("32768", proc.stdout)

    def test_run_creates_file_with_limits_markers_and_variants(self):
        proc = self.invoke("--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertTrue(self.config.exists())
        raw = self.config.read_text()
        self.assertIn("// cline-config:begin local-llm", raw)
        self.assertIn("// cline-config:end local-llm", raw)
        cfg = parse_jsonc(self.config)
        llm = cfg["provider"]["local-llm"]
        self.assertEqual(self.url, llm["options"]["baseURL"])
        self.assertFalse(llm["options"]["headerTimeout"])
        models = llm["models"]
        self.assertEqual({"q-intel", "q-nvidia", "q-plain"}, set(models))
        self.assertEqual({"context": 327680, "output": 32768}, models["q-intel"]["limit"])
        self.assertEqual({"context": 200000, "output": 32768}, models["q-nvidia"]["limit"])
        self.assertNotIn("limit", models["q-plain"])
        for entry in models.values():
            self.assertTrue(entry["reasoning"])
            self.assertEqual(
                {str(b): b for b in (2048, 4096, 8192, 32768, 65536)},
                {k: v["thinking_token_budget"] for k, v in entry["variants"].items()},
            )

    def test_rerun_regenerates_in_place_without_new_backup(self):
        self.invoke("--url", self.url)
        first = self.config.read_text()
        proc = self.invoke("--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(first, self.config.read_text())
        self.assertEqual([], list(self.oc_dir.glob("opencode.jsonc.bak-*")))

    def test_unmarked_file_is_backed_up_then_merged(self):
        self.oc_dir.mkdir()
        self.config.write_text(USER_FILE)
        proc = self.invoke("--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        backups = list(self.oc_dir.glob("opencode.jsonc.bak-*"))
        self.assertEqual(1, len(backups))
        self.assertEqual(USER_FILE, backups[0].read_text())
        cfg = parse_jsonc(self.config)
        # User settings outside the managed region survive.
        self.assertEqual("dark", cfg["theme"])
        self.assertEqual("@ai-sdk/anthropic", cfg["provider"]["anthropic"]["npm"])
        # The managed region is regenerated with the live URL and limits.
        llm = cfg["provider"]["local-llm"]
        self.assertEqual(self.url, llm["options"]["baseURL"])
        self.assertEqual({"context": 327680, "output": 32768}, llm["models"]["q-intel"]["limit"])
        raw = self.config.read_text()
        self.assertIn("// cline-config:begin local-llm", raw)
        self.assertIn("// a personal comment that must survive", raw)

    def test_disabled_providers_are_left_untouched(self):
        self.oc_dir.mkdir()
        self.config.write_text('{"disabled_providers": ["local-llm"], "theme": "dark"}\n')
        original = self.config.read_text()
        proc = self.invoke("--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("skipped", proc.stdout)
        self.assertEqual(original, self.config.read_text())

    def test_editor_swap_file_refuses_to_write(self):
        self.oc_dir.mkdir()
        self.config.write_text("{}\n")
        (self.config.parent / "opencode.jsonc.swp").write_text("")
        proc = self.invoke("--url", self.url)
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("editor", proc.stderr)
        self.assertEqual("{}\n", self.config.read_text())

    def test_output_limit_override(self):
        proc = self.invoke("--url", self.url, "--output-limit", "12345")
        self.assertEqual(0, proc.returncode, proc.stderr)
        llm = parse_jsonc(self.config)["provider"]["local-llm"]
        self.assertEqual({"context": 327680, "output": 12345}, llm["models"]["q-intel"]["limit"])

    def test_output_limit_flag_rejects_leading_zero(self):
        # "08" must be rejected as data, not misparsed by bash arithmetic
        # (leading-zero values look octal to [[ -gt ]]).
        proc = self.invoke("--url", self.url, "--output-limit", "08")
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("leading zeros", proc.stderr)
        self.assertFalse(self.config.exists())

    def test_output_limit_env_must_be_a_positive_integer(self):
        # A typo in the env var fails loud instead of silently falling back
        # to the default (the default was the old behavior).
        env = dict(self.env, LLM_OUTPUT_LIMIT="not-a-number")
        env.pop("LLM_URL", None)
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--url", self.url],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("LLM_OUTPUT_LIMIT must be a positive integer", proc.stderr)
        self.assertFalse(self.config.exists())

    def test_small_context_gets_a_clamped_output_budget(self):
        # The default 32768 output budget would consume the whole 16384
        # window; it must be clamped so input always has room.
        small = FakeServer({
            "/v1/models": {"data": [{"id": "small", "max_model_len": 16384}]},
        })
        self.addCleanup(small.close)
        env = dict(self.env)
        env.pop("LLM_URL", None)
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--url", small.v1],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        llm = parse_jsonc(self.config)["provider"]["local-llm"]
        self.assertEqual({"context": 16384, "output": 8192}, llm["models"]["small"]["limit"])

    def test_discovery_failure_does_not_delete_literal_none_file(self):
        # The cleanup trap must never carry the "none" sentinel: when
        # discovery fails but the main fetch still succeeds (a backend that
        # recovers between the two calls), the old trap expanded to
        # `rm -f <tmp> none` and deleted a ./none in the caller's CWD.
        cwd = Path(self.temp.name) / "cwd"
        cwd.mkdir()
        (cwd / "none").write_text("precious")
        flaky = FlakyModelsServer(
            {"data": [{"id": "q-intel", "max_model_len": 327680}]}
        )
        self.addCleanup(flaky.close)
        env = dict(self.env)
        env.pop("LLM_URL", None)
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--url", flaky.v1],
            env=env, cwd=str(cwd), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, proc.returncode, f"{proc.stdout}\n{proc.stderr}")
        self.assertEqual("precious", (cwd / "none").read_text())
        # The fetch succeeded, so the config was written - without limits,
        # because discovery is what failed.
        llm = parse_jsonc(self.config)["provider"]["local-llm"]
        self.assertNotIn("limit", llm["models"]["q-intel"])

    def test_strict_failure_leaves_no_temp_files(self):
        # die() exits, and an exit inside a function does not fire the
        # RETURN trap: the temp files must be removed explicitly, not leak
        # into $TMPDIR.
        private = Path(self.temp.name) / "private-tmp"
        private.mkdir()
        (private / "sentinel").write_text("x")
        env = dict(self.env, TMPDIR=str(private))
        env.pop("LLM_URL", None)
        before = {p.name for p in private.iterdir()}
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--url", "http://127.0.0.1:1/v1"],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertNotEqual(0, proc.returncode)
        after = {p.name for p in private.iterdir()}
        self.assertEqual(before, after, "temp files leaked into $TMPDIR")
        self.assertFalse(self.config.exists())

    def test_bad_output_limit_rejected(self):
        proc = self.invoke("--url", self.url, "--output-limit", "nope")
        self.assertNotEqual(0, proc.returncode)
        self.assertFalse(self.config.exists())

    def test_unreachable_url_fails_hard(self):
        proc = self.invoke("--url", "http://127.0.0.1:1/v1")
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("cannot reach", proc.stderr)
        self.assertFalse(self.config.exists())

    def test_router_without_context_info_writes_no_limits(self):
        # LiteLLM-like: /models has no context fields and no /model/info.
        router = FakeServer({
            "/v1/models": {"data": [
                {"id": "q-a"}, {"id": "q-b"},
            ]},
        })
        self.addCleanup(router.close)
        proc = self.invoke("--url", router.v1)
        self.assertEqual(0, proc.returncode, proc.stderr)
        llm = parse_jsonc(self.config)["provider"]["local-llm"]
        self.assertNotIn("limit", llm["models"]["q-a"])
        self.assertNotIn("limit", llm["models"]["q-b"])
        # The live (with-context) server still works afterwards in the same dir.
        proc = self.invoke("--url", self.url)
        self.assertEqual(0, proc.returncode, proc.stderr)
        llm = parse_jsonc(self.config)["provider"]["local-llm"]
        self.assertEqual({"context": 327680, "output": 32768}, llm["models"]["q-intel"]["limit"])


if __name__ == "__main__":
    unittest.main()
