#!/bin/sh
# Optional Site Manager workaround for bridge networking, tested against the
# report layout in 6.0.24. Keep the original service and bundle intact.
set -eu
app=/usr/share/unifi-core/app
unit=/usr/lib/systemd/system/unifi-core.service
self=/usr/local/sbin/uos-lan-report
dropin=/run/systemd/system/unifi-core.service.d
run=/run/uos-lan-report
stock=$app/service.js
patched=$app/uos-lan-report.generated.js

configure() {
    [ -r "$unit" ] && [ -r "$stock" ] && [ -x /usr/bin/node24 ] || return 1
    grep -qx 'Type=notify' "$unit" || return 1
    # Do not replace a custom launch command.
    for f in /etc/systemd/system/unifi-core.service /run/systemd/system/unifi-core.service \
        /etc/systemd/system/unifi-core.service.d/*.conf \
        /usr/lib/systemd/system/unifi-core.service.d/*.conf "$dropin"/*.conf; do
        if [ -f "$f" ] && grep -Eq '^[[:space:]]*(Type|ExecStart)[[:space:]]*=' "$f"; then
            return 1
        fi
    done
    line=$(grep '^ExecStart=' "$unit")
    [ "$(printf '%s\n' "$line" | wc -l)" -eq 1 ] || return 1
    case "$line" in
        "ExecStart=/usr/bin/node24 "*' '"$stock") ;;
        *) return 1 ;;
    esac
    # Keep systemd's argument expansion (including $UNIFI_CORE_HEAP_OPTS).
    args=${line#ExecStart=}
    args=${args%" $stock"}
    mkdir -p "$dropin"
    printf '[Service]\nPassEnvironment=UOS_MANAGEMENT_IP UOS_MANAGEMENT_PORT\nExecStart=\nExecStart=/bin/sh %s --launch %s\nExecStartPost=-/bin/rm -f %s/pending\n' \
        "$self" "$args" "$run" > "$dropin/.uos-report-tmp"
    mv -f "$dropin/.uos-report-tmp" "$dropin/99-uos-lan-report.conf"
}

prepare() {
    /usr/bin/node24 - "$stock" "$1" <<'JS' || return 1
const fs = require('node:fs');
const ip = process.env.UOS_MANAGEMENT_IP;
const port = process.env.UOS_MANAGEMENT_PORT ?? '11443';
const first = Number(ip?.split('.')[0]);
if (!require('node:net').isIPv4(ip) || first === 0 || first === 127 || first >= 224 ||
    !/^[1-9][0-9]{0,4}$/.test(port) || Number(port) > 65535)
    throw Error('Invalid UOS_MANAGEMENT_IP or UOS_MANAGEMENT_PORT');

const src = fs.readFileSync(process.argv[2], 'utf8');
// Require one known report shape. Preserve ipAddrs, identity and other fields.
const pattern = /(hostname:[\w$]+\(\),ip:)[\w$]+,mgmt_port:[\w$]+\.ports\.https(,ipAddrs:[\w$]+,mac:[\w$]+\.mac,hardware:[\w$]+,host_type:[\w$]+\.sysid,login_token:)/g;
if ((src.match(pattern) || []).length !== 1)
    throw Error('Unknown or ambiguous Core report format');
const out = src.replace(pattern, (_, left, right) =>
    left + JSON.stringify(ip) + ',mgmt_port:' + Number(port) + right);
fs.writeFileSync(process.argv[3], out, {flag: 'wx', mode: 0o644});
JS
    /usr/bin/node24 --check "$1" >/dev/null 2>&1
}

case "${1:-}" in
    --configure) configure ;;
    --launch)
        shift
        # Type=notify runs ExecStartPost only after READY. If the copy fails
        # before then, the next start uses stock Core for the rest of this boot.
        if mkdir -p "$run" && [ ! -e "$run/pending" ] && [ ! -e "$run/stock" ] &&
           [ -w "$app" ] && [ ! -L "$patched" ]; then
            tmp=$(mktemp -d "$app/.uos-report.XXXXXXXX") || tmp=
            if [ -n "$tmp" ] && prepare "$tmp/report.js" &&
               mv -f "$tmp/report.js" "$patched" && touch "$run/pending"; then
                rmdir "$tmp" || :
                echo 'Using LAN endpoint for Site Manager reporting' >&2
                exec "$@" "$patched"
            fi
            if [ -n "$tmp" ]; then rm -rf "$tmp" || :; fi
        fi
        echo 'Using original UniFi Core without LAN report override' >&2
        touch "$run/stock" 2>/dev/null || :
        exec "$@" "$stock"
        ;;
    *) exit 1 ;;
esac
