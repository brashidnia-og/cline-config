import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "bin" / "lib" / "multitool.py"


class MultitoolInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        self.home.mkdir()
        self.project = Path(self.temp.name) / "project"
        self.project.mkdir()

    def run_installer(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        result = subprocess.run(["python3", str(INSTALLER), *args], env=env,
                                capture_output=True, text=True, check=False)
        if result.returncode:
            self.fail(
                f"multitool {args!r} failed (exit={result.returncode})\\n"
                f"stdout:\\n{result.stdout}\\nstderr:\\n{result.stderr}"
            )
        return result

    def test_full_lite_switch_preserves_personal_content(self):
        personal = self.home / ".agents" / "skills" / "private-skill"
        personal.mkdir(parents=True)
        (personal / "SKILL.md").write_text("private\n")
        self.run_installer("install", "--profile", "full")
        self.assertEqual(53, len(list((self.home / ".agents/skills").glob("*/SKILL.md"))) - 1)
        self.assertTrue((self.home / ".agents/skills/decorator-pattern/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/cli-subagent-progress-logging/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/android-wireless-adb/scripts/discover_wireless_devices.py").is_file())
        self.assertTrue((self.home / ".agents/skills/subagent-model-routing/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/design-for-change/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/polymorphism-and-strategy/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/state-machine-design/SKILL.md").is_file())
        self.assertEqual(18, len(list((self.home / ".codex/agents").glob("*.toml"))))
        self.assertTrue((self.home / ".codex/agents/architecture-reviewer.toml").is_file())
        self.run_installer("install", "--profile", "lite")
        self.assertEqual(36, len(list((self.home / ".agents/skills").glob("*/SKILL.md"))) - 1)
        self.assertTrue((self.home / ".agents/skills/decorator-pattern/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/cli-subagent-progress-logging/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/subagent-model-routing/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/design-for-change/SKILL.md").is_file())
        self.assertTrue((self.home / ".agents/skills/state-machine-design/references/gameplay.md").is_file())
        self.assertFalse((self.home / ".codex/agents/architecture-reviewer.toml").exists())
        self.assertEqual(8, len(list((self.home / ".claude/agents").glob("*.md"))))
        self.assertFalse((self.home / ".claude/agents/architecture-reviewer.md").exists())
        self.assertEqual("private\n", (personal / "SKILL.md").read_text())
        self.run_installer("install", "--profile", "full")
        self.assertEqual(53, len(list((self.home / ".hermes/skills/cline-config").glob("*/SKILL.md"))))
        self.assertTrue((self.home / ".codex/agents/architecture-reviewer.toml").is_file())

    def test_profile_switch_preserves_opt_in_model_agents(self):
        # The alias marker is distinct from ordinary role installers.
        alias = self.home / ".config/opencode/agents/cline-model-scout-example.md"
        alias.parent.mkdir(parents=True)
        content = "model: example/qwen\\n<!-- cline-config:model-agent:v1 -->\\n"
        alias.write_text(content)
        self.run_installer("install", "--profile", "full")
        self.run_installer("install", "--profile", "lite")
        self.assertEqual(content, alias.read_text())

    def test_project_rules_replace_only_managed_block(self):
        begin = b"<!-- cline-config:begin rules -->"
        end = b"<!-- cline-config:end rules -->"
        prefix = b"# Other rules\r\n\r\n<!-- other-tool:begin rules -->\r\n"
        suffix = b"\r\n<!-- other-tool:end rules -->\r\npersonal instructions"
        original = prefix + begin + b"\r\nold generated content\r\n" + end + suffix
        for name in ("AGENTS.md", "CLAUDE.md"):
            (self.project / name).write_bytes(original)

        self.run_installer("install", "--profile", "lite", "--project", str(self.project), "--dry-run")
        for name in ("AGENTS.md", "CLAUDE.md"):
            self.assertEqual(original, (self.project / name).read_bytes())
        self.assertFalse((self.project / ".claude").exists())

        self.run_installer("install", "--profile", "full", "--project", str(self.project), "--force")
        for name in ("AGENTS.md", "CLAUDE.md"):
            updated = (self.project / name).read_bytes()
            self.assertTrue(updated.startswith(prefix + begin + b"\r\n"))
            self.assertTrue(updated.endswith(end + suffix))
            self.assertEqual(1, updated.count(begin))
            self.assertIn(b"profile=full", updated)
            self.assertNotIn(b"old generated content", updated)
        self.assertTrue(list((self.project / ".claude/rules").glob("cline-config-*.md")))

        self.run_installer("install", "--profile", "lite", "--project", str(self.project), "--skip-codex")
        for name in ("AGENTS.md", "CLAUDE.md"):
            updated = (self.project / name).read_bytes()
            self.assertTrue(updated.startswith(prefix + begin + b"\r\n"))
            self.assertTrue(updated.endswith(end + suffix))
            self.assertEqual(1, updated.count(begin))
            self.assertIn(b"profile=lite", updated)
            self.assertNotIn(b"profile=full", updated)
        self.assertIn(b"tool=Hermes", (self.project / "AGENTS.md").read_bytes())

    def test_malformed_markers_and_ambiguous_legacy_rules_are_preserved(self):
        begin = b"<!-- cline-config:begin rules -->\n"
        end = b"<!-- cline-config:end rules -->\n"
        for original in (
            begin + b"# Missing end\n",
            begin + end + begin + end,
            b"<!-- cline-config:managed profile=lite tool=Codex -->\n# External rules\n",
        ):
            with self.subTest(original=original):
                agents = self.project / "AGENTS.md"
                agents.write_bytes(original)
                result = self.run_installer(
                    "install", "--project", str(self.project), "--force",
                    "--skip-claude", "--skip-hermes",
                )
                self.assertEqual(original, agents.read_bytes())
                self.assertIn("left untouched", result.stdout)

    def test_mcp_preserves_existing_servers_and_settings(self):
        codex = self.home / ".codex" / "config.toml"
        codex.parent.mkdir()
        codex.write_text('model = "chosen-model"\n[mcp_servers."local-playwright"]\ncommand = "custom"\n')
        claude = self.home / ".claude.json"
        claude.write_text(json.dumps({"theme": "dark", "mcpServers": {"local-playwright": {"command": "custom"}}}))
        self.run_installer("mcp")
        c = tomllib.loads(codex.read_text())
        self.assertEqual("chosen-model", c["model"])
        self.assertEqual("custom", c["mcp_servers"]["local-playwright"]["command"])
        self.assertFalse(c["mcp_servers"]["external-tavily"]["enabled"])
        self.assertEqual("custom", json.loads(claude.read_text())["mcpServers"]["local-playwright"]["command"])
        self.run_installer("mcp")
        self.assertEqual(10, len(tomllib.loads(codex.read_text())["mcp_servers"]))


if __name__ == "__main__":
    unittest.main()
