# Troubleshooting

## The cards are not in the card picker

Or a dashboard says "Custom element doesn't exist: cook-manager-pit-card".

The cards are loaded by the integration when Home Assistant starts, so:

1. Check that Cook Manager is set up under **Settings → Devices & services**. The cards are only
   loaded once it is.
2. Restart Home Assistant after installing or updating.
3. Reload the page with the browser's cache bypassed (Ctrl+Shift+R, or Cmd+Shift+R on a Mac). In
   the phone app, reset the frontend cache from the Companion app settings (under Debugging on an
   iPhone, Troubleshooting on Android), then close and reopen the app.

There is no dashboard resource to add. If you added one by hand, take it out again.

## A probe is not in the list

A cook only offers probes that could be used right now. A probe is left out when:

- its sensor has no reading, or is unavailable;
- it reads one of the **Readings that mean no probe** in the setup options (`-1` to begin with),
  which is what some thermometers report with nothing plugged in;
- one of its **Probe link sensors** says its thermometer is disconnected or the probe is in its
  dock, or it has been quiet for longer than **Probe silent for**
  (see [Probes that are not really there](probes.md#probes-that-are-not-really-there));
- it is in the meat of another running cook, or is the pit probe of a lit pit;
- it is not ticked under **Probes** in the setup options.

`sensor.cook_manager_probes_online` lists every probe that has a reading and what is using it.

## No alert arrives

Alerts go to whoever pressed Start, found through Home Assistant's people:

1. The user who pressed Start has to be linked to a person (**Settings → People**).
2. That person's phone, with the Home Assistant app, has to be among the person's devices.
3. If no phone is found, or an automation started the cook, the alert goes to the services under
   **Notify (everyone)** in the setup options. With none chosen there, nothing is sent.

Also check the alert itself is on: the cog on the cook card for this cook, and **Alerts to send**
in the setup options for the standard set. "Stall detected" and "grill back in its band" are off
to begin with.

Every alert is fired as a `cook_manager_event` event whether or not it is sent. Watch for it under
**Developer tools → Events** to tell an alert that was not raised from one that did not arrive.

The app allows 500 pushes a day to each phone. A phone that is near that is updated less often, and
from 470 only alerts are sent (see [Notifications](notifications.md)).

## There is no curve on a card

The curve on the cook card and the pit card comes from the Home Assistant recorder.

- It appears once there are three readings, a minute or so into the cook.
- If the recorder is off, or Cook Manager's sensors are excluded from it, there is no curve. The
  rest of the card works without it.

The history card does not need the recorder; it reads Cook Manager's own files. "The file with
this cook's curve is no longer there" means the file under `config/cook_manager/cooks/` was
removed.

## There is no time remaining

No estimate is shown:

- in the first minutes, before there is enough of a curve;
- while the meat is not rising: a low-and-slow stall, or meat that has been taken off to wrap;
- while the grill reads colder than the meat's target (not lit yet, or the meat is not on);
- with a wireless probe, until the meat has gone on the grill
  (see [How a cook runs](how-a-cook-runs.md#on-the-grill-lid-open-and-off-the-heat)).

## The rest started too soon, or did not start

**Back to cooking** on the card takes a resting or finished cook back a stage. **Next stage**
moves it on by hand. What starts the rest by itself depends on the probe; see
[How a cook runs](how-a-cook-runs.md#on-the-grill-lid-open-and-off-the-heat).

## After a restart

A running cook carries on. Its probes get five minutes to report again before one is reported
missing, since thermometer integrations take a while to reconnect. An iKamand that was holding a
temperature keeps it.

## The iKamand is offline

- Give it a fixed address in your router, and enter that address in the setup options.
- Remove any other iKamand integration. Two programs commanding one iKamand will fight.
- It has to be reachable from Home Assistant on port 80, on the same network or routed to it.

## Asking for help

Open an [issue](https://github.com/joe98477/ha-cook-manager/issues) with your Cook Manager and Home
Assistant versions and what thermometer you use. Two files say most of what there is to know:

- **Diagnostics.** Settings → Devices & services → Cook Manager → the three dots → **Download
  diagnostics**. The setup options and the state of every cook and pit as they are now. Addresses,
  notify services and user ids are left out; the entity ids of your probes are in it.
- **The cook's record**, if it is about how a cook ran: its file from `config/cook_manager/cooks/`,
  which holds the whole curve and every alert.

For more detail in the log, add this to `configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.cook_manager: debug
```
