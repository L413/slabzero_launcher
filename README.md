# SlabZero Launcher

## Debian and Armbian ARM64 setup

The installer targets Debian 12 (bookworm) and Debian 13 (trixie) ARM64,
including Armbian 26.11.3 Minimal (CLI), Debian 13, with the vendor 6.1.172
kernel on the Radxa Zero 3W (1 GB). Hardware support depends on the image,
device tree and drivers and must be checked on the actual board.

On a fresh Armbian image, first log in as `root` with password `1234` and
follow the first-boot prompts to change the password and create a regular user
with sudo access. Log in as that user before cloning; never run the installer
as root. Debian users should likewise log in as the intended launcher user.
Git, network access, systemd, and sudo access are required. NetworkManager will
be installed for Wi-Fi configuration; check your existing network setup before
installing it on a remotely managed device. Run:

```sh
git clone https://github.com/L413/slabzero_launcher.git && cd slabzero_launcher && ./install.sh
```

Reboot after installation. The script installs Sway, Python/pygame, Java, audio
tools, build dependencies and Moonlight Embedded; configures 50% RAM zram swap
where supported; and starts the launcher in Sway on TTY1. It adds the installing
user to the available `video`, `input`, `render`, `audio`, `netdev`, and `seat`
groups. Group membership takes effect after a new login and grants device access;
actual backlight, NetworkManager and governor permissions depend on the image.
It backs up an existing Sway config and getty override before replacing them.
It installs a sudoers rule allowing the login user to run only
`systemctl poweroff` and `systemctl reboot` non-interactively; launcher
shutdown and restart actions use this rule.
Re-running the script preserves the autostart block and skips an already-built
Moonlight version.

Packages include `python3-pygame`, `python3-pil`, `python3-numpy`, and
`python3-flask` from apt, plus `python3-pip` and `python3-venv`. Debian 13
enforces PEP 668: use apt for system Python packages, or create a virtual
environment with `python3 -m venv .venv` for additional pip packages; the
installer does not run system-wide pip. It uses `default-jre` for Java
and PipeWire, `pipewire-pulse`, WirePlumber and `libspa-0.2-bluetooth` for
audio, with `pulseaudio-utils` for `pactl`. Existing audio configuration and
user-session service availability may require adjustment.

Menu transitions use NumPy for the radial ripple; without it they fall back to
a zoom with the same blur.

### Transitions

Settings, File Manager, Gallery, Web Manager and Music open inside the launcher
window, sharing its screen, fonts, mixer and controller. Opening or closing one
ripples and blurs the current screen, holds that full blur still while the work
happens, waits two ordinary frames, then crossfades to the blurred destination
and ripples it into focus, still animating (about 1 s plus loading). Nothing is
loaded or closed until the full blur is on screen. Closing plays the minor back
sound on the press.

The ripple durations (`RIPPLE_OUT_MS`, `RIPPLE_IN_MS`), their easing curves
(`RIPPLE_OUT_EASE`, `RIPPLE_IN_EASE`) and the wave strength are constants at the
top of `helpers/warp_transition.py`. A slow frame advances the ripple by at most
`MAX_STEP_MS`, so it slows down instead of jumping.

This is enabled by `"view": "<python file>"` in an app's `app.json` (honoured
only under `content/System/`). The file provides `create_view(screen, sounds)`,
returning a `helpers/views.py` `View`; running it directly still opens it in
its own window. Because these apps now share one process, an app that crashes
is closed and reported, but one that hangs would hang the launcher.

In the Sway session, games and other separate processes use a loading curtain
for launching, resuming, leaving and closing:

1. The current picture (the home screen, or a `grim` screenshot of the game)
   blurs and ripples while the app's icon appears. Nothing is started yet.
2. The curtain holds, fully blurred, while the game starts or stops behind it.
   It waits for the window to map and then for a settle delay.
3. It crossfades to a blurred view of what is ready, then ripples into focus:
   the live home screen, or the running game as the curtain fades away.

Slow work runs off the animation loop. The hold is limited to 6 seconds (5 when
closing). An app can raise this in its `app.json` with `"load_timeout"` (up to
60) and change the 0.8 second `"settle_seconds"` (up to 10); PokeMMO and
Moonlight do. If no window appears in time, the curtain fades out anyway and
the launcher reports that the app is slow. A game that ignores the close
request returns to the home screen, where **Close Game** can force it.

Sway draws a fullscreen window above floating ones, so the game is kept out of
fullscreen until the curtain lifts. It may still show for an instant if it asks
for fullscreen itself. The blurred game view comes from one screenshot taken
with the curtain 90% opaque, so the game is faintly visible for a few frames.
Without `grim` or NumPy, the curtain simply fades away from over the game.

Without Sway, the launcher has to give up the display, so games only get the
"Launching..." card and it cannot cover their loading time.

### Idle performance

The launcher and bundled Settings, File Manager, Gallery and Web Manager
stay at the normal rate for five seconds after input, then drop to 5 FPS
while idle. Scrolling, held navigation, slideshow crossfades and transitions
use the normal rate (30 FPS by default).
Change **Power & Performance > Idle FPS** (1-15) and **Launcher FPS** (1-60) with
left/right in Settings. Changes are saved and applied when returning to the
launcher; older configurations automatically receive the 5/30 FPS defaults.
System apps use the same saved limits, cached fonts and glass panels.
Gallery thumbnails load on selection/refresh rather than while drawing,
and Web Manager checks its server process at most once a second.
Bubble movement follows elapsed time, so lowering the render rate does not
slow the animation. Foreground text, icons and panels are reused until their
displayed state changes; the clock/FPS readout refreshes at most once a second.
A blanked screen is presented once, and static game overlays redraw only on
input or a status change. Controller deadzone noise does not keep the menu at
the active frame rate. All launcher/transition loops use sleeping
`Clock.tick`, not a busy-loop tick.

The mixer uses a 2048-sample buffer: 48 kHz in Sway (the usual PipeWire graph
rate), 44.1 kHz in direct/desktop mode. Sway requests matching PulseAudio
latency without changing global PipeWire configuration. The bundled WAV files
are 44.1 kHz; SDL converts them for the 48 kHz output. Game audio-stream
polling runs only when games exist. Image slideshows do not play
audio or change the music volume. Images are cover-fitted off the UI thread,
not while drawing. The number of scaled surfaces kept depends on RAM (below).

### Memory tiers and running games

`helpers/memory.py` reads `MemTotal` from `/proc/meminfo`. Boards with up to
1536 MB (the 1 GB Zero 3W) keep 3 scaled preview surfaces; larger boards keep
24, with no setting to change after an upgrade.

Starting a game or app drops the preview cache and returns freed memory to the
kernel; previews reload when they are next shown. While a game is in front and
the overlay is closed, the launcher wakes 10 times a second to check for the
overlay button and game exit, without drawing, and closes its audio mixer. The
mixer reopens for the overlay or the home screen, where menu music starts from
the beginning. Settings and other system screens keep the mixer open.

`./install.sh` also sets `vm.swappiness=100` and `vm.vfs_cache_pressure=50`
(`/etc/sysctl.d/99-slabzero-ram.conf`) and limits the in-RAM journal to 16 MB
(`/etc/systemd/journald.conf.d/slabzero.conf`).

The HUD battery icon shows a lightning bolt while charging or connected to
external power, including when no battery gauge is available. The SoC temperature
is orange from 70°C and red from 80°C. These are advisory Radxa Zero 3W/3E UI
warnings, not changes to the kernel's thermal protection. Thresholds are
`TEMP_WARNING_C` / `TEMP_CRITICAL_C` in `src/launcher.py`; the colors are
`temperature_warning` / `temperature_critical` in `helpers/theme.json`.
An unreadable temperature sensor displays `--°C`, not a simulated cool value.
The Wi-Fi symbol uses three signal arcs based on live kernel RSSI (25/50/75%
thresholds); `iw link` is used only when the kernel metric is unavailable.
There are no HUD radio scans. A connected adapter with unreadable strength
shows `?`, not full signal.

Power detection accepts system charger readings, charging status even without
capacity, and a connected USB-C sink. Peripheral batteries are ignored.
A TCPM `online=0` with no confirmed connected sink can leave incoming power
undetectable even while the board is USB-powered. In that case the battery
icon shows `?` only if battery capacity is also unavailable; it never invents
charging status. Unknown battery percentage
remains `--%`. PD/PPS online values greater than zero are accepted.

A four-second, warmed-up idle profile with dummy SDL video/audio on the
development host measured about 29% CPU before optimization and 7% afterward,
with font renders falling from about 6370 to fewer than 20. The optimized
Settings, File Manager, Gallery and Web Manager measured about 1.4–1.7% CPU
at 5 FPS on that host after the inactivity delay. This is not a Radxa
or PipeWire measurement: verify the 10–15% idle target on the board with
`top -p <launcher-pid>` after startup/scrolling settle, and inspect PipeWire
separately with `pw-top`. Slideshow crossfades and games are not idle.
If the device's actual PipeWire graph is not 48 kHz, inspect its configuration
before changing the mixer rate; thermal improvement depends on the board,
drivers, cooling and other running processes.

When Armbian's zram service is enabled or active, the installer preserves its
other settings and sets `ZRAM_PERCENTAGE=50` in
`/etc/default/armbian-zram-config`. It keeps `SWAP_ALGORITHM` if it is already
`lz4` or `zstd`, and otherwise sets `zstd` (or `lz4` where zstd is unavailable).
Otherwise it uses `zram-tools` and
`/etc/default/zramswap`. It does not restart swap or Armbian's RAM-backed logs;
changes apply after reboot. If legacy `zram-config`, conflicting services, or
`systemd-zram-generator`, unrecognized active zram swap, or an inability to
inspect swap are detected, it leaves them unchanged and asks for manual
configuration. Verify the resulting swap with `swapon --show` and
`zramctl` after reboot.

**Physical access warning:** TTY1 automatically logs in as the installing user
without a password. Other TTYs retain their normal login behavior. To disable
this, remove `/etc/systemd/system/getty@tty1.service.d/autologin.conf` (or
restore the backed-up override), then run `sudo systemctl daemon-reload`.
Removing the marked SlabZero block from `~/.bash_profile` disables the
automatic Sway start. The Settings screen can enable or disable this autostart
without a reinstall. It can also keep returning to the launcher after the
launcher closes, while crash recovery remains enabled. These settings apply
when the current launcher session exits or the device next logs in. The script
does not restart the currently active getty.

To opt into disabling the enabled `cups` and `ModemManager` services and the
`apt-daily` / `apt-daily-upgrade` timers for future boots, run
`./install.sh --optimize-boot`. This can disable printing or cellular modems,
and **turns off automatic package and security updates** (update with
`sudo apt update && sudo apt upgrade`). The script records what it disabled;
restore it with `./install.sh --restore-boot-services`. Services are not
stopped immediately; the timers are. These steps do not guarantee a particular
boot time.

### Launcher version

The root [VERSION](VERSION) file (for example `v1.0.0`) is the only place the
version is defined. It is shown in the main menu's top bar and in Settings.
Update checks read `VERSION` from the target commit and show
`Update available: v1.0.0 → v1.1.0` before asking to install; if it cannot be
read, the target is reported as unknown. Offline checks report an error and
change nothing. Change `VERSION` when publishing a release.

### Passwordless controller-only updates

Fresh full installations automatically provision the protected updater.
For an existing device where `systemctl show slabzero-update.service -p LoadState`
reports `not-found`, enable it **once over SSH or with a keyboard**, logged in
as the normal launcher user, after updating the checkout:

```sh
cd ~/slabzero_launcher
git pull --ff-only
./install.sh --enable-device-updates
```

This initial setup still requires your sudo password. It cannot safely grant
itself administrator access without that authorization. No password is saved.
`--enable-device-updates` installs only the protected updater and its permission
rule; it does not reinstall packages or rebuild Moonlight.
Restart the launcher after setup. Subsequent **Settings > Maintenance >
Check for Updates** operations need only controller confirmation, not a keyboard
or password. Settings stays visible while installation runs; its bottom status
line shows the newest nonblank installer output line instead of "Working...".
Output includes stdout and stderr, with terminal formatting removed, and is
refreshed twice a second without reading unrelated system logs. Only the latest
line is retained, bounded to 4096 characters; it is clipped to the screen width.
Old output is ignored when a new update starts. Settings restarts the launcher
on success. A normal `./install.sh` also delegates its system work to
the protected service once enabled. Explicit administrative options such as
enabling the boot splash still require normal authorization.
Existing root-owned updater copies gain output reporting when refreshed by a
protected system update (reporting then works on subsequent updates), or by
rerunning `./install.sh --enable-device-updates` once over SSH after deploying
this revision. Until output is available, Settings says "Waiting for installer
output..."; it does not pretend that an old installer line belongs to a new run.

The only new passwordless command is:

```sh
sudo -n /usr/bin/systemctl start slabzero-update.service
```

The root-owned unit runs `/usr/local/libexec/slabzero-device-updater.py` with
isolated Python, no terminal input, and a clean environment. Each run downloads
a fresh copy of **`https://github.com/L413/slabzero_launcher.git`, branch `main`**
into a private temporary directory under root-owned
`/var/lib/slabzero-updater/`. It never executes the user's checkout, user Git
hooks/configuration, or a caller-supplied repository or script as root.
System installation cannot access home directories. Sway configuration and
other home-directory setup run separately as the launcher user.
Already-enabled SlabZero Plymouth themes are refreshed during system updates.

**Trust boundary:** enabling this feature trusts the code published to that
upstream branch (and the installer's package/build sources) with administrator
access. It does not grant passwordless shells, arbitrary installer execution,
or arbitrary `systemctl` operations. The trusted configuration, updater,
service and sudoers rule are root-owned; editing the working checkout does not
change the privileged source.

After system installation succeeds, Settings fast-forwards the user checkout
to the exact installed revision. Modified `config/settings_config.json` is
backed up, temporarily stashed by itself, and restored with device values taking
precedence over new defaults (including nested Moonlight settings). Modified
library history and app `stats.json` files, including untracked statistics, are
also backed up and restored. Modified tracked Python bytecode is temporarily
stashed and replaced by the updated version; other untracked files are left
alone. Backups are kept privately under
`~/.local/state/slabzero/update-backups/`. Existing Git stashes and unrelated
local edits are preserved. Staged, deleted, symlinked or concurrently modified
runtime files, other local conflicts and divergence are reported, not
discarded; a failed system install does not advance the user checkout. On
failure, the runtime stash is retained for recovery. A device still running an
older updater may need one manual checkout recovery to receive this fix.
Package/system changes are not transactional and are not automatically rolled
back on failure. Do not power off during an update. Logs are available over SSH
with `sudo journalctl -u slabzero-update.service`; resolve the error and retry
from Settings. Failed user-session setup remains retryable even if the Git
revision is already current. Its success marker is stored in
`~/.local/state/slabzero/device-update-revision`. The service has a one-hour
timeout.

To revoke passwordless updates, wait for any active update to finish, then
remove `/etc/sudoers.d/slabzero-update` and
`/etc/systemd/system/slabzero-update.service` with sudo and run
`sudo systemctl daemon-reload`. This leaves the existing power-action rule
unchanged. Ordinary installs then use normal sudo authorization again.

### Graphical Linux boot screen

A full installation on Armbian enables silent boot and the SlabZero splash
(`assets/branding/splash.png`, 800×480) by default; pass `--no-boot-splash` to
skip it.
On an existing device, run `./install.sh --boot-splash` once, then reboot. A
plain `./install.sh` or over-the-air update on a device with protected updates
does not newly enable it, but does refresh an already-installed SlabZero theme.
Other devices with the theme should rerun `--boot-splash` after updating.

Automatic configuration supports Armbian's `/boot/armbianEnv.txt` and Debian
GRUB installations with `update-grub`; other bootloaders are rejected. On
Armbian it sets:

- `console=serial`, so kernel and systemd messages stay off the display
- `verbosity=0` and `bootlogo=true` (`bootlogo=false` makes Armbian add
  `splash=verbose`, which hides the Plymouth splash)
- in `extraargs`: `quiet splash loglevel=0`, hidden systemd/udev status, no
  cursor or kernel logo, and no `console=ttyN`; unrelated arguments are kept

`loglevel=0` also reduces kernel messages on the serial console. Serial login,
SSH, `dmesg` and the journal are unaffected. Sway's own output is in
`journalctl -t slabzero-sway`. Splash setup rebuilds all initramfs images (do
not interrupt it) and creates `~/.hushlogin` to suppress the login MOTD.

A graphical splash requires a working early framebuffer/DRM driver. Firmware,
U-Boot and messages printed before that driver loads cannot be hidden by
Plymouth; the last splash frame is retained and Sway shows the same image, but
a brief black moment may remain. Disk-unlock prompts still appear.
Keep physical or serial recovery access for the first reboot.

**Rollback:** the installer saves
`/boot/armbianEnv.txt.slabzero-backup-<timestamp>` before changing the file and
prints the restore command. The oldest backup holds the original settings:

```sh
ls /boot/armbianEnv.txt.slabzero-backup-*
sudo cp /boot/armbianEnv.txt.slabzero-backup-<timestamp> /boot/armbianEnv.txt
sudo rm /etc/systemd/system/plymouth-quit.service.d/slabzero.conf
sudo plymouth-set-default-theme -r
sudo update-initramfs -u -k all
```

If the device will not boot, restore the backup by editing the SD card on
another computer. For GRUB, remove
`/etc/default/grub.d/99-slabzero-splash.cfg` and run `sudo update-grub` instead
of restoring the Armbian file. Remove `~/.hushlogin` to show the MOTD again
(only if this setup created it).

The handheld Sway session is controller/touch-only: physical mouse, touchpad and tablet
pointer devices are not attached to its input seat, so applications and games
cannot bring back the system cursor through mouse movement or a cursor change.
Keyboard and touchscreen devices are attached at startup, on hot-plug and after
configuration reloads; gamepads remain handled directly by SDL.
Devices sharing a keyboard and pointer
identifier are excluded together. The input monitor blocks on Sway events
instead of polling. This applies to both installed and manually started SlabZero
Sway sessions, not other desktops; restart the Sway session after updating.
Games that draw a cursor inside their own graphics, or applications that create
software virtual-pointer devices, need their own cursor/input settings.
The launcher and bundled system menus also hide their SDL cursor.

Web File Manager opens connected gamepads and refreshes them on hot-plug.
Press any button (including the D-pad), a key, or tap the screen to stop the
server and return. Server shutdown uses bounded waits, including forced cleanup,
and also runs if the menu encounters an error.

### Music player

**Music** (under System) searches YouTube Music for songs, artists and
playlists. Audio plays in a background `mpv` controlled through
`/tmp/slabzero_mpv.sock`, so it keeps playing after you leave the app, during
games and emulators, and across launcher restarts from Settings. It stops only
when you choose **Stop**, or shut down, reboot or exit the launcher. Menu
background music and previews are silent while it plays.

| Action | Controller | Keyboard |
| --- | --- | --- |
| Move / select / back | D-pad, A, B | arrows, Enter, Esc |
| Search | X | X |
| Play / pause | Y | Space |
| Previous / next | L1 / R1 | `[` / `]` |
| Music volume | Vol buttons on screen | `-` / `=` |

In the [game overlay](#game-overlay-experimental), choose **Music** to see the
player state and use left/right for music volume. Anywhere in the overlay, X
toggles play/pause and L1/R1 skip tracks. Music volume is separate from the
system volume in **Sound**, which also affects music.

While something is queued, the home screen's top bar shows its title, artist and
progress; long names scroll. The game overlay shows the same as a card floating
at the top of the screen.

Packages (all installed by `install.sh`): `mpv` and `python3-venv` from apt,
plus `yt-dlp[default,deno]` and `ytmusicapi` from pip in
`/opt/slabzero-music`. Rerun `./install.sh` while online to upgrade them, which
is often the fix when YouTube changes and tracks stop playing. To install them
by hand:

```sh
sudo apt-get install mpv python3-venv
sudo python3 -m venv /opt/slabzero-music
sudo /opt/slabzero-music/bin/pip install --upgrade "yt-dlp[default,deno]" ytmusicapi
```

To start tracks sooner, `helpers/ytdl_fast.py` first asks YouTube as a client
that needs no JavaScript solving, and runs the slower full lookup only if that
fails. A player that is already running keeps its old settings until it is
stopped or the device restarts.

Player errors are logged to `~/.cache/slabzero/mpv.log`. Searching and playback
need a network connection.

### Games

The launcher reads per-app `app.json` manifests under `content/Games/` and
includes entries for PokeMMO and Moonlight. Install the official Linux PokeMMO
client separately at `~/PokeMMO/PokeMMO.sh` and provide its required game files
according to the client instructions. Set `POKEMMO_DIR` before starting Sway
to use another directory. Client and game files are not included.

**Snake** is a built-in test game. Steer with the D-pad, stick or arrow keys;
Start or Enter pauses; B or Esc pauses, then exits. After Game Over, press A,
Start or Enter to restart. It never stops background music, and its high score
is saved in `~/.local/share/slabzero/snake.json`.

Game and system app manifests can set `"icon": "icon.png"` to an image path
relative to the app directory. Missing or unreadable icons use
`assets/images/no-icon.png`; if that image is unavailable, the launcher uses
its letter placeholder.

Press Super+Enter to open a terminal in Sway, or use SSH. Pair Moonlight
Embedded with a Sunshine or GameStream host:
`moonlight pair <host-ip>`, then enter the PIN on the host. Set the host, app,
bitrate, FPS and codec under **Settings > Moonlight**; a blank host uses
discovery. The app must exist on the host: Sunshine provides `Desktop` (the
default) and `Steam Big Picture`. `Steam` is mainly a GeForce Experience name.
Quit a stream with Play+Back+LB+RB (or Ctrl+Alt+Shift+Q).

Moonlight's output is saved to `~/.cache/slabzero/moonlight.log`. If it exits
with an error, the home screen shows the reason.

The installer builds the upstream Rockchip MPP backend when the relevant
development package and libraries are available. If they are unavailable or
the backend fails to build, it reports this and builds the SDL software backend
instead. The build uses one job to limit memory use on the 1 GB board.

By default streams run inside Sway with SDL, which does **not** use hardware
decoding. **Settings > Moonlight > Hardware Decode (Direct DRM)** instead
closes Sway, runs `moonlight -platform rk` on the bare display, then restarts
Sway and the launcher. The overlay, screenshots and background apps are not
available during such a stream. It needs:

- `./install.sh` run once on the device (it installs the TTY1 session wrapper,
  `scripts/session.sh`), followed by a reboot;
- the Rockchip backend (`ls /usr/local/lib/libmoonlight-rk.so`);
- no other running games.

If a requirement is missing, the launcher says so and streams with SDL.
Actual PokeMMO and Moonlight compatibility depends on the device's graphics
drivers.

Place `.png`, `.jpg`, `.jpeg`, or `.webp` images in an app's `previews/`
directory to show an alphabetically sorted slideshow behind the carousel:

```text
content/Games/example/
  app.json
  previews/
    01-title.png
    02-gameplay.jpg
    03-map.webp
```

If `previews/` does not exist, the launcher instead looks for matching
`preview_*.png/jpg/jpeg/webp` files directly in the app directory. An existing
but empty `previews/` directory does not use the fallback. With no valid images,
the normal background/art stays visible. Videos, GIF animation and the former
single `preview.png` convention are no longer used.

After five seconds of focus, the first image fades in over 0.6 seconds once
loaded. Each image then holds for 2.5 seconds, crossfades to the next over
0.6 seconds, and loops back to the first. Selection changes, opening an app
menu, leaving the launcher, dimming or blanking the screen reset the slideshow.
Changing `HOLD_SEC`, `FADE_SEC`, and `START_DELAY_SEC` at the top of
`helpers/visual_preview.py` adjusts the timings (or pass `hold_sec`/`fade_sec`
to `VisualPreview`).

Pillow loads and center-crops each image to cover the 800x480 preview rectangle,
preserving aspect ratio without black bars. A single worker preloads the next
image; drawing only blits cached surfaces. The cache is bounded to 24 surfaces
(about 35 MiB at 800x480), or 3 on boards with up to 1.5 GB of RAM, not source
images; longer slideshows load evicted
images again when needed. Files over 16 MiB or 16 megapixels and unreadable
images are skipped with a diagnostic. Slideshows are silent and leave launcher
music unchanged; optional standalone `preview.ogg/mp3/wav` audio remains
separate from the slideshow.

### Settings

Open the **Settings** tile under System. Use the D-pad or arrow keys to select a
category, A/Enter to enter or select, left/right to adjust a value, and B/Esc
to return to the sidebar or launcher. Long lists show a scrollbar and arrows;
move up or down to reveal more options.

The sidebar places Wi-Fi and Bluetooth together, then display/media settings,
followed by controller and system settings. Panels have clear headings and
action descriptions. **Power & Performance** holds battery, CPU/FPS and device
power controls; **Maintenance** holds updates, backups, setup and File Drop.
**Launcher** holds auto-start/relaunch preferences and confirmed **Restart
launcher** / **Close launcher** buttons. Restart reloads only the launcher.
Close leaves the device and Sway desktop running and bypasses automatic
launcher relaunch for that deliberate exit; it does not power off or change
the saved relaunch preference. Device restart/power-off remain separate.

The on-screen keyboard also accepts physical keyboard input; its password field
is masked. **Wi-Fi** shows the
active connection's actual SSID and IP, even when the network is missing from
scan results. Connected and saved networks appear first; duplicate access
points are collapsed. Selecting a saved network reuses NetworkManager's saved
credentials, while new secured networks open the controller-operated password
keyboard. **Change password** lets you replace a saved password. Selecting an
already connected network does not reconnect or ask for its password.
The panel includes Wi-Fi power, a confirmed disconnect action, and manual
refresh. Status refreshes every 10 seconds while the panel is open; background
refresh does not request a new radio scan.

Wi-Fi uses NetworkManager (`nmcli`); WSL without `nmcli` shows labeled sample
networks that cannot be connected. NetworkManager must manage the Wi-Fi
adapter, and the logged-in user must have permission to change connections.
An unmanaged adapter or failed scan is reported rather than silently showing
an offline device. Enterprise/EAP networks require a preconfigured
NetworkManager profile; the password keyboard configures personal networks.

#### Unmanaged Wi-Fi on Netplan / networkd images

If `wlan0` is connected but NetworkManager reports reason 77 (unmanaged via
udev), and `networkctl status wlan0` identifies
`/run/systemd/network/10-netplan-wlan0.network`, networkd currently owns it.
Settings can display the external SSID/IP when `iw`/`ip` are available, but
cannot change that connection until ownership is corrected.

Do not stop networkd or run `netplan apply` while relying on Wi-Fi SSH.
For an existing **Netplan `wifis.wlan0` connection with saved access-points**,
run this one-time setup from the updated checkout through SSH:

```sh
sudo python3 scripts/configure-wifi-networkmanager.py
```

It validates the modified configuration in an isolated directory, preserves
the existing Wi-Fi credentials and IP settings, and backs up configuration
privately under `/var/backups/slabzero-wifi/`. It changes only the `wlan0`
renderer, adds a wlan0-only udev/NetworkManager override, and enables
NetworkManager for boot. It does **not** apply Netplan, reload udev, restart
networking or disable networkd; other interfaces retain their existing renderer.
Reboot when ready and reconnect SSH (the DHCP address may change). The Wi-Fi
menu should then show and control the connection. This is deliberately not a
passwordless menu action.

If credentials are outside Netplan or the configuration matches other
interfaces, the script refuses the migration: use Ethernet/a console for a
manual handover. If reconnection fails after reboot, restore the backed-up
files from Ethernet/a console and remove the paths listed in the backup's
`created-files.txt`, then reboot.

Display changes are applied to all Sway outputs and written to
`~/.config/sway/config.d/display.conf` only after Sway accepts them. Restart
Sway after rerunning the installer so the new config include is loaded. On
WSL without a Sway session the sample display is not applied or persisted.
Audio uses ALSA Master, falling back to PipeWire `wpctl` when needed.
Controller Test includes deadzone and a persistent A/B swap used by the
launcher and shared system-app controls. Select **Test controller** to test
all buttons without activating settings; press Start or Esc to leave test mode.
Use left/right on that row to choose a connected controller. Brightness and sleep settings are
retained; applying brightness requires write access to the backlight device.
Holding a direction on the D-pad or stick keeps moving through menus, settings
lists and the on-screen keyboard.

The sleep timeout (default 10 minutes, or Never) puts the device into a deep
sleep: the launcher closes all games and apps, stops music, the web manager and
File Drop, powers off the display and exits, leaving only a small input watcher.
**Unsaved game progress is lost.** Playing music does not prevent sleep. Press a
key or button, move a stick, or reconnect a controller to wake; the launcher
then starts again. This needs read access to `/dev/input` (the `input` group).
Without it, the launcher only powers off the display and stays loaded.
Direct DRM Moonlight streams run outside the launcher and are not put to sleep.
Sway and backlight errors are reported in the launcher log; backlight control
requires device permissions. HDMI power-off depends on the display and driver
supporting Sway output power.

On a Radxa Zero 3, the setup wizard appears automatically until completed.
It can also be reopened through **Maintenance > Run Setup Wizard**. Connect
or skip Wi-Fi, check the stick and adjust its deadzone, then select favorites
and optionally set a default focused app. Changes are saved on completion.

**Bluetooth** is a dedicated panel with adapter power, **Scan for new devices**,
and **Refresh paired devices**. It lists controllers and other devices as well
as headphones, with explicit **Pair & connect**, **Connect**, **Disconnect**,
and confirmed **Forget** actions. Put a new device in pairing mode before
scanning. Existing devices/status are refreshed without repeatedly starting
discovery, and connect/disconnect success is checked against BlueZ device state.
Pairing keeps a `NoInputNoOutput` agent active for controller-friendly Just Works
devices; devices requiring confirmation or a PIN/passkey need pairing through
the system's Bluetooth tools first.

Connecting headphones from the launcher selects them as the PipeWire/PulseAudio
output and moves current playback streams to them, unmuting them and raising a
zero volume to 40%. If they connected on their own, choose **Use for audio** to
do the same. **Audio > Scan Bluetooth audio**
remains a shortcut for audio devices. BlueZ, `bluetoothctl`, PipeWire/WirePlumber
and the Bluetooth audio plugin must be available (included by the installer).
Missing adapters, blocked power, pairing failures, and missing audio outputs
are reported in the menu. Non-Radxa desktops retain the unavailable stub.

**Power & Performance > Performance** selects Battery Saver (`powersave`), Balanced
(`schedutil`, or `ondemand` if unavailable), or Turbo (`performance`). The
user needs permission to write each CPU policy's `scaling_governor`; an
unsupported governor or permission failure is reported. The saved selection is
reapplied at launcher startup. On non-Radxa desktops it is saved without
changing the host CPU. Governors do not guarantee particular clock frequencies.

**Maintenance > File Drop** starts or stops a separate local server on port
8080 which remains running after leaving Settings. Open the displayed
`http://<name>.local:8080` address (or the IP address shown below it), enter the
code shown in Settings, and drop files into the page. Files are saved without
overwriting into `uploads/`; they are not installed or applied automatically.
Uploads are limited to 512 MiB each. **Use only a trusted network:** HTTP does
not encrypt the access code or files. Stop the service when finished. Its
private state and diagnostic log are in `$XDG_RUNTIME_DIR/slabzero/` (or
`~/.cache/slabzero/` if that variable is unset).

`install.sh` enables `avahi-daemon`, so the device is reachable as
`<hostname>.local`. A fresh-image hostname (`radxa-zero3`, `armbian` or
`debian`) is changed to `slabzero`; any other hostname is kept. **Maintenance >
Portal Name** renames the device (lowercase letters, digits and hyphens, up to
32 characters) through a root-owned helper,
`/usr/local/libexec/slabzero-set-hostname`, which is the only extra command the
login user may run for this. Existing installations need one system update or
`install.sh` run first. If another device already has the name, Avahi publishes
`slabzero-2.local` (and so on); Settings shows the name actually in use.

Theme colors for the launcher, overlays, background and Settings live in
`helpers/theme.json`. Edit its named RGB/RGBA arrays and restart the launcher
and Settings to apply changes. All named keys are required.

Settings are stored in `config/settings_config.json`. Update checks fetch
remote Git metadata first. When a change is available, Settings asks for
confirmation, installs system changes through the protected fixed-upstream
service, and fast-forwards to that exact revision without opening a terminal
or requesting a password. If the protected updater has not been provisioned,
Settings reports the one-time SSH setup command instead of opening an
interactive installer. A missing or denied permission is reported; there is
no fallback to password-prompting administrator commands.
Device-local settings are preserved automatically during an update, and Settings
does not save new options while the update is running. Git still refuses updates
that would overwrite other conflicting local files; commit or back those up
before updating.
Generated Python caches, captured screenshots, uploads and config backups are
ignored for new Git additions. Files already tracked remain tracked and can
still cause update conflicts, including game state; only the device settings
file is automatically preserved by the updater. Base-install files remain tracked.

If an older launcher is already blocked by local changes to
`config/settings_config.json`, publish the updater fix first, then run this
once over SSH from the device's launcher repository, without changing options
in Settings at the same time:

```sh
git diff --quiet -- config/settings_config.json || (
    git stash push -m "SlabZero settings backup" -- config/settings_config.json &&
    git pull --ff-only --no-autostash &&
    git restore --source='stash@{0}' --worktree -- config/settings_config.json
)
```

This keeps the original settings in a Git stash and restores their contents
without a three-way settings merge. Leave the stash as a recovery copy. If
pull fails because of another file, keep the stash and restore settings with
the final `git restore` command before resolving that separate conflict.
Do not use `git reset --hard` to fix device-local settings.

Power actions require confirmation and the installer's scoped noninteractive
sudo authorization; failures are displayed. The underlying console is cleared
before poweroff or reboot to avoid exposing the terminal. Wi-Fi passwords are
passed to `nmcli` as command arguments and may be visible to local users while
connecting.

### Project layout

```text
launcher.py             compatibility entry point
compositor_launcher.py  Sway session/overlay entry point
src/                    launcher UI
helpers/                shared UI, controller, audio, and compositor modules
assets/                 branding and sound effects
config/                 app state and Sway configuration
content/                games, system apps, and their app.json manifests
scripts/                startup, app, update, and release utilities
tests/                  automated tests
screenshots/            captured images
install.sh              Debian 12/13 and Armbian ARM64 setup
```

## Running on WSL

On Windows, double-click `scripts/open-wsl.cmd` to open a Debian WSL terminal.

If running from VS Code connected to WSL, run `bash scripts/open-wsl.sh` instead; it opens
another WSL terminal using Windows Terminal. A `.cmd` file is a Windows batch
file and cannot be run as a Linux command.

Neither file launches the application. In the terminal, start it yourself:

```sh
cd ~/slabzero_launcher
python3 launcher.py
```

Running the launcher requires WSLg, Python 3 and pygame. On WSLg it also
requires Sway: the normal launcher command starts the compositor session so
compatible games can use the overlay. To use the plain desktop launcher
without the overlay instead, run `SLABZERO_DESKTOP=1 python3 launcher.py`.
The WSL compositor session uses a Windows PowerShell helper to fill Windows
display 2 when it is a secondary display with an aspect ratio within 2% of
the launcher's 5:3 layout. Otherwise, it centers the window on the primary
display. It also requests keyboard focus; Windows may prevent this. If multiple
matching windows appear at once, the helper reports an error instead of guessing.
On other Wayland desktops, window placement is controlled by the desktop
compositor; the plain desktop launcher requests centering where SDL supports it.

The launcher uses WSL's audio output with a larger mixer buffer to reduce
startup crackling; this may add a little sound latency. If audio
is unavailable, it reports the error and continues without sound. Check that
WSLg audio is working if sound is needed. To explicitly run without sound:

```sh
SDL_AUDIODRIVER=dummy python3 launcher.py
```

The pygame AVX2 warning is separate from audio and does not prevent startup.

Windows executables do not run natively in WSL; games need a compatible Linux
build or a separately configured compatibility layer.

## Controllers on WSL

Windows controllers are not automatically available as Linux input devices in
WSL. For a USB controller, follow Microsoft's
[USB device guide](https://learn.microsoft.com/en-us/windows/wsl/connect-usb)
to install usbipd-win, then keep a WSL terminal open and use PowerShell:

1. Run `usbipd list` and find the controller's bus ID.
2. In an administrator PowerShell, run `usbipd bind --busid <busid>`.
3. Run `usbipd attach --wsl --busid <busid>`.

Replace `<busid>` with the controller's bus ID. Attaching gives WSL control of
the USB device, so Windows cannot use it until it is detached with
`usbipd detach --busid <busid>` or unplugged. A controller may also need a
Linux driver or input-device permissions. Check `ls -l /dev/input` in WSL,
then open Settings > Controller Test in the launcher to test it. If no input
device appears, check the USB attachment and Linux driver before troubleshooting
the launcher. These USB steps do not describe Bluetooth controller passthrough.
Some WSL kernels omit the dedicated DualSense (`hid-playstation`) driver; if
the PS5 controller does not work after attachment, check the running kernel's
driver configuration or use a kernel with the necessary controller support.
The eventual handheld's Linux kernel needs the appropriate driver for its own
USB gamepad as well.

Known controllers use SDL's button mappings: on a PS5 controller, X selects
and Circle goes back. Unmapped gamepads use their raw button numbers.
No controller is needed for launcher menus: use the arrow keys to navigate,
Enter to select, and Escape to go back. Click the launcher window first if it
does not respond to the keyboard.
Back on the home screen does nothing; use the explicit power or exit actions
when you want to leave the launcher.

## Game overlay (experimental)

On WSLg, install Sway and `grim`, then start the main launcher:

```sh
python3 launcher.py
```

On another Wayland desktop, use `python3 compositor_launcher.py` to start the
compositor session. Launch a compatible game from the library, such as
**Overlay Test Game**. Press **F12**
or the PS5 controller's **Create** button (to the left of the touchpad) on the
home screen or while playing to open the control-centre overlay: a slim dock of
round icons with the focused one enlarged and labelled, status pills on either
side and, when a track is loaded, the [Music](#music-player) card at the top.
Release the button before pressing it again to close; holding it will not
repeatedly toggle the menu. The overlay fades and slides in and out.

On the home screen the dock holds Capture, Sound and Music; there is no Game
menu, because no game is in front. F12, Create, or Escape/Circle closes it,
Capture saves the home screen without the overlay, and it closes by itself after
a minute without input so the dim and sleep timers can run.

Over a game the dock adds Game. The game keeps running above a short bottom
strip; SDL windows cannot be see-through pixel by pixel here, so the strip is
evenly translucent rather than fading into the game, and its corners are square.
The menu
uses the launcher's sound effects when audio is available. Use the arrow keys
and Enter, the controller, or the mouse; Escape
or Circle goes back, and F12 or Create resumes the game. Close a submenu with
Escape or Circle before switching icons. In Sound, use left/right or drag the
slider to change the system volume. Return to launcher leaves the game running;
its icon shows **RUNNING** and Resume returns to it. Its launcher menu also
offers Close Game, with confirmation before closing. Its audio is muted while
it is in the background and restored on resume. Close game shows a confirmation
and warns about unsaved progress; selecting it again after a close request
offers a force close. Screenshots are saved in `screenshots/`.
Open **Gallery** under System to browse them, including while a game is
running in the background. Use the arrow keys, controller, or mouse to select
an image; Enter or X opens it, Escape or Circle goes back, and R or Triangle
refreshes the list. Press Delete on the keyboard or Square on the controller
to remove the selected screenshot after confirming with Enter or X.
The game overlay does not open over system apps. System app controls use the
launcher’s move, select, and back sounds when audio is available.

The volume slider and background game muting require `pactl` and a working
PulseAudio-compatible server. Muting applies to identifiable streams from the
game's process group; direct ALSA audio and streams without local process
metadata cannot be managed. Streams with a shared PulseAudio restore identity
are not muted to avoid changing other applications' audio settings; the
launcher reports an error instead. Newly created streams are checked while
the game is in the background, so they may briefly play before being muted.

The Frutiger Aero pack in `assets/sfx/` contains ten WAV sounds. Each sound,
including background music, prefers `.wav`, then falls back to `.mp3` or `.ogg`.
Minor sounds accompany secondary actions; most major confirmations use `select`.
Returning to the launcher or a game, closing a game, returning from an app, or
waking the screensaver uses `resume` without an additional select or exit sound.
On returning to the home screen, `resume` plays as the screen appears, together
with the music.
Capture a
screenshot through the overlay or with Print Screen in the compositor.

Edit `config/audio_mixer.json` to adjust individual levels in the `launcher`
and `system_apps` sections, from `0` (mute) to `1` (full volume). The balanced
defaults keep `move` slightly quieter and music beneath the UI effects; the
quieter screenshot recording uses a higher mixer gain to balance it.
Restart the launcher and reopen system apps after editing. Missing or invalid
values use defaults; invalid values are reported in the terminal. These levels
do not change the system volume.

`startup.wav` plays during normal boot; `superstartup.wav` replaces it for the
first Setup Wizard boot, the restart after an in-app Git update, or when
`"superstartup": true` is set in `config/settings_config.json`. If unavailable,
the normal startup sound is used. Music starts when the home screen appears and
pauses while a game runs. Startup and shutdown transitions wait for their sounds.

On the home screen, connected charging power adds bright bubbles and a pulsing
battery glow. After three minutes without input, a bubble-and-clock screensaver
fades in; the configured sleep timeout can power off the display sooner. Input
wakes it without activating the menu. The startup animation does not replace the startup sound.

Settings > Display offers a scheduled Night Mode. Enable it and adjust its
24-hour start and end times with left/right in 30-minute increments; equal times
mean all day. Settings > Power & Performance sets the critical battery threshold
(default 3%). The home screen asks before shutting down and defaults to dismiss;
the warning re-arms when the battery recovers or external power is connected.
The optional runtime estimate uses the kernel's battery estimate when available,
otherwise observed SOC discharge over time; it is unavailable until sufficient
discharge is observed and is only an approximation. The battery gauge must be
exposed through `/sys/class/power_supply/`. Without a working MAX17048 device
tree overlay and driver, the gauge is unavailable rather than a required device;
verify the overlay, I2C bus, wiring and supply on the board.

Maintenance provides Backup Config, which saves configuration files
and game save folders as a timestamped ZIP under `backups/`. Review and protect
these archives: configuration and saves can contain private information.
Check for Updates fetches first and asks before installing the trusted update
and fast-forwarding the local checkout. In a Sway session the launcher is automatically
restarted after a crash, with backoff; a clean exit ends Sway unless the
launcher relaunch setting is enabled. The explicit **Close launcher** action
instead leaves Sway running without relaunching the menu. The warning also interrupts
launcher-managed Sway games and overlays. Standalone system apps launched
outside Sway are not monitored while their process owns the display.

This is an experimental 800x480 Sway session, not a universal desktop overlay:
only games launched from this session can be managed. Games need a compatible
graphics stack and a window managed by Sway. In WSL this session disables
Xwayland, so games must support Wayland; on other Linux systems X11 games also
require working Xwayland. Direct DRM/KMS games and games that detach from their
original process group are not supported. The launcher can find a window in
the launched process group, but cannot track a game after its wrapper exits.
Each newly launched game uses a separate compositor workspace so background
games do not share the screen.
Game commands must be direct commands
without shell pipes, redirection, or variable expansion. Closing sends a
termination signal to the game's process group; detached processes may remain.
For an executable in the game's own folder, prefix its name with `./` in
`app.json`, for example `"exec": "./game"`. The file also needs execute
permission.
Add any game options to the `exec` command itself; a separate `args` field is
not currently supported. For example, `"exec": "./game --savepath ./saves"`
passes a relative save path to games that support that option.
Close running games before opening other system apps or exiting normally. A
game may also receive the controller's Create button while the overlay opens.
While the overlay (or anything else in the launcher) is in front of a running
game, the launcher takes an exclusive grab on the controllers, so the game
receives no controller input until you return to it.

`python3 scripts/overlay_test.py` remains a separate keyboard-only overlay prototype.

Shared Python modules are in `helpers/`; run the launcher from the project root.
