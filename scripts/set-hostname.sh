#!/bin/bash
# Installed root-owned as /usr/local/libexec/slabzero-set-hostname. The launcher
# user may run it through sudo, so it accepts only one valid mDNS host label.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin

# Keeps the new name resolvable locally; without this sudo warns on every call.
update_hosts() {
    local file="$1" old="$2" new="$3" updated
    updated="$(awk -v old="$old" -v new="$new" '
        $1 == "127.0.1.1" {
            line = $1 "\t" new
            for (i = 2; i <= NF; i++) if ($i != old && $i != new) line = line " " $i
            print line
            found = 1
            next
        }
        { print }
        END { if (!found) print "127.0.1.1\t" new }
    ' "$file")"
    printf '%s\n' "$updated" > "$file"
}

main() {
    if (($# != 1)) || [[ ! "$1" =~ ^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$ ]]; then
        echo "Usage: $0 <hostname: a-z, 0-9 and inner hyphens, max 32>" >&2
        exit 2
    fi
    local old
    old="$(hostname)"
    hostnamectl set-hostname "$1"
    update_hosts /etc/hosts "$old" "$1"
    # Avahi reads the host name only when it starts.
    systemctl try-restart avahi-daemon.service ||
        echo "The .local name will update after reboot." >&2
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
