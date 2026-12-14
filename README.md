# Platinum Elite

Home Assistant custom integration for the Platinum Elite controller.

## Status

Early development. Expect breaking changes.

## How it works

The integration is cloud-only. It talks to the Platinum Elite controller through the vendor's AWS IoT cloud, the same way the mobile app does, so it needs an internet connection.

## Installation

Install through HACS as a custom repository:

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/marcins/ha-platinum-elite` with category **Integration**.
3. Install **Platinum Elite** and restart Home Assistant.

## Pairing

Add the integration in Home Assistant and enter the 6-digit pairing code shown on the wall tablet. You must be at the tablet to get the code.

Pairing creates a dedicated cloud identity for Home Assistant, the same way the mobile app does. The tablet lists it as a paired device.

If Home Assistant can no longer sign in, or the tablet removes it, Home Assistant asks you to pair again. Enter a new code from the tablet. If the old identity was rejected, or was created by a version before 0.2.0, a new one is created. Your entities stay the same either way. If a new identity was created, Home Assistant says so, and the old one may still be listed on the tablet. Remove it there.

Identities created before 0.2.0 include part of their password in the username. To replace one, remove Home Assistant from the tablet's paired devices. Home Assistant then asks you to pair again and creates a new identity.

If you enter a code for a tablet that is already set up, or for a different tablet while pairing again, Home Assistant removes the pairing it just made. If it can't, it asks you to remove the extra entry on the tablet.

Deleting the integration in Home Assistant only closes the local connection. The identity stays paired until you remove it from the tablet.

## Development

```bash
scripts/setup
```

```bash
scripts/develop
```

Then open http://127.0.0.1:8123. The dev instance only listens on loopback. To reach it from another device, change `http.server_host` in `config/configuration.yaml`.

- `config/` persists the dev Home Assistant instance.
- `uv run pytest` runs the tests.
- `scripts/lint` formats and lints.

## Disclaimer

This project is not affiliated with the manufacturer.

## Licence

MIT. See [LICENSE](LICENSE).
