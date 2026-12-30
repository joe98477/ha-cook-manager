# Reference

Entities, services, events and the cook record files.

## Entities

For each slot (`Cook 1`, `Cook 2`, …):

| Entity | Purpose |
|---|---|
| `sensor.cook_1` | Status: idle, cooking, resting, done. Attributes carry the detail. A done cook goes back to idle by itself (see below). |
| `sensor.cook_1_temperature`, `sensor.cook_1_grill_temperature` | The chosen probes. The meat one is unknown once the probe has been pulled out of a cook that is resting or done. |
| `sensor.cook_1_time_remaining`, `sensor.cook_1_finish_time` | To the pull temperature while cooking, rest left while resting. |
| `sensor.cook_1_progress`, `sensor.cook_1_stage` | Progress to the pull temperature, current stage. |
| `binary_sensor.cook_1_attention` | On when done, at temperature and waiting to come off, the probe is lost or, while it is cooking, the grill is out of its band. |
| `select.cook_1_probe`, `select.cook_1_grill_probe`, `select.cook_1_grill_controller` | What the slot uses. |
| `select.cook_1_recipe`, `select.cook_1_doneness` | Recipe and doneness; choosing them fills in the targets. |
| `number.cook_1_target`, `number.cook_1_grill_target` | Targets; can be changed during a cook. |
| `number.cook_1_weight` | Weight of the meat, optional; stored with the cook record. |
| `select.cook_1_pit` | The pit the cook is in, or None. |
| `number.cook_1_cook_time` | Minutes for a cook by the clock; 0 cooks to the meat target. |
| `text.cook_1_name` | Name used in alerts. |
| `button.cook_1_start`, `button.cook_1_stop`, `button.cook_1_next_stage`, `button.cook_1_previous_stage` | Controls. |

A done cook leaves its slot by itself, as Stop would: half an hour after it was done once its
probe is out of the meat (pulled out, docked, switched off, or the cook had none), and after six
hours whatever the probe reads. Its notification goes with it. The slot keeps its setup for
cooking the same again.

For each pit (here one named `Kamado Joe`), on a device of its own:

| Entity | Purpose |
|---|---|
| `sensor.kamado_joe` | Status: off, heating, ready, low, high, or idle (lit, its cooks over). Attributes carry the probe, controller, target, fan output, lid, who lit it, since when it is idle and its cook slots. |
| `sensor.kamado_joe_temperature` | The pit probe's reading. |
| `select.kamado_joe_pit_probe`, `select.kamado_joe_controller` | What reads the pit and what holds its temperature. |
| `number.kamado_joe_target` | The pit's target. |
| `switch.kamado_joe_lit` | On while the pit is lit. Refuses to turn off while meat is cooking in the pit. Turning it on again has an idle pit watched afresh. |

Shared: `binary_sensor.cook_manager_cooking` (any cook running),
`sensor.cook_manager_active_cooks`, `sensor.cook_manager_probes_online` (each probe with what is
using it).

## Services

Temperatures given to a service are degrees Celsius, whatever unit Home Assistant shows. `target`
takes 0 to 150 and `grill_target` 0 to 500.

- `cook_manager.start_cook`: slot, plus any of name, pit, probe, grill_probe, grill_controller,
  recipe, doneness, target, grill_target, weight, minutes, turn_reminder. `recipe` is a recipe's
  id (see [Recipes](recipes.md)), `doneness` an id or name from that recipe. Probes and the
  controller are entity ids; the iKamand's own entities work here too. `pit` is a pit's name;
  `minutes` above 0 makes it a cook by the clock. Like the other fields it stays with the slot:
  send `minutes: 0` to cook to a temperature in a slot that was last used by the clock.
- `cook_manager.stop_cook`, `cook_manager.next_stage`, `cook_manager.previous_stage`: slot.
- `cook_manager.configure_cook`: slot, plus notify, alerts (see [Notifications](notifications.md))
  and turn_reminder. `notify` is a list of any of `starter` (whoever starts the cook), `all`
  (everyone), and person entity ids such as `person.alex`. `alerts` is a list of `approaching`,
  `target_reached`, `stage_started`, `done`, `grill_ready`, `grill_band`, `grill_recovered`,
  `probe` and `stalled`; leave it out, or send nothing for it, to go back to the standard set.
- A pit is lit and put out with its switch, and set with its selects and number.
- `cook_manager.reload_recipes`

## Events

Every alert is also fired as a `cook_manager_event` event with `slot`, `name`, `type` and
`message`, for your own automations. Types: `started`, `stage_started`, `approaching`,
`target_reached`, `done`, `stopped`, `grill_ready`, `grill_low`, `grill_high`, `grill_falling`,
`grill_recovered`, `probe_lost`, `probe_restored`, `stalled`, `lid_opened`, `lid_closed`,
`on_heat`, `off_heat`, and `turn`. `lid_opened`, `lid_closed`, `on_heat` and `off_heat` are events
only; no notification is sent for them. Most types carry more, in degrees Celsius: `temperature`,
`grill_target`, and for a stage change the stage's `stage`, `stage_index`, `grill_temp` and `rest`.

A pit fires the same event with `pit` (its id), `name` (its name) and `slot: null`: `pit_lit`,
`pit_idle`, `pit_out`, and its own `grill_ready`, `grill_low`, `grill_high`, `grill_falling`,
`grill_recovered`, `lid_opened` and `lid_closed`. A cook in a pit still fires its own grill events
with its `slot`, so an automation on `grill_low` that should act once for a pit can filter on
`slot` being null.

## Cook records

Every finished cook is written to its own JSON file in `config/cook_manager/cooks/`, for example
`20261121-1830_brisket.json` (a second cook of the same name started in the same minute gets
`_2` added). The file holds the recipe, targets, weight, stages, every alert with
its time, and the full curve: one row every 30 seconds of time, meat, grill, and the grill
controller's target and output (fan percent for an iKamand), and the wireless meat probe's own
ambient reading when the grill probe is a separate one, in degrees Celsius, including the
rest. The `columns` entry names the columns. A twelve hour cook is about 50 KB. Nothing else is needed: no InfluxDB, and the files are not affected by the
Home Assistant recorder purge. They are plain files, so they can be backed up, graphed or shared.
A record names the entities its probes and controller were read from; take the `sources` entry
out before sharing one if you would rather not show those. A cook that drops off the end of the
list of 500 has its file removed with it.

Set `number.cook_1_weight` before starting if you know it; weight is stored with the record.
The record also says which pit the cook was in, and for a cook by the clock its minutes.
