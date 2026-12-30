# Recipes

A recipe sets the meat target (with doneness levels if it has them), the grill target, the rest,
and the stages a cook moves through. Without one, choose **Manual** and set the targets yourself.

## Built-in recipes

Temperatures in degrees Celsius; the cards show them in your unit. The doneness listed first is
the one a cook starts with.

| Recipe | `id` | Target (°C) | Grill (°C) | Rest (min) | Stages |
|---|---|---|---|---|---|
| Beef steak | `beef_steak` | Medium rare 57, rare 52, medium 63, medium well 68, well done 72 | 230 | 5 | Cook, rest |
| Beef steak (reverse sear) | `beef_steak_reverse_sear` | Medium rare 57, rare 52, medium 63 | by stage | 5 | Slow cook, heat grill for sear, sear, rest |
| Beef roast | `beef_roast` | Medium rare 57, rare 52, medium 63, well done 72 | 160 | 20 | Cook, rest |
| Beef roast or fillet (reverse sear) | `beef_roast_reverse_sear` | Medium rare 57, rare 52, medium 63 | by stage | by stage | Slow cook, heat grill for sear, sear, rest |
| Beef brisket (low and slow) | `beef_brisket` | Sliced 93, pulled 96 | by stage | by stage | Smoke, wrapped, rest |
| Beef short ribs | `beef_short_ribs` | 95 | 125 | 30 | Cook, rest |
| Beef burgers | `beef_burgers` | 71 | 220 | 3 | Cook, rest |
| Pulled pork (shoulder) | `pork_pulled` | 95 | by stage | by stage | Smoke, wrapped, rest |
| Pork loin or chops | `pork_loin` | Medium 63, well done 71 | 180 | 5 | Cook, rest |
| Pork ribs | `pork_ribs` | 93 | 120 | 15 | Cook, rest |
| Sausages | `pork_sausages` | 72 | 180 | none | Cook |
| Lamb leg roast | `lamb_leg` | Medium 63, medium rare 57, well done 72 | 160 | 20 | Cook, rest |
| Lamb shoulder (low and slow) | `lamb_shoulder` | 93 | 130 | 30 | Cook, rest |
| Whole chicken | `chicken_whole` | 74 | 180 | 15 | Cook, rest |
| Chicken breast | `chicken_breast` | 74 | 200 | 5 | Cook, rest |
| Chicken thighs or wings | `chicken_thighs` | 80 | 190 | 5 | Cook, rest |
| Whole turkey | `turkey_whole` | 74 | 165 | 30 | Cook, rest |
| Salmon | `salmon` | Medium 52, cooked through 63 | 180 | 3 | Cook, rest |

Steak, the beef roasts, pork loin and lamb leg are taken off 3 or 4 °C before their target, which
they reach while resting. "By stage" means the recipe's stages set it: a brisket smokes at 120 °C and
goes to 135 °C once wrapped.

## Food safety

The built-in recipes carry the USDA FSIS safe minimum internal temperature as `safe_min`. Some
doneness levels sit below it by choice (a rare steak). Cook Manager reports temperatures; what is
safe to eat is your call. Check with a calibrated thermometer.

Several built-in doneness levels are below the safe minimum for their meat: rare and medium rare
beef and lamb, and medium salmon. Nothing warns you when you pick one.

## Your own recipes

Put YAML files in `config/cook_manager/recipes/` and call `cook_manager.reload_recipes`.
Temperatures are degrees Celsius. Recipe files are plain YAML: `!include`, `!secret` and
`!env_var` are not followed, so a recipe from someone else cannot read anything on your system.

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

The keys of a recipe, besides its stages:

| Key | Meaning |
|---|---|
| `id`, `name` | The id is what `start_cook` takes; the name is what the cards show. A recipe of your own with the id of a built-in one replaces it. |
| `category` | `beef`, `pork`, `lamb`, `poultry`, `fish` or `other`. Picks the notification icon and emoji. |
| `doneness` | A list of `id`, `name` and `target`. The first one is the default. |
| `target` | The meat target, for a recipe with no doneness list. |
| `carryover` | Degrees the meat goes on rising after it comes off. "Take it off" is sent this many degrees before the target: the pull temperature. Default 0. |
| `grill_temp` | The grill target for the whole recipe. A stage can set its own. |
| `rest_minutes` | The rest, for a recipe without stages. |
| `turn_at` | Percent of the meat's rise at which to send "turn it over" (see [Turn reminder](how-a-cook-runs.md#turn-reminder)). |
| `safe_min` | A note of the food-safety minimum. It is not shown and nothing is checked against it. |
| `icon`, `emoji` | For the notification, in place of the category's. |

A stage ends on exactly one of `meat_temp` (a number, `target`, `pull` for target minus
carryover, or so many degrees short of either: `target - 10`), `grill_temp`, `minutes`, or
`manual: true` (waits for Next stage). A stage that waits for the grill (the heat-up before a
sear) also ends when a wireless probe shows the meat going back on. A stage's `notify`
text says what to do when it ends, and is sent in place of the next stage's name (for the last
stage, in place of "done"). A recipe
without stages cooks to the pull temperature and then rests for `rest_minutes`.
