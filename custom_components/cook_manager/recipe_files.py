"""Recipes off the disk: the built-in file and the user's own."""

from __future__ import annotations

from pathlib import Path

import yaml

from .engine import Recipe, RecipeError, parse_recipe


def load_recipe_files(builtin: Path, user_dir: Path) -> tuple[dict[str, Recipe], list[str]]:
    """Read built-in and user recipes. Runs in the executor."""
    recipes: dict[str, Recipe] = {}
    problems: list[str] = []
    files: list[tuple[Path, str]] = [(builtin, "built-in")]
    if user_dir.is_dir():
        files.extend((path, "user") for path in sorted(user_dir.glob("*.yaml")))
    for path, source in files:
        try:
            # Plain YAML only: Home Assistant's own loader would follow !include, !secret and
            # !env_var in a recipe copied from someone else, into names that go out in alerts.
            content = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError, UnicodeDecodeError) as err:
            problems.append(f"{path.name}: {err}")
            continue
        if content is None:
            continue  # an empty file
        items = content if isinstance(content, list) else [content]
        for item in items:
            try:
                recipe = parse_recipe(item, source=source)
            except RecipeError as err:
                problems.append(f"{path.name}: {err}")
                continue
            recipes[recipe.id] = recipe
    return recipes, problems
