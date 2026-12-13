#!/bin/sh
# Install the optional public page and Telegram bot next to a checkout of this repo.
# Does not install OctoPrint, does not open port 5000, and does not write a bot token.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
UNIT_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
mkdir -p "$UNIT_DIR"
cp "$ROOT/docs/lavka-public.service" "$UNIT_DIR/lavka-public.service"
cp "$ROOT/docs/lavka-telegram.service" "$UNIT_DIR/lavka-telegram.service"
# Point the units at this checkout, not at a guessed home path.
sed -i "s#%h/OctoPlugin#$ROOT#g" "$UNIT_DIR/lavka-public.service" "$UNIT_DIR/lavka-telegram.service"
systemctl --user daemon-reload
systemctl --user enable --now lavka-public.service
if [ -f /opt/stacks/octoprint/lavka-data/telegram.env ] || [ -n "${LAVKA_TELEGRAM_TOKEN:-}" ]; then
  systemctl --user enable --now lavka-telegram.service
else
  echo "Bot unit is installed but not started. Create lavka-data/telegram.env with LAVKA_TELEGRAM_TOKEN= first, mode 600."
fi
echo "Public page: http://127.0.0.1:8788/"
echo "Tailscale, public page only:"
echo "  tailscale funnel --bg http://127.0.0.1:8788"
echo "Do not funnel port 5000. OctoPrint stays on the tailnet."
