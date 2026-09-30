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


def _session(port: int, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/session", timeout=timeout,
        ) as response:
            import json
            data = json.load(response)
            return data if data.get("app") == "workbook-studio" else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _stop_old(port: int, session: dict, wait: float = 20.0) -> bool:
    """Ask a running Studio to quit; True once its port answers no more."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST",
        headers={"X-Studio-Token": str(session.get("token", "")),
                 "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=5).close()
    except (OSError, urllib.error.URLError):
        pass
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if _session(port, timeout=1.0) is None:
            time.sleep(0.5)          # let the old server release its port
            return True
        time.sleep(0.5)
    return False


def main(argv: list[str] | None = None) -> None:
    import sys

    import uvicorn
    from .code_version import code_version
    from .webapp import create_app

    args = sys.argv[1:] if argv is None else argv
    replace, no_browser = "--replace" in args, "--no-browser" in args
    preferred = 8765
    if _already_running(preferred):
        # A Studio left running in the background may be an older program than
        # the files on disk (after an update): replace it instead of reopening it.
        running = _session(preferred)
        if running is None or not (replace or running.get("version") != code_version()):
            webbrowser.open(f"http://127.0.0.1:{preferred}/")
            return
        if not _stop_old(preferred, running):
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
            if no_browser and port == preferred:
                return               # the page that asked for the restart reloads itself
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
