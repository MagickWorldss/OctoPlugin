# Lavka

OctoPrint plugin for a one-printer shop: camera, queue, a public page, and Telegram. English is the main language. The public page and the bot also switch between English, Lithuanian, and Russian. This repository is the source. The running shop in the screenshot is [Smokier-House](https://smokier-house-server.taildc5a8d.ts.net/).

The OctoPrint tab is for the owner. The browser page is for the customer. Printer controls are not on the public page.

![Smokier-House shop](docs/shop.jpg)

## What a customer sees

- Live camera and the table state.
- How many orders are in the queue, and a rough time until the queue ends. Other people's names, files, and addresses stay hidden.
- A form: STL or 3MF, spool, color, shipping, Telegram.
- A price in three lines. **Item** is plastic plus labor, without shipping. **Total** is the item plus the chosen shipping. Stars are counted from the total.
- After the print, the bot offers the same amount as a Revolut transfer or a Telegram Stars invoice.
- A **Printed** shelf and an **I want the same** button.
- Language switch: EN / LT / RU. The choice is kept in a cookie.

While there is only an STL, the price is an estimate: volume × density × fill × euros per gram. Fill does not see supports. When the slice provides grams and hours, that same order is recalculated with the rates stored on it and becomes "from the slice".

Default labor is electricity plus 1 € per hour. At 0.35 €/kWh and about 110 W that is 0.0385 €/h of electricity, so 1.0385 €/h. Until the slice has hours, the rate is spread over 12 g/h (0.0865 €/g). Changing the numbers in settings applies to the next order only.

## What the owner sees

The plugin tab in OctoPrint starts with **Printed**: title, the item price without shipping, a photo, and an optional STL/3MF. Cards already on the shelf are listed there, with a remove button. The public page only displays them. A new file order is not published by itself.

Below that: the camera, then the queue with contacts and the buttons "This is printing", "Money arrived", "Shipped", "Delivered".

Settings are in English. Pick the tab language (English, Lithuanian, or Russian) and, if the tab should leave the navbar, uncheck "Show this tab in the OctoPrint navbar". The catalog lives on that tab, so leave it visible while uploading photos. This is not an OctoPrint skin.

Stars are marked paid automatically. The bot cannot see a Revolut transfer; confirm it with "Money arrived". The Revolut link carries the amount and the order number.

A camera-only page for a stream window is `/cam`. The public MJPEG address is `/webcam/stream`. Website, Telegram snapshots, and a restream are separate HTTP clients of the same camera server, so they do not take the camera away from each other.

## Install

Step by step, including the public page, the bot, and Tailscale, is in [INSTALL.md](INSTALL.md). Do not publish OctoPrint port 5000.

In OctoPrint's plugin manager, use the release archive, or install from the [plugin repository](https://plugins.octoprint.org/) once the listing is accepted:

```bash
pip install https://github.com/MagickWorldss/OctoPlugin/archive/refs/tags/0.6.3.zip
```

The plugin does not install services and does not phone home. The public page and the bot are separate programs next to OctoPrint: `lavka_public.py`, `lavka_telegram.py`, `docs/lavka-tiktok.service`.

The bot token stays in `lavka-data/telegram.env` (`LAVKA_TELEGRAM_TOKEN=...`, mode 600) or in settings. It is not in git.

## Donate

This is not payment for an order.

- [Revolut](https://revolut.me/smokier)
- [PayPal](https://paypal.me/Rubasheuski)

## License

AGPL-3.0-or-later
