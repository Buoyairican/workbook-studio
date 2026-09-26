"""Stage 4: print-quality proof and the approve-before-save Block Lab preview."""
from __future__ import annotations

import base64

import pytest

from kidsbook.fit import browser
from test_workbook_webapp import request, running_app
from workbook_studio.block_packages import validate_block_package
from workbook_studio.block_quality import MEASURE_JS, MIN_FILL, assess
from workbook_studio.format_v2_design import AGE_BANDS
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError
from workbook_studio.starter_blocks import starter_blocks



def measured(**changes) -> dict:
    value = {"clientWidth": 400, "clientHeight": 200, "scrollWidth": 400, "scrollHeight": 200,
             "fill": 0.8, "smallest_pt": 13.0, "overlaps": [], "squeezed": [], "uneven": False}
    value.update(changes)
    return value


def test_assess_names_every_kind_of_print_problem():
    assert assess(measured(), measured(), caption_pt=9).ok
    cases = {
        "does not fit": dict(maximum=measured(scrollHeight=260)),
        "fills only": dict(normal=measured(fill=MIN_FILL - 0.05)),
        "below 9pt": dict(normal=measured(smallest_pt=7.5)),
        "overlaps": dict(maximum=measured(overlaps=['text "a" and text "b"'])),
        "squeezes a picture": dict(normal=measured(squeezed=[30])),
        "different sizes": dict(normal=measured(uneven=True)),
        "second line": dict(normal=measured(wrapped=["A cat cat map cat"])),
    }
    for phrase, change in cases.items():
        verdict = assess(change.get("maximum", measured()), change.get("normal", measured()),
                         caption_pt=9)
        assert not verdict.ok and phrase in " ".join(verdict.failures), phrase


def test_measurement_finds_overlaps_uneven_cells_squeezed_icons_and_blank_space():
    document = """<!doctype html><html><head><style>
      body { margin:0; --fv2-icon-md:42pt; } #slot { position:relative; width:300px; height:300px; }
      #slot > * { position:absolute; }
      .wbp-letter-box { width:30px; height:30px; border:1px solid; }
      .wbp-icon { width:10px; height:10px; }
    </style></head><body><div id="slot"><div class="wbp-slot-body" style="inset:0">
      <p class="t" style="position:absolute;top:0;left:0;margin:0;font-size:16px">Hello there</p>
      <p style="position:absolute;top:4px;left:10px;margin:0;font-size:16px">Overlap</p>
      <span class="wbp-letter-box" style="position:absolute;top:60px;left:0"></span>
      <span class="wbp-letter-box" style="position:absolute;top:60px;left:50px;width:40px"></span>
      <div class="wbp-icon wbp-icon-size-md" style="position:absolute;top:100px;left:0"></div>
    </div></div></body></html>"""
    with browser() as page:
        page.set_content(document)
        result = page.evaluate(MEASURE_JS, "#slot")
    assert result["overlaps"] and "Hello there" in result["overlaps"][0]
    assert result["uneven"] is True
    assert result["squeezed"] == [8]              # a 42pt icon printed at 8pt
    assert result["fill"] < 0.5                    # marks stop at 110px of 300px


def starter(identifier: str) -> dict:
    return next(item for item in starter_blocks() if item["id"] == identifier)


def test_real_proof_refuses_a_block_that_leaves_its_box_empty():
    payload = starter("word-and-line")
    payload["size"] = "full"          # one word and one row on a whole page
    with pytest.raises(StudioError) as error:
        GuidedManager._proof_block_package(validate_block_package(payload))
    assert error.value.code == "block_package_quality"
    assert any("fills only" in detail for detail in error.value.details)


def test_real_proof_reports_quality_for_every_age_and_trim():
    report = GuidedManager._proof_block_package(
        validate_block_package(starter("rhyme-match")), previews=True)
    assert report["age_bands"] == list(AGE_BANDS)
    assert set(report["quality"]) == set(AGE_BANDS)
    assert all(report["quality"][band][trim]["fill"] >= MIN_FILL
               for band in AGE_BANDS for trim in ("6x9", "8.5x11"))
    assert len(report["previews"]) == 8
    assert base64.b64decode(report["previews"][0]["png"]).startswith(b"\x89PNG")


def test_preview_shows_problems_without_saving_and_save_requires_the_approved_package(tmp_path):
    good, empty = starter("rhyme-match"), starter("word-and-line")
    empty["size"] = "full"
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        import json

        status, preview = request(app, "/api/library/blocks/preview", method="POST",
                                  token=token, data={"package": json.dumps(empty)})
        assert status == 200 and preview["can_save"] is False and preview["age_bands"] == []
        assert len(preview["previews"]) == 8
        status, library = request(app, "/api/library", token=token)
        assert not [item for item in library["blocks"] if item["id"] == "word-and-line"]

        status, preview = request(app, "/api/library/blocks/preview", method="POST",
                                  token=token, data={"package": json.dumps(good)})
        assert status == 200 and preview["can_save"] is True
        changed = dict(good, label="Rhyme Match Changed")
        status, error = request(app, "/api/library/blocks/import-package", method="POST",
                                token=token, data={"package": json.dumps(changed),
                                                   "approved_fingerprint": preview["fingerprint"]})
        assert status == 400 and "changed after its preview" in json.dumps(error)
        status, record = request(app, "/api/library/blocks/import-package", method="POST",
                                 token=token, data={"package": json.dumps(good),
                                                    "approved_fingerprint": preview["fingerprint"]})
        assert status == 200 and record["package"]["proof"]["age_bands"] == list(AGE_BANDS)


def test_every_starter_block_passes_the_quality_proof_for_its_intended_ages():
    intended_young = {"word-and-line", "sound-boxes", "trace-and-write", "letter-trace",
                      "missing-letter", "rhyme-match", "count-and-write", "draw-and-write"}
    # Starter blocks are added as new blocks, so they face the new-block checks.
    for payload in starter_blocks():
        bands = GuidedManager._proof_block_package(
            validate_block_package(payload), new_block=True)["age_bands"]
        assert bands, payload["id"]
        if payload["id"] in intended_young:
            assert "4-6" in bands, payload["id"]
        elif payload["id"] == "long-reading-passage":
            assert bands == ["10-11", "12-14"]
        else:
            assert "7-9" in bands or "10-11" in bands, payload["id"]


def test_font_check_names_characters_the_book_font_cannot_print():
    font = {ord(character) for character in "abc ABC"}
    verdict = assess(measured(characters="abc \u2192"), measured(characters="A\u2b50"),
                     caption_pt=9, font_characters=font)
    failure = [item for item in verdict.failures if "book font" in item]
    assert len(failure) == 1 and "\u2192" in failure[0]
    # A retest of a block already in use skips the row and font checks.
    lenient = assess(measured(characters="\u2192", wrapped=["x"]), measured(), caption_pt=9,
                     check_rows=False)
    assert lenient.ok


def test_measurement_finds_rows_that_break_onto_a_second_line():
    document = """<!doctype html><html><body style="margin:0"><div id="slot" style="width:200px">
      <div class="wbp-slot-body">
        <div class="wbp-row" style="display:flex;flex-wrap:wrap;width:200px">
          <span style="width:120px;height:20px">A</span><span style="width:120px;height:20px">B</span>
        </div>
        <div class="wbp-row" style="display:flex;flex-wrap:wrap;width:200px">
          <span style="width:60px;height:20px">C</span><span style="width:60px;height:30px">D</span>
        </div>
      </div></div></body></html>"""
    with browser() as page:
        page.set_content(document)
        result = page.evaluate(MEASURE_JS, "#slot")
    assert result["wrapped"] == ["A B"] or result["wrapped"] == ["AB"]
    assert "C" in result["characters"]


def test_new_blocks_are_refused_for_unprintable_characters_but_retests_are_not():
    payload = starter("sound-boxes")
    payload["fixtures"]["normal"]["word"] = "c\u2192t"
    package = validate_block_package(payload)
    with pytest.raises(StudioError) as error:
        GuidedManager._proof_block_package(package, new_block=True)
    assert any("book font cannot print: \u2192" in detail for detail in error.value.details)
    assert GuidedManager._proof_block_package(package)["age_bands"]
