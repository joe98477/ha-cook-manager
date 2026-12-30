# Contributing

Bug reports, recipes, reports of thermometers that work (or do not), and code are all welcome.
For anything larger than a fix, open an issue first so we can agree on the shape of it.

## Setting up

Python 3.14 is what the current Home Assistant needs.

```
python -m venv .venv
source .venv/bin/activate
pip install -r requirements_dev.txt
pip install -r requirements_dev.txt -c "$(python -c 'import homeassistant, pathlib; print(pathlib.Path(homeassistant.__file__).parent / "package_constraints.txt")')"
```

The second `pip install` is not a mistake. The test plugin installs Home Assistant, and the second
pass puts Home Assistant's dependencies back on the versions it pins, which newer releases of them
otherwise break.

## Before you push

```
pytest
ruff check .
ruff format .
```

The same three run on every pull request, with the tests on both the oldest Home Assistant that
`hacs.json` allows and the current one.

## How the code is laid out

```
custom_components/cook_manager/
  engine/            the cook logic: no Home Assistant in it, and no clock of its own
    cook.py            one cook: stages, the meat going on and off, lid, alerts
    pit.py             one pit, watched with or without meat in it
    eta.py             the time estimate
    recipes.py         the recipe format
  ikamand.py         the iKamand's local protocol, also free of Home Assistant
  manager.py         the slots and pits: reads the probes, drives the cooks, hands out what follows
  models.py          Slot and Pit, the two things the manager holds
  notifications.py   who is told, and each cook's live notification on the phones
  history.py         the list of finished cooks and their record files
  recipe_files.py    recipes off the disk
  options.py         the setup options as the lists the code works with
  services.py        the cook_manager services
  websocket.py       what the cards ask for beyond entity states
  sensor.py, select.py, number.py, ...   the entities, which show and set what the manager holds
  frontend/          the dashboard cards: one plain JavaScript file, no build step
  recipes/builtin.yaml
tests/
  data/              recorded cooks that tests replay
```

Two things make the engine easy to test, and are worth keeping:

- It is handed the time with every reading and never reads the clock, so a twelve hour cook is
  tested in milliseconds.
- It knows nothing of Home Assistant. `tests/test_engine.py` and `tests/test_timed_engine.py`
  drive it directly.

Anything a cook has to remember over a restart has to be in both `Cook.as_dict` and
`Cook.from_dict`. A test in `tests/test_restart.py` fails for an attribute that is in neither and
is not named there as rebuilt.

## Recipes

A new built-in recipe goes in `recipes/builtin.yaml` (the format is in
[docs/recipes.md](docs/recipes.md)). Say where its temperatures come from in the pull request.

## Releasing

1. Set the version in `custom_components/cook_manager/manifest.json`.
2. Add a section for it at the top of `CHANGELOG.md`. A test fails if the two disagree.
3. Merge to `main`, then tag it: `git tag v0.11.1 && git push origin v0.11.1`.

The tag publishes a GitHub release with that section of the changelog as its notes, which is what
HACS shows to people when it offers the update.

## Icon

`tools/make_icon.py` draws `brand/icon.png` and `brand/icon@2x.png` (it needs Pillow, which
`requirements_dev.txt` installs).
