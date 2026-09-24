"""Studio stays fast and safe when the library is large or the window closes.

- The Library reads every file once per change, not once per item.
- Leftover temporary files from an interrupted save never break the Library.
- Long Library work (print tests) keeps going, and is reported, after the
  window that started it is closed, and cannot be started twice at once.
"""
from __future__ import annotations

import threading
import time
import urllib.request

import pytest

from test_workbook_webapp import request, running_app
from workbook_studio.format_v2_store import FormatV2Store
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.guided_store import GuidedStore
from workbook_studio.service import WorkbookService


def _icon_spec(icon_id: str) -> dict:
    return {"id": icon_id, "label": icon_id.title(), "keywords": [], "license": "CC0-1.0",
            "attribution": "", "source": "",
            "svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
                   '<circle cx="12" cy="12" r="9"/></svg>'}


def test_store_sees_every_change_on_disk_despite_its_cache(tmp_path):
    store = GuidedStore(tmp_path / "library")
    first = store.publish("icon", "sun", "Sun", _icon_spec("sun"))
    assert [item["label"] for item in store.list("icon")] == ["Sun"]
    # Another process (or a second Studio) changes the library on disk.
    other = GuidedStore(tmp_path / "library")
    other.publish("icon", "moon", "Moon", _icon_spec("moon"))
    other.set_enabled("icon", "sun", first["version"], False)
    listed = {item["id"]: item for item in store.list("icon")}
    assert set(listed) == {"sun", "moon"} and listed["sun"]["enabled"] is False
    # A damaged file is still reported, never served from the cache.
    path = tmp_path / "library" / "definitions" / "icon" / "moon" / "v00000001.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception, match="damaged"):
        store.list("icon")


def test_leftover_temporary_files_do_not_break_the_library(tmp_path):
    store = GuidedStore(tmp_path / "library")
    store.publish("icon", "sun", "Sun", _icon_spec("sun"))
    folder = tmp_path / "library" / "definitions" / "icon" / "sun"
    (folder / ".v00000002.json.k2j4h1zq.tmp").write_text("{", encoding="utf-8")
    assert [item["id"] for item in store.list("icon")] == ["sun"]
    assert store.next_version("icon", "sun") == 2
    formats = FormatV2Store(tmp_path / "v2")
    (tmp_path / "v2" / "definitions" / "asset" / "cat").mkdir(parents=True)
    (tmp_path / "v2" / "definitions" / "asset" / "cat" / ".v00000001.json.x1y2.tmp").write_text("")
    assert formats.list("asset") == []


def test_opening_the_library_does_not_rescan_per_picture(tmp_path, monkeypatch):
    from test_picture_assets import _png

    service = WorkbookService(tmp_path / "books")
    manager = service.guided_manager
    raw = _png((400, 300))
    for number in range(12):
        manager.format_store.import_picture(
            f"pic-{number}", f"Picture {number}", raw,
            license="LicenseRef-UserOwned", attribution="", source="")
    scans = []
    original = FormatV2Store._checked_definitions_uncached
    monkeypatch.setattr(FormatV2Store, "_checked_definitions_uncached",
                        lambda self, kind=None: scans.append(kind) or original(self, kind))
    first = manager.catalog()
    assert len(first["pictures"]) == 12 and all(item["enabled"] for item in first["pictures"])
    cold = len(scans)
    assert cold <= 4, scans                 # one scan per kind, not one per picture
    manager.catalog()
    assert len(scans) == cold               # nothing changed on disk: no rescan
    manager.format_store.set_picture_enabled("pic-3", 1, False)
    after = {item["id"]: item["enabled"] for item in manager.catalog()["pictures"]}
    assert after["pic-3"] is False and after["pic-4"] is True


def test_library_work_finishes_and_is_reported_after_the_window_closes(tmp_path, monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def slow_install(self):
        started.set()
        assert release.wait(20)
        return {"installed": ["x"], "skipped": []}

    reloads = []
    original_reload = WorkbookService.reload_guided_registry
    monkeypatch.setattr(GuidedManager, "install_starter_blocks", slow_install)
    monkeypatch.setattr(WorkbookService, "reload_guided_registry",
                        lambda self: reloads.append(1) or original_reload(self))
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        # The window sends the request, then closes before the answer arrives.
        outgoing = urllib.request.Request(
            app + "/api/library/blocks/starter-pack", data=b"{}", method="POST",
            headers={"X-Studio-Token": token, "Content-Type": "application/json"})
        with pytest.raises(OSError):
            urllib.request.urlopen(outgoing, timeout=0.5)
        assert started.wait(5)
        status, activity = request(app, "/api/library/activity")
        assert status == 200
        assert [(item["key"], item["state"]) for item in activity["tasks"]] == [
            ("starter-pack", "running")]
        # A reopened window cannot start the same work a second time.
        status, result = request(app, "/api/library/blocks/starter-pack", method="POST",
                                 token=token, data={})
        assert status == 409 and result["error"]["code"] == "library_task_running"
        reloads.clear()
        release.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            tasks = request(app, "/api/library/activity")[1]["tasks"]
            if tasks[0]["state"] != "running":
                break
            time.sleep(0.05)
        assert tasks[0]["state"] == "complete"
        assert "starter blocks" in tasks[0]["message"]
        assert reloads, "the finished work must also refresh what new books can use"
        status, _ = request(app, "/api/library/blocks/starter-pack", method="POST",
                            token=token, data={})
        assert status == 200


def test_failed_library_work_is_reported_with_its_reason(tmp_path, monkeypatch):
    from workbook_studio.models import StudioError

    def failing_retest(self, definition_id, version):
        raise StudioError("block_package_quality", "The block does not print well.",
                          details=("Ages 4-6 on 6x9: too empty.",))

    monkeypatch.setattr(GuidedManager, "retest_block_package", failing_retest)
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, _ = request(app, "/api/library/blocks/demo/1/retest", method="POST",
                            token=token, data={})
        assert status == 400
        tasks = request(app, "/api/library/activity")[1]["tasks"]
        assert tasks[0]["state"] == "error" and "too empty" in tasks[0]["message"]


def test_launcher_waits_for_a_busy_studio_instead_of_starting_another(monkeypatch):
    import socket

    from workbook_studio import launch

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        blocker.bind(("127.0.0.1", 8765))
    except OSError:
        pytest.skip("port 8765 is in use on this machine")
    blocker.listen(1)
    answers = iter([False, False, True])
    opened = []
    monkeypatch.setattr(launch, "_already_running", lambda port: next(answers))
    monkeypatch.setattr(launch.webbrowser, "open", opened.append)
    monkeypatch.setattr(launch.time, "sleep", lambda seconds: None)
    try:
        launch.main()
    finally:
        blocker.close()
    assert opened == ["http://127.0.0.1:8765/"]
