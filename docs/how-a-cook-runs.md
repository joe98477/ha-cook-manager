# How a cook runs

What Cook Manager reads from the probes while a cook is on: the meat going on and coming off, the lid, the rest, the turn, and when the grill is worth an alert. None of it needs setting up; this is the reference for when it does something you did not expect.

## On the grill, lid open and off the heat

With a wireless probe and its own ambient sensor as the grill probe, a cook can be set up and
started with the meat still on the bench. The card shows "Waiting for the meat to go on" until the
ambient climbs 20 °C above the lowest it has read since Start (or reads 60 °C or more). Time
remaining and progress run from that moment, and it is in the cook record as `on_heat_at`.

A probe with no ambient sensor (a wired probe) cannot show the meat going on, so the cook counts
as on the grill from Start. Started with the probe still lying in the air, it corrects itself
when the probe goes into the meat: a reading under where the cook began becomes the new start,
and progress, the turn reminder and the time estimate run from there. With pits there is no need
to start early: light the pit, and add the cook when the meat goes on.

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

With any probe, wired ones included, the meat reading itself shows the probe leaving the meat.
At the pull temperature "take it off" is sent and the cook stays where it is, however long the
meat is left on. Then:

- **The probe is pulled out.** Meat does not change by degrees within a minute. A reading that
  falls 5 °C or more within a minute (out into the air), or jumps 10 °C or more (left hanging over
  the fire), is the probe out of the meat. The rest starts, timed from the last reading in the
  meat. What the probe reads from then on is not shown as the meat temperature
  (`sensor.cook_1_temperature` is unknown, `probe_out` is true) and does not count towards the peak.
- **The probe stays in.** Press **Next stage** when the meat comes off. Without that, the rest
  starts once the reading has sunk 10 °C under its peak, timed from the peak, so the cook still
  ends by itself.
- **The thermometer is switched off or unplugged.** The rest starts from its last reading.

The same is watched for while a cook rests and after it is done, so a probe pulled out later is
not shown as the meat either.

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
- **Wrapped.** Off and back on, or a recipe stage marked `wrapped: true`, and the card says so.
  Reading under the pit is not taken as a wrap: beside the meat the sensor reads 15 to 50 °C
  under a pit probe with nothing round it.

The grill alerts and the time estimate keep going by the pit probe, which reads the grill itself
and is not affected by a wrap. The card shows the reading under the grill temperature as "at
the meat", and it is in the cook record and on the history card's curve.

## Cooking by time

Set **By time** on the cook card (or `number.cook_1_cook_time` above 0) and the cook runs for that
many minutes. No meat probe is needed. One can still be chosen; its temperature is shown and
recorded but does not end the cook.

- The recipe's stages are left out: the cook is the minutes, then the recipe's rest if it has one.
- "2 min to go" is sent two minutes before the end (one minute for cooks under ten minutes, none
  under four), then "Time is up, take it off".
- **Remind me to turn** sends "Turn it over" half-way. It is on to begin with for recipes that
  turn their meat.
- The cook time can be changed while it runs. **Take it off now** ends it early and starts the
  rest; a cook with no rest is ended with Stop.
- When it is done, **Same again** starts the same cook over, for the next batch.

Setting the cook time back to 0 cooks to the meat target again.

## Turn reminder

Recipes for meat cooked over direct heat (steak, burgers, pork loin or chops, chicken breast and
thighs) send "turn it over" once. It goes by the meat's temperature: 40 % of the rise from when
it went on the grill to the pull temperature, so 34 °C for a chicken breast that went on at 8 °C
and comes off at 74 °C. The centre runs behind the outside, and heat already in the first side
keeps reaching it after the turn; that is why it is before half-way.

How fast the meat is rising moves it between 30 % and 50 %: the turn is due when the centre is
four minutes of rise short of half-way. Hot and fast is nearer 30 %, gentle heat nearer 50 %.
Set `turn_at` (a percentage, 10 to 90) on your own recipes; it applies to the stage that cooks
to the pull temperature. The reminder is part of the "Stage changes, turn" alerts.

## Reverse sear

"Beef steak (reverse sear)" and "Beef roast or fillet (reverse sear)" run in four stages:

1. **Slow cook** at a low pit (110 °C for the steak, 120 °C for the roast) to 11 or 10 °C short
   of the target, whatever the doneness. Then "Take it off and rest it while the grill heats up".
2. **Heat grill for sear.** Ends when the pit reaches 245 °C (230 °C for the roast), when a
   wireless probe shows the meat back on the grill, or with Next stage.
3. **Sear** to the pull temperature, then "take it off".
4. **Rest.**

The sear goes by the meat probe, so a wired probe has to be back in the meat for it; without
one, press Next stage when the sear is done.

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
count towards it. When the target is changed with the grill at or above its old target, the fall is
judged from then on: a pit that drifted from 148 to 136 against 120 and is raised to 250 for a sear
is heating up, not running out of fuel. One that was already under its target keeps its fall.

Meat that has not risen at all for 15 minutes is reported as stalled at any temperature, not
only in the 55 to 82 °C band of the low-and-slow stall. "Stall detected" is off by default; turn
it on per cook or in the setup options.
