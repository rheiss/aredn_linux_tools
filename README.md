# aredn_linux_tools

Tools that run on a Linux (Debian) host connected to an AREDN mesh node.

## Tools

- [aredn_status.py](#aredn_statuspy-mesh-node-status-checker): mesh node status checker
- [ntp/](ntp/README.md): make the Debian host an NTP time server for the mesh (chrony),
  plus `ntp_check.py` for testing any NTP server

## aredn_status.py: mesh node status checker

Polls each node's `/cgi-bin/sysinfo.json` (no login, nothing installed on the nodes)
and prints a status table: up/down, model, firmware, uptime, load, link counts
(RF / DtD / tunnel) and the worst RF SNR for each node.

Needs Python 3.7+ and the standard library only.

### Usage

```bash
# Crawl outward from the node this box is plugged into (doesn't cross tunnels)
./aredn_status.py

# Start from a specific node, by name or IP, and list each node's neighbors
./aredn_status.py --start KD2ETU-home -v

# Check a fixed list of nodes; a node missing from the mesh shows as DOWN
cp nodes.example.txt nodes.txt   # then edit
./aredn_status.py --nodes nodes.txt

# Machine-readable output
./aredn_status.py --json
```

How nodes are found: starting from `--start` (default `localnode.local.mesh`) and
any entries in `--nodes`, the script follows every node's RF and DtD neighbor links.
It skips tunnel links unless you pass `--follow-tunnels`, because tunnels can reach
hundreds of nodes. Use `--max-hops N` to limit how far it goes.

A node that has gone down completely disappears from its neighbors' link lists,
so the crawl alone can't report it. List your own nodes in `--nodes` to catch that.

### Warnings and exit codes

| Exit | Meaning |
|------|---------|
| 0 | all nodes OK |
| 1 | warning: RF SNR below `--snr-warn` (15 dB) or 1-minute load above `--load-warn` (2.0) |
| 2 | at least one node down or not answering HTTP |

Example cron entry that logs only when something isn't OK:

```cron
*/10 * * * * /opt/aredn_linux_tools/aredn_status.py --nodes /opt/aredn_linux_tools/nodes.txt --no-color > /tmp/aredn_status.txt || cat /tmp/aredn_status.txt | logger -t aredn
```

### Notes

- Uses HTTP on port 80 and falls back to 8080 (older firmware). Override with `--port`.
- If the host can't resolve `*.local.mesh` names, use `--start <node IP>`. The crawl
  uses neighbor IPs where it can. Newer firmware sometimes reports a neighbor by a
  link-local address (169.254.x.x), which only works on that one radio link, so for
  those the script looks up the node's `.local.mesh` name instead. The host's DNS
  should point at its mesh node, which it does by default if it gets its address
  by DHCP from the node.
- Tested on AREDN 4.26.10.0 (MikroTik hAP ac2, GL.iNet GL-AR300M16).
- sysinfo.json fields vary a little between firmware versions; the script reads
  them defensively.
