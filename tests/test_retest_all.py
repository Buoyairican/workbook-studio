"""One button retests every block, icon or Book Format that needs it."""
from __future__ import annotations

from workbook_studio import guided_manager
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError
from workbook_studio.starter_blocks import starter_blocks

from test_workbook_webapp import request, running_app


def test_retest_all_blocks_keeps_going_past_a_failure_and_reports_it(tmp_path, monkeypatch):
    def proof(package, **_):
        if package.id == "sound-boxes" and not proof.installing:
            raise StudioError("block_package_overflow", "Sound Boxes does not fit.")
        return {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}

    proof.installing = True
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(proof))
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, _ = request(app, "/api/library/blocks/starter-pack", method="POST",
                            token=token, data={})
        assert status == 200
    # Studio is updated: every block needs a new print test.
    monkeypatch.setattr(guided_manager, "proof_implementation_fingerprint", lambda: "f" * 64)
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, library = request(app, "/api/library", token=token)
        waiting = [item["id"] for item in library["blocks"]
                   if item.get("available_for_formats") is False]
        assert len(waiting) == len(starter_blocks())          # all need a retest

        proof.installing = False
        status, result = request(app, "/api/library/retest-all/blocks", method="POST",
                                 token=token, data={})
        assert status == 200
        assert len(result["passed"]) == len(starter_blocks()) - 1
        assert [item["id"] for item in result["failed"]] == ["sound-boxes"]
        assert "does not fit" in result["failed"][0]["message"]
        assert result["summary"].startswith(f"{len(starter_blocks()) - 1} passed")

        status, library = request(app, "/api/library", token=token)
        assert [item["id"] for item in library["blocks"]
                if item.get("available_for_formats") is False] == ["sound-boxes"]
        status, activity = request(app, "/api/library/activity", token=token)
        task = next(item for item in activity["tasks"] if item["key"] == "retest-all:blocks")
        assert task["state"] == "complete" and "did not" in task["message"]

        status, again = request(app, "/api/library/retest-all/formats", method="POST",
                                token=token, data={})
        assert status == 200 and [item["id"] for item in again["failed"]] == ["sound-boxes"]
        status, error = request(app, "/api/library/retest-all/pictures", method="POST",
                                token=token, data={})
        assert status == 400
