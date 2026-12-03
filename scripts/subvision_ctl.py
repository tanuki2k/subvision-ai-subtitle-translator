#!/usr/bin/env python3
"""
Sends a command to the running SubVision AI, for binding to a desktop keyboard shortcut
on Linux. Standard library only, so it starts at once.

    subvision_ctl.py toggle | select-region | sample
"""

import os
import socket
import sys
import tempfile

COMMANDS = ("toggle", "select-region", "sample")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(f"usage: {os.path.basename(sys.argv[0])} {' | '.join(COMMANDS)}", file=sys.stderr)
        return 2
    # The app's QLocalServer is a Unix socket of this name in the temporary folder.
    name = os.environ.get("SUBVISION_SOCKET_NAME") or f"SubVisionAI_SingleInstance_IPC_v2_{os.getuid()}"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(os.path.join(tempfile.gettempdir(), name))
            client.sendall(sys.argv[1].encode() + b"\n")
    except OSError:
        print("SubVision AI isn't running. Start it first.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
