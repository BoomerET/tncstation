#!/usr/bin/env python3
import sys, serial
s = serial.Serial(sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyACM0", 115200)

def call(a):
    c = bytes(x >> 1 for x in a[:6]).decode(errors="replace").strip()
    ssid = (a[6] >> 1) & 0x0F
    return f"{c}-{ssid}" if ssid else c

def decode(f):
    if not f or f[0] & 0x0F: return          # data frames only
    f, addrs, i = f[1:], [], 0
    while i + 7 <= len(f):
        a = f[i:i+7]
        addrs.append(call(a) + ("*" if i >= 14 and a[6] & 0x80 else ""))
        i += 7
        if a[6] & 1: break
    if len(addrs) < 2: return
    path = "".join("," + a for a in addrs[2:])
    print(f"{addrs[1]}>{addrs[0]}{path}: {f[i+2:].decode(errors='replace')}", flush=True)

buf, esc = bytearray(), False
while True:
    b = s.read(1)[0]
    if b == 0xC0:
        if buf: decode(bytes(buf)); buf.clear()
    elif esc: buf.append({0xDC: 0xC0, 0xDD: 0xDB}.get(b, b)); esc = False
    elif b == 0xDB: esc = True
    else: buf.append(b)

