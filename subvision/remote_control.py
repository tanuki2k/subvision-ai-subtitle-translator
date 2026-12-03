"""
SubVision AI — commands sent to the running app, for desktop keyboard shortcuts
(see scripts/subvision_ctl.py). They arrive on the single-instance socket.
"""

COMMANDS = {
    b"toggle": "toggle_translation",
    b"select-region": "open_roi_selector",
    b"sample": "run_sample_test",
}


def handle_command(window, message: bytes) -> None:
    """Runs a known command; anything else (a second launch sends SHOW) shows the window."""
    getattr(window, COMMANDS.get(message.strip(), "_restore_from_tray"))()


def serve(server, window) -> None:
    def on_connection() -> None:
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            if connection is None:
                continue
            if not connection.bytesAvailable():
                connection.waitForReadyRead(300)
            message = bytes(connection.readAll())
            connection.close()
            connection.deleteLater()
            handle_command(window, message)

    server.newConnection.connect(on_connection)
