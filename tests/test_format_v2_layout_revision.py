"""Book Format layout revision 2: printed titles, real front matter, filled slots.

Revision 1 output is frozen for formats published before revisions existed;
revision 2 is what the Book Format builder writes for every new version.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from kidsbook.copytext import copyright_paragraphs
from kidsbook.fit import browser
from workbook_studio import format_v2_layout as layout
from workbook_studio.block_packages import package_css, validate_block_package
from workbook_studio.format_v2_runtime import FormatV2Book
from workbook_studio.format_v2_schema import FormatV2ValidationError
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import Stage, StudioError

import test_format_v2_runtime as base


def revision_2_payload(trims=("6x9", "8.5x11")) -> dict:
    payload = base.format_payload()
    payload["supported_trims"] = list(trims)
    payload["page_model"]["layout_revision"] = 2
    return payload


def revision_2_runtime(payload: dict | None = None, package_map=None):
    return base.runtime(payload or revision_2_payload(), package_map)


def titled_plan(page_count: int = 18, titles=None) -> dict:
    plan = base.complete_plan(page_count)
    titles = titles or ["Short A Words", "Short A Words", "Short E Words",
                        "Short I Words", "Short O Words", "Short U Words"]
    for index, entry in enumerate(plan["pages"]):
        entry["title"] = titles[(index // 3) % len(titles)]
    return plan


INTRO = {"heading": "Hello, reader!", "paragraphs": ["Say each word out loud, then write it."]}


# --- schema -------------------------------------------------------------------

def test_schema_accepts_revision_two_and_formats_without_the_field():
    assert base.validated_format(revision_2_payload()).manifest()["page_model"][
        "layout_revision"] == 2
    assert "layout_revision" not in base.validated_format().manifest()["page_model"]
    for bad in (3, 0, "2", True, None):
        payload = revision_2_payload()
        payload["page_model"]["layout_revision"] = bad
        with pytest.raises(FormatV2ValidationError, match="layout_revision"):
            base.validated_format(payload)


def test_runtime_reads_the_pinned_revision():
    assert base.runtime().layout_revision == 1
    assert revision_2_runtime().layout_revision == 2


# --- revision 1 stays frozen --------------------------------------------------

# Recorded from the revision-1 renderer before layout revisions were added.
REVISION_1_HTML_SHA256 = {
    "6x9": "c9367bb9837b9c2955453f48a243c463b65a119ab41e9a650c96bb4e48b480cc",
    "8.5x11": "f70f67a4dc4e6a8942de3435716978eee88d5189573628a38690f8a1cff4ad20",
}


@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_revision_1_html_is_byte_identical_to_the_published_renderer(trim):
    book = base.runtime()
    plan = base.complete_plan()
    content = base.content_for(plan["pages"])
    document = book._html({**base.meta(), "trim": trim}, plan,
                          {"heading": "Hello", "paragraphs": ["Welcome."]}, content["pages"])
    assert hashlib.sha256(document.encode()).hexdigest() == REVISION_1_HTML_SHA256[trim]
    assert book.physical_page_count(base.meta(), plan) == len(plan["pages"]) + 6


def test_revision_1_plans_keep_their_original_title_rules():
    book = base.runtime()
    plan = base.complete_plan()
    assert plan["pages"][0]["title"] == "Activity 1"
    assert book._validate_plan(plan, base.meta()) is plan


# --- front matter arithmetic ------------------------------------------------------

def test_front_matter_is_even_at_least_24_pages_and_numbers_pages():
    short = layout.front_matter(["Short A Words"] * 18, "6x9")
    assert (short.contents_pages, short.blank_after_intro) == (1, 0)
    assert short.front_pages == 4 and short.physical_pages == 24
    assert short.physical_page(1) == 5 and short.physical_page(18) == 22

    unique = [f"Skill {chr(65 + n // 26)}{chr(65 + n % 26)}" for n in range(80)]
    long = layout.front_matter(unique, "6x9")
    assert long.contents_pages == 4          # 20 rows per 6x9 contents page
    assert long.front_pages == 8             # title, copyright, 4 contents, intro, blank
    assert long.physical_pages == 88 and long.physical_pages % 2 == 0
    assert layout.front_matter(unique, "8.5x11").contents_pages == 4  # 24 rows


def test_sections_group_consecutive_pages_with_the_same_title():
    runs = layout.sections(["Short A", "short a", "Short E", "Short A"])
    assert [(item.title, item.first_content_page, item.last_content_page)
            for item in runs] == [("Short A", 1, 2), ("Short E", 3, 3), ("Short A", 4, 4)]


@pytest.mark.parametrize("title", [
    "Activity 3", "Page 12", "practice", "Lesson #4", "Untitled", "12", "<section title naming the skill>",
    "No", "A title that is far too long to print on one line", "Two\nlines",
])
def test_generic_or_unprintable_titles_are_rejected(title):
    assert layout.page_title_problem(title)


@pytest.mark.parametrize("title", ["Short A Words", "Adding to 10", "The -at Family", "Nouns"])
def test_real_section_titles_are_accepted(title):
    assert layout.page_title_problem(title) is None


# --- plan validation and prompts ------------------------------------------------

def test_revision_2_plan_requires_real_titles_that_fit_the_page():
    book = revision_2_runtime()
    plan = titled_plan()
    assert book._validate_plan(plan, base.meta()) is plan

    generic = copy.deepcopy(plan)
    generic["pages"][3]["title"] = "Activity 4"
    with pytest.raises(StudioError, match="Plan page 4 needs a real section title"):
        book._validate_plan(generic, base.meta())

    wide = copy.deepcopy(plan)
    wide["pages"][0]["title"] = "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW"
    with pytest.raises(StudioError, match="too wide to print"):
        book._validate_plan(wide, base.meta())


def _prompt(book, tmp_path: Path, stage: Stage, plan: dict | None = None, **kwargs) -> str:
    project = tmp_path / "words"
    project.mkdir(parents=True, exist_ok=True)
    (project / "meta.json").write_text(json.dumps(base.meta()), encoding="utf-8")
    if plan is not None:
        (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    class Service:
        @staticmethod
        def resolve_project(_project):
            return project

    return book.get_prompt(Service(), project, stage, **kwargs)


def test_revision_2_plan_prompt_asks_for_section_titles_without_a_generic_example(tmp_path):
    text = _prompt(revision_2_runtime(), tmp_path, Stage.PLAN)
    assert "real section title" in text
    assert '"label": "Practice"' in text
    assert "Activity 1" not in text
    assert "Activity 1" in _prompt(base.runtime(), tmp_path / "r1", Stage.PLAN)


@pytest.mark.parametrize("revision", [1, 2])
def test_content_prompts_state_each_pages_difficulty(tmp_path, revision):
    book = base.runtime() if revision == 1 else revision_2_runtime()
    plan = base.complete_plan() if revision == 1 else titled_plan()
    text = _prompt(book, tmp_path, Stage.CONTENT, plan, batch_number=1)
    assert "Difficulty runs from 1 (easiest) to 5 (hardest)" in text
    levels = json.loads(text.split("Page levels: ", 1)[1].split("\n", 1)[0])
    assert [item["page"] for item in levels] == list(range(1, 9))
    assert {item["difficulty"] for item in levels} == {2}
    assert levels[0]["phase"] == "Practice"
    assert ("so every slot on the page must practise that title's skill" in text) is (revision == 2)


# --- revision 2 document -----------------------------------------------------------

def test_revision_2_document_prints_titles_page_numbers_and_front_matter():
    book = revision_2_runtime()
    plan = titled_plan()
    content = base.content_for(plan["pages"])
    meta = {**base.meta(), "author": "Ayoub Ennaciri"}
    document = book._html(meta, plan, INTRO, content["pages"])
    front = book.front_matter(meta, plan)

    assert '<body class="fv2-r2 fv2-style-card">' in document
    assert document.count('<div class="page ') == front.physical_pages == 24
    assert document.count('class="fv2-head"') == 18
    first = front.physical_page(1)
    assert (f'<span class="fv2-head-title">Short A Words</span>'
            f'<span class="fv2-folio">{first}</span>') in document
    for paragraph in copyright_paragraphs("Ayoub Ennaciri", 2026):
        assert paragraph in document
    # One contents row per run of same-titled pages, with its first page number.
    assert document.count('class="fv2-toc-row"') == len(front.sections) == 5
    assert f'<span class="fv2-toc-page">{first}</span>' in document
    assert "Say each word out loud" in document
    assert "wbp-slot-body" in document and ".fv2-r2 .wbp-slot-body" in document


# --- real browser: fill rules -------------------------------------------------------

def _layout_package(layout_node: dict, size: str = "one_third") -> object:
    payload = base.package_payload("fill-test", size, 10)
    payload["layout"] = layout_node
    payload["fixtures"]["maximum"] = {"instruction": "Write each new word twice."}
    return validate_block_package(payload, available_icons=set(), available_fonts=set())


FILL_LAYOUT = {
    "type": "stack", "style": {"align": "center", "gap": "sm", "padding": "none"},
    "children": [
        {"type": "text", "source": "instruction"},
        {"type": "row", "style": {"gap": "xs"}, "children": [
            {"type": "box", "style": {"border": "thin"},
             "children": [{"type": "spacer", "size": "xs"}]},
            {"type": "box", "style": {"border": "thin"},
             "children": [{"type": "spacer", "size": "xs"}]},
            {"type": "box", "style": {"border": "thin"},
             "children": [{"type": "spacer", "size": "xs"}]},
        ]},
        {"type": "writing_lines", "count": 2, "line_style": "solid"},
        {"type": "divider"},
        {"type": "box", "style": {"border": "dashed"},
         "children": [{"type": "spacer", "size": "sm"}]},
    ],
}

_MEASURE = """() => {
  const slot = document.getElementById('slot').getBoundingClientRect();
  const box = (selector) => {
    const node = document.querySelector('#slot ' + selector);
    const r = node.getBoundingClientRect();
    return {width: r.width, height: r.height, top: r.top - slot.top, bottom: r.bottom - slot.top};
  };
  const cells = [...document.querySelectorAll('#slot .wbp-row > .wbp-box')].map(n => {
    const r = n.getBoundingClientRect(); return {width: r.width, height: r.height};
  });
  return {slot: {width: slot.width, height: slot.height}, lines: box('.wbp-writing-lines'),
          divider: box('.wbp-divider'), area: box('.wbp-stack > .wbp-box'), cells};
}"""


def _measure(package, revision: int) -> dict:
    content = {"instruction": "Write the word."}
    width, height = layout.block_box_in("6x9", package.units, revision=2)
    rendered = package.render(content, layout_revision=revision)
    document = f"""<!doctype html><html><head><style>
    * {{ box-sizing:border-box; }} html,body {{ margin:0; padding:0; }}
    #slot {{ width:{width}in; height:{height}in; }}
    #slot > .wbp-root {{ width:100%; height:100%; }}
    {package_css(revision)}
    </style></head><body class="fv2-r{revision}"><div id="slot">{rendered}</div></body></html>"""
    with browser() as page:
        page.set_content(document, wait_until="load")
        return page.evaluate(_MEASURE)


def test_revision_2_stretches_lines_and_answer_areas_and_uses_spare_height():
    package = _layout_package(FILL_LAYOUT)
    old = _measure(package, 1)
    new = _measure(package, 2)
    slot = new["slot"]

    # Revision 1: centre-aligned stacks collapse lines, dividers and empty boxes.
    assert old["lines"]["width"] == 0 and old["divider"]["width"] == 0
    assert old["area"]["width"] < 10 and old["area"]["height"] < 20

    # Revision 2: full width, a usable answer area, and no empty strip below.
    assert new["lines"]["width"] == pytest.approx(slot["width"], abs=1)
    assert new["divider"]["width"] == pytest.approx(slot["width"], abs=1)
    assert new["area"]["width"] == pytest.approx(slot["width"], abs=1)
    assert new["area"]["height"] >= 48          # 36pt minimum = 48 CSS px
    assert new["area"]["bottom"] == pytest.approx(slot["height"], abs=1.5)
    assert new["lines"]["height"] > old["lines"]["height"]
    # Lines spread to at most a 40pt pitch (2 lines + 12pt gap); the answer
    # area takes the rest of the spare height.
    assert new["lines"]["height"] <= (2 * 40 + 12) * 4 / 3 + 1
    # Letter boxes in a row are cells: a usable square that never stretches.
    for cell in new["cells"]:
        assert cell["width"] >= 37 and cell["height"] >= 37   # 28pt
        assert cell["height"] < 60


def test_revision_2_centres_blocks_that_have_no_answer_space():
    package = _layout_package({
        "type": "stack", "style": {"gap": "sm"},
        "children": [{"type": "text", "source": "instruction"}],
    })
    content = {"instruction": "Circle it."}
    rendered = package.render(content, layout_revision=2)
    assert 'class="wbp-slot-body wbp-slot-center"' in rendered
    growing = _layout_package(FILL_LAYOUT).render(content, layout_revision=2)
    assert 'class="wbp-slot-body wbp-slot-fill"' in growing
    assert "wbp-answer-cell" in growing and "wbp-answer-area" in growing


def test_block_proof_measures_the_revision_2_box_for_new_formats():
    package = _layout_package(FILL_LAYOUT)
    report = GuidedManager._proof_block_package(package)
    for trim in ("6x9", "8.5x11"):
        width, height = layout.block_box_in(trim, 5, revision=2)
        assert report["trims"][trim] == {"width_in": round(width, 3),
                                         "height_in": round(height, 3)}

    assert report["age_bands"] == ["7-9", "10-11", "12-14"]   # too full for 4-6 type

    # Content too tall for every reader age is refused before any book.
    payload = json.loads(package.canonical_json)
    payload["layout"]["children"][2]["count"] = 12
    taller = validate_block_package(payload, available_icons=set(), available_fonts=set())
    with pytest.raises(StudioError, match="one third block does not print well at any") as error:
        GuidedManager._proof_block_package(taller)
    assert error.value.code == "block_package_overflow"


# --- real build: preflight at both trims ---------------------------------------------

class _Style:
    book_factory = FormatV2Book


class _Registry:
    @staticmethod
    def style(_identifier, _version):
        return _Style()


class _Service:
    registry = _Registry()

    def __init__(self, project: Path):
        self.project = project
        self.events = []

    def resolve_project(self, _project):
        return self.project

    def _event(self, _path, kind, **data):
        self.events.append(kind)


@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_revision_2_book_builds_and_passes_preflight(tmp_path, trim):
    book = revision_2_runtime()
    project = tmp_path / "words"
    (project / "content").mkdir(parents=True)
    meta = {**base.meta(), "trim": trim, "studio": {
        "schema_version": 1, "project_id": "words", "generation_mode": "manual",
        "engine": {"id": "format-v2", "version": 2},
        "category": {"id": "cvc", "version": 1}, "style": {"id": "cvc", "version": 1},
        "definition_fingerprints": {"category": "a" * 64, "style": "b" * 64},
    }}
    plan = titled_plan()
    (project / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (project / "intro.json").write_text(json.dumps(INTRO), encoding="utf-8")
    for number, start in enumerate((0, 8, 16), 1):
        batch = base.content_for(plan["pages"][start:start + 8])
        (project / "content" / f"batch-{number:02d}.json").write_text(
            json.dumps(batch), encoding="utf-8")

    service = _Service(project)
    readiness = book.validate_build(service, project)
    assert readiness.physical_pages == 24
    result = book.build_pdf(service, project)

    assert len(PdfReader(str(result.pdf_path)).pages) == 24
    manifest = json.loads((result.output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["preflight"]["ok"] is True
    assert manifest["preflight"]["margin_violations"] == []
    answers = result.answers_path.read_text(encoding="utf-8")
    assert "## Page 5 · Slot 1" in answers and "## Page 1 · Slot" not in answers
    snapshot = book.snapshot(service, project, meta)
    assert snapshot.latest_pdf == result.pdf_path
