#!/bin/sh
# A virtual screen for the Topaz browser, a VNC server on it (only reachable inside the container) and noVNC,
# so the Topaz browser can be seen and signed in to from the Foto Scale page. Then Foto Scale itself.
set -e
export DISPLAY=:99 HOME="${FOTOSCALE_DATA:-/data}"
mkdir -p "$HOME"
rm -f /tmp/.X99-lock
Xvfb :99 -screen 0 1600x960x24 -nolisten tcp >/dev/null 2>&1 &
sleep 1
x11vnc -display :99 -localhost -forever -shared -nopw -rfbport 5900 -quiet >/dev/null 2>&1 &
websockify 127.0.0.1:6080 127.0.0.1:5900 >/dev/null 2>&1 &
exec python3 -m fotoscale
