#!/usr/bin/env python3
"""
ntp_check.py - ask one or more NTP servers for the time and show how far off this
machine's clock is. Works from any host on the mesh (Linux, Mac), stdlib only.

    ./ntp_check.py debian-mini.local.mesh
    ./ntp_check.py 10.1.2.3 KD2ETU-Node1 --timeout 3

Exit code 0 if every server answered, 1 otherwise.
"""
import argparse
import socket
import struct
import sys
import time

NTP_EPOCH_OFFSET = 2208988800  # seconds from 1900-01-01 to 1970-01-01


def ntp_to_unix(sec, frac):
    return sec - NTP_EPOCH_OFFSET + frac / 2**32


def query(host, timeout):
    if "." not in host and ":" not in host:
        host += ".local.mesh"
    addr = socket.getaddrinfo(host, 123, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t1 = time.time()
        s.sendto(b"\x23" + 47 * b"\0", addr)  # LI=0, version 4, mode 3 (client)
        data, _ = s.recvfrom(512)
        t4 = time.time()
    if len(data) < 48:
        raise RuntimeError("short reply")
    stratum = data[1]
    refid = data[12:16]
    t2 = ntp_to_unix(*struct.unpack("!II", data[32:40]))
    t3 = ntp_to_unix(*struct.unpack("!II", data[40:48]))
    if stratum == 0:
        raise RuntimeError("server sent kiss-o'-death (%s)" % refid.decode("ascii", "replace"))
    ref = (refid.decode("ascii", "replace").strip("\0") if stratum == 1
           else socket.inet_ntoa(refid))
    offset = ((t2 - t1) + (t3 - t4)) / 2
    delay = (t4 - t1) - (t3 - t2)
    return addr[0], stratum, ref, offset, delay


def main():
    p = argparse.ArgumentParser(description="Query NTP servers.")
    p.add_argument("servers", nargs="+", help="hostname or IP (bare names get .local.mesh)")
    p.add_argument("--timeout", type=float, default=3.0)
    args = p.parse_args()

    ok = True
    print("%-28s %-15s %7s  %-15s %12s %10s" % ("SERVER", "IP", "STRATUM", "REFERENCE",
                                                  "OFFSET", "DELAY"))
    for host in args.servers:
        try:
            ip, stratum, ref, offset, delay = query(host, args.timeout)
            print("%-28s %-15s %7d  %-15s %+10.3f s %8.1f ms" % (
                host, ip, stratum, ref, offset, delay * 1000))
        except Exception as e:
            ok = False
            print("%-28s %s" % (host, "NO ANSWER: %s" % e))
    print("\nOFFSET = how far THIS machine's clock is from the server (+ means we're behind).")
    print("Stratum 2-4 = synced to the internet; stratum 10 = server running on its own clock.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
