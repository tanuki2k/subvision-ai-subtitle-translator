"""
SubVision AI — screen or window capture through the desktop sharing portal.

Runs as its own process on the *system* Python, because the GObject and GStreamer
bindings come from the distribution, not from the app's environment. Standard library
and `gi` only.

Output: one JSON status line, then one reply per request line "x y width height"
(width 0 means the whole frame): four unsigned 32-bit integers (box width and height,
frame width and height; frame 0 × 0 before the first image) followed by BGRx pixels.
It exits when stdin closes or sharing ends.
"""

import itertools
import json
import os
import struct
import sys

MONITOR, WINDOW = 1, 2
_NAME = "org.freedesktop.portal.Desktop"
_PATH = "/org/freedesktop/portal/desktop"
_IFACE = "org.freedesktop.portal.ScreenCast"


def crop_rows(read, frame_w, frame_h, box) -> bytes:
    """Cuts a box out of a BGRx frame; `read(offset, size)` gets bytes. Outside is black."""
    x, y, w, h = box
    out = bytearray(w * h * 4)
    x0, x1 = max(x, 0), min(x + w, frame_w)
    if x1 > x0:
        for row in range(max(y, 0), min(y + h, frame_h)):
            start = ((row - y) * w + (x0 - x)) * 4
            out[start : start + (x1 - x0) * 4] = read((row * frame_w + x0) * 4, (x1 - x0) * 4)
    return bytes(out)


def _status(**fields) -> None:
    sys.stdout.buffer.write((json.dumps(fields) + "\n").encode())
    sys.stdout.buffer.flush()


class _Cancelled(Exception):
    pass


def _open_stream(Gio, GLib):
    """Asks the user what to share. Returns (bus, session, node, source_type, fd)."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    counter = itertools.count()
    variant = GLib.Variant

    def call(method, args, reply_type=None):
        return bus.call_sync(_NAME, _PATH, _IFACE, method, args, reply_type, 0, -1, None)

    def request(method, make_args):
        token = f"subvision{os.getpid()}_{next(counter)}"
        loop, answer = GLib.MainLoop(), {}

        def on_response(*args):
            answer["value"] = args[-1].unpack()
            loop.quit()

        subscription = bus.signal_subscribe(
            _NAME, "org.freedesktop.portal.Request", "Response",
            f"{_PATH}/request/{sender}/{token}", None, 0, on_response,
        )
        call(method, make_args(token))
        loop.run()
        bus.signal_unsubscribe(subscription)
        code, result = answer["value"]
        if code == 1:
            raise _Cancelled()
        if code:
            raise RuntimeError(f"{method} was refused by the desktop (code {code}).")
        return result

    offered = bus.call_sync(
        _NAME, _PATH, "org.freedesktop.DBus.Properties", "Get",
        variant("(ss)", (_IFACE, "AvailableSourceTypes")), None, 0, -1, None,
    ).unpack()[0]
    session = request(
        "CreateSession",
        lambda token: variant("(a{sv})", ({
            "handle_token": variant("s", token),
            "session_handle_token": variant("s", f"subvision{os.getpid()}"),
        },)),
    )["session_handle"]
    request("SelectSources", lambda token: variant("(oa{sv})", (session, {
        "handle_token": variant("s", token),
        "types": variant("u", offered & (MONITOR | WINDOW)),
        "multiple": variant("b", False),
    })))
    result = request("Start", lambda token: variant("(osa{sv})", (session, "", {
        "handle_token": variant("s", token),
    })))
    node, properties = result["streams"][0]
    reply, fds = bus.call_with_unix_fd_list_sync(
        _NAME, _PATH, _IFACE, "OpenPipeWireRemote", variant("(oa{sv})", (session, {})),
        GLib.VariantType("(h)"), 0, -1, None, None,
    )
    return bus, session, node, properties.get("source_type", MONITOR), fds.get(reply.unpack()[0])


def main(max_fps: int) -> None:
    import threading

    import gi

    gi.require_version("Gst", "1.0")
    gi.require_version("GstApp", "1.0")
    from gi.repository import Gio, GLib, Gst, GstApp  # noqa: F401 (GstApp adds try_pull_sample)

    Gst.init(None)
    try:
        bus, session, node, source_type, fd = _open_stream(Gio, GLib)
    except _Cancelled:
        _status(event="cancelled")
        return
    _status(event="ready", source_type=source_type)
    # videorate drops surplus frames before the costly conversion.
    pipeline = Gst.parse_launch(
        f"pipewiresrc fd={fd} path={node} always-copy=true "
        f"! videorate drop-only=true max-rate={max_fps} "
        "! videoconvert ! video/x-raw,format=BGRx "
        "! appsink name=sink max-buffers=1 drop=true sync=false"
    )
    sink = pipeline.get_by_name("sink")
    pipeline.set_state(Gst.State.PLAYING)

    # "Stop sharing" in the desktop closes the session; ending the process tells the app.
    bus.signal_subscribe(
        _NAME, "org.freedesktop.portal.Session", "Closed", session, None, 0,
        lambda *_: os._exit(0),
    )
    threading.Thread(target=GLib.MainLoop().run, daemon=True).start()

    latest = None
    errors = pipeline.get_bus()
    for line in sys.stdin.buffer:
        if errors.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS):
            break
        latest = sink.try_pull_sample(0) or latest
        x, y, w, h = map(int, line.split())
        frame_w = frame_h = 0
        if latest is not None:
            caps = latest.get_caps().get_structure(0)
            frame_w, frame_h = caps.get_value("width"), caps.get_value("height")
        if w == 0:
            x, y, w, h = 0, 0, frame_w, frame_h
        pixels = bytes(w * h * 4)
        if latest is not None:
            pixels = crop_rows(latest.get_buffer().extract_dup, frame_w, frame_h, (x, y, w, h))
        sys.stdout.buffer.write(struct.pack("<4I", w, h, frame_w, frame_h) + pixels)
        sys.stdout.buffer.flush()
    pipeline.set_state(Gst.State.NULL)


if __name__ == "__main__":
    try:
        main(int(sys.argv[1]) if len(sys.argv) > 1 else 30)
    except BrokenPipeError:
        pass
    except Exception as exc:  # reported to the app, which shows it to the user
        _status(event="error", message=str(exc))
