# Web game installer

On the handheld, open **Web File Manager** from the launcher. Connect a phone or
PC to the same trusted network, open the displayed address, and enter the
displayed access code. The server stops when you exit the manager.
The manager requires Flask; on Debian-based systems install it with
`sudo apt install python3-flask`.

The native installer accepts:

- A Linux ARM64 executable, or a ZIP containing one.
- A ZIP containing a C/C++ CMake project at the root or in one top-level folder.

The installer creates a launcher entry under `content/Games`. If several ARM64
executables are found, enter the desired path relative to the uploaded folder.
CMake output is under `.slabzero-build/`. Existing game folders are never
replaced. Uploads are limited to 512 MiB and extracted ZIPs to 1 GiB.

For source builds, install CMake, a C/C++ compiler and the game's own
dependencies on the ARM64 handheld first. On Debian-based systems the basic
tools are available with `sudo apt install cmake build-essential`. Builds can
take up to 30 minutes. Errors appear in the browser; not all projects can be
built automatically.

Only upload games you trust: source builds and installed executables run with
the handheld user's permissions and are not sandboxed. The access code prevents
casual access, but traffic is not encrypted; use a trusted network and never
expose this server to the internet.

Windows executables, x86 Linux executables and console ROMs cannot be converted
to native ARM64 games. The PC Docker preview can test uploads but cannot build
ARM64 games, and its temporary changes do not persist.
