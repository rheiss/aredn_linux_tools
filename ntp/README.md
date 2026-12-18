# NTP time server for the mesh

Turns the Debian host into a time server (chrony) for the AREDN mesh. Nodes and
devices on the mesh that have no internet access can then get correct time from it.

- When the Debian host has internet access, it syncs to the Debian NTP pool and
  passes that time on to the mesh.
- When the internet is down, it keeps serving its own clock at stratum 10, so
  everything on the mesh still agrees on the time. Its clock drifts slowly until
  the internet comes back.

## Install (on the Debian host, as root)

```bash
cd ~/aredn_linux_tools/ntp
./setup_chrony.sh
```

The script:
- installs chrony, which replaces `systemd-timesyncd`
- drops [aredn-ntp.conf](aredn-ntp.conf) into `/etc/chrony/conf.d/aredn.conf`
- restarts chrony
- opens UDP port 123 to `10.0.0.0/8` if `ufw` is active
- shows the sync status

Running it again is safe.

Check it on the Debian host:

```bash
chronyc sources -v    # '^*' marks the source it is synced to
chronyc tracking      # stratum, current offset
chronyc clients       # who on the mesh has asked it for time
```

## Give the Debian host a mesh name

So nodes can use a name instead of an IP that might change:

1. On the node the Debian host is plugged into, open the DHCP / LAN settings and
   add a **DHCP reservation** for the Debian host (for example `debian-mini`). Leave
   it set to be advertised on the mesh, not marked as local-only.
2. The host is then reachable mesh-wide as `debian-mini.local.mesh`.
3. Optional: add an **advertised service** for it, such as "NTP time server",
   so other people see it in the mesh services list.

## Point your nodes at it

In each node's setup page, find the time / NTP settings and set the NTP server to
`debian-mini.local.mesh`, or the host's 10.x.x.x address. The exact menu location
varies by firmware version.

## Test from any machine on the mesh

```bash
./ntp_check.py debian-mini.local.mesh
```

It shows the server's stratum, what it's synced to, and how far your own clock
is from it. Stratum 2-4 means it has internet time; stratum 10 means it is running
on its own clock.

## Going further: GPS for off-grid time

For accurate time with no internet at all, add a USB GPS receiver to the Debian
host and configure `gpsd` and chrony to use it. That makes the host a stratum-1
server. A GPS with a PPS output is the most accurate option.
