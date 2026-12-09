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

## Development

```bash
scripts/setup
```

```bash
scripts/develop
```

Then open http://localhost:8123.

- `config/` persists the dev Home Assistant instance.
- `uv run pytest` runs the tests.
- `scripts/lint` formats and lints.

## Disclaimer

This project is not affiliated with the manufacturer.

## Licence

MIT. See [LICENSE](LICENSE).
