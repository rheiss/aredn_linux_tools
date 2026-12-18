#!/usr/bin/env bash
# setup_chrony.sh - make this Debian host an NTP time server for an AREDN mesh.
# Run as root on the Debian host. Safe to run again.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
CONF_SRC="$HERE/aredn-ntp.conf"
CONF_DIR=/etc/chrony/conf.d
CONF_DST="$CONF_DIR/aredn.conf"

if [[ $EUID -ne 0 ]]; then
    echo "Run as root (sudo $0)" >&2
    exit 1
fi

echo "==> Installing chrony (this replaces systemd-timesyncd if present)"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq chrony

echo "==> Installing $CONF_DST"
mkdir -p "$CONF_DIR"
install -m 0644 "$CONF_SRC" "$CONF_DST"
if ! grep -Eq '^\s*confdir\s+/etc/chrony/conf\.d' /etc/chrony/chrony.conf; then
    echo "    adding 'confdir $CONF_DIR' to /etc/chrony/chrony.conf"
    printf '\n# Added by aredn_linux_tools setup_chrony.sh\nconfdir %s\n' "$CONF_DIR" >> /etc/chrony/chrony.conf
fi

echo "==> Restarting chrony"
systemctl enable --now chrony >/dev/null
systemctl restart chrony

if command -v ufw >/dev/null && grep -q "Status: active" <<<"$(ufw status)"; then
    echo "==> ufw is active: allowing NTP (udp/123) from 10.0.0.0/8"
    ufw allow from 10.0.0.0/8 to any port 123 proto udp
fi

echo "==> Waiting a few seconds for chrony to pick up sources"
sleep 8
echo
chronyc -n sources || true
echo
chronyc tracking || true
echo
echo "This host's addresses (give mesh nodes one of the 10.x.x.x ones, or its .local.mesh name):"
ip -4 -o addr show scope global | awk '{print "   " $2 "  " $4}'
cat <<'MSG'

If 'chronyc sources' shows a line starting with '^*', chrony is synced to the internet.
If it shows no sources, this host has no internet: it will still serve its own clock
to the mesh (stratum 10), but that clock will slowly drift.
MSG
