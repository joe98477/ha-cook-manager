# Cook Manager

Run cooks in Home Assistant on any temperature probe you already have. Pick a probe, pick a recipe
or a target, press start. Cook Manager tracks the cook, estimates the time remaining, moves through
recipe stages and sends alerts. Everything runs locally; no vendor cloud or app is involved.

It uses temperature sensors that other integrations provide (Inkbird, Meater, ESPHome, anything
that is a temperature sensor), so probes from different brands can be mixed in one cook. One
device it talks to itself: the Kamado Joe iKamand, whose cloud service has been shut down
(see [iKamand](#ikamand)).

**Status: early (0.6.0).** Tested against Home Assistant 2026.10.

## What it does

- **Cook slots.** A fixed number of slots (default 4), each one a cook that can run at the same time.
- **Probe pool.** You choose which temperature sensors are probes. A slot offers the ones that
  have a reading right now.
- **Meat and grill probes.** Each slot takes a meat probe, and optionally a grill probe. Choosing a
  wireless probe sets its own ambient sensor as the grill probe.
- **Lid and off the heat.** A sharp fall of the grill temperature is read as the lid opening, or
  as the meat coming off (see [On the grill, lid open and off the heat](#on-the-grill-lid-open-and-off-the-heat)).
- **Recipes.** Built-in recipes with doneness levels, carryover, rest time and stages (for example
  smoke, wrap, rest). Add your own as YAML files.
- **Time remaining.** Fitted to the probe curve. With a grill probe the meat is modelled as heating
  towards the grill temperature; without one the recent rise is extrapolated. The fit follows
  the last few degrees of rise, so a steak is read over a couple of minutes and a brisket over 25.
  No estimate is shown during a low-and-slow stall, or while the grill reads colder than the target
  (grill not lit yet, meat not on).
- **Alerts.** Approaching target, target reached, stage changes, rest finished, grill above or
  below its band, probe lost, stall. Sent to whoever started the cook (see
  [Notifications](#notifications)).
- **Grill controller (optional).** A built-in iKamand, or a climate entity from another
  integration, is handed the grill target at each stage. The controller keeps doing its own
  regulation; Cook Manager only sets the target.
- **Survives restarts.** A running cook carries on after Home Assistant restarts.

## Install

Add this repository as a custom repository in the Home Assistant Marketplace (HACS on versions
before 2026.11), install **Cook Manager**, restart, then add it under
**Settings → Devices & services → Add integration**.

Manual install: copy `custom_components/cook_manager` into your `config/custom_components` folder
and restart.

## Setup options

| Option | Meaning |
|---|---|
| Cook slots | How many cooks can run at once (1 to 8). |
| Probes | Temperature sensors to offer as probes. A climate entity is read through its current temperature. |
| Grill controllers | Climate entities from other integrations that may be handed the grill target. |
| iKamand address | IP address of an iKamand for Cook Manager to talk to directly. Optional. |
| Notify (everyone) | Notify services for cooks set to notify everyone, and the fallback list. |
| Alerts to send | Which alerts are sent as notifications. |
| Page a notification opens | Dashboard path opened when a phone notification is tapped. |
| Readings that mean no probe | Values a probe reports with nothing plugged in, for example `-1`. |
| Probe link sensors | Binary sensors from a thermometer that say whether it, or one of its probes, is really there (see [Probes that are not really there](#probes-that-are-not-really-there)). |
| Probe silent for | Minutes without a report after which a sensor probe counts as having no reading. For thermometers that keep their last temperature after the link drops. 0 (the default) turns it off. |
| Approaching alert | Degrees before a meat target at which to alert. |
| Grill band | How far the grill may sit from its target before an alert. |

## Probes that are not really there

A slot only offers probes that have a reading, and a running cook alerts when its probe goes
quiet. That relies on the probe's sensor going unavailable when the thermometer is switched off.
Some integrations do not do that: the sensor keeps its last temperature, and a wireless probe
sitting in its charging dock reports room temperature. Two options deal with it.

**Probe link sensors.** Pick the thermometer's own binary sensors:

- A *connected* sensor (the base's Bluetooth link, or one per probe). Once it has been off for
  more than 90 seconds, the probes on the same device have no reading. The 90 seconds is there
  because some integrations connect in short sessions and the sensor goes off in between.
- A *charging* sensor (device class battery charging or plug). While it is on, the probe is in
  its dock and has no reading.

A link sensor applies to every probe on its device. If its entity id carries a probe number
(`..._probe_2_connected`), it applies only to probes with the same number.

**Probe silent for.** A sensor probe that has not reported for this many minutes has no
reading. Leave it at 0 for sensors that only report when the temperature changes.

For an Inkbird INT-14 through the `inkbird_int14` integration: choose BLE Connected, and each
probe's Connected and Charging sensors. Probe silent for does not help with this one: the
integration reports all its sensors again whenever anything changes, link down or not.

## On the grill, lid open and off the heat

With a wireless probe and its own ambient sensor as the grill probe, a cook can be set up and
started with the meat still on the bench. The card shows "Waiting for the meat to go on" until the
ambient climbs 20 °C above the lowest it has read since Start (or reads 60 °C or more). Time
remaining and progress run from that moment, and it is in the cook record as `on_heat_at`. With a
fixed grill probe the cook counts as on the grill from Start.

A sharp fall of the grill temperature (12 °C or 12 %, whichever is more, within two and a half
minutes) is read as the lid opening. The card shows "lid open", grill-low alerts wait for five
minutes, and when the temperature comes back the lid counts as closed.

With a wireless probe and its own ambient sensor as the grill probe, a fall that does not come
back is the meat coming off the heat:

- When the meat reaches its pull temperature the "take it off" alert is sent, and the cook
  stays where it is. The rest starts once the ambient falls and stays down for a minute, and is
  timed from when the fall began. Next stage starts it by hand. If the probe is pulled out
  instead and stops reporting, the rest starts from its last reading.
- Taken off within 5 °C of the pull temperature, the rest starts after the ambient has stayed
  down for two and a half minutes.
- Taken off further from the pull temperature, the meat is taken to be coming back: wrapped,
  turned or sauced. The card shows "Off the grill", there is no time estimate and no grill
  alert, and the cook carries on when the ambient climbs again (5 °C above its lowest, and
  above the meat). If it is not back within half an hour the rest starts, timed from when it
  came off. Next stage starts the rest straight away.

With a grill probe that stays in the grill, or none, the rest starts as soon as the pull
temperature is reached, as there is nothing to see the meat come off with.

A rest that began too soon can be undone. **Back to cooking** on the card (the Previous stage
button, or `cook_manager.previous_stage`) takes a resting cook back a stage, and a finished cook
back to its cooking stage; the history keeps one entry for it. With a wireless probe the same
happens by itself when a resting cook that is more than 5 °C short of its temperature is back
in the heat.

## A wireless meat probe with a separate pit probe

Choose a wireless probe for the meat and another probe (a wired pit probe, an iKamand) as the
grill probe, and Cook Manager still reads the wireless probe's own ambient sensor, as a third
reading. Nothing needs setting: it is found from the meat probe. It is used for what a pit
probe cannot see:

- **On the grill.** A cook started with the meat on the bench waits for it to go on, and the
  time estimate and progress run from then.
- **Off the grill.** "Take it off" waits to see the meat leave before the rest starts, and meat
  taken off part-way (to wrap) is waited for, as described above.
- **Lid or meat.** A fall of the pit reading that comes back is the lid. While the sensor by the
  meat still reads within 20 °C of the pit, or above it, the meat is in there however long the
  lid stays open. When that sensor falls away from the pit, the meat is off.
- **Wrapped.** Off and back on, or 15 °C under the pit for ten minutes, and the card says so.

The grill alerts and the time estimate keep going by the pit probe, which reads the grill itself
and is not affected by a wrap. The card shows the reading under the grill temperature as "at
the meat", and it is in the cook record and on the history card's curve.

## Turn reminder

Recipes for meat cooked over direct heat (steak, burgers, pork loin or chops, chicken breast and
thighs) send "turn it over" once. It goes by the meat's temperature: 40 % of the rise from when
it went on the grill to the pull temperature, so 34 °C for a chicken breast that went on at 8 °C
and comes off at 73 °C. The centre runs behind the outside, and heat already in the first side
keeps reaching it after the turn; that is why it is before half-way.

How fast the meat is rising moves it between 30 % and 50 %: the turn is due when the centre is
four minutes of rise short of half-way. Hot and fast is nearer 30 %, gentle heat nearer 50 %.
Set `turn_at` (a percentage, 10 to 90) on your own recipes; it applies to the stage that cooks
to the pull temperature. The reminder is part of the "Stage changes, turn" alerts.

## Grill alerts and probes that read low

The grill is low or high when it is more than the grill tolerance (15 °C unless changed in the
setup options) from its target, for three minutes, once it has first reached that band. A grill
that has not reached the band half an hour after a stage starts, and is no longer climbing, is
reported low as well.

A wireless probe's ambient sensor sits by the meat, not at the dome, and reads under the pit.
When it is the grill probe:

- It gets another 10 °C of room below the target before it counts as low.
- Once the meat is wrapped the sensor is inside the wrap and its level means little. That is
  taken to be so from when the meat comes off and goes back on, or from a recipe stage marked
  `wrapped: true`. From then on there is no grill-low alert from the level, and the time
  estimate goes by the meat's own rise.

Whatever the probe, a slow fall is reported as the fuel running out: 10 °C down within an hour
and a half, to below the band (or, under a wrap, to 5 °C or more below the target). The alert
repeats for each further 10 °C, and is part of the "Too low or high" alerts. Lid openings do not
count towards it.

Meat that has not risen at all for 15 minutes is reported as stalled at any temperature, not
only in the 55 to 82 °C band of the low-and-slow stall. "Stall detected" is off by default; turn
it on per cook or in the setup options.

## Entities

For each slot (`Cook 1`, `Cook 2`, …):

| Entity | Purpose |
|---|---|
| `sensor.cook_1` | Status: idle, cooking, resting, done. Attributes carry the detail. |
| `sensor.cook_1_temperature`, `sensor.cook_1_grill_temperature` | The chosen probes. |
| `sensor.cook_1_time_remaining`, `sensor.cook_1_finish_time` | To the pull temperature while cooking, rest left while resting. |
| `sensor.cook_1_progress`, `sensor.cook_1_stage` | Progress to the pull temperature, current stage. |
| `binary_sensor.cook_1_attention` | On when done, at temperature and waiting to come off, the probe is lost or the grill is out of its band. |
| `select.cook_1_probe`, `select.cook_1_grill_probe`, `select.cook_1_grill_controller` | What the slot uses. |
| `select.cook_1_recipe`, `select.cook_1_doneness` | Recipe and doneness; choosing them fills in the targets. |
| `number.cook_1_target`, `number.cook_1_grill_target` | Targets; can be changed during a cook. |
| `number.cook_1_weight` | Weight of the meat, optional; stored with the cook record. |
| `text.cook_1_name` | Name used in alerts. |
| `button.cook_1_start`, `button.cook_1_stop`, `button.cook_1_next_stage`, `button.cook_1_previous_stage` | Controls. |

Shared: `binary_sensor.cook_manager_cooking` (any cook running),
`sensor.cook_manager_active_cooks`, `sensor.cook_manager_probes_online`.

## Notifications

Each cook slot has its own settings, behind the cog on the cook card. **Send alerts to** takes any
mix of:

- **Whoever starts the cook** (the default). The alerts go to the phones of the person who pressed
  Start. Cook Manager finds them through the Home Assistant person linked to that user and the
  phones (Home Assistant app) listed as that person's device trackers.
- **Everyone.** The notify services chosen in the setup options.
- **Named people.** Their phones.

**Meat alerts** and **Grill alerts** switch individual alerts on or off for that slot only;
Reset goes back to the standard set. Without the
card, use the `cook_manager.configure_cook` service (`slot`, `notify`, `alerts`); the current
values are attributes of `sensor.cook_1`.

If the person has no phone that can be found, or the cook was started by an automation, the
"everyone" list is used.

On phones with the Home Assistant app each cook has one notification that updates in place and is
removed when the cook is stopped. Between alerts it is kept up to date: the first line is where
the cook stands now ("Meat 52° of 73°, about 12 min · grill 141°"), and under it the last alert
with its time. It is refreshed without sound, every minute in the last half hour of the cook or
the rest and every five minutes before that, and only when something has changed (phones take a
limited number of pushes a day). Swipe it away on Android and it stays away until the next alert. The title starts with an emoji for the kind of meat, and on
Android the notification icon matches it (steak, drumstick, fish, pig, sheep; a grill for a cook
without a recipe). A recipe can set its own with `icon` and `emoji`. "Target reached", "done" and "probe lost" are sent as
time-sensitive on iOS and on their own high-importance channel ("Cook alerts") on Android; whether
they sound through Do Not Disturb is set on the phone, per channel. Other notify services get a
plain title and message.

The standard set of alerts, for slots that have not chosen their own, is under **Alerts to send**
in the setup options. "Stall detected" and "grill back in its
band" are off by default. Every alert still fires as an event either way.

## Dashboard cards

Four cards come with the integration. There is nothing to install or register; after a restart
they are in the card picker under "Cook Manager".

```yaml
type: custom:cook-manager-cook-card
slot: 1
```

One cook slot. While idle it is the setup: name, recipe, doneness, probes, targets, Start. The
cog opens the slot's settings: who gets its alerts, which alerts, grill controller and weight. While a cook runs it shows the meat temperature on a dial that fills
towards the pull temperature, the grill, the time left and when it will be ready, the rate, the
curve since the start, the recipe stages, and Next stage and Stop.

```yaml
type: custom:cook-manager-ikamand-card
```

The iKamand: pit temperature dial, fan output, food probes, pit target, hold or turn off, and
Fire it up. With more than one iKamand add `host: 192.168.1.50`.

```yaml
type: custom:cook-manager-summary-card
navigation_path: /lovelace/bbq
show_idle: false
```

A small card for a home page: one line for each running cook with its temperature, pull
temperature, time left and a ring that fills as it cooks. Tapping it opens `navigation_path`.
With `show_idle: false` it takes no space while nothing is cooking.

```yaml
type: custom:cook-manager-history-card
limit: 8
```

Past cooks, newest first: name, date, how long it took, the peak meat temperature and the target.
`limit` is how many are listed before "Show more". Tapping a cook opens it: the meat and grill
curves with the pull temperature, the stage changes and the rest marked, the readings at any point
under your finger, and everything that happened with its time. **Delete this cook** at the bottom
removes it from the list together with its record file, after asking. It reads the
[cook records](#cook-records), so it goes back as far as they do (the last 500 cooks).

## iKamand

Enter the iKamand's IP address in the setup options and Cook Manager talks to it directly over
your local network. No cloud, no app and no other integration is needed. Give the iKamand a fixed
address in your router. If you used another iKamand integration, remove it first; two programs
commanding one iKamand will fight.

It adds an `iKamand` device:

| Entity | Purpose |
|---|---|
| `climate.ikamand` | Thermostat. Heat holds the pit target with the fan; off stops the fan. |
| `sensor.ikamand_pit_temperature`, `sensor.ikamand_probe_1` to `_3` | Pit and food probes. Unknown while nothing is plugged in. |
| `sensor.ikamand_fan` | Fan output in percent. |
| `switch.ikamand_fire_it_up`, `number.ikamand_fire_it_up_duration` | Fan flat out for the set minutes to light the charcoal. |

The pit and food probes appear in every slot's probe list and the iKamand appears as a grill
controller. With the iKamand as a slot's grill controller:

- Starting the cook starts the iKamand on the grill target, and each recipe stage hands it the
  next one.
- When the meat comes off (the rest starts, or the cook is stopped) the fan is stopped, unless
  another running cook uses the same iKamand.
- After Fire it up, it goes back to the cook's grill target instead of switching off.
- Cook Manager keeps the iKamand on its target: after a power blip or a dropped connection the
  target is sent again, and the 24 hour limit the iKamand puts on a cook is renewed, so long
  cooks do not end by themselves.
- If Home Assistant restarts while the iKamand is running, the iKamand carries on.

The iKamand still does the fan regulation itself. Its range is 66 to 260 °C.

The local protocol was worked out by the
[plmilord iKamand integration](https://github.com/plmilord/Hass.io-custom-component-ikamand).

## Services

- `cook_manager.start_cook`: slot, plus any of name, probe, grill_probe, grill_controller,
  recipe, doneness, target, grill_target, weight. Probes and the controller are entity ids;
  the iKamand's own entities work here too.
- `cook_manager.stop_cook`, `cook_manager.next_stage`, `cook_manager.previous_stage`: slot.
- `cook_manager.configure_cook`: slot, plus notify and alerts (see [Notifications](#notifications)).
- `cook_manager.reload_recipes`

## Events

Every alert is also fired as a `cook_manager_event` event with `slot`, `name`, `type` and
`message`, for your own automations. Types: `started`, `stage_started`, `approaching`,
`target_reached`, `done`, `stopped`, `grill_ready`, `grill_low`, `grill_high`, `grill_falling`,
`grill_recovered`, `probe_lost`, `probe_restored`, `stalled`, `lid_opened`, `lid_closed`,
`on_heat`, `off_heat`, and `turn`. `lid_opened`, `lid_closed`, `on_heat` and `off_heat` are events only; no notification is sent for them.

## Your own recipes

Put YAML files in `config/cook_manager/recipes/` and call `cook_manager.reload_recipes`.
Temperatures are degrees Celsius.

```yaml
id: my_brisket
name: My brisket
category: beef          # beef, pork, lamb, poultry, fish or other
icon: mdi:food-steak    # optional: notification icon (default from the category)
emoji: "🥩"              # optional: in the notification title (default from the category)
safe_min: 63
# turn_at: 40           # optional: remind to turn the meat at this percent of its rise
doneness:
  - {id: sliced, name: Sliced, target: 93}
  - {id: pulled, name: Pulled, target: 96}
stages:
  - id: smoke
    name: Smoke
    grill_temp: 120
    until: {meat_temp: 70}
    notify: Wrap the brisket   # sent when this stage ends
  - id: wrapped
    name: Wrapped
    wrapped: true              # a wireless probe's ambient sensor is under the wrap
    grill_temp: 135
    until: {meat_temp: pull}
  - id: rest
    name: Rest
    rest: true
    until: {minutes: 60}
```

A stage ends on exactly one of `meat_temp` (a number, `target`, or `pull` for target minus
carryover), `grill_temp`, `minutes`, or `manual: true` (waits for Next stage). A stage's `notify`
text says what to do when it ends, and is sent in place of the next stage's name (for the last
stage, in place of "done"). A recipe
without stages cooks to the pull temperature and then rests for `rest_minutes`.

## Cook records

Every finished cook is written to its own JSON file in `config/cook_manager/cooks/`, for example
`20261121-1830_brisket.json`. The file holds the recipe, targets, weight, stages, every alert with
its time, and the full curve: one row every 30 seconds of time, meat, grill, and the grill
controller's target and output (fan percent for an iKamand), and the wireless meat probe's own
ambient reading when the grill probe is a separate one, in degrees Celsius, including the
rest. The `columns` entry names the columns. A twelve hour cook is about 50 KB. Nothing else is needed: no InfluxDB, and the files are not affected by the
Home Assistant recorder purge. They are plain files, so they can be backed up, graphed or shared.

Set `number.cook_1_weight` before starting if you know it; weight is stored with the record.

## Food safety

The built-in recipes carry the USDA FSIS safe minimum internal temperature as `safe_min`. Some
doneness levels sit below it by choice (a rare steak). Cook Manager reports temperatures; what is
safe to eat is your call. Check with a calibrated thermometer.

## Development

```
pip install -r requirements_test.txt
pytest
```

The cook logic lives in `custom_components/cook_manager/engine/` and has no Home Assistant
imports.
