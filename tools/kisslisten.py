import fcntl, os, struct, sys, termios, time, tty

fd = os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY)
tty.setraw(fd)
try:
    fcntl.ioctl(fd, termios.TIOCMBIS, struct.pack("I", termios.TIOCM_DTR | termios.TIOCM_RTS))
except OSError as e:
    print("could not set DTR/RTS:", e)
print("Listening, Ctrl+C to stop", flush=True)

def call(a):
    ssid = (a[6] >> 1) & 15
    name = "".join(chr(b >> 1) for b in a[:6]).strip()
    return f"{name}-{ssid}" if ssid else name

buf = b""
try:
    while True:
        data = os.read(fd, 1024)
        if not data:
            print("TNC disconnected")
            break
        print(time.strftime("%H:%M:%S"), "raw", data.hex(" "), flush=True)
        buf += data
        *frames, buf = buf.split(b"\xc0")
        for f in frames:
            f = f.replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")
            if len(f) < 17 or f[0] & 15:
                continue
            f, calls = f[1:], []
            while len(f) >= 7:
                a, f = f[:7], f[7:]
                calls.append(call(a))
                if a[6] & 1:
                    break
            if len(calls) > 1:
                path = ",".join([calls[0]] + calls[2:])
                print(f"  PACKET {calls[1]}>{path}: {f[2:].decode('latin-1')}", flush=True)
except KeyboardInterrupt:
    print()

