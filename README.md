# Cook Manager

[![Validate](https://github.com/joe98477/ha-cook-manager/actions/workflows/validate.yml/badge.svg)](https://github.com/joe98477/ha-cook-manager/actions/workflows/validate.yml)
[![Test](https://github.com/joe98477/ha-cook-manager/actions/workflows/test.yml/badge.svg)](https://github.com/joe98477/ha-cook-manager/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/joe98477/ha-cook-manager)](https://github.com/joe98477/ha-cook-manager/releases)

Run barbecue and oven cooks in Home Assistant, on whatever temperature probes you already have.
Pick a probe, pick a recipe or a target, press Start. Cook Manager follows the cook, estimates the
time left, moves through the recipe's stages and tells your phone when to act.

Everything runs locally. No vendor cloud or app is involved.

![The pit card with two cooks running](https://raw.githubusercontent.com/joe98477/ha-cook-manager/main/docs/images/pit-card.png)

## What it does

- **Any probe.** It uses the temperature sensors other integrations provide, so probes from
  different thermometers can be mixed in one cook. See [Probes](docs/probes.md).
- **Several cooks at once**, each with its own probe, target and alerts, and **pits** for the
  cooks that share a grill: one pit probe, one target, one set of grill alerts.
- **Recipes** with doneness levels, carryover, rest and stages (smoke, wrap, rest; or a reverse
  sear). Eighteen are built in, and your own are a YAML file each.
- **Time remaining**, fitted to the probe's curve, and a finish time.
- **It reads the cook, not only the number.** The meat going on and coming off the grill, the lid
  being opened, the probe pulled out, a wrap, a stall, the fuel running out.
- **Alerts to whoever started the cook**: nearly there, take it off, turn it, rest over, grill out
  of its band, probe lost. One live notification per cook, counting down on the phone.
- **Cooks by the clock**, for food too thin for a probe.
- **A record of every cook**: the curve and every alert, in a plain file, shown on a history card.
- **Grill controllers.** A climate entity can be handed the grill target at each stage. The
  Kamado Joe iKamand, whose cloud service has been shut down, is driven directly over your network.
- **Survives restarts and power cuts.** A running cook carries on.

| | |
|---|---|
| ![A running cook](https://raw.githubusercontent.com/joe98477/ha-cook-manager/main/docs/images/cook-card.png) | ![A past cook, with its curve and what happened](https://raw.githubusercontent.com/joe98477/ha-cook-manager/main/docs/images/history-cook.png) |

## Install

Needs Home Assistant 2025.6 or later, and a thermometer that Home Assistant already reads.

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=joe98477&repository=ha-cook-manager&category=integration)

1. In HACS, add `https://github.com/joe98477/ha-cook-manager` as a custom repository of type
   Integration (the button above does this), and install **Cook Manager**.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Cook Manager**.

[![Open your Home Assistant instance and start setting up Cook Manager.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=cook_manager)

Without HACS: copy `custom_components/cook_manager` into your configuration's
`custom_components` folder and restart.

## A first cook

1. In the setup options tick your thermometer's sensors under **Probes**, and name your grill
   under **Pits**.
2. Add the pit card to a dashboard. It comes with the integration:

   ```yaml
   type: custom:cook-manager-pit-card
   ```

3. **Light the pit**, **Add a cook**, pick a recipe and the probe that is in the meat, and press
   **Start**.

[Getting started](docs/getting-started.md) goes through it step by step, with what is needed for
alerts to reach your phone.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Install, the setup options, a first cook, an example dashboard. |
| [Probes](docs/probes.md) | What works, wireless probes, and probes that are not really there. |
| [Pits](docs/pits.md) | Several cooks on one grill. |
| [How a cook runs](docs/how-a-cook-runs.md) | On and off the grill, the lid, the rest, cooking by time, the turn, reverse sear, grill alerts. |
| [Notifications](docs/notifications.md) | Who gets which alerts, and the live notification. |
| [Dashboard cards](docs/cards.md) | The five cards and their options. |
| [Recipes](docs/recipes.md) | The built-in recipes, and writing your own. |
| [iKamand](docs/ikamand.md) | The Kamado Joe iKamand, driven locally. |
| [Reference](docs/reference.md) | Entities, services, events and the cook record files. |
| [Troubleshooting](docs/troubleshooting.md) | Cards missing, no alert, a probe not offered, no curve. |

[Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Units and food safety

Cook Manager shows temperatures in the unit Home Assistant is set to. Recipe files, services and
cook records are in degrees Celsius.

It reports temperatures; what is safe to eat is your call. Some built-in doneness levels are below
the food-safety minimum by choice (a rare steak), and nothing warns you when you pick one. Check
with a calibrated thermometer. See [Recipes](docs/recipes.md#food-safety).

## Status

Early, and in use on one household's grills: an Inkbird INT-14 and a Kamado Joe iKamand. Reports
from other thermometers are welcome.

## Credits

The iKamand's local protocol was worked out by the
[plmilord iKamand integration](https://github.com/plmilord/Hass.io-custom-component-ikamand).
