# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use **Report a vulnerability** under
the repository's [Security tab](https://github.com/joe98477/ha-cook-manager/security), which
reaches the maintainer privately. Say which version you run (Settings → Devices & services →
Cook Manager), what can be done, and how to reproduce it.

Only the latest version is fixed.

## What Cook Manager touches

- It reads the temperature sensors and climate entities you choose, and sets the target of the
  grill controllers you choose.
- It writes under your Home Assistant configuration directory: `cook_manager/cooks/` (one file
  for each finished cook) and its own entry in `.storage`. It reads `cook_manager/recipes/`.
- It sends notifications through the notify services you choose and the mobile app of the people
  you choose.
- It makes no connection outside your network. The dashboard cards load nothing from elsewhere.
- **iKamand:** the device only speaks plain HTTP without a password, so anything on the same
  network can read and control it. That is how the device is made. Keep it on a network you trust.
