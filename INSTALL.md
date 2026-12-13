# Install Lavka

The OctoPrint plugin is the owner tab: catalog, camera, queue, order status. The public page, the Telegram bot, and Tailscale are separate. The plugin does not start them.

Do not publish OctoPrint port 5000 on the internet. The public page is the only thing that should be reachable by a link.

## 1. Plugin

In OctoPrint: Settings → Plugin Manager → Get More → from URL:

```
https://github.com/MagickWorldss/OctoPlugin/archive/refs/tags/0.6.3.zip
```

Restart OctoPrint. Open the Lavka tab. The printed catalog is the first block. Prices, spools, shipping, the Revolut link, and the star rate are in the plugin settings. A saved star rate of 0 is raised once to 0.0229 (100 stars = 2.29 €). Later changes apply only to the next order.

## 2. Public page

The page and the bot read the same data directory as the plugin.

- Inside the OctoPrint container that directory is `/octoprint/lavka-data`.
- On this style of host it is `/opt/stacks/octoprint/lavka-data`.
- Override either with the environment variable `LAVKA_DATA`.

From a checkout of this repository:

```sh
chmod +x scripts/install-companion.sh
./scripts/install-companion.sh
```

The script installs two user systemd units and starts the public page on `127.0.0.1:8788`. It does not write a bot token.

If systemd user services should survive logout:

```sh
sudo loginctl enable-linger "$USER"
```

## 3. Telegram bot

Create a bot in BotFather. Save the token only on the server, mode 600:

```
/opt/stacks/octoprint/lavka-data/telegram.env
```

```
LAVKA_TELEGRAM_TOKEN=
```

See `docs/telegram.env.example`. Do not commit that file. Then:

```sh
systemctl --user enable --now lavka-telegram.service
```

Open the bot once and press Start. Until then Telegram will not deliver messages to that chat. Put the bot username, without `@`, in the plugin settings.

## 4. Tailscale

Install Tailscale from [tailscale.com/download](https://tailscale.com/download) and sign in:

```sh
sudo tailscale up
```

Publish only the public page:

```sh
tailscale funnel --bg http://127.0.0.1:8788
```

OctoPrint stays on the tailnet, for example `http://100.x.x.x:5000`. Cura’s “add printer by IP” wants that bare IP, not a URL with `http://`.

To turn the public link off:

```sh
tailscale funnel --https=443 off
```

## 5. Check

- `http://127.0.0.1:8788/` shows the camera, the queue, and the order form.
- `http://127.0.0.1:5000/webcam/?action=snapshot` returns a JPEG and does not require the OctoPrint interface to be public.
- A new order appears in the Lavka tab and as a file under OctoPrint → Files. The bot sends that file to the owner after Start has been pressed.
