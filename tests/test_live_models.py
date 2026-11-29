"""Installed bots that have a Codex login answer with Codex gpt-6-luna, not agy.

2026-11-29: the user cancelled the Codex plan but its login still works, and asked "把agy全部移到luna"
to save agy quota. agy may stay as a fallback, never as the main model or the compressor. Profiles
without a Codex login can't switch until the user signs in, so they are skipped. Runs only where
Hermes is installed (skipped elsewhere, e.g. CI).
"""
import json
import os
import unittest
from pathlib import Path

HERMES = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes"


def has_codex_login(profile_dir):
    path = profile_dir / "auth.json"
    if not path.is_file():
        return False
    data = json.loads(path.read_text(encoding="utf-8"))
    return "openai-codex" in data.get("providers", {}) or bool(data.get("credential_pool", {}).get("openai-codex"))


def yaml_value(text, dotted):
    """A plain `key: value` from nested YAML mappings (no PyYAML here); None when the key is absent."""
    keys, depth, indent = dotted.split("."), 0, -1
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("- "):
            continue
        current = len(line) - len(line.lstrip(" "))
        if current <= indent:  # left the block we were inside
            return None
        name, _, value = stripped.partition(":")
        if name == keys[depth]:
            if depth == len(keys) - 1:
                return value.strip().strip("'\"")
            depth, indent = depth + 1, current
    return None


class YamlValueTests(unittest.TestCase):
    def test_reads_nested_keys_across_blank_lines_and_ignores_other_blocks(self):
        text = "compression:\n  provider: x\nauxiliary:\n  vision:\n    provider: v\n\n  compression:\n    provider: openai-codex\n    base_url: ''\n"
        self.assertEqual(yaml_value(text, "auxiliary.compression.provider"), "openai-codex")
        self.assertEqual(yaml_value(text, "auxiliary.compression.base_url"), "")
        self.assertIsNone(yaml_value(text, "auxiliary.compression.model"))
        self.assertIsNone(yaml_value("auxiliary:\n  vision:\n    provider: v\nmodel:\n  provider: p\n", "auxiliary.compression.provider"))


def profiles_with_codex():
    root = HERMES / "profiles"
    return [p for p in sorted(root.iterdir()) if (p / "config.yaml").is_file() and has_codex_login(p)] if root.is_dir() else []


@unittest.skipUnless(profiles_with_codex(), "Hermes with a Codex login is not installed here")
class LiveModelTests(unittest.TestCase):
    def test_main_model_and_compression_use_luna(self):
        for profile in profiles_with_codex():
            text = (profile / "config.yaml").read_text(encoding="utf-8")
            with self.subTest(profile=profile.name):
                self.assertEqual(yaml_value(text, "model.provider"), "openai-codex")
                self.assertEqual(yaml_value(text, "model.default"), "gpt-6-luna")
                # No compression block (or "auto") means Hermes compresses with the main model.
                provider = yaml_value(text, "auxiliary.compression.provider")
                if provider not in (None, "", "auto"):
                    self.assertEqual(provider, "openai-codex")
                    self.assertEqual(yaml_value(text, "auxiliary.compression.model"), "gpt-6-luna")
                    self.assertIn(yaml_value(text, "auxiliary.compression.base_url"), (None, ""))


if __name__ == "__main__":
    unittest.main()
