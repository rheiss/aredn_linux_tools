#!/usr/bin/env python3
"""
aredn_status.py - check the status of AREDN mesh nodes from a Linux host on the mesh.

Polls each node's /cgi-bin/sysinfo.json (no login needed) and prints a status table.
Nodes are found by crawling neighbor links outward from a starting node, and/or
from a list of nodes you expect to be up (so a node that has vanished shows as DOWN).

Standard library only. Python 3.7+.

Exit codes: 0 = all OK, 1 = warnings, 2 = at least one node down/unreachable.
"""

import argparse
import ipaddress
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

QUERY = "/cgi-bin/sysinfo.json?link_info=1&lqm=1"


# ---------------------------------------------------------------- helpers

def clean_name(name):
    """'dtdlink.KD2ETU-hap.local.mesh' -> 'KD2ETU-hap'"""
    name = (name or "").strip()
    name = re.sub(r"\.local\.mesh\.?$", "", name, flags=re.I)
    name = re.sub(r"^(dtdlink|mid\d+|xlink\d+|lan)\.", "", name, flags=re.I)
    return name


def is_ip(s):
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def neighbor_target(n):
    """Address to reach a neighbor from this host. Link-local IPs (169.254.x.x, fe80::)
    only work on that one radio link, so use the node's mesh name instead."""
    try:
        if ipaddress.ip_address(n["ip"]).is_link_local:
            return to_target(n["name"])
    except ValueError:
        pass
    return n["ip"]


def to_target(entry):
    """Turn a node-list entry into something we can connect to."""
    entry = entry.strip()
    host = entry.split(":")[0]
    if not is_ip(host) and "." not in host:
        entry = entry.replace(host, host + ".local.mesh", 1)
    return entry


def categorize(link_type):
    t = (link_type or "").upper()
    if "RF" in t:
        return "RF"
    if any(k in t for k in ("TUN", "WIREGUARD", "VPN", "SUPER")):
        return "TUN"
    return "DTD"  # DtD, XLINK, unknown wired


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def fetch(target, port, timeout):
    """Fetch sysinfo.json. target may be 'host' or 'host:port'. Falls back to :8080."""
    if ":" in target and not is_ip(target):
        urls = ["http://%s%s" % (target, QUERY)]
    else:
        ports = [port] + ([8080] if port != 8080 else [])
        urls = ["http://%s:%d%s" % (target, p, QUERY) for p in ports]
    last_err = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "aredn-status/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            last_err = e
    raise RuntimeError(str(getattr(last_err, "reason", last_err)))


def summarize(target, data):
    """Pull the interesting bits out of sysinfo.json (field locations vary by firmware)."""
    nd = data.get("node_details") or {}
    si = data.get("sysinfo") or {}
    loads = si.get("loads") or []
    counts = {"RF": 0, "DTD": 0, "TUN": 0}
    neighbors = []

    for ip, li in (data.get("link_info") or {}).items():
        cat = categorize(li.get("linkType"))
        counts[cat] += 1
        snr = None
        sig, noise = num(li.get("signal")), num(li.get("noise"))
        if cat == "RF" and sig is not None and noise is not None and sig != 0:
            snr = sig - noise
        neighbors.append({
            "ip": ip,
            "name": clean_name(li.get("hostname")) or ip,
            "type": cat,
            "snr": snr,
            "lq": num(li.get("linkQuality")),
            "nlq": num(li.get("neighborLinkQuality")),
        })

    # Prefer LQM's SNR for RF neighbors when the node reports it.
    trackers = (((data.get("lqm") or {}).get("info") or {}).get("trackers") or {})
    lqm_snr = {}
    for t in trackers.values():
        snr = num(t.get("snr"))
        if (t.get("type") in (None, "RF")) and snr and not t.get("blocked"):
            lqm_snr[clean_name(t.get("hostname")).upper()] = snr
    for n in neighbors:
        if n["type"] == "RF" and n["name"].upper() in lqm_snr:
            n["snr"] = lqm_snr[n["name"].upper()]

    rf_snrs = [n["snr"] for n in neighbors if n["type"] == "RF" and n["snr"] is not None]
    meshrf = data.get("meshrf") or {}
    return {
        "name": data.get("node") or target,
        "target": target,
        "status": "UP",
        "model": nd.get("model") or data.get("model") or "?",
        "firmware": nd.get("firmware_version") or data.get("firmware_version") or "?",
        "uptime": str(si.get("uptime") or "?"),
        "load1": num(loads[0]) if loads else None,
        "rf": "%s ch%s/%sMHz" % (meshrf.get("status", "?"), meshrf.get("channel", "?"),
                                  meshrf.get("chanbw", "?")) if meshrf else "-",
        "links": counts,
        "worst_snr": min(rf_snrs) if rf_snrs else None,
        "neighbors": sorted(neighbors, key=lambda n: (n["type"], n["name"].upper())),
        "warnings": [],
        "error": None,
    }


def down_record(name, target, err):
    return {"name": name, "target": target, "status": "DOWN", "model": "-", "firmware": "-",
            "uptime": "-", "load1": None, "rf": "-", "links": {"RF": 0, "DTD": 0, "TUN": 0},
            "worst_snr": None, "neighbors": [], "warnings": [], "error": err}


# ---------------------------------------------------------------- crawl

def crawl(seeds, args):
    """Breadth-first walk of the mesh, starting from seeds (list of (name, target))."""
    results = {}          # NAME.upper() -> record
    failed = {}           # NAME.upper() -> down record (resolved later)
    tried = set()
    frontier = [(name, tgt, 0) for name, tgt in seeds]

    def work(item):
        name, tgt, hops = item
        try:
            return item, summarize(tgt, fetch(tgt, args.port, args.timeout))
        except Exception as e:
            return item, down_record(name, tgt, str(e))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        while frontier and len(results) < args.max_nodes:
            batch = []
            for item in frontier:
                if item[1] not in tried:
                    tried.add(item[1])
                    batch.append(item)
            frontier = []
            for (name, tgt, hops), rec in pool.map(work, batch):
                key = rec["name"].upper()
                if rec["status"] == "DOWN":
                    failed.setdefault(clean_name(name).upper(), rec)
                    continue
                if key in results:
                    continue  # same node reached via another interface IP
                results[key] = rec
                if args.discover and (args.max_hops is None or hops < args.max_hops):
                    for n in rec["neighbors"]:
                        if n["type"] == "TUN" and not args.follow_tunnels:
                            continue
                        if n["name"].upper() not in results:
                            frontier.append((n["name"], neighbor_target(n), hops + 1))

    # A neighbor that failed on one IP but answered on another is fine.
    for key, rec in failed.items():
        if key not in results:
            results[key] = rec
    return list(results.values())


# ---------------------------------------------------------------- output

def evaluate(records, args):
    worst = 0
    for r in records:
        if r["status"] != "UP":
            worst = 2
            continue
        if r["worst_snr"] is not None and r["worst_snr"] < args.snr_warn:
            r["warnings"].append("low SNR %s dB" % r["worst_snr"])
        if r["load1"] is not None and r["load1"] > args.load_warn:
            r["warnings"].append("high load %.2f" % r["load1"])
        if r["warnings"]:
            r["status"] = "WARN"
            worst = max(worst, 1)
    return worst


def print_table(records, args):
    color = sys.stdout.isatty() and not args.no_color
    paint = {"UP": "\033[32m", "WARN": "\033[33m", "DOWN": "\033[31m"}

    def fmt_snr(v):
        return "-" if v is None else "%d dB" % v

    rows = []
    for r in sorted(records, key=lambda r: ({"DOWN": 0, "WARN": 1, "UP": 2}[r["status"]],
                                            r["name"].upper())):
        l = r["links"]
        rows.append([r["name"], r["status"], r["model"], r["firmware"], r["uptime"],
                     "-" if r["load1"] is None else "%.2f" % r["load1"],
                     "%d/%d/%d" % (l["RF"], l["DTD"], l["TUN"]), fmt_snr(r["worst_snr"]),
                     r["error"] or ", ".join(r["warnings"])])
    head = ["NODE", "STATUS", "MODEL", "FIRMWARE", "UPTIME", "LOAD", "RF/DTD/TUN",
            "WORST SNR", "NOTES"]
    widths = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    widths[2] = min(widths[2], 28)

    def line(cells, status=None):
        out = []
        for i, (c, w) in enumerate(zip(cells, widths)):
            c = str(c)[:w] if i == 2 else str(c)
            cell = c.ljust(w)
            if i == 1 and color and status:
                cell = paint[status] + cell + "\033[0m"
            out.append(cell)
        return "  ".join(out).rstrip()

    print(line(head))
    print(line(["-" * w for w in widths]))
    for row in rows:
        print(line(row, row[1]))
        if args.verbose:
            rec = next(r for r in records if r["name"] == row[0])
            for n in rec["neighbors"]:
                lq = "" if n["lq"] is None else "  LQ %s%%/%s%%" % (n["lq"], n["nlq"])
                print("      -> %-4s %-28s %-15s %s%s" % (
                    n["type"], n["name"], n["ip"], fmt_snr(n["snr"]), lq))

    counts = {s: sum(r["status"] == s for r in records) for s in ("UP", "WARN", "DOWN")}
    print("\n%d nodes: %d up, %d warn, %d down" % (
        len(records), counts["UP"], counts["WARN"], counts["DOWN"]))


def load_node_file(path):
    entries = []
    with open(path) as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if line:
                entries.append(line)
    return entries


def main():
    p = argparse.ArgumentParser(description="Check the status of AREDN mesh nodes.")
    p.add_argument("--start", default="localnode.local.mesh",
                   help="node to start discovery from (name or IP; default %(default)s)")
    p.add_argument("--nodes", metavar="FILE",
                   help="file of nodes that should be up (one name or IP per line)")
    p.add_argument("--no-discover", dest="discover", action="store_false",
                   help="only check --start/--nodes; don't crawl neighbors")
    p.add_argument("--no-start", action="store_true",
                   help="don't use --start as a seed (use with --nodes)")
    p.add_argument("--follow-tunnels", action="store_true",
                   help="also crawl across tunnel links (can reach a LOT of nodes)")
    p.add_argument("--max-hops", type=int, default=None, help="limit crawl depth")
    p.add_argument("--max-nodes", type=int, default=200, help="safety cap (default %(default)s)")
    p.add_argument("--port", type=int, default=80, help="HTTP port (falls back to 8080)")
    p.add_argument("--timeout", type=float, default=5.0, help="per-request seconds")
    p.add_argument("--workers", type=int, default=10, help="parallel requests")
    p.add_argument("--snr-warn", type=float, default=15, help="warn below this RF SNR (dB)")
    p.add_argument("--load-warn", type=float, default=2.0, help="warn above this 1-min load")
    p.add_argument("-v", "--verbose", action="store_true", help="list each node's neighbors")
    p.add_argument("--json", action="store_true", help="print JSON instead of a table")
    p.add_argument("--no-color", action="store_true")
    args = p.parse_args()

    seeds = []
    if not args.no_start:
        seeds.append((clean_name(args.start), to_target(args.start)))
    if args.nodes:
        seeds += [(clean_name(e), to_target(e)) for e in load_node_file(args.nodes)]
    if not seeds:
        p.error("nothing to check: give --start and/or --nodes")

    records = crawl(seeds, args)
    rc = evaluate(records, args)
    if args.json:
        print(json.dumps(records, indent=2))
    else:
        print_table(records, args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
