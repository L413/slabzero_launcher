# Linux preview

Start Docker Desktop, then run in PowerShell from the project directory:

```powershell
.\preview.ps1
```

Open the displayed link in a browser and click the screen to send keyboard input.
The virtual display is 800×480. Stop it with `docker stop slabzero-preview`.
Shutdown or exit restarts the launcher in the preview.
Use the newly displayed link after restarting, rather than an old browser tab.

A standard browser-recognized controller can be connected at any time. Click the
preview and press a controller button to let the browser recognize it. The D-pad
and left stick map to arrow keys, A to Enter, B to Escape, X to X, and Y to Y. These are
keyboard events, so the gamepad tester cannot show the physical controller.
On the handheld or a desktop running the launcher directly, the controller
calibrator detects controllers connected while it is open and selects the newly
connected device. Use Left/Right or LB/RB to switch between connected controllers.

Select or click an app icon to open its menu. Choose Start, App Info, or Cancel;
App Info shows playtime, runs, and average session length. Use the arrow keys or
controller to move between menu buttons, and Escape or B to go back.
System utilities show Open instead of Start; power actions show their own names.
Use Add to Favorites or Remove Favorite in an app's menu to manage the
Favorites row. The Recent row appears after launching apps, with the most
recent first. These rows only show apps that are currently available.

In File Manager, press Y to open the storage overview, which lists app folders
outside System by size, including saves. It also scans supported removable content
locations; symbolic links are excluded. Press A or R to refresh, and B or Y to
return to file browsing. The overview is read-only; file browsing retains its
protected, hold-to-delete controls.

The launcher shows a persistent warning at 15% or below when the battery is not
plugged in or charging. The remaining-time estimate appears only when the device
reports a usable time or discharge rate; otherwise it is unavailable. Warnings
are shown in the launcher, not over a running game. The browser preview does not
simulate a battery.

The preview runs Linux on the PC, not the handheld's ARM64 hardware. Audio is
disabled, and the launcher runs on a temporary copy of the project, so changes
made inside the preview do not persist. It is intended for local use only.
Windows game executables do not run natively in this Linux preview or on the
ARM64 handheld; use a Linux build for the respective architecture.
