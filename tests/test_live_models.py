"""Installed bots that have a Codex login answer with Codex gpt-6-luna, not agy.

2026-11-29: the user cancelled the Codex plan but its login still works, and asked "把agy全部移到luna"
to save agy quota. agy may stay as a fallback, never as the main model or the compressor. Profiles
without a Codex login can't switch until the user signs in, so they are skipped. Runs only where
Hermes is installed (skipped elsewhere, e.g. CI).
"""
import json
import os
import re
import unittest
from pathlib import Path

HERMES = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes"


def has_codex_login(profile_dir):
    path = profile_dir / "auth.json"
    if not path.is_file():
        return False
    data = json.loads(path.read_text(encoding="utf-8"))
    return "openai-codex" in data.get("providers", {}) or bool(data.get("credential_pool", {}).get("openai-codex"))


def section(text, name, indent=""):
    """The lines of a top-level (or nested) YAML block, enough for simple key: value checks."""
    match = re.search(rf"^{indent}{name}:\n((?:{indent}  .*\n?)*)", text, re.M)
    return match.group(1) if match else ""


def profiles_with_codex():
    root = HERMES / "profiles"
    return [p for p in sorted(root.iterdir()) if (p / "config.yaml").is_file() and has_codex_login(p)] if root.is_dir() else []


@unittest.skipUnless(profiles_with_codex(), "Hermes with a Codex login is not installed here")
class LiveModelTests(unittest.TestCase):
    def test_main_model_and_compression_use_luna(self):
        for profile in profiles_with_codex():
            text = (profile / "config.yaml").read_text(encoding="utf-8")
            with self.subTest(profile=profile.name):
                model = section(text, "model")
                self.assertIn("provider: openai-codex", model)
                self.assertIn("default: gpt-6-luna", model)
                compression = section(text, "compression", "  ")  # auxiliary.compression
                self.assertNotIn("antigravity", compression)


if __name__ == "__main__":
    unittest.main()
