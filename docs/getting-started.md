# Getting started

From nothing to a first cook, in about ten minutes.

## What you need

- **Home Assistant 2025.6 or later.**
- **A thermometer that Home Assistant can already read.** Cook Manager does not talk to
  thermometers itself (the one exception is the [iKamand](ikamand.md)). It uses the temperature
  sensors another integration provides, so set that integration up first and check that each probe
  shows as a sensor with a temperature. See [Probes](probes.md) for what works.
- **For alerts on your phone:** the Home Assistant app, signed in as a user who is linked to a
  person (Settings → People), with the phone listed under that person's devices. That is how
  Cook Manager finds the phone of whoever pressed Start.
- **For the curves on the cards:** the recorder, which is on unless you turned it off.

## 1. Install

With HACS: add `https://github.com/joe98477/ha-cook-manager` as a custom repository of type
Integration, install **Cook Manager**, and restart Home Assistant.

By hand: copy the `custom_components/cook_manager` folder into the `custom_components` folder of
your Home Assistant configuration, and restart.

## 2. Add the integration

**Settings → Devices & services → Add integration → Cook Manager.** One screen of options
appears. For a first cook only two matter:

- **Probes**: tick the temperature sensors of your thermometer.
- **Pits**: type a name for your grill, for example `Kamado`. Optional, but the pit card is the
  easiest way in. See [Pits](pits.md).

Everything can be changed later under **Configure** on the integration. All the options:

| Option | Meaning |
|---|---|
| Cook slots | How many cooks can run at once (1 to 8). |
| Pits | Names of your grills and smokers, for example `Kamado Joe` and `Barrel smoker`. Optional (see [Pits](pits.md)). |
| Probes | Temperature sensors to offer as probes. A climate entity is read through its current temperature. |
| Grill controllers | Climate entities from other integrations that may be handed the grill target. |
| iKamand address | IP address of an iKamand for Cook Manager to talk to directly. Optional. |
| Notify (everyone) | Notify services for cooks set to notify everyone, and the fallback list. |
| Alerts to send | Which alerts are sent as notifications. |
| Page a notification opens | Dashboard path opened when a phone notification is tapped. |
| Readings that mean no probe | Values a probe reports with nothing plugged in, for example `-1`. |
| Probe link sensors | Binary sensors from a thermometer that say whether it, or one of its probes, is really there (see [Probes that are not really there](probes.md#probes-that-are-not-really-there)). |
| Probe silent for | Minutes without a report after which a sensor probe counts as having no reading. For thermometers that keep their last temperature after the link drops. 0 (the default) turns it off. |
| Approaching alert | Degrees before a meat target at which to alert. |
| Grill band | How far the grill may sit from its target before an alert. |

## 3. Put a card on a dashboard

Edit a dashboard, **Add card**, and search for "Cook Manager". The cards come with the integration;
there is nothing else to install. If they are not in the list, see
[Troubleshooting](troubleshooting.md#the-cards-are-not-in-the-card-picker).

Start with the pit card, which shows every pit with its cooks:

```yaml
type: custom:cook-manager-pit-card
```

## 4. Cook something

1. On the pit card choose the cog on your pit and pick its **pit probe**, if a probe sits in the
   grill. Press **Light the pit**. From here the pit is watched: heating up, in its band, losing
   heat, lid open.
2. Press **Add a cook**. Give it a name, pick a **recipe** (and a doneness if it has them), and
   pick the **probe** that is in the meat. Only probes that have a reading right now are offered.
3. Press **Start**.

The card now shows the meat temperature against the temperature to take it off at, the time left
once there is enough of a curve to tell, and the recipe's stages. Your phone gets an alert when it
is nearly there, when to take it off, and when the rest is over.

No recipe that fits? Choose **Manual** and set the target yourself. Nothing thick enough for a
probe? Choose **By time** and it runs for a number of minutes instead
(see [Cooking by time](how-a-cook-runs.md#cooking-by-time)).

## An example dashboard

A page for the barbecue, and a line on the home page that only appears while something is cooking:

```yaml
# A view of its own, here at /lovelace/bbq
title: Barbecue
path: bbq
cards:
  - type: custom:cook-manager-pit-card
  - type: custom:cook-manager-history-card
    limit: 8
```

```yaml
# On the home page
type: custom:cook-manager-summary-card
navigation_path: /lovelace/bbq
```

All five cards and their options are in [Dashboard cards](cards.md).

## Where to go next

- [Pits](pits.md): several cooks on one grill.
- [How a cook runs](how-a-cook-runs.md): the meat going on and off, the lid, the rest, the turn.
- [Notifications](notifications.md): who gets which alerts.
- [Recipes](recipes.md): the built-in ones, and writing your own.
- [Reference](reference.md): entities, services, events and the cook record files.
