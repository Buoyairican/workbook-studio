"""Studio's answer mixing never breaks a block's own rules."""
from __future__ import annotations

import copy

from workbook_studio.content_profiles import profile_for
from workbook_studio.mixing_guard import guard
from workbook_studio.models import StudioError

BLOCK = {
    "id": "g1-picture-word-match", "label": "Picture Word Match",
    "content_prompt": "Match each picture to its word.",
    "assets": {"pictures": [{"id": name, "version": 1} for name in ("bag", "bat", "fan", "hat", "pan")]},
    "content_schema": {"type": "object", "properties": {
        "instruction": {"type": "string", "maxLength": 60},
        "pictures": {"type": "array", "minItems": 5, "maxItems": 5,
                     "items": {"type": "string", "enum": ["bag", "bat", "fan", "hat", "pan"]}},
        "words": {"type": "array", "minItems": 5, "maxItems": 5,
                  "items": {"type": "string", "maxLength": 8}}}},
    "layout": {"type": "row", "children": [
        {"type": "repeat", "source": "pictures", "columns": 1,
         "template": {"type": "picture", "source": "$item", "size": "sm", "fit": "contain"}},
        {"type": "repeat", "source": "words", "columns": 1,
         "template": {"type": "text", "source": "$item"}}]},
    "rules": {"answer": {"type": "open_response", "text": "Answers will vary."}},
}
SAMPLE = {"instruction": "Match each picture to its word.",
          "pictures": ["bag", "bat", "fan", "hat", "pan"], "words": ["bag", "bat", "fan", "hat", "pan"]}


class _Package:
    def __init__(self, manifest):
        self._manifest = manifest

    def manifest(self):
        return self._manifest


class _Blocks:
    def __init__(self, equal):
        self.equal = equal

    def mock(self, block_id):
        return copy.deepcopy(SAMPLE)

    def validate(self, block_id, content):
        if self.equal and content["pictures"] != content["words"]:
            raise StudioError("invalid", "'pictures' must equal 'words'.")


class _Runtime:
    def __init__(self, manifest, equal):
        self.packages = {manifest["id"]: _Package(manifest)}
        self.blocks = _Blocks(equal)
        self.profiles = {manifest["id"]: profile_for(manifest, manifest["id"], manifest["label"])}


def test_a_block_whose_rules_forbid_mixing_keeps_the_writers_order():
    ruled = {**BLOCK, "rules": {**BLOCK["rules"], "assertions": [
        {"type": "equals", "left_field": "pictures", "right_field": "words"}]}}
    runtime = _Runtime(ruled, equal=True)
    assert runtime.profiles[BLOCK["id"]].arrangement["type"] == "pairs"
    guard(runtime)
    assert runtime.profiles[BLOCK["id"]].arrangement is None


def test_a_rule_found_only_by_trying_a_sample_turns_mixing_off_too():
    runtime = _Runtime(BLOCK, equal=True)          # no declared rule, but validation refuses
    guard(runtime)
    assert runtime.profiles[BLOCK["id"]].arrangement is None


def test_blocks_that_allow_mixing_are_still_mixed():
    runtime = _Runtime(BLOCK, equal=False)
    guard(runtime)
    assert runtime.profiles[BLOCK["id"]].arrangement["type"] == "pairs"


# --- the activity check behind the book page's warning ------------------------------------

def test_a_real_format_reports_no_problems(tmp_path, monkeypatch):
    import fill4_book as book_kit

    service, category = book_kit.install(tmp_path / "books", monkeypatch)
    book = book_kit.new_book(service, category)
    assert service.activity_problems(book.project_id) == []


def test_an_activity_that_cannot_print_is_reported_before_writing():
    from workbook_studio.activity_check import report

    runtime = _Runtime(BLOCK, equal=False)
    runtime.blocks.render = lambda block_id, content: (_ for _ in ()).throw(
        StudioError("render_failed", "The picture 'bag' is missing."))
    runtime.blocks.answer = lambda block_id, content: ""
    problems = report(runtime)
    assert problems == [{"block": BLOCK["id"], "label": "Picture Word Match",
                         "problem": "The picture 'bag' is missing."}]


def test_an_instruction_in_the_blocks_own_example_is_learned():
    from workbook_studio.activity_check import prepare
    from workbook_studio.content_quality import check_slot

    manifest = {**BLOCK, "fixtures": {"normal": {**SAMPLE, "instruction": "Colour each picture."}}}
    runtime = _Runtime(manifest, equal=False)
    runtime.blocks.render = runtime.blocks.answer = lambda block_id, content: ""
    prepare(runtime)
    assert "pictures" in runtime.profiles[BLOCK["id"]].can
    assert not any("cannot do" in problem for problem in check_slot(
        runtime.profiles[BLOCK["id"]], {**SAMPLE, "instruction": "Colour each picture."}))


def test_an_activity_forced_to_print_answers_in_order_is_reported():
    from workbook_studio.activity_check import report

    ruled = {**BLOCK, "rules": {**BLOCK["rules"], "assertions": [
        {"type": "equals", "left_field": "pictures", "right_field": "words"}]}}
    runtime = _Runtime(ruled, equal=True)
    runtime.blocks.render = runtime.blocks.answer = lambda block_id, content: ""
    problems = report(runtime)
    assert len(problems) == 1 and "straight lines" in problems[0]["problem"]
