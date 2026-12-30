# iKamand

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
  another running cook uses the same iKamand. As a pit's controller it holds the pit's target
  until the pit goes out (see [Pits](pits.md)).
- After Fire it up, it goes back to the cook's grill target instead of switching off.
- Cook Manager keeps the iKamand on its target: after a power blip or a dropped connection the
  target is sent again, and the 24 hour limit the iKamand puts on a cook is renewed, so long
  cooks do not end by themselves.
- If Home Assistant restarts while the iKamand is running, the iKamand carries on. A Fire it up
  that was running still ends at its time, and then goes back to the target or switches off.

The iKamand still does the fan regulation itself. Its range is 66 to 260 °C.

The local protocol was worked out by the
[plmilord iKamand integration](https://github.com/plmilord/Hass.io-custom-component-ikamand).
