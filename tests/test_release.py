"""The version is written in two places, which have to agree before a release is tagged."""

import json
from pathlib import Path
import re

ROOT = Path(__file__).parent.parent


def test_the_changelog_begins_with_the_manifest_version() -> None:
    manifest = json.loads((ROOT / "custom_components" / "cook_manager" / "manifest.json").read_text(encoding="utf-8"))
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    newest = re.search(r"^## (\S+)", changelog, re.MULTILINE)
    assert newest is not None, "CHANGELOG.md has no version heading"
    assert newest.group(1) == manifest["version"], "add this version to the top of CHANGELOG.md"
