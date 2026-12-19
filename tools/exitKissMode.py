"""
One-off diagnostic/recovery script: sends the standard KISS exit
sequence directly over the serial port, bypassing kamxl.py's normal
Terminal Mode protocol entirely (which won't get a response at all
if the TNC is actually in KISS mode -- that's the point of this
script).

Per the KAM-XL manual ("Exiting KISS mode", ch. "Interface
Communication modes"): send FEND (0xC0), FF (0xFF), FEND (0xC0). The
TNC should reply with its normal Kantronics sign-on banner and drop
back into TERMINAL interface mode for this session.

The OpenTNC takes the same sequence and answers with its own sign-on
banner, e.g. (firmware 7.2):

    AE6EO OpenTNC 7.2, built from git version 461d426
    Board target rpi_pico/rp2040, clock speed 125000000
    ...

so a reply is recognized by the model name ("OpenTNC", "KAM"), never
by a firmware version, or by a cmd: prompt.

Which mode the TNC is in is decided by a cmd: prompt, never by whether
the exit bytes come back as an echo (OpenTNC 8.4-alpha1 echoed them
while leaving KISS, so an echo proves nothing):

1. A lone CR first. A TNC in KISS ignores it; one at cmd: answers with
   a prompt -- then it's already out of KISS and nothing is sent.
2. Otherwise the KISS exit, then another lone CR. A cmd: prompt in
   either reply means it has left KISS. (The OpenTNC may first reject
   echoed exit bytes: "Unknown command: ..." -- harmless, and the CR
   clears them.)

Nothing else may have the port open while this runs: a running daemon
would read part of the replies (and the script checks for that first).

Note that on the KAM-XL this only fixes the *current* session. INTFACE
is a saved parameter that controls what mode the TNC boots into -- if
it's set to KISS, the unit will go straight back into KISS mode on its
next power-cycle/reset unless INTFACE is explicitly set back to
TERMINAL (see the follow-up instructions this script prints if it
works). The OpenTNC's equivalent is a saved KISS ON, which tncstation
no longer uses (it enters with KISS NOW, which isn't saved).

If opening the port fails with "Inappropriate ioctl for device", an
AX.25 KISS daemon (e.g. kissattach, often run as a systemd service)
is likely already attached to it -- stop that first. See
serial_errors.py for the detail; this script surfaces that guidance
automatically rather than showing a raw traceback.

Usage:
    python3 tools/exitKissMode.py /dev/ttyUSB1
"""

import sys
import time

from typing import Optional, Tuple

import serial

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # the repo root

from serial_errors import describe_serial_open_failure

PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/kamxl"
BAUDRATE = 19200

KISS_EXIT = bytes([0xC0, 0xFF, 0xC0])
PROBE = b"\r"
PROMPT = b"cmd:"

# Collect the reply until the TNC has been quiet this long, or for at
# most REPLY_MAX seconds: a sign-on banner is several lines, and the
# OpenTNC's cmd: prompt can follow it.
REPLY_QUIET = 1.0
REPLY_MAX = 5.0


def recognize(response: bytes) -> Optional[str]:
    """
    Which TNC answered: "OpenTNC", "KAM-XL", "TNC" (a bare cmd: prompt),
    or None (nothing recognizable). The OpenTNC is recognized by name in
    its sign-on banner, or by its "Type 'help' ..." line after rejecting
    a command -- never by a firmware version.
    """
    text = response.lower()
    if b"opentnc" in text or b"type 'help'" in text:
        return "OpenTNC"
    if b"kam" in text:
        return "KAM-XL"
    if b"cmd:" in text:
        return "TNC"
    return None


def assess(before: bytes, response: bytes = b"", probe: bytes = b"") -> Tuple[Optional[str], str]:
    """
    (model, state) from the reply to the first CR (``before``), and, if
    the exit was sent, the replies to it (``response``) and to the CR
    after it (``probe``). state is:

      "already"  at cmd: before anything was sent -- not in KISS
      "left"     a cmd: prompt after the exit -- it left KISS
      "unknown"  no prompt at all: still in KISS, or not answering

    Decided by the cmd: prompt only. Whether the exit bytes were echoed
    doesn't matter (firmware differs).
    """
    model = recognize(before) or recognize(response) or recognize(probe)
    if PROMPT in before.lower():
        return model, "already"
    if PROMPT in response.lower() or PROMPT in probe.lower():
        return model, "left"
    return model, "unknown"


def other_users(port: str) -> list:
    """PIDs and names of other processes that have ``port`` open (Linux;
    only processes this user may look at)."""
    import os
    try:
        target = os.path.realpath(port)
    except OSError:
        return []
    found = []
    me = os.getpid()
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if os.path.realpath(f"/proc/{pid}/fd/{fd}") == target:
                    with open(f"/proc/{pid}/cmdline", "rb") as f:
                        cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
                    found.append((int(pid), cmd))
                    break
        except OSError:
            continue
    return found


def read_reply(ser: "serial.Serial") -> bytes:
    data = bytearray()
    deadline = time.monotonic() + REPLY_MAX
    quiet_since = time.monotonic()

    while time.monotonic() < deadline:
        chunk = ser.read(ser.in_waiting or 1)
        if chunk:
            data.extend(chunk)
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= REPLY_QUIET:
            break

    return bytes(data)


def show(label: str, data: bytes) -> None:
    print(f"\n{label} -- raw bytes received ({len(data)}):")
    print(repr(data))
    print("Decoded (best effort):")
    print(data.decode("ascii", errors="replace"))


def main():
    busy = other_users(PORT)
    if busy:
        print(f"{PORT} is already open in another program:")
        for pid, cmd in busy:
            print(f"    {pid}  {cmd}")
        print("Stop it first (e.g. sudo systemctl stop the tncstation "
              "daemon) -- it would read part of the TNC's replies.")
        sys.exit(1)

    print(f"Opening {PORT} at {BAUDRATE} baud...")

    try:
        ser = serial.Serial(
            port=PORT,
            baudrate=BAUDRATE,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.1,
        )
    except Exception as exc:
        print(f"\nCould not open {PORT}:\n")
        print(describe_serial_open_failure(exc))
        sys.exit(1)

    time.sleep(0.1)
    ser.reset_input_buffer()

    # 1. A lone CR: ignored in KISS, answered with cmd: at command mode.
    print("Sending a carriage return to see whether it's at cmd: already...")
    ser.write(PROBE)
    ser.flush()
    before = read_reply(ser)

    response = probe = b""
    if PROMPT not in before.lower():
        # 2. No prompt, so presumably in KISS: send the exit, then a CR.
        print("No cmd: prompt -- sending KISS exit sequence (FEND, FF, FEND)...")
        ser.write(KISS_EXIT)
        ser.flush()
        response = read_reply(ser)
        print("Sending a carriage return to check for a cmd: prompt...")
        ser.write(PROBE)
        ser.flush()
        probe = read_reply(ser)

    ser.close()

    show("First CR", before)
    if response or probe or PROMPT not in before.lower():
        show("KISS exit", response)
        show("CR after the exit", probe)

    model, state = assess(before, response, probe)
    who = "TNC" if model in (None, "TNC") else model
    name = f"The {who}"

    if state == "already":
        print(
            f"\n{name} is already at its cmd: prompt -- it wasn't in KISS "
            "mode (the daemon takes it out when it stops), so the exit "
            "wasn't sent. Nothing to do."
        )
    elif state == "unknown":
        print(
            "\nNo cmd: prompt, before or after the KISS exit. Either it's "
            "still stuck, or it isn't talking at this baud rate -- unplug "
            "and replug it (an OpenTNC comes up at cmd:), or try a direct "
            "terminal (picocom/screen) session to see raw behavior."
        )
    elif model == "KAM-XL":
        print(
            "\nIt worked -- the KAM-XL left KISS mode and is back at its "
            "cmd: prompt.\n"
            "IMPORTANT: this only fixes the current session. To "
            "stop it from booting back into KISS mode next time, run "
            "learnKam.py or a quick script that does:\n"
            '    kam.send_command("INTFACE TERMINAL")\n'
            '    kam.send_command("RESET")\n'
            "(or power-cycle it once more after setting INTFACE, per "
            "the manual)."
        )
    else:
        print(
            f"\nIt worked -- the {who} left KISS mode and is back at its cmd: prompt.\n"
            "Any \"Unknown command\" above is just echoed exit bytes being "
            "rejected; the command line is clear now.\n"
            "OpenTNC: nothing to undo for tncstation's own KISS entry (KISS "
            "NOW isn't saved). If it ever starts up in KISS by itself, a "
            "saved KISS ON is left over: type KISS at cmd: to check, and "
            "KISS OFF to clear it."
            + ("" if model == "OpenTNC" else
               "\nKAM-XL: if INTFACE is saved as KISS it boots back into "
               "KISS -- set INTFACE TERMINAL and RESET (see learnKam.py).")
        )


if __name__ == "__main__":
    main()
