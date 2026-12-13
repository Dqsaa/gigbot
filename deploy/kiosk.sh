#!/bin/bash
# Started by gigbot-kiosk.service. Waits for the desktop and for GIGBOT, then opens the kiosk.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
sock=""
until [ -n "$sock" ]; do
  sock=$(ls "$XDG_RUNTIME_DIR"/wayland-[0-9] 2>/dev/null | head -n 1)
  [ -n "$sock" ] || sleep 1
done
export WAYLAND_DISPLAY="$(basename "$sock")"
until curl -sf http://127.0.0.1:8080/health >/dev/null; do sleep 2; done
exec "$(command -v chromium || command -v chromium-browser)" \
  --kiosk --ozone-platform=wayland --window-size=480,320 --force-device-scale-factor=1 \
  --noerrdialogs --disable-infobars --no-first-run --disable-session-crashed-bubble \
  --password-store=basic --disable-pinch --overscroll-history-navigation=0 \
  --disable-extensions --disable-background-networking --renderer-process-limit=1 \
  --autoplay-policy=no-user-gesture-required \
  --user-data-dir="$HOME/.config/gigbot-kiosk" http://127.0.0.1:8080/kiosk
