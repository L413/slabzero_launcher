# Running on WSL

On Windows, double-click `open-wsl.cmd` to open a Debian WSL terminal.

If running from VS Code connected to WSL, run `open-wsl.sh` instead; it opens
another WSL terminal using Windows Terminal. A `.cmd` file is a Windows batch
file and cannot be run as a Linux command.

Neither file launches the application. In the terminal, start it yourself:

```sh
cd ~/slabzero-launcher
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

The launcher uses WSL's audio output. If audio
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
then open Controller Calibration in the launcher to test it. If no input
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

## Game overlay (experimental)

On WSLg, install Sway and `grim`, then start the main launcher:

```sh
python3 launcher.py
```

On another Wayland desktop, use `python3 compositor_launcher.py` to start the
compositor session. Launch a compatible game from the library, such as
**Overlay Test Game**. While playing, press **F12**
or the PS5 controller's **Create** button (to the left of the touchpad) to
open the translucent icon bar. Release the button before pressing it again to
resume; holding it will not repeatedly toggle the menu. Choose Game, Capture,
or Sound to open its menu;
battery, Wi-Fi, playtime, storage, and time appear in the corners. The menu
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

Optional overlay sounds can be added to `sfx/` as `.wav`, `.mp3`, or `.ogg`:
`overlay_open`, `submenu_open`, `back`, `screenshot`, `volume`,
`close_confirm`, `game_close`, and `return_home`. When a file is absent,
the launcher uses the existing select or move sound instead.
Screenshots use the `capture` volume setting; the older `capture` sound name
still works if `screenshot` is absent.

For quieter secondary actions, add `minor_select.wav` (or `.mp3`) and
`minor_back.wav` (or `.mp3`) to `sfx/`. Opening an app's options menu uses
`minor_select`; starting the game uses the main `select` sound. The minor
sounds also play for secondary selections and going back, including resuming
from the overlay. Without them, the existing select, back, move, or resume
sounds are used instead.

Edit `config/audio_mixer.json` to adjust individual sound volumes. The
`launcher` and `system_apps` sections are separate; values range from `0`
(mute) to `1` (full volume). If a sound file is missing, its fallback sound
uses the fallback's volume. Restart the launcher and reopen system apps after
editing. Invalid values are reported in the terminal and use defaults. This
file does not change background music or the system volume.

The included `sfx/startup.wav` and `sfx/shutdown.wav` play during launcher
transitions. Music starts once the home screen appears. You can replace these
files; to use MP3 instead, remove the corresponding WAV and name the MP3
`startup.mp3` or `shutdown.mp3`. Longer sounds extend the transition so they
can finish.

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

`python3 overlay_test.py` remains a separate keyboard-only overlay prototype.

Shared Python modules are in `helpers/`; run the launcher from the project root.
