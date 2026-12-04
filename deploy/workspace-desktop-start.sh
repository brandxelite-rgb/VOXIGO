#!/bin/sh
set -eu
test -s /run/secrets/agent-vnc-pass || {
    echo 'VNC password file required. See docs/WORKSPACE.md.' >&2
    exit 64
}
Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp &
display_pid=$!
trap 'kill "$display_pid" 2>/dev/null || true' EXIT INT TERM
ready=0
for _ in 1 2 3 4 5 6 7 8; do
    if [ -S /tmp/.X11-unix/X99 ]; then ready=1; break; fi
    sleep 1
done
test "$ready" = 1
dbus-run-session -- xfce4-session >/tmp/xfce.log 2>&1 &
x11vnc -display "$DISPLAY" -rfbauth /run/secrets/agent-vnc-pass \
    -localhost -rfbport 5900 -forever -shared -noxdamage >/tmp/x11vnc.log 2>&1 &
# Only the deliberately published loopback proxy or admin SSH tunnel should reach here.
websockify --web=/usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900
