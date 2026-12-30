# Notifications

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

When a cook is stopped its slot goes back to **Whoever starts the cook**, so the next person to
use the slot does not send their alerts to the last one's list.

On phones with the Home Assistant app each cook has one live notification, from Start until the
cook is stopped or leaves its slot by itself after it is done:

- It is a **Live Update** on Android 16 and later (pinned at the top, with a chip in the status
  bar) and a Live Activity on iOS 17.2 and later. Older phones show it as an ordinary
  notification with the same content.
- **The time left counts down on the phone itself**, second by second, to the expected finish
  (or the end of the rest), so it is always current without anything being sent. A **progress
  bar** shows how far the meat has come towards its pull temperature, or how far the rest has run.
  While there is nothing to count down (waiting for the meat to go on, "take it off") the status
  bar chip shows the meat temperature instead.
- The text says where the cook stands ("Meat 52° of 73° · grill 141°"), and under it the last
  alert with its time. It is updated without a sound when that changes: each degree of the meat
  in the last 10 °C before its pull temperature and every second degree before that, the grill
  by 5 °C, the cook's state, or the finish time by two minutes or a tenth of the time left. At
  most once a minute.
- An alert sounds on the same notification and leads with itself until the next update.

The Home Assistant app allows 500 pushes a day per phone through its cloud relay (reset at
midnight UTC). A cook sends about 30 to 40 an hour, so several at once fit. A phone that has had
400 today is updated every five minutes, and from 470 only alerts are sent. Notifications that
reach the phone over its own connection to Home Assistant (the app's persistent connection, on
the home network) go round the cloud relay, and should not count towards it.
Swipe the notification away and it stays away until the next alert.
On Samsung phones the status bar chip for apps other than Samsung's own may need "Live
notifications for all apps" in the developer options.

The title starts with an emoji for the kind of meat, and on
Android the notification icon matches it (steak, drumstick, fish, pig, sheep; a grill for a cook
without a recipe). A recipe can set its own with `icon` and `emoji`. "Target reached", "done" and "probe lost" are sent as
time-sensitive on iOS and on their own high-importance channel ("Cook alerts") on Android; whether
they sound through Do Not Disturb is set on the phone, per channel. Other notify services get a
plain title and message.

The standard set of alerts, for slots that have not chosen their own, is under **Alerts to send**
in the setup options. "Stall detected" and "grill back in its
band" are off by default. Every alert still fires as an event either way.
