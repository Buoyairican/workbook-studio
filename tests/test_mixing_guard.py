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
