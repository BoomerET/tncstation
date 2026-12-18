#!/usr/bin/env python3
"""Minimal AGWPE protocol tester for OpenTNC (or any AGW-speaking TNC).

Usage:
  python3 agw_test.py HOST [PORT] [--mycall N0CALL] [--send "text"] [--listen SECONDS]

It asks the TNC for its version ('R') and port list ('G'), turns on
monitoring ('m'), optionally sends one UNPROTO/UI frame ('M') to CQ,
then prints every frame the TNC sends back until the listen time runs out.
"""
import argparse
import socket
import struct
import time

HDR = struct.Struct("<B3xcxBx10s10sI4x")  # 36-byte AGW header


def frame(kind, port=0, pid=0, call_from="", call_to="", data=b""):
    return HDR.pack(port, kind.encode(), pid,
                    call_from.encode().ljust(10, b"\0"),
                    call_to.encode().ljust(10, b"\0"), len(data)) + data


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("TNC closed the connection")
        buf += chunk
    return buf


def describe(kind, port, call_from, call_to, data):
    if kind == "R" and len(data) >= 8:
        major, minor = struct.unpack("<HxxHxx", data[:8])
        return f"Version: {major}.{minor}"
    if kind == "G":
        return "Ports: " + data.decode(errors="replace").strip("\0")
    if kind == "g" and len(data) >= 12:
        return f"Port {port} capabilities: {data.hex(' ')}"
    text = data.decode(errors="replace").strip("\0\r\n")
    names = {"U": "Monitored UI", "I": "Monitored I", "S": "Monitored S",
             "T": "Own TX", "K": "Raw frame", "X": "Register reply",
             "C": "Connected", "D": "Data", "d": "Disconnected",
             "y": "Outstanding frames"}
    label = names.get(kind, f"Frame '{kind}'")
    return f"{label} port {port} {call_from}>{call_to}: {text}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("port", nargs="?", type=int, default=8000)
    ap.add_argument("--mycall", default="N0CALL")
    ap.add_argument("--send", help="text of one UI frame to send to CQ")
    ap.add_argument("--listen", type=float, default=30)
    args = ap.parse_args()

    sock = socket.create_connection((args.host, args.port), timeout=5)
    print(f"Connected to {args.host}:{args.port}")
    sock.sendall(frame("R"))
    sock.sendall(frame("G"))
    sock.sendall(frame("g"))
    sock.sendall(frame("X", call_from=args.mycall))
    sock.sendall(frame("m"))
    if args.send:
        sock.sendall(frame("M", pid=0xF0, call_from=args.mycall,
                           call_to="CQ", data=args.send.encode()))
        print(f"Sent UI frame {args.mycall}>CQ: {args.send}")

    deadline = time.time() + args.listen
    sock.settimeout(1)
    while time.time() < deadline:
        try:
            hdr = recv_exact(sock, HDR.size)
        except socket.timeout:
            continue
        port, kind, _pid, cf, ct, length = HDR.unpack(hdr)
        data = recv_exact(sock, length) if length else b""
        print(describe(kind.decode(errors="replace"), port,
                       cf.rstrip(b"\0").decode(errors="replace"),
                       ct.rstrip(b"\0").decode(errors="replace"), data))
    sock.close()


if __name__ == "__main__":
    main()

