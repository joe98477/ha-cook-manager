# Probes

Cook Manager reads temperature sensors that other integrations provide. It does not care about
the brand, and probes from different thermometers can be mixed in one cook.

## What works

| What Home Assistant has | How Cook Manager uses it |
|---|---|
| A sensor with a temperature (a wired probe on a multi-probe thermometer, an ESPHome sensor, anything else) | A meat probe, a grill probe or a pit probe. |
| A wireless meat probe that also has an ambient sensor | The meat probe, and its ambient sensor as the grill probe. The ambient shows the meat going on and coming off the grill (see [How a cook runs](how-a-cook-runs.md)). |
| A climate entity (a pellet grill, a controller from another integration) | Its current temperature as a probe, and the entity as a grill controller that is handed the grill target. |
| A Kamado Joe iKamand, first generation | Read and controlled directly, with no other integration (see [iKamand](ikamand.md)). |

A wireless probe's ambient sensor is found by itself. It has to be on the same device as the meat
sensor in Home Assistant, have `ambient` in its entity id, and carry the same probe number if there
is one (`..._probe_2` and `..._probe_2_ambient`). Tick both sensors under **Probes** in the setup
options.

Sensors in °F are converted. Cook Manager works in degrees Celsius inside and shows the unit Home
Assistant is set to.

So far it has been used with an Inkbird INT-14 (four wireless probes, through the `inkbird_int14`
custom integration) and an iKamand. If you run it on something else, an
[issue](https://github.com/joe98477/ha-cook-manager/issues) saying how it went is welcome, whether
it worked or not.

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
