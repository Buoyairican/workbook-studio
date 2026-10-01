"""Forking a book onto a new format version, keeping its pages."""
from __future__ import annotations

import json

import pytest

import fill4_book as book_kit
from test_book_title_pdf import title_pdf
from workbook_studio import StudioError
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.definitions import default_registry
from workbook_studio.starter_blocks import starter_blocks


@pytest.fixture
def book_and_new_version(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, book = book_kit.written_book(root, monkeypatch)
    service.save_title_pdf(book.project_id, title_pdf("6x9"))
    manager = GuidedManager(root, default_registry())
    rhyme = {item["id"]: item for item in starter_blocks()}["rhyme-match"]
    manager.publish_block_package({**rhyme, "label": "Rhyme Match (fixed)",
                                   "version": manager.store.next_version("block", "rhyme-match")})
    manager.publish_format_v2("quality-format", "Quality Format",
                              book_kit.format_spec(manager, theme={"accent_color": "#aa3322"}))
    service.reload_guided_registry()
    versions = sorted(item["version"] for item in service.registry.public_catalog()["categories"]
                      if item["id"] == "quality-format")
    return service, book, versions[-1]


def test_the_preview_compares_both_versions(book_and_new_version):
    service, book, version = book_and_new_version
    preview = service.fork_preview(book.project_id, "quality-format", version)
    assert preview["keep_possible"] is True
    assert [item["label"] for item in preview["updated"]] == ["Rhyme Match (fixed)"]
    assert "Missing Letter" in preview["same"] and not preview["removed"]
    assert "Colours and block style changed" in preview["look"]


def test_keeping_pages_carries_everything_through_the_new_checks(book_and_new_version):
    service, book, version = book_and_new_version
    snapshot, report = service.fork_keeping_pages(book.project_id, "quality-format", version)
    assert report["plan"] and report["intro"] and report["title_pdf"]
    assert report["kept"] == [1, 2, 3] and report["write_again"] == []
    assert snapshot.completed_batches == (1, 2, 3) and snapshot.path != book.path
    plan = json.loads((snapshot.path / "plan.json").read_text("utf-8"))
    refs = {slot["block"]["id"]: slot["block"]["version"]
            for page in plan["pages"] for slot in page["slots"]}
    assert refs["rhyme-match"] == 2
    # The same words, the same answers, now on the new version.
    old = service.open_page_batch(book.project_id, 1)["batch"]["pages"]
    new = service.open_page_batch(snapshot.project_id, 1)["batch"]["pages"]
    def same(content):
        # Code keys and the printed order of choices are Studio's own, seeded per book.
        content = {k: v for k, v in content.items() if k != "key"}
        if isinstance(content.get("choices"), list) and isinstance(content.get("answer"), int):
            content["answer"] = content["choices"][content["answer"]]
            content["choices"] = sorted(content["choices"])
        return content
    words = lambda pages: [[same(slot["content"]) for slot in page["slots"]] for page in pages]
    assert words(old) == words(new)
    service.validate_build(snapshot.project_id)        # ready to make the PDF


def test_a_batch_the_new_version_refuses_is_left_to_write_again(book_and_new_version):
    service, book, version = book_and_new_version
    saved = book.path / "content" / "batch-02.json"
    data = json.loads(saved.read_text("utf-8"))
    slot = next(slot for page in data["pages"] for slot in page["slots"]
                if slot["block"]["id"] == "missing-letter")
    slot["content"]["instruction"] = "Draw the cat."           # written before the checks
    saved.write_text(json.dumps(data), encoding="utf-8")
    snapshot, report = service.fork_keeping_pages(book.project_id, "quality-format", version)
    assert report["kept"] == [1, 3]
    assert report["write_again"][0]["batch"] == 2 and "drawing area" in report["write_again"][0]["reason"]
    assert snapshot.completed_batches == (1, 3)


def test_pages_cannot_be_kept_when_a_used_activity_is_gone(book_and_new_version, tmp_path):
    service, book, _ = book_and_new_version
    manager = GuidedManager(book.path.parent, default_registry())
    spec = book_kit.format_spec(manager)
    spec["blocks"] = [item for item in spec["blocks"] if item["ref"]["id"] != "word-sort"]
    spec["progression"]["phases"][0]["block_ids"] = [
        block for block in spec["progression"]["phases"][0]["block_ids"] if block != "word-sort"]
    manager.publish_format_v2("quality-format", "Quality Format", spec)
    service.reload_guided_registry()
    newest = max(item["version"] for item in service.registry.public_catalog()["categories"]
                 if item["id"] == "quality-format")
    preview = service.fork_preview(book.project_id, "quality-format", newest)
    assert preview["keep_possible"] is False and "Word Sort" in preview["reason"]
    with pytest.raises(StudioError):
        service.fork_keeping_pages(book.project_id, "quality-format", newest)


def test_the_fork_box_offers_both_choices_and_keeps_pages(book_and_new_version):
    from playwright.sync_api import sync_playwright
    from test_workbook_webapp import running_app

    service, book, version = book_and_new_version
    with running_app(book.path.parent) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 1000})
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#fork-book").click()
            page.locator(".fork-compare-card").wait_for()
            assert page.locator("#fork-category").input_value() == f"quality-format@{version}"
            card = page.locator(".fork-compare-card").inner_text()
            assert "Rhyme Match (fixed) (v1 → v2)" in card and "can be kept" in card
            assert page.locator('input[name="fork_mode"][value="keep"]').is_checked()
            page.locator("#fork-dialog").screenshot(path="/tmp/claude-0/-home-user-workbook-studio/a662296b-33e4-5bf1-b780-a2c276c77455/scratchpad/fork-dialog.png")
            page.locator('#fork-form button[type="submit"]').click()
            page.locator("#fork-dialog:not([open])").wait_for(state="attached")
            page.wait_for_function("document.querySelector('h1').textContent.includes('— V2')")
        finally:
            browser.close()
    forked = [item for item in service.list_projects() if item.title.endswith("— V2")]
    assert forked and forked[0].completed_batches == (1, 2, 3)
