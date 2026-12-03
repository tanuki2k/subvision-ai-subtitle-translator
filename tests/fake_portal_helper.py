"""Stands in for subvision/portal_capture_helper.py in tests. Standard library only."""

import struct
import sys

mode = sys.argv[1]  # window | monitor | cancel | die | resize
if mode == "cancel":
    print('{"event": "cancelled"}', flush=True)
    sys.exit(0)
source = 1 if mode == "monitor" else 2
print('{"event": "ready", "source_type": %d}' % source, flush=True)

requests = 0
for line in sys.stdin.buffer:
    requests += 1
    if mode == "die" and requests > 1:
        sys.exit(0)
    frame_w, frame_h = (80, 40) if mode == "resize" and requests > 1 else (64, 32)
    x, y, w, h = map(int, line.split())
    if w == 0:
        x, y, w, h = 0, 0, frame_w, frame_h
    # Each pixel records its own position: blue = column, green = row.
    pixels = b"".join(bytes((x + col, y + row, 7, 255)) for row in range(h) for col in range(w))
    sys.stdout.buffer.write(struct.pack("<4I", w, h, frame_w, frame_h) + pixels)
    sys.stdout.buffer.flush()
