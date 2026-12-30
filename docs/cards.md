# Dashboard cards

Five cards come with the integration. There is nothing to install or register; after a restart
they are in the card picker under "Cook Manager". The curves on the pit and cook cards come from
the Home Assistant recorder; the history card reads Cook Manager's own cook records.

## Pit card

![The pit card](images/pit-card.png)

```yaml
type: custom:cook-manager-pit-card
```

Every pit, each with its cooks under it. For several cooks at once this one card takes the place
of a cook card for each slot. A pit shows its temperature against its target, the controller's fan
(or how long it has been lit), **Light the pit** and the pit target; the cog opens its probe and
controller. A pit whose cooks are over shows "Nothing on", with **Watch it again** and **Put out**. Under it is one line for each cook: a ring that fills as it cooks, the name, the time
left, the meat temperature against its pull temperature, and the initial of whoever started it when
that is not you. Tap a line and the whole cook unfolds in place, the same as the cook card. **Add a
cook** takes a free slot, clears what the last cook left in it and opens its setup, already in that
pit. Tap the pit temperature for a graph of the pit since it was lit: the target as it was moved
(by hand or by a recipe stage), with the grill tolerance shaded either side of it, and the time,
reading and target under your finger. It comes from the Home Assistant recorder and is refreshed
every minute while it is open. When someone else is cooking too, **All cooks / Mine** appears at the top. Cooks in no pit are
listed under "Other cooks".

`pit: Kamado Joe` shows that one pit only, for a page or a column for each pit.

A slot is held from **Add a cook** until its cook is stopped or **Remove** is pressed. When every
slot is held, the one that was set up and never started the longest ago (and more than five
minutes ago) is given to the next person, and failing that the cook that finished longest ago. Raise **Cook slots** in the setup
options if you run out.

## Cook card

![The cook card](images/cook-card.png)

```yaml
type: custom:cook-manager-cook-card
slot: 1
```

One cook slot. While idle it is the setup: name, recipe, doneness, pit, probes, to a temperature
or by time, targets, Start. The
cog opens the slot's settings: who gets its alerts, which alerts, grill controller and weight. While a cook runs it shows the meat temperature on a dial that fills
towards the pull temperature, the grill, the time left and when it will be ready, the rate, the
curve since the start, the recipe stages, and Next stage and Stop.

## iKamand card

```yaml
type: custom:cook-manager-ikamand-card
```

The iKamand: pit temperature dial, fan output, food probes, pit target, hold or turn off, and
Fire it up. With more than one iKamand add `host: 192.168.1.50`.

## Summary card

![The summary card](images/summary-card.png)

```yaml
type: custom:cook-manager-summary-card
navigation_path: /lovelace/bbq
```

A small card for a home page: one line for each running cook with its temperature, pull
temperature, time left and a ring that fills as it cooks. With pits, the cooks are grouped under
a line for each lit pit with its temperature and state. Tapping it opens `navigation_path`.
It takes no space while nothing is cooking; with `show_idle: true` it stays, and says so.

## History card

| | |
|---|---|
| ![The history card](images/history-card.png) | ![A past cook opened](images/history-cook.png) |

```yaml
type: custom:cook-manager-history-card
limit: 8
```

Past cooks, newest first: name, date, how long it took, the peak meat temperature and the target.
`limit` is how many are listed before "Show more", and `title` replaces the heading. Tapping a cook opens it: the meat and grill
curves with the pull temperature, the stage changes and the rest marked, the readings at any point
under your finger, and everything that happened with its time. **Delete this cook** at the bottom
removes it from the list together with its record file, after asking. Only an administrator
sees it and may delete a cook. It reads the
[cook records](reference.md#cook-records), so it goes back as far as they do (the last 500 cooks).
