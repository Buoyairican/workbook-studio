"""Windows-friendly single-click launcher for the private local web app."""
from __future__ import annotations

import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def _already_running(port: int, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/session", timeout=timeout,
        ) as response:
            import json
            return json.load(response).get("app") == "workbook-studio"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def main() -> None:
    import uvicorn
    from .webapp import create_app

    preferred = 8765
    if _already_running(preferred):
        webbrowser.open(f"http://127.0.0.1:{preferred}/")
        return

    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        try:
            listening.bind(("127.0.0.1", preferred))
        except OSError:
            # Studio may be running but busy with a long print test.  Opening
            # that window is always better than a second Studio on another
            # port working on the same library.
            for _ in range(5):
                if _already_running(preferred):
                    webbrowser.open(f"http://127.0.0.1:{preferred}/")
                    return
                time.sleep(1)
            listening.bind(("127.0.0.1", 0))
        listening.listen(128)
        port = listening.getsockname()[1]
        projects = Path(__file__).resolve().parent.parent / "book"
        app = create_app(projects)
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, access_log=False,
            log_level="warning", workers=1, use_colors=False,
        ))
        app.state.stop_server = lambda: setattr(server, "should_exit", True)
        def open_when_ready() -> None:
            for _ in range(100):
                if _already_running(port):
                    webbrowser.open(f"http://127.0.0.1:{port}/")
                    return
                time.sleep(0.1)

        threading.Thread(target=open_when_ready, daemon=True).start()
        server.run(sockets=[listening])
    finally:
        listening.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        from tkinter import Tk, messagebox
        root = Tk()
        root.withdraw()
        messagebox.showerror(
            "Workbook Studio could not start",
            f"{exc}\n\nCheck the installation instructions in README.md.",
        )
        root.destroy()
