#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(id -un)"
MOONLIGHT_VERSION="v2.7.1"
WORK_DIR=""
trap 'if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then rm -rf -- "$WORK_DIR"; fi' EXIT
trap 'echo "Setup failed at line $LINENO." >&2' ERR

status() { printf '\n==> %s\n' "$*"; }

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
    local -a optional=()
    for package in librockchip-mpp-dev librga-dev; do
        candidate="$(apt-cache policy "$package" | awk '/Candidate:/ {print $2}')"
        if [[ -n "$candidate" && "$candidate" != "(none)" ]]; then
            optional+=("$package")
            [[ "$package" != librockchip-mpp-dev ]] || mpp=true
        fi
    done
    if ((${#optional[@]})); then
        sudo -A apt-get install -y "${optional[@]}"
    fi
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
    cmake -S "$WORK_DIR/moonlight" -B "$WORK_DIR/moonlight-build" \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local
    if [[ "$mpp" == true ]] &&
       grep -Eq '^ROCKCHIP_(INCLUDE_DIR|LIBRARY):[^=]*=.*NOTFOUND' "$WORK_DIR/moonlight-build/CMakeCache.txt"; then
        echo "Rockchip MPP was installed but Moonlight could not detect it." >&2
        exit 1
    fi
    cmake --build "$WORK_DIR/moonlight-build" --parallel "$(nproc)"
    if [[ "$mpp" == true && ! -f "$WORK_DIR/moonlight-build/libmoonlight-rk.so" ]]; then
        echo "Moonlight did not build its Rockchip backend." >&2
        exit 1
    fi
    sudo -A cmake --install "$WORK_DIR/moonlight-build"
    sudo -A ldconfig
    printf '%s\n' "$marker" > "$WORK_DIR/moonlight-marker"
    sudo -A install -d /usr/local/share/slabzero
    sudo -A install -m 644 "$WORK_DIR/moonlight-marker" /usr/local/share/slabzero/moonlight-build
}

configure_zram() {
    status "Configuring zram swap (50% of RAM, zstd)"
    if [[ -f /etc/default/zramswap ]]; then
        awk '!/^[[:space:]]*(ALGO|PERCENT|SIZE)=/' /etc/default/zramswap > "$WORK_DIR/zramswap"
    else
        : > "$WORK_DIR/zramswap"
    fi
    printf 'ALGO=zstd\nPERCENT=50\n' >> "$WORK_DIR/zramswap"
    if ! cmp -s "$WORK_DIR/zramswap" /etc/default/zramswap; then
        if [[ -e /etc/default/zramswap ]]; then
            sudo -A cp -a /etc/default/zramswap "/etc/default/zramswap.slabzero-backup-$(date +%Y%m%d%H%M%S)"
        fi
        sudo -A install -m 644 "$WORK_DIR/zramswap" /etc/default/zramswap
        sudo -A systemctl enable zramswap.service
        sudo -A systemctl restart zramswap.service
    else
        sudo -A systemctl enable --now zramswap.service
    fi
}

configure_session() {
    status "Configuring Sway and passwordless TTY1 autologin for $USER_NAME"
    mkdir -p "$HOME/.config/sway" "$HOME/.local/bin"
    if ! cmp -s "$ROOT/config/sway/config" "$HOME/.config/sway/config"; then
        backup_file "$HOME/.config/sway/config"
        cp -- "$ROOT/config/sway/config" "$HOME/.config/sway/config"
    fi
    if [[ "$(readlink -- "$HOME/.local/bin/slabzero-compositor" || true)" != "$ROOT/scripts/compositor.sh" ]]; then
        backup_file "$HOME/.local/bin/slabzero-compositor"
        ln -sfnT -- "$ROOT/scripts/compositor.sh" "$HOME/.local/bin/slabzero-compositor"
    fi
    if [[ ! -e "$HOME/.bash_profile" ]]; then
        printf '%s\n' '[ ! -r "$HOME/.profile" ] || . "$HOME/.profile"' > "$HOME/.bash_profile"
    fi
    if ! grep -Fxq '# BEGIN SLABZERO SWAY AUTOSTART' "$HOME/.bash_profile" 2>/dev/null; then
        cat >> "$HOME/.bash_profile" <<'PROFILE'

# BEGIN SLABZERO SWAY AUTOSTART
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
    exec sway
fi
# END SLABZERO SWAY AUTOSTART
PROFILE
    fi
    cat > "$WORK_DIR/autologin.conf" <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $USER_NAME --noclear %I \$TERM
EOF
    local override=/etc/systemd/system/getty@tty1.service.d/autologin.conf
    if ! sudo -A cmp -s "$WORK_DIR/autologin.conf" "$override"; then
        sudo -A install -d /etc/systemd/system/getty@tty1.service.d
        if sudo -A test -e "$override"; then
            sudo -A cp -a "$override" "${override}.slabzero-backup-$(date +%Y%m%d%H%M%S)"
        fi
        sudo -A install -m 644 "$WORK_DIR/autologin.conf" "$override"
        sudo -A systemctl daemon-reload
    fi
    sudo -A systemctl enable getty@tty1.service
    sudo -A systemctl enable --now seatd.service
    sudo -A usermod -aG video "$USER_NAME"
}

configure_boot_optimization() {
    local state="$HOME/.config/slabzero/boot-services-disabled" service
    mkdir -p "$(dirname "$state")"
    if [[ -e "$state" ]]; then
        echo "Boot optimization already recorded in $state; restore it first."
        return
    fi
    : > "$state"
    chmod 600 "$state"
    for service in cups.service ModemManager.service; do
        if systemctl is-enabled --quiet "$service" 2>/dev/null; then
            printf '%s\n' "$service" >> "$state"
            sudo -A systemctl disable "$service"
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
            cups.service|ModemManager.service) sudo -A systemctl enable "$service" ;;
            *) echo "Unexpected service in $state: $service" >&2; return 1 ;;
        esac
    done < "$state"
    rm -- "$state"
    echo "Recorded boot services restored."
}

main() {
    local optimize_boot=false restore_boot=false
    case "${1:-}" in
        "") ;;
        --optimize-boot) optimize_boot=true ;;
        --restore-boot-services) restore_boot=true ;;
        *) echo "Usage: $0 [--optimize-boot|--restore-boot-services]" >&2; exit 1 ;;
    esac
    if (($# > 1)); then
        echo "Only one option may be supplied." >&2
        exit 1
    fi
    if [[ "$EUID" -eq 0 ]]; then
        echo "Run install.sh as the intended login user, not as root." >&2
        exit 1
    fi
    if [[ "$(dpkg --print-architecture)" != arm64 ]] ||
       ! grep -q '^ID=debian$' /etc/os-release ||
       ! grep -q '^VERSION_ID="12"$' /etc/os-release; then
        echo "This installer targets Debian 12 arm64; no changes were made." >&2
        exit 1
    fi
    if [[ ! "$USER_NAME" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
        echo "Unsupported login name for the systemd autologin configuration." >&2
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
    status "Installing Debian packages"
    sudo -A apt-get update
    sudo -A apt-get install -y sway xwayland seatd foot git python3 python3-pygame python3-pil python3-av python3-pip python3-flask network-manager bluez \
        openjdk-17-jre zram-tools alsa-utils grim pulseaudio pulseaudio-utils \
        build-essential cmake pkg-config libopus-dev libevdev-dev libudev-dev libasound2-dev \
        libavahi-client-dev uuid-dev libcurl4-openssl-dev libssl-dev libexpat1-dev \
        libsdl2-dev libavcodec-dev libavutil-dev libdrm-dev libpulse-dev
    install_moonlight
    configure_zram
    configure_session
    if [[ "$optimize_boot" == true ]]; then
        configure_boot_optimization
    fi
    status "Setup complete. Reboot to start Sway and the launcher on TTY1."
    echo "TTY1 now logs in as $USER_NAME without a password; protect physical access."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
