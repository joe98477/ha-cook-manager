# Pits

With more than one grill going, and more than one person cooking, the grill belongs to the pit and
not to each cook. Name your pits under **Pits** in the setup options. Each pit then has:

- **A pit probe**, chosen on the pit. Thermometers move between pits, so it is a setting you change
  when you light the pit, not part of the setup options. It can be changed while the pit is lit.
- **A target**, the one grill target of every cook in the pit.
- **A controller**, if you use one: a built-in iKamand or a climate entity. Leave it at None to
  run the pit by hand.
- **Lit or not.** Light the pit and it is watched from then on: up to temperature, above or below
  its band, losing heat, lid open. No cook is needed, so a smoker can be lit with a thermometer in
  it an hour before the meat and its probes go on. Starting a cook in a pit lights it.
- **Idle after its cooks.** When the last cook on its grill comes off (its rest starts, it is done
  or it is stopped) the pit stays lit and its controller keeps its target: the meat may go back on
  for a sear, or the next cook may follow. It is idle from then: still read, and shown as "Nothing
  on", but no alerts are sent about it, so a fire left to die says nothing. Starting a cook in it,
  or **Watch it again** on the pit card, has it watched afresh. An idle pit goes out by itself when
  its probe has read under half its target (and under 60 °C) for 15 minutes, when it has had no
  reading at all for 15 minutes (the thermometer switched off), or after two hours; **Put out**
  does it by hand.

A cook is put in a pit with **Add a cook** on the pit card (or `select.cook_1_pit`). In a pit:

- Its grill probe, grill target and controller are the pit's. Changing one from a cook changes it
  for the pit.
- Without a pit probe a wireless meat probe still brings its own ambient sensor, as outside a pit.
  With a pit probe the ambient sensor is read beside it
  (see [A wireless meat probe with a separate pit probe](how-a-cook-runs.md#a-wireless-meat-probe-with-a-separate-pit-probe)).
- **Grill alerts are sent once for the pit**, not once for each cook in it, to whoever lit the pit
  and everyone with a cook running in it. The title is the pit's name. The cooks still show the
  grill state, and their `grill_*` events still fire.
- **Meat alerts name the pit**: "🍗 Chicken · Kamado Joe".
- A recipe stage that sets a grill temperature (a sear after a slow start) moves the pit's target
  while that cook is the only one cooking in the pit, or when the others in it are already at a
  stage that asks for the same temperature (two fillets going on to their sear). Choosing a recipe sets the target of a
  pit that is not lit and has no other cook waiting in it; otherwise the pit stays as it was set,
  and the cook card offers the recipe's temperature with one tap.

A meat probe in a running cook is not offered to another cook, nor as a grill or pit probe, and
the probe of a lit pit is not offered as a meat probe. The ambient sensors of wireless probes are
offered as grill and pit probes only.

Pits are optional. With none named, everything works slot by slot as before.
