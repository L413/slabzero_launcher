#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(id -un)"
MOONLIGHT_VERSION="v2.7.1"
WORK_DIR=""
SYSTEM_UPDATE=false
trap 'if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then rm -rf -- "$WORK_DIR"; fi' EXIT
trap 'echo "Setup failed at line $LINENO." >&2' ERR

status() { printf '\n==> %s\n' "$*"; }

supported_release() {
    local ID="" VERSION_ID="" VERSION_CODENAME="" DEBIAN_CODENAME=""
    source "${1:-/etc/os-release}"
    case "$ID:${DEBIAN_CODENAME:-$VERSION_CODENAME}:$VERSION_ID" in
        debian:bookworm:*|debian:trixie:*|debian::12|debian::13|armbian:bookworm:*|armbian:trixie:*) return 0 ;;
        *) return 1 ;;
    esac
}

backup_file() {
    local file="$1" backup
    if [[ -e "$file" || -L "$file" ]]; then
        backup="${file}.slabzero-backup-$(date +%Y%m%d%H%M%S)"
        while [[ -e "$backup" || -L "$backup" ]]; do backup="${backup}-1"; done
        cp -a -- "$file" "$backup"
        printf 'Backed up %s to %s\n' "$file" "$backup"
    fi
}

install_moonlight() {
    local package candidate mpp=false marker
    for package in librockchip-mpp-dev librga-dev; do
        candidate="$(apt-cache policy "$package" | awk '/Candidate:/ {print $2}')"
        if [[ -n "$candidate" && "$candidate" != "(none)" ]]; then
            if sudo apt-get install -y "$package"; then
                [[ "$package" != librockchip-mpp-dev ]] || mpp=true
            else
                echo "Optional $package could not be installed; continuing without it." >&2
            fi
        fi
    done
    if [[ "$mpp" == false ]]; then
        echo "Rockchip MPP development package is unavailable from apt; the Rockchip backend requires MPP headers and libraries." >&2
    fi
    marker="$MOONLIGHT_VERSION mpp=$mpp"
    if [[ -x /usr/local/bin/moonlight && -f /usr/local/share/slabzero/moonlight-build ]] &&
       [[ "$(</usr/local/share/slabzero/moonlight-build)" == "$marker" ]] &&
       { [[ "$mpp" == false ]] || [[ -f /usr/local/lib/libmoonlight-rk.so ]]; }; then
        echo "Moonlight $marker is already installed."
        return
    fi

    status "Building Moonlight Embedded $MOONLIGHT_VERSION"
    git clone --branch "$MOONLIGHT_VERSION" --depth 1 --recurse-submodules --shallow-submodules \
        https://github.com/moonlight-stream/moonlight-embedded.git "$WORK_DIR/moonlight"
    if [[ "$mpp" == true ]] &&
       cmake -S "$WORK_DIR/moonlight" -B "$WORK_DIR/moonlight-build" \
           -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local &&
       cmake --build "$WORK_DIR/moonlight-build" --parallel 1 &&
       [[ -f "$WORK_DIR/moonlight-build/libmoonlight-rk.so" ]]; then
        :
    else
        [[ "$mpp" == false ]] || echo "Rockchip backend unavailable; building Moonlight with SDL instead." >&2
        mpp=false
        marker="$MOONLIGHT_VERSION mpp=$mpp"
        rm -rf -- "$WORK_DIR/moonlight-build"
        cmake -S "$WORK_DIR/moonlight" -B "$WORK_DIR/moonlight-build" \
            -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local \
            -DCMAKE_DISABLE_FIND_PACKAGE_Rockchip=TRUE
        cmake --build "$WORK_DIR/moonlight-build" --parallel 1
    fi
    sudo cmake --install "$WORK_DIR/moonlight-build"
    sudo ldconfig
    printf '%s\n' "$marker" > "$WORK_DIR/moonlight-marker"
    sudo install -d /usr/local/share/slabzero
    sudo install -m 644 "$WORK_DIR/moonlight-marker" /usr/local/share/slabzero/moonlight-build
}

unit_in_use() {
    systemctl is-active --quiet "$1" 2>/dev/null || systemctl is-enabled --quiet "$1" 2>/dev/null
}

configure_zram() {
    local defaults="${1:-/etc/default}" config service active_swap
    status "Configuring zram swap (50% of RAM)"
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' zram-config 2>/dev/null || true)" == installed ]] ||
       unit_in_use zram-config.service; then
        echo "Existing zram-config detected; leaving it unchanged. Configure 50% swap manually." >&2
        return
    fi
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' systemd-zram-generator 2>/dev/null || true)" == installed ]]; then
        echo "Existing systemd-zram-generator detected; leaving it unchanged. Configure 50% swap manually." >&2
        return
    fi
    if unit_in_use armbian-zram-config.service; then
        if unit_in_use zramswap.service; then
            echo "Both Armbian zram and zramswap are enabled or active; resolve the conflict manually." >&2
            return
        fi
        config="$defaults/armbian-zram-config"
        service=armbian-zram-config.service
        local algorithm="" algorithms=/sys/block/zram0/comp_algorithm
        if [[ -f "$config" ]]; then
            # Keep a fast algorithm the owner chose; replace lzo and friends.
            algorithm="$(sed -nE 's/^[[:space:]]*(export[[:space:]]+)?SWAP_ALGORITHM[[:space:]]*=[[:space:]]*["'\'']?(lz4|zstd)["'\'']?[[:space:]]*(#.*)?$/\2/p' "$config" | tail -n 1)"
            awk '!/^[[:space:]]*(export[[:space:]]+)?(ENABLED|SWAP|ZRAM_PERCENTAGE|SWAP_ALGORITHM)[[:space:]]*=/' "$config" > "$WORK_DIR/zram-config"
        else
            : > "$WORK_DIR/zram-config"
        fi
        if [[ -z "$algorithm" ]]; then
            algorithm=zstd
            if [[ -r "$algorithms" ]] && ! grep -qw zstd "$algorithms" && grep -qw lz4 "$algorithms"; then
                algorithm=lz4
            fi
        fi
        printf 'ENABLED=true\nSWAP=true\nZRAM_PERCENTAGE=50\nSWAP_ALGORITHM=%s\n' "$algorithm" >> "$WORK_DIR/zram-config"
    else
        if ! unit_in_use zramswap.service; then
            if ! active_swap="$(swapon --noheadings --raw --output NAME)"; then
                echo "Cannot inspect active swap; configure 50% zram swap manually." >&2
                return
            fi
            if grep -q '^/dev/zram' <<< "$active_swap"; then
                echo "Unrecognized active zram swap detected; leaving it unchanged. Configure 50% swap manually." >&2
                return
            fi
        fi
        sudo apt-get install -y zram-tools
        config="$defaults/zramswap"
        service=zramswap.service
        if [[ -f "$config" ]]; then
            awk '!/^[[:space:]]*(export[[:space:]]+)?(ALGO|PERCENT|SIZE)[[:space:]]*=/' "$config" > "$WORK_DIR/zram-config"
        else
            : > "$WORK_DIR/zram-config"
        fi
        printf 'ALGO=zstd\nPERCENT=50\n' >> "$WORK_DIR/zram-config"
    fi
    if ! cmp -s "$WORK_DIR/zram-config" "$config"; then
        if [[ -e "$config" ]]; then
            sudo cp -a "$config" "${config}.slabzero-backup-$(date +%Y%m%d%H%M%S)"
        fi
        sudo install -m 644 "$WORK_DIR/zram-config" "$config"
    fi
    sudo systemctl enable "$service"
    echo "Zram settings will take effect after reboot; existing swap was not restarted."
}

install_drop_in() {
    local source="$1" target="$2"
    cmp -s "$source" "$target" && return 1
    sudo install -d "$(dirname "$target")"
    sudo install -m 644 "$source" "$target"
}

configure_memory_tuning() {
    local etc="${1:-/etc}"
    status "Tuning memory use"
    # Push idle pages into compressed zram early, but keep file metadata cached longer.
    printf 'vm.swappiness=100\nvm.vfs_cache_pressure=50\n' > "$WORK_DIR/99-slabzero-ram.conf"
    if install_drop_in "$WORK_DIR/99-slabzero-ram.conf" "$etc/sysctl.d/99-slabzero-ram.conf"; then
        sudo sysctl -q -p "$etc/sysctl.d/99-slabzero-ram.conf" ||
            echo "Memory settings will apply after reboot." >&2
    fi
    # Caps the journal held in RAM (/run/log/journal).
    printf '[Journal]\nRuntimeMaxUse=16M\n' > "$WORK_DIR/journald-slabzero.conf"
    if install_drop_in "$WORK_DIR/journald-slabzero.conf" "$etc/systemd/journald.conf.d/slabzero.conf"; then
        sudo systemctl try-restart systemd-journald.service ||
            echo "The journal limit will apply after reboot." >&2
    fi
}

configure_hostname() {
    local current="${1:-$(hostname)}" helper=/usr/local/libexec/slabzero-set-hostname
    status "Configuring <hostname>.local network discovery"
    sudo apt-get install -y avahi-daemon
    sudo systemctl enable --now avahi-daemon

    # Settings > Maintenance > Portal Name renames the device through this helper.
    sudo install -d -o root -g root -m 755 /usr/local/libexec /etc/sudoers.d
    sudo install -o root -g root -m 755 "$ROOT/scripts/set-hostname.sh" "$helper"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$USER_NAME" "$helper" > "$WORK_DIR/slabzero-hostname"
    sudo visudo -cf "$WORK_DIR/slabzero-hostname"
    sudo install -o root -g root -m 440 "$WORK_DIR/slabzero-hostname" /etc/sudoers.d/slabzero-hostname

    # Only replace image defaults; a name the owner chose is kept.
    case "$current" in
        radxa-zero3|armbian|debian)
            sudo "$helper" slabzero ||
                echo "Warning: could not rename $current to slabzero." >&2
            ;;
    esac
}

configure_user_session() {
    status "Configuring Sway for $USER_NAME"
    mkdir -p "$HOME/.config/sway" "$HOME/.local/bin"
    if ! cmp -s "$ROOT/config/sway/config" "$HOME/.config/sway/config"; then
        backup_file "$HOME/.config/sway/config"
        cp -- "$ROOT/config/sway/config" "$HOME/.config/sway/config"
    fi
    if [[ "$(readlink -- "$HOME/.local/bin/slabzero-compositor" || true)" != "$ROOT/scripts/compositor.sh" ]]; then
        backup_file "$HOME/.local/bin/slabzero-compositor"
        ln -sfnT -- "$ROOT/scripts/compositor.sh" "$HOME/.local/bin/slabzero-compositor"
    fi
    if [[ "$(readlink -- "$HOME/.local/bin/slabzero-session" || true)" != "$ROOT/scripts/session.sh" ]]; then
        backup_file "$HOME/.local/bin/slabzero-session"
        ln -sfnT -- "$ROOT/scripts/session.sh" "$HOME/.local/bin/slabzero-session"
    fi
    if [[ ! -e "$HOME/.bash_profile" ]]; then
        printf '%s\n' '[ ! -r "$HOME/.profile" ] || . "$HOME/.profile"' > "$HOME/.bash_profile"
    fi
    local auto_start
    auto_start="$(python3 - "$ROOT/config/settings_config.json" <<'PY'
import json
import pathlib
import sys

try:
    settings = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
except (OSError, ValueError):
    settings = {}
print("true" if settings.get("auto_start_launcher", True) else "false")
PY
)"
    # Sway's output goes to the journal (journalctl -t slabzero-sway), not the screen.
    local launch='        exec systemd-cat -t slabzero-sway "$HOME/.local/bin/slabzero-session"'
    if [[ "$auto_start" == true ]] && ! grep -Fxq "$launch" "$HOME/.bash_profile" 2>/dev/null; then
        if grep -Fxq '# END SLABZERO SWAY AUTOSTART' "$HOME/.bash_profile" 2>/dev/null; then
            sed -i \
                '/^# BEGIN SLABZERO SWAY AUTOSTART$/,/^# END SLABZERO SWAY AUTOSTART$/d' \
                "$HOME/.bash_profile"
        fi
        cat >> "$HOME/.bash_profile" <<PROFILE

# BEGIN SLABZERO SWAY AUTOSTART
if [ -z "\${WAYLAND_DISPLAY:-}" ] && [ "\$(tty)" = "/dev/tty1" ]; then
    if [ -x "\$HOME/.local/bin/slabzero-session" ]; then
$launch
    fi
    exec systemd-cat -t slabzero-sway sway
fi
# END SLABZERO SWAY AUTOSTART
PROFILE
    elif [[ "$auto_start" != true ]]; then
        sed -i \
            '/^# BEGIN SLABZERO SWAY AUTOSTART$/,/^# END SLABZERO SWAY AUTOSTART$/d' \
            "$HOME/.bash_profile"
    fi
}

configure_system_session() {
    local group
    local -a groups=()
    status "Configuring passwordless TTY1 autologin for $USER_NAME"
    # --skip-login/--nonewline/--noissue keep the autologin from printing on TTY1.
    cat > "$WORK_DIR/autologin.conf" <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --skip-login --nonewline --noissue --autologin $USER_NAME --noclear %I \$TERM
EOF
    local override=/etc/systemd/system/getty@tty1.service.d/autologin.conf
    if ! sudo cmp -s "$WORK_DIR/autologin.conf" "$override"; then
        sudo install -d /etc/systemd/system/getty@tty1.service.d
        if sudo test -e "$override"; then
            sudo cp -a "$override" "${override}.slabzero-backup-$(date +%Y%m%d%H%M%S)"
        fi
        sudo install -m 644 "$WORK_DIR/autologin.conf" "$override"
        sudo systemctl daemon-reload
    fi
    sudo systemctl enable getty@tty1.service
    sudo systemctl enable --now seatd.service
    for group in video input render audio netdev seat; do
        if getent group "$group" >/dev/null; then groups+=("$group"); fi
    done
    if ((${#groups[@]})); then
        local group_list
        group_list="$(IFS=,; echo "${groups[*]}")"
        sudo usermod -aG "$group_list" "$USER_NAME"
    fi
    cat > "$WORK_DIR/slabzero-power" <<EOF
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot
EOF
    sudo visudo -cf "$WORK_DIR/slabzero-power"
    sudo install -d -m 755 /etc/sudoers.d
    sudo install -m 440 -o root -g root \
        "$WORK_DIR/slabzero-power" /etc/sudoers.d/slabzero-power
}

configure_session() {
    configure_user_session
    configure_system_session
    configure_device_updates
}

configure_device_updates() {
    status "Enabling the protected device updater for $USER_NAME"
    printf '{"user":"%s"}\n' "$USER_NAME" > "$WORK_DIR/device-updater.json"
    printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl start slabzero-update.service\n' \
        "$USER_NAME" > "$WORK_DIR/slabzero-update-sudoers"
    sudo visudo -cf "$WORK_DIR/slabzero-update-sudoers"
    sudo install -d -o root -g root -m 755 /usr/local/libexec /var/lib/slabzero-updater
    sudo install -o root -g root -m 644 \
        "$ROOT/scripts/device-updater.py" /usr/local/libexec/slabzero-device-updater.py
    sudo install -o root -g root -m 644 \
        "$ROOT/config/systemd/slabzero-update.service" /etc/systemd/system/slabzero-update.service
    sudo install -o root -g root -m 644 \
        "$WORK_DIR/device-updater.json" /etc/slabzero-updater.json
    sudo install -d -o root -g root -m 755 /etc/sudoers.d
    sudo install -o root -g root -m 440 \
        "$WORK_DIR/slabzero-update-sudoers" /etc/sudoers.d/slabzero-update
    sudo systemctl daemon-reload
}

configure_boot_splash() {
    local boot="${1:-/boot}" etc="${2:-/etc}" target kind backup
    local theme=/usr/share/plymouth/themes/slabzero
    if [[ -f "$boot/armbianEnv.txt" ]]; then
        kind=armbian
        target="$boot/armbianEnv.txt"
        # console=serial   keeps kernel and systemd messages off the display
        # bootlogo=true    stops Armbian's boot script adding splash=verbose,
        #                  which would make Plymouth show text instead
        # Serial login and SSH are not changed.
        python3 - "$target" > "$WORK_DIR/boot-splash-config" <<'PY'
import pathlib
import re
import sys

lines = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
values = {}
kept = []
for line in lines:
    match = re.match(r"^(console|verbosity|bootlogo|extraargs)=(.*)$", line)
    if not match:
        kept.append(line)
        continue
    key, value = match.groups()
    if key in values:
        sys.exit(f"Duplicate {key} in armbianEnv.txt; resolve it before enabling the splash.")
    if "'" in value or '"' in value or "\\" in value:
        sys.exit(f"Unsupported quoted/escaped {key} in armbianEnv.txt; configure the splash manually.")
    values[key] = value
args = values.get("extraargs", "").split()
options = ["quiet", "splash", "loglevel=0", "systemd.show_status=false",
           "rd.systemd.show_status=false", "udev.log_level=3", "rd.udev.log_level=3",
           "vt.global_cursor_default=0", "logo.nologo", "plymouth.ignore-serial-consoles"]
keys = {option.split("=")[0] for option in options}
args = [arg for arg in args
        if arg.split("=")[0] not in keys and not re.match(r"console=tty[0-9]", arg)]
kept.extend(["console=serial", "verbosity=0", "bootlogo=true",
             "extraargs=" + " ".join(args + options)])
print("\n".join(kept))
PY
    elif [[ -f "$etc/default/grub" ]] && command -v update-grub >/dev/null; then
        kind=grub
        target="$etc/default/grub.d/99-slabzero-splash.cfg"
        printf '%s\n' \
            'GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT:-} quiet splash loglevel=0 systemd.show_status=false vt.global_cursor_default=0 logo.nologo plymouth.ignore-serial-consoles"' \
            > "$WORK_DIR/boot-splash-config"
    else
        echo "Boot splash requires /boot/armbianEnv.txt or GRUB with update-grub; no boot configuration was changed." >&2
        return 1
    fi

    status "Installing the SlabZero Plymouth boot splash"
    sudo apt-get install -y plymouth plymouth-themes initramfs-tools
    sudo install -d "$theme" "$(dirname "$target")"
    sudo install -m 644 "$ROOT/config/plymouth/slabzero.plymouth" "$ROOT/config/plymouth/slabzero.script" \
        "$ROOT/assets/branding/splash.png" "$theme/"

    # Leave the last splash frame on screen until Sway takes over the display.
    sudo install -d "$etc/systemd/system/plymouth-quit.service.d"
    sudo install -m 644 "$ROOT/config/systemd/plymouth-quit-retain-splash.conf" \
        "$etc/systemd/system/plymouth-quit.service.d/slabzero.conf"
    sudo systemctl daemon-reload

    if ! sudo cmp -s "$WORK_DIR/boot-splash-config" "$target"; then
        if sudo test -e "$target"; then
            backup="${target}.slabzero-backup-$(date +%Y%m%d%H%M%S)"
            sudo cp -a "$target" "$backup"
            # Rollback: restores the previous boot parameters (also possible
            # from another computer by editing the SD card).
            printf 'Backed up %s. To roll back: sudo cp %s %s\n' "$target" "$backup" "$target"
        fi
        sudo install -m 644 "$WORK_DIR/boot-splash-config" "$target"
    fi
    sudo plymouth-set-default-theme slabzero
    sudo update-initramfs -u -k all
    if [[ "$kind" == grub ]]; then
        sudo update-grub
    fi
    if [[ "$SYSTEM_UPDATE" == false ]]; then
        touch "$HOME/.hushlogin"
    fi
    echo "Boot splash configured for the next reboot. Firmware output and early driver messages may still appear."
}

configure_boot_optimization() {
    local state="$HOME/.config/slabzero/boot-services-disabled" service
    mkdir -p "$(dirname "$state")"
    touch "$state"
    chmod 600 "$state"
    # The apt timers stop background package updates from running mid-game.
    for service in cups.service ModemManager.service apt-daily.timer apt-daily-upgrade.timer; do
        if ! grep -Fxq "$service" "$state" && systemctl is-enabled --quiet "$service" 2>/dev/null; then
            printf '%s\n' "$service" >> "$state"
            if [[ "$service" == *.timer ]]; then
                sudo systemctl disable --now "$service"
            else
                sudo systemctl disable "$service"
            fi
        fi
    done
    echo "Disabled recorded services for future boots; restore with install.sh --restore-boot-services."
}

restore_boot_services() {
    local state="$HOME/.config/slabzero/boot-services-disabled" service
    if [[ ! -f "$state" ]]; then
        echo "No recorded boot service changes."
        return
    fi
    while IFS= read -r service; do
        case "$service" in
            cups.service|ModemManager.service) sudo systemctl enable "$service" ;;
            apt-daily.timer|apt-daily-upgrade.timer) sudo systemctl enable --now "$service" ;;
            *) echo "Unexpected service in $state: $service" >&2; return 1 ;;
        esac
    done < "$state"
    rm -- "$state"
    echo "Recorded boot services restored."
}

install_music() {
    status "Installing the music player (yt-dlp and ytmusicapi)"
    # Debian's yt-dlp is too old for YouTube, so keep current releases in a private venv.
    # The deno extra supplies the JavaScript runtime that yt-dlp needs for YouTube.
    # Rerunning this upgrades them; failure (for example, offline) does not block setup.
    if ! sudo sh -c 'umask 022 &&
            python3 -m venv /opt/slabzero-music &&
            /opt/slabzero-music/bin/pip install --no-cache-dir --upgrade "yt-dlp[default,deno]" ytmusicapi'; then
        echo "Warning: the music player packages were not installed or upgraded; rerun install.sh while online." >&2
    fi
}

install_system() {
    status "Installing Debian packages"
    sudo apt-get update
    sudo apt-get install -y sway swaybg xwayland seatd foot git python3 python3-pygame python3-pil python3-numpy python3-pip python3-venv python3-flask network-manager bluez iw \
        default-jre alsa-utils grim pipewire pipewire-pulse wireplumber libspa-0.2-bluetooth pulseaudio-utils mpv \
        build-essential cmake pkg-config libopus-dev libevdev-dev libudev-dev libasound2-dev \
        libavahi-client-dev uuid-dev libcurl4-openssl-dev libssl-dev libexpat1-dev \
        libsdl2-dev libavcodec-dev libavutil-dev libdrm-dev libpulse-dev
    install_music
    install_moonlight
    configure_zram
    configure_memory_tuning
    configure_hostname
}

main() {
    local optimize_boot=false restore_boot=false boot_splash=false skip_splash=false enable_updates=false user_session=false
    case "${1:-}" in
        "") ;;
        --optimize-boot) optimize_boot=true ;;
        --restore-boot-services) restore_boot=true ;;
        --boot-splash) boot_splash=true ;;
        --no-boot-splash) skip_splash=true ;;
        --enable-device-updates) enable_updates=true ;;
        --user-session) user_session=true ;;
        --system-update)
            if [[ "$EUID" -ne 0 || "$#" -ne 2 ]]; then
                echo "--system-update is reserved for the root-owned update service." >&2
                exit 1
            fi
            SYSTEM_UPDATE=true
            USER_NAME="$2"
            ;;
        *) echo "Usage: $0 [--optimize-boot|--restore-boot-services|--boot-splash|--no-boot-splash|--enable-device-updates]" >&2; exit 1 ;;
    esac
    if (($# > 1)) && [[ "$SYSTEM_UPDATE" == false ]]; then
        echo "Only one option may be supplied." >&2
        exit 1
    fi
    if [[ "$EUID" -eq 0 && "$SYSTEM_UPDATE" == false ]]; then
        echo "Run install.sh as the intended login user, not as root." >&2
        exit 1
    fi
    if [[ ! "$USER_NAME" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
        echo "Unsupported login name for the systemd autologin configuration." >&2
        exit 1
    fi
    if [[ "$user_session" == true ]]; then
        configure_user_session
        return
    fi
    if [[ "$#" -eq 0 && -f /etc/systemd/system/slabzero-update.service ]]; then
        sudo -n /usr/bin/systemctl start slabzero-update.service
        configure_user_session
        status "Protected system update complete."
        return
    fi
    if [[ "$(dpkg --print-architecture)" != arm64 ]] || ! supported_release; then
        echo "This installer targets Debian 12/13 or Debian-based Armbian bookworm/trixie on arm64; no changes were made." >&2
        exit 1
    fi
    if [[ ! -d /run/systemd/system ]]; then
        echo "A running systemd system is required for seatd, zram, and TTY1 autologin." >&2
        exit 1
    fi
    if [[ "$restore_boot" == true ]]; then
        restore_boot_services
        return
    fi
    WORK_DIR="$(mktemp -d)"
    if [[ "$enable_updates" == true ]]; then
        configure_device_updates
        status "Protected updater enabled. Restart the launcher to use controller-only updates."
        return
    fi
    if [[ "$SYSTEM_UPDATE" == true ]]; then
        sudo() {
            if [[ "$1" == apt-get ]]; then
                command apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "${@:2}"
            else
                command "$@"
            fi
        }
        install_system
        configure_system_session
        configure_device_updates
        if [[ -f /usr/share/plymouth/themes/slabzero/slabzero.plymouth ]]; then
            configure_boot_splash
        fi
        status "Protected system installation complete."
        return
    fi
    install_system
    configure_session
    # Silent boot is the default on Armbian; other bootloaders need --boot-splash.
    if [[ "$boot_splash" == true ]] ||
       { [[ "$skip_splash" == false && -f /boot/armbianEnv.txt ]]; }; then
        configure_boot_splash
    fi
    if [[ "$optimize_boot" == true ]]; then
        configure_boot_optimization
    fi
    status "Setup complete. Reboot to start Sway and the launcher on TTY1."
    echo "TTY1 now logs in as $USER_NAME without a password; protect physical access."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
