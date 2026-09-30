"""A small real book on a "fill-4" Book Format, for the content quality tests."""
from __future__ import annotations

from pathlib import Path

from workbook_studio import BookSpec, WorkbookService
from workbook_studio.classic_blocks import classic_package
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.starter_blocks import starter_blocks

BLOCKS = ["rhyme-match", "fill-the-blank", "word-sort", "choice-question", "missing-letter",
          "classic-code-breaker", "classic-read-passage"]

FAMILIES = [("cat", "hat"), ("pig", "wig"), ("sun", "run"), ("bed", "red"), ("dog", "log"),
            ("cup", "pup"), ("fan", "van"), ("hen", "ten"), ("pot", "hot"), ("bug", "rug"),
            ("map", "cap"), ("fig", "dig"), ("mop", "top"), ("jet", "net"), ("bun", "fun"),
            ("bat", "mat"), ("pin", "fin"), ("box", "fox"), ("jam", "ham"), ("kid", "lid"),
            ("wet", "pet"), ("tub", "cub"), ("nap", "tap"), ("cot", "dot")]
CVC = [word for pair in FAMILIES for word in pair]


def install(root: Path, monkeypatch) -> tuple[WorkbookService, dict]:
    """A library with the test blocks and one active fill-4 format."""
    import workbook_studio.format_v2_catalog as catalog

    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum",
                              "age_bands": ["4-6", "7-9", "10-11", "12-14"]}))
    monkeypatch.setattr(catalog, "proof_format", lambda category, style: {
        "trims": {}, "format_fingerprint": category.runtime.definition.fingerprint,
        "runtime_fingerprint": category.runtime.fingerprint(),
        "proof_implementation_sha256": catalog.format_v2_proof_implementation_fingerprint()})
    manager = GuidedManager(root, default_registry())
    starters = {item["id"]: item for item in starter_blocks()}
    for block_id in BLOCKS:
        package = (classic_package(block_id.removeprefix("classic-"))
                   if block_id.startswith("classic-") else starters[block_id])
        manager.publish_block_package(package)
    spec = format_spec(manager)
    manager.publish_format_v2("quality-format", "Quality Format", spec)
    service = WorkbookService(root)
    category = next(item for item in service.registry.public_catalog()["categories"]
                    if item["id"] == "quality-format")
    return service, category


def format_spec(manager, theme: dict | None = None) -> dict:
    """The test format, built from the newest version of each test block."""
    blocks = {}
    for item in manager.catalog()["format_v2"]["blocks"]:
        if item["id"] not in blocks or item["version"] > blocks[item["id"]]["version"]:
            blocks[item["id"]] = item
    icons = sorted({(icon["id"], icon["version"]) for block_id in BLOCKS
                    for icon in (blocks[block_id].get("assets") or {}).get("icons", [])})
    ref = lambda item: {"id": item["id"], "version": item["version"]}
    spec = {
        "schema_version": 2, "description": "Quality test format.",
        "supported_trims": ["6x9", "8.5x11"], "assets": [],
        "icons": [{"id": icon, "version": version} for icon, version in icons], "pictures": [],
        "fonts": {"body": {"id": "comic-neue", "version": 1},
                  "heading": {"id": "comic-neue", "version": 1}},
        "title_page": {"mode": "book-pdf"},
        "page_model": {"kind": "vertical-units", "units": 15, "slot_padding_pt": 6,
                       "max_slots": 5, "layout_revision": 2, "age_band": "7-9",
                       "block_fit": "fill-4"},
        "blocks": [{"ref": ref(blocks[block_id]), "allowed_units": [blocks[block_id]["units"]]}
                   for block_id in BLOCKS],
        "progression": {"mode": "flat", "allocation": "largest-remainder", "phases": [
            {"id": "practice", "label": "Practice", "weight": 100, "difficulty": 2,
             "block_ids": BLOCKS}]},
        "theme": {"heading_color": "#18392b", "rule_color": "#374a41",
                  "accent_color": "#2b7155", "block_style": "card"},
    }
    if theme:
        spec["theme"] = {**spec["theme"], **theme}
    return spec


def new_book(service: WorkbookService, category: dict, pages: int = 18):
    return service.create_project(BookSpec(
        niche="CVC words", title="Quality Book", author="Author", audience="grade 1",
        trim="6x9", pages=pages, year=2026,
        category_id=category["id"], category_version=category["version"],
        style_id=category["styles"][0]["id"], style_version=category["styles"][0]["version"]))


def content(block_id: str, n: int) -> dict:
    """Good, distinct content for the n-th use of a block."""
    pick = lambda k: FAMILIES[(n * 5 + k * 11) % len(FAMILIES)]   # distinct for 24 uses
    if block_id == "rhyme-match":
        pairs = [pick(k) for k in range(3)]
        return {"instruction": "Match each word to its rhyme.",
                "left": [a for a, _ in pairs], "right": [b for _, b in pairs]}
    if block_id == "fill-the-blank":
        first, second = pick(0)[0], pick(1)[0]
        return {"instruction": "Write the missing word.",
                "sentences": [f"I see a ___ at home number {n}.", f"The ___ is on mat {n}."],
                "words": [first, second]}
    if block_id == "word-sort":
        a, b = pick(0), pick(1)
        return {"instruction": "Sort the words.", "words": [a[0], a[1], b[0], b[1]],
                "groups": [f"-{a[0][1:]} words", f"-{b[0][1:]} words"]}
    if block_id == "choice-question":
        word = CVC[n % len(CVC)]
        return {"instruction": "Circle one.", "question": f"Which word rhymes with {pick(0)[0]}?",
                "choices": [pick(0)[1], word if word not in pick(0) else "zzz", "the"],
                "answer": 0}
    if block_id == "missing-letter":
        word = CVC[(n * 5) % len(CVC)]
        return {"instruction": "Fill the gap.", "word": f"{word[0]}___{word[2]}",
                "answer": word[1]}
    if block_id == "classic-code-breaker":
        return {"heading": "Crack the Code", "instruction": "Use the key to find the word.",
                "key": [], "answer": CVC[(n * 7) % len(CVC)].upper(), "reveal": ""}
    if block_id == "classic-read-passage":
        a, b = pick(0), pick(1)
        return {"heading": "Read and Answer",
                "passage": f"Sam has a {a[0]} and a {b[0]}. The {a[0]} sat on day {n}. "
                           f"Then Sam got a {a[1]} too.",
                "questions": [f"What did Sam have on day {n}?", "What did Sam get?"],
                "answer_lines": 1}
    raise KeyError(block_id)


def batch(entries: list[dict], counter: dict | None = None) -> dict:
    """Content for planned pages; pass one counter along to keep a book's items distinct."""
    counter = {} if counter is None else counter
    pages = []
    for entry in entries:
        slots = []
        for slot in entry["slots"]:
            block_id = slot["block"]["id"]
            counter[block_id] = counter.get(block_id, 0) + 1
            slots.append({"slot": slot["slot"], "block": slot["block"],
                          "content": content(block_id, counter[block_id])})
        pages.append({"page": entry["page"], "slots": slots})
    return {"schema_version": 2, "pages": pages}


def written_book(root: Path, monkeypatch, pages: int = 18):
    """A fill-4 book with its plan, introduction and every batch written."""
    import json

    from workbook_studio import Stage

    service, category = install(root, monkeypatch)
    book = new_book(service, category, pages)
    service.accept_response(book.project_id, Stage.PLAN, json.dumps({
        "schema_version": 2, "sections": [
            {"title": "Short A Words", "pages": pages // 3},
            {"title": "Short I Words", "pages": pages // 3},
            {"title": "Short O Words", "pages": pages - 2 * (pages // 3)}]}))
    service.accept_response(book.project_id, Stage.INTRO,
                            json.dumps({"heading": "Hello", "paragraphs": ["Have fun."]}))
    plan = json.loads((book.path / "plan.json").read_text(encoding="utf-8"))
    counter: dict = {}
    for number, start in enumerate(range(0, pages, 8), 1):
        service.accept_response(book.project_id, Stage.CONTENT,
                                json.dumps(batch(plan["pages"][start:start + 8], counter)),
                                batch_number=number)
    return service, book
