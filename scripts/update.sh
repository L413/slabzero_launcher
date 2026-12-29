#!/usr/bin/env bash
set -uo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="L413/slabzero_launcher"
BRANCH="main"
AUTO_UPDATE="false"
# Set GITHUB_TOKEN in the environment for private repositories.

ZIP="/tmp/slabzero_update.zip"
BACKUP="/tmp/slabzero_backup"
ZIP_OWNED=false
BACKUP_OWNED=false
KEEP_BACKUP=false
STAGE=""
OLD_SLOT=""
KEEP_OLD=false

log() { printf 'Updater: %s\n' "$*" >&2; }

cleanup() {
    if [[ -n "$OLD_SLOT" && -d "$OLD_SLOT/original" && ! -e "$APP_DIR" && ! -L "$APP_DIR" ]]; then
        if ! mv -T -- "$OLD_SLOT/original" "$APP_DIR"; then
            KEEP_BACKUP=true
            KEEP_OLD=true
            log "Automatic restoration failed. Original: $OLD_SLOT/original; backup: $BACKUP"
        fi
    fi
    if [[ -n "$STAGE" && -d "$STAGE" ]]; then
        rm -rf -- "$STAGE" || log "Could not remove staging directory: $STAGE"
    fi
    if [[ -n "$OLD_SLOT" && -d "$OLD_SLOT" && "$KEEP_OLD" == false ]]; then
        rm -rf -- "$OLD_SLOT" || log "Could not remove old installation: $OLD_SLOT"
    fi
    if [[ "$ZIP_OWNED" == true ]]; then
        rm -f -- "$ZIP" || log "Could not remove $ZIP"
    fi
    if [[ "$BACKUP_OWNED" == true && "$KEEP_BACKUP" == false ]]; then
        rm -rf -- "$BACKUP" || log "Could not remove $BACKUP"
    fi
}

launch() {
    cleanup
    trap - EXIT
    if ! cd -- "$APP_DIR"; then
        if [[ "$KEEP_OLD" == true ]] && cd -- "$OLD_SLOT/original"; then
            log "Launching from the preserved original installation."
            exec ./scripts/start.sh
        elif [[ "$KEEP_BACKUP" == true ]] && cd -- "$BACKUP"; then
            log "Launching from the preserved backup."
            exec ./scripts/start.sh
        fi
        log "Cannot enter $APP_DIR; attempting to launch by absolute path."
        exec "$APP_DIR/scripts/start.sh"
    fi
    exec ./scripts/start.sh
}

trap cleanup EXIT
trap 'log "Update interrupted."; launch' HUP INT TERM

prompt_update() {
    local remote="$1" local_version="$2" result

    # The launcher already uses Pygame; it also gives the prompt native gamepad input.
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$remote" "$local_version" <<'PY'
import os
import sys
import time

try:
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
    import pygame
    pygame.display.init()
    pygame.font.init()
    pygame.joystick.init()
    screen = pygame.display.set_mode((800, 480), pygame.FULLSCREEN)
    pygame.mouse.set_visible(False)
    joysticks = [pygame.joystick.Joystick(i) for i in range(pygame.joystick.get_count())]
    for joystick in joysticks:
        joystick.init()
    font = pygame.font.Font(None, 32)
    small = pygame.font.Font(None, 25)
except Exception as exc:
    print(f"Updater: graphical prompt unavailable: {exc}", file=sys.stderr)
    sys.exit(2)

selected = False
deadline = time.monotonic() + 10
clock = pygame.time.Clock()
message = f"Update available: {sys.argv[2]} → {sys.argv[1]}"
while time.monotonic() < deadline:
    events = pygame.event.get()
    if any(event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED) for event in events):
        joysticks = [pygame.joystick.Joystick(i) for i in range(pygame.joystick.get_count())]
        for joystick in joysticks:
            joystick.init()
    for event in events:
        if event.type == pygame.QUIT:
            sys.exit(1)
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                sys.exit(1)
            if event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN):
                selected = not selected
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                sys.exit(0 if selected else 1)
        elif event.type == pygame.JOYHATMOTION and event.value != (0, 0):
            selected = not selected
        elif event.type == pygame.JOYAXISMOTION and event.axis in (0, 1) and abs(event.value) > 0.6:
            selected = event.value < 0
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 0:
                sys.exit(0 if selected else 1)
            if event.button == 1:
                sys.exit(1)
    screen.fill((8, 15, 25))
    for text, y in ((message, 165), ("Install now?", 205)):
        surface = font.render(text, True, (245, 245, 245))
        screen.blit(surface, surface.get_rect(center=(400, y)))
    for x, label, active in ((310, "Yes", selected), (490, "No", not selected)):
        rect = pygame.Rect(x - 70, 260, 140, 50)
        pygame.draw.rect(screen, (45, 100, 145) if active else (30, 40, 50), rect, border_radius=6)
        surface = font.render(label, True, (255, 255, 255))
        screen.blit(surface, surface.get_rect(center=rect.center))
    hint = small.render("Choose with arrows / D-pad; Enter / A confirms; Esc / B skips", True, (180, 190, 200))
    screen.blit(hint, hint.get_rect(center=(400, 355)))
    pygame.display.flip()
    clock.tick(30)
sys.exit(1)
PY
        result=$?
        if [[ "$result" -eq 0 ]]; then return 0; fi
        if [[ "$result" -eq 1 ]]; then return 1; fi
    fi

    if [[ -t 0 && -t 1 ]] && command -v dialog >/dev/null 2>&1; then
        dialog --clear --timeout 10 --defaultno --yesno \
            "Update available: $local_version -> $remote. Install now?" 8 70
        return $?
    elif [[ -t 0 && -t 1 ]] && command -v whiptail >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
        timeout 10s whiptail --defaultno --yesno \
            "Update available: $local_version -> $remote. Install now?" 8 70
        return $?
    elif [[ -t 0 ]]; then
        printf 'Update available: %s -> %s. Install now? [y/N] ' "$local_version" "$remote" >&2
        local answer=""
        read -r -t 10 answer || return 1
        [[ "$answer" == [yY] || "$answer" == [yY][eE][sS] ]]
        return $?
    fi
    log "No interactive prompt is available; skipping the update."
    return 1
}

extract_update() {
    python3 - "$ZIP" "$STAGE" <<'PY'
import os
import shutil
import stat
import sys
import zipfile

archive, root = sys.argv[1:]
try:
    with zipfile.ZipFile(archive) as source:
        entries = []
        seen = set()
        for info in source.infolist():
            name = info.filename.replace("\\", "/")
            parts = name.rstrip("/").split("/")
            mode = info.external_attr >> 16 if info.create_system == 3 else 0
            kind = stat.S_IFMT(mode)
            if (not name or name.startswith("/") or
                    any(part in ("", ".", "..") for part in parts) or
                    ":" in parts[0] or kind not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ValueError(f"unsafe archive entry: {info.filename!r}")
            path = os.path.join(root, *parts)
            key = "/".join(parts)
            if key in seen:
                raise ValueError(f"duplicate archive entry: {info.filename!r}")
            seen.add(key)
            current = root
            for part in parts:
                current = os.path.join(current, part)
                if os.path.islink(current):
                    raise ValueError(f"archive entry would follow a symbolic link: {info.filename!r}")
            entries.append((info, path, name.endswith("/"), mode))

        for info, path, is_directory, mode in entries:
            if is_directory:
                os.makedirs(path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with source.open(info) as src, open(path, "wb") as dest:
                shutil.copyfileobj(src, dest)
            if mode & 0o111:
                os.chmod(path, os.stat(path).st_mode | (mode & 0o111))
except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
    print(f"Updater: extraction failed: {exc}", file=sys.stderr)
    sys.exit(1)
PY
}

install_update() {
    local version="$1" asset_id="$2" parent

    if ! (umask 077; set -o noclobber; : > "$ZIP") 2>/dev/null; then
        log "$ZIP already exists or cannot be created; leaving it untouched."
        return 1
    fi
    ZIP_OWNED=true
    log "Updating to $version..."
    log "Downloading $version..."
    if ! curl --fail --location --progress-bar --connect-timeout 3 --max-time 300 \
        "${AUTH[@]}" -H "Accept: application/octet-stream" \
        -o "$ZIP" "https://api.github.com/repos/$REPO/releases/assets/$asset_id"; then
        log "Download failed."
        return 1
    fi
    if ! unzip -tq "$ZIP"; then
        log "Downloaded archive failed its integrity check."
        return 1
    fi

    if ! (umask 077; mkdir -- "$BACKUP"); then
        log "$BACKUP already exists or cannot be created; leaving it untouched."
        return 1
    fi
    BACKUP_OWNED=true
    if [[ ! -d "$APP_DIR" || -L "$APP_DIR" ]] || ! cp -a -- "$APP_DIR/." "$BACKUP/"; then
        log "Could not back up the installation."
        return 1
    fi
    parent="${APP_DIR%/*}"
    STAGE=$(mktemp -d "$parent/.slabzero-stage.XXXXXXXX") || {
        log "Could not create staging directory."
        return 1
    }
    if ! cp -a -- "$BACKUP/." "$STAGE/" || ! extract_update; then
        log "Update was not installed; the original installation is unchanged."
        return 1
    fi
    if [[ -L "$STAGE/VERSION" || -d "$STAGE/VERSION" || ! -f "$STAGE/scripts/start.sh" || -L "$STAGE/scripts/start.sh" ]]; then
        log "Update has an unsafe version file or no regular scripts/start.sh."
        return 1
    fi
    if ! printf '%s\n' "$version" > "$STAGE/VERSION" ||
        ! find "$STAGE" -type f -name '*.sh' -exec chmod +x -- {} + ||
        { [[ -f "$STAGE/launcher.py" && ! -L "$STAGE/launcher.py" ]] && ! chmod +x -- "$STAGE/launcher.py"; }; then
        log "Could not finalize the staged update."
        return 1
    fi

    OLD_SLOT=$(mktemp -d "$parent/.slabzero-old.XXXXXXXX") || {
        log "Could not reserve a rollback location."
        return 1
    }
    if ! mv -T -- "$APP_DIR" "$OLD_SLOT/original"; then
        log "Could not move the original installation."
        return 1
    fi
    if ! mv -T -- "$STAGE" "$APP_DIR"; then
        log "Could not install the staged update; restoring the original."
        if ! mv -T -- "$OLD_SLOT/original" "$APP_DIR"; then
            KEEP_BACKUP=true
            KEEP_OLD=true
            log "Automatic restoration failed. Original: $OLD_SLOT/original; backup: $BACKUP"
        fi
        return 1
    fi
    STAGE=""
    log "Installed $version."
    return 0
}

main() {
    local local_version="v0.0.0" release_data remote_version asset_id version_file
    AUTH=()
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        AUTH=(-H "Authorization: Bearer $GITHUB_TOKEN")
    fi
    if ! command -v curl >/dev/null 2>&1 ||
        ! curl -fsSL --connect-timeout 3 --max-time 5 -o /dev/null https://api.github.com; then
        log "Offline; starting the installed launcher."
        launch
    fi
    if ! command -v python3 >/dev/null 2>&1 || ! command -v unzip >/dev/null 2>&1; then
        log "python3 and unzip are required to update; starting the installed launcher."
        launch
    fi
    if [[ "$REPO" == "<USER>/<REPO>" ]]; then
        log "Set REPO in update.sh before checking for updates."
        launch
    fi
    # version.txt is only read for installations made before VERSION existed.
    version_file="$APP_DIR/VERSION"
    [[ -f "$version_file" ]] || version_file="$APP_DIR/version.txt"
    if [[ -f "$version_file" ]]; then
        local_version=$(cat -- "$version_file") || {
            log "Cannot read the local version."
            launch
        }
        local_version="${local_version%$'\r'}"
    fi
    release_data=$(curl -fsSL --connect-timeout 3 --max-time 10 "${AUTH[@]}" \
        "https://api.github.com/repos/$REPO/releases/latest") || {
        log "Could not retrieve the latest release."
        launch
    }
    release_data=$(printf '%s' "$release_data" | python3 -c '
import json, re, sys
try:
    release = json.load(sys.stdin)
    tag = release["tag_name"]
    if not isinstance(tag, str) or not re.fullmatch(r"v?(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", tag):
        raise ValueError("invalid release tag")
    asset = next((a for a in release.get("assets", []) if a.get("name") == f"slabzero-launcher-{tag}.zip"), None)
    print(tag)
    print(asset["id"] if asset else "")
except (ValueError, KeyError, TypeError) as exc:
    print(f"Updater: invalid release metadata: {exc}", file=sys.stderr)
    sys.exit(1)
') || {
        log "Could not parse the latest release."
        launch
    }
    remote_version="${release_data%%$'\n'*}"
    remote_version="${remote_version%$'\r'}"
    asset_id="${release_data#*$'\n'}"
    asset_id="${asset_id%$'\r'}"
    if [[ "$remote_version" == "$local_version" ]]; then
        log "Already up to date ($local_version)."
        launch
    fi
    if [[ ! "$asset_id" =~ ^[0-9]+$ ]]; then
        log "Release $remote_version has no matching ZIP asset."
        launch
    fi
    if [[ "$AUTO_UPDATE" != "true" ]] && ! prompt_update "$remote_version" "$local_version"; then
        log "Update skipped."
        launch
    fi
    if ! install_update "$remote_version" "$asset_id"; then
        log "Update failed; starting the installed launcher."
    fi
    launch
}

main "$@"
