# Changelog

What changed in each version of Cook Manager, newest first. A line marked **Changed** is a
change in how something you may already rely on behaves.

Versions before 0.11.1 were not published as releases; their entries are taken from the commit
history.

## 0.11.1 (2026-12-30)

Fixes from a review of the whole integration.

- **Fixed: a running cook was only saved when Home Assistant stopped cleanly.** A crash or a
  power cut lost the cook. It is now written as it starts, at every change and every 30 seconds.
- **Fixed: an iKamand could be left flat out.** Reloading the integration during "Fire it up"
  with no cook on (changing a setup option is enough) made it hold 260 °C and renew that for a
  day at a time. A Fire it up now ends at its time, restart or not.
- Fixed: after a restart a probe was reported missing at once, and a cook waiting at its
  temperature went to its rest. Probes now get five minutes to report again.
- Fixed: alerts already sent (probe lost, stalled, grill low or high) were sent again after a
  restart.
- Fixed: the curve of a cook unfolded inside the pit card never updated.
- Fixed: two cooks of the same name started in the same minute shared one record file, and
  deleting either removed the other's curve.
- Fixed: a setup that would not load after `start_cook` was given a target that is not a number.
- Fixed: an iKamand answering with a value that is not a number stopped being read.
- Fixed: `start_cook` with an unknown recipe, doneness or pit had already changed the slot's
  name, probes and recipe before it failed. It now changes nothing.
- **Changed: only an administrator can delete a cook from the history.**
- **Changed: recipe files are plain YAML.** `!include`, `!secret` and `!env_var` are no longer
  followed in files under `cook_manager/recipes/`.
- **Changed:** `start_cook` accepts a `target` of 0 to 150 °C and a `grill_target` of 0 to 500 °C.
- A cook that drops off the end of the 500 kept in the history has its record file removed.
- New: **Download diagnostics** on the integration's page gives a file to attach to a bug report:
  the setup options and the state of the cooks, without addresses, notify services or user ids.
- The lists the cards offer to choose from (who to notify, alerts, pits, stages) are no longer
  written to the recorder with every change of a cook's figures.
- iKamand card in °F: the pit target steps by 10 °F and Fire it up shows 500 °F, where both showed
  Celsius numbers.

## 0.11.0 (2026-12-21)

- Live cook notifications on the phone: countdown, progress and temperatures from start to end.

## 0.10.2 (2026-12-21)

- Pit temperature graph on the pit card.
- No fuel alert when the pit is raised for a sear.

## 0.10.1 (2026-12-20)

- A pit stays lit after its last cook and goes idle, until it is put out, has cooled, or two
  hours have passed.
- **Changed: reaching the target no longer starts the rest with a wired probe.** Every cook says
  "take it off" and waits. The rest starts when the meat is seen leaving the heat, when the probe
  is pulled out or lost, or with Next stage.
- **Changed: a finished cook leaves its slot by itself**, 30 minutes on once its probe is out, or
  after six hours.
- A probe pulled out of the meat is no longer shown as the meat temperature.
- Recipes: stages can end at `target - N` or `pull - N`. New recipe: beef roast or fillet
  (reverse sear).

## 0.10.0 (2026-12-19)

- Pits: several cooks sharing one grill, with its own probe, target and controller.
- Cooks by the clock.
- Pit card.

## 0.9.4 (2026-12-06)

- Cards show temperatures in the display unit (°F where Home Assistant is set to it).

## 0.9.3 (2026-12-06)

- The cook card laid out as before 0.9.2.

## 0.9.2 (2026-12-06)

- Cook card: the dial beside the figures.

## 0.9.1 (2026-12-06)

- The cook's phone notification is kept up to date.

## 0.9.0 (2026-12-06)

- A wireless meat probe's own ambient sensor is read beside a separate pit probe: it tells the
  meat going on and coming off, and a lid opening from the meat being taken off.
- Turn reminder (`turn_at` in a recipe).
- **Changed:** cook records are format 3, with an `ambient` column.

## 0.8.0 (2026-12-05)

- A wrap is not the end of the cook.
- Fuel running out is reported.
- `previous_stage` service.
- **Changed:** the last stage's `notify` text goes out with the done alert.

## 0.7.1 (2026-12-04)

- Cook history card: delete a cook.

## 0.7.0 (2026-12-04)

- Cook history card: past cooks with their curve, stages and alerts.

## 0.6.2 (2026-12-04)

- Wireless probe: a cook started on the bench waits for the meat to go on the grill.

## 0.6.1 (2026-12-04)

- Time remaining follows fast cooks.
- Notification icon and emoji by kind of meat.

## 0.6.0 (2026-11-29)

- The rest waits for the meat to come off.
- Lid open detection.
- A wireless probe brings its own ambient sensor as the grill probe.

## 0.5.1 (2026-11-29)

- Cook settings laid out in sections.

## 0.5.0 (2026-11-28)

- Probe link sensors: probes whose thermometer is gone, or that sit in their dock, are hidden.

## 0.4.1 (2026-11-28)

- "Probe silent for": a sensor probe that stops reporting has no reading.

## 0.4.0 (2026-11-21)

- Notifications to whoever started the cook, with a switch for each kind of alert.
- Cook settings behind a cog on the card.
- **Changed:** the Notify select entity is gone; use the cog on the card or the
  `configure_cook` service.
- **Changed:** cook records are format 2, with the grill controller's target and output.

## 0.3.0 (2026-11-21)

- Dashboard cards shipped with the integration: cook card, iKamand card and summary card.

## 0.2.0 (2026-11-21)

- Talks to the Kamado Joe iKamand directly: thermostat, probes, fan and Fire it up.

## 0.1.0 (2026-11-21)

- First version: cook slots, a pool of probes, recipes, alerts and a time estimate. Each finished
  cook is written to its own record file.
