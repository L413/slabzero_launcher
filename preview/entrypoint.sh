#!/bin/sh
set -eu

mkdir -p /home/preview/app
cp /source/launcher.py /home/preview/app/
cp /source/controller_support.py /home/preview/app/
cp /source/aero_theme.py /home/preview/app/
cp /source/battery_monitor.py /home/preview/app/
cp /source/library_state.py /home/preview/app/
cp /source/storage_stats.py /home/preview/app/
cp -R /source/config /source/content /source/sfx /home/preview/app/
cd /home/preview/app

Xvfb "$DISPLAY" -screen 0 800x480x24 -nolisten tcp &
display_pid=$!
vnc_pid=
web_pid=
cleanup() {
    kill "$display_pid" ${vnc_pid:+"$vnc_pid"} ${web_pid:+"$web_pid"} 2>/dev/null || true
}
trap cleanup EXIT

ready=false
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
        ready=true
        break
    fi
    if ! kill -0 "$display_pid" 2>/dev/null; then
        echo "Virtual display exited unexpectedly." >&2
        exit 1
    fi
    sleep 1
done
if [ "$ready" != true ]; then
    echo "Virtual display did not become ready." >&2
    exit 1
fi

x11vnc -display "$DISPLAY" -localhost -forever -nopw -rfbport 5900 &
vnc_pid=$!
websockify --web /usr/share/novnc 6080 localhost:5900 &
web_pid=$!
while :; do
    if /usr/bin/python3 -u launcher.py; then
        echo "Launcher exited; restarting the preview."
        sleep 1
    else
        exec_status=$?
        echo "Launcher failed with exit code $exec_status." >&2
        exit "$exec_status"
    fi
done
