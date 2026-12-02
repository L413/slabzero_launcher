# Running on WSL

On Windows, double-click `open-wsl.cmd` to open a Debian WSL terminal. It
does not launch the application; in the terminal, navigate to the project and
start it yourself:

```sh
cd ~/slabzero-launcher
python3 launcher.py
```

Running the launcher requires WSLg, Python 3 and pygame. Alternatively, from
the project directory run:

```sh
python3 launcher.py
```

The launcher opens in a desktop window and uses WSL's audio output. If audio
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

Shared Python modules are in `helpers/`; run the launcher from the project root.
