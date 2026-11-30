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
and left stick map to arrow keys, A to Enter, B to Escape, and X to X. These are
keyboard events, so the gamepad tester cannot show the physical controller.

The preview runs Linux on the PC, not the handheld's ARM64 hardware. Audio is
disabled, and the launcher runs on a temporary copy of the project, so changes
made inside the preview do not persist. It is intended for local use only.
Windows game executables do not run natively in this Linux preview or on the
ARM64 handheld; use a Linux build for the respective architecture.
