"""Varied, answerable content for "fill-4" Book Formats (expert review RC1-RC6)."""
from __future__ import annotations

import json

import pytest

from workbook_studio import Stage, StudioError
from workbook_studio.classic_blocks import classic_package
from workbook_studio.content_profiles import profile_for
from workbook_studio.content_quality import Ledger, arrange, check_slot, content_words, rhymes
from workbook_studio.starter_blocks import starter_blocks

import fill4_book as book_kit

STARTERS = {item["id"]: item for item in starter_blocks()}


def profile(block_id):
    if block_id.startswith("classic-"):
        return profile_for(classic_package(block_id.removeprefix("classic-")))
    return profile_for(STARTERS[block_id])


# --- profiles: read from the block itself -------------------------------------------------

def test_profiles_are_read_from_each_blocks_own_layout_and_answer_rule():
    rhyme = profile("rhyme-match")
    assert rhyme.arrangement == {"type": "pairs", "left": "left", "right": "right",
                                 "relation": "rhyme"}
    assert profile("fill-the-blank").arrangement == {"type": "bank", "bank": "words",
                                                     "items": "sentences"}
    assert profile("word-sort").arrangement == {"type": "sort", "items": "words",
                                                "groups": "groups"}
    assert profile("choice-question").arrangement["type"] == "choice"
    assert profile("classic-code-breaker").arrangement == {"type": "code"}
    passage = profile("classic-read-passage")
    assert passage.prose_fields == ("passage",) and "questions" in passage.ask_fields
    assert "draw" not in passage.can and "draw" in profile("classic-draw-frame").can


def test_an_ai_made_matching_block_gets_a_profile_without_declaring_anything():
    block = {
        "id": "picture-word-match", "label": "Picture Word Match",
        "content_prompt": "Match each picture to its word.",
        "assets": {"pictures": [{"id": "cat", "version": 1}, {"id": "van", "version": 1}]},
        "content_schema": {"type": "object", "properties": {
            "instruction": {"type": "string", "maxLength": 60},
            "pictures": {"type": "array", "minItems": 3, "maxItems": 4,
                         "items": {"type": "string", "enum": ["cat", "van"]}},
            "words": {"type": "array", "minItems": 3, "maxItems": 4,
                      "items": {"type": "string", "maxLength": 8}}}},
        "layout": {"type": "row", "children": [
            {"type": "repeat", "source": "pictures", "columns": 1,
             "template": {"type": "picture", "source": "$item", "size": "sm", "fit": "contain"}},
            {"type": "repeat", "source": "words", "columns": 1,
             "template": {"type": "text", "source": "$item"}}]},
        "rules": {"answer": {"type": "open_response", "text": "Answers will vary."}},
    }
    made = profile_for(block)
    assert made.arrangement == {"type": "pairs", "left": "pictures", "right": "words",
                                "relation": "names"}
    assert {"match", "pictures"} <= made.can
    # The van picture may not sit beside another word in the canonical order...
    assert check_slot(made, {"instruction": "Match.", "pictures": ["cat", "van", "cat"],
                             "words": ["cat", "cat", "van"]})
    # ...and after mixing, no picture is ever printed beside its own word.
    for seed in range(40):
        mixed, key = arrange(made, {"pictures": ["cat", "van", "cat"],
                                    "words": ["cat", "van", "cat"]}, f"s{seed}")
        assert key == "cat - cat; van - van; cat - cat"
        assert mixed["words"][1] != "van"


# --- checks: answers a child can actually give -------------------------------------------

@pytest.mark.parametrize("content, reason", [
    ({"instruction": "Match the rhymes.", "left": ["ham", "pot", "fan"],
      "right": ["jam", "hot", "man"]}, None),
    ({"instruction": "Match the rhymes.", "left": ["ham", "pot", "fan"],
      "right": ["hot", "jam", "man"]}, "do not rhyme"),
    ({"instruction": "Match the rhymes.", "left": ["bat", "hat", "pig"],
      "right": ["cat", "mat", "wig"]}, "more than one word"),
    ({"instruction": "Draw a picture of each rhyme.", "left": ["ham", "pot", "fan"],
      "right": ["jam", "hot", "man"]}, "no drawing area"),
])
def test_rhyme_pairs_must_rhyme_with_their_own_partner_only(content, reason):
    problems = check_slot(profile("rhyme-match"), content)
    if reason is None:
        assert problems == []
    else:
        assert any(reason in problem for problem in problems), problems


def test_a_choice_question_may_not_print_its_answer():
    choice = profile("choice-question")
    given_away = {"instruction": "Circle one.", "question": "Which word matches a pig?",
                  "choices": ["pig", "cup", "sun"], "answer": 0}
    assert any("already contains the answer" in item for item in check_slot(choice, given_away))
    both = {"instruction": "Circle one.", "question": "Which is bigger, 5 or 3?",
            "choices": ["5", "3"], "answer": 0}
    assert check_slot(choice, both) == []


def test_stories_must_be_sentences_and_questions_must_suit_writing_lines():
    passage = profile("classic-read-passage")
    grid = {"heading": "Find", "passage": "c a t x b e d x p i g x h o t x r u n x s u n",
            "questions": ["Draw the cat.", "What is red?"], "answer_lines": 1}
    problems = " ".join(check_slot(passage, grid))
    assert "not written as sentences" in problems and "no drawing area" in problems
    blanks = {"heading": "Read", "passage": "Sam has a ___. The ___ is red and fun to see.",
              "questions": ["What does Sam have?", "What color is it?"], "answer_lines": 1}
    assert any("no word bank" in item for item in check_slot(passage, blanks))
    story = {"heading": "Read", "passage": "Sam has a red hat. He puts it on. It is fun.",
             "questions": ["What does Sam have?", "What color is the hat?"], "answer_lines": 1}
    assert check_slot(passage, story) == []


def test_banks_and_sorts_must_carry_their_answers_in_order():
    bank = profile("fill-the-blank")
    assert any("exactly one ___ blank" in item for item in check_slot(bank, {
        "instruction": "Fill it.", "sentences": ["The ___ ran to the ___.", "I see a ___."],
        "words": ["cat", "dog"]}))
    sort = profile("word-sort")
    assert any("cannot be shared equally" in item for item in check_slot(sort, {
        "instruction": "Sort.", "words": ["cat", "hat", "mat", "pig", "wig"],
        "groups": ["-at", "-ig"]}))


# --- arrangement: Studio mixes, the true answer is kept ---------------------------------

def test_mixing_never_prints_answers_in_order_and_keeps_the_key():
    bank = profile("fill-the-blank")
    content = {"instruction": "Fill it.", "sentences": ["I see a ___.", "The ___ ran."],
               "words": ["cat", "dog", "sun"]}
    for seed in range(30):
        mixed, key = arrange(bank, content, f"seed-{seed}")
        assert mixed["words"][:2] != ["cat", "dog"] and sorted(mixed["words"]) == ["cat", "dog", "sun"]
        assert key == "1. cat; 2. dog"
    choice = profile("choice-question")
    positions = set()
    for seed in range(30):
        mixed, _ = arrange(choice, {"question": "Which rhymes with cat?",
                                    "choices": ["hat", "dog", "sun"], "answer": 0}, f"c{seed}")
        assert mixed["choices"][mixed["answer"]] == "hat"
        positions.add(mixed["answer"])
    assert positions == {0, 1, 2}


def test_studio_builds_a_real_code_key_with_extra_letters():
    code = profile("classic-code-breaker")
    mixed, _ = arrange(code, {"answer": "CAT", "key": []}, "code")
    values = [item["value"] for item in mixed["key"]]
    assert set("CAT") <= set(values) and len(values) >= 6
    assert values[:3] != ["C", "A", "T"]
    assert len({item["symbol"] for item in mixed["key"]}) == len(values)


# --- variety across the book -------------------------------------------------------------

def test_the_ledger_catches_repeats_across_batches_but_allows_distant_short_ones():
    change = profile("rhyme-match")
    ledger = Ledger()
    chain = {"left": ["dog", "lot", "hop"], "right": ["log", "hot", "mop"]}
    ledger.add(30, 1, change, chain)
    words = content_words(change, {"left": ["hop", "dog", "lot"], "right": ["mop", "log", "hot"]})
    assert ledger.repeat_of(40, change, words) == (30, 1)
    assert ledger.repeat_of(90, change, words) == (30, 1)        # rich content: anywhere
    letter = profile("missing-letter")
    ledger.add(7, 2, letter, {"word": "c___t", "answer": "a"})
    short = content_words(letter, {"word": "c___t", "answer": "a"})
    assert ledger.repeat_of(10, letter, short) == (7, 2)
    assert ledger.repeat_of(60, letter, short) is None           # far apart: allowed
    assert "p30 Rhyme Match: dog lot hop log hot mop" in ledger.prompt(
        {"rhyme-match": change, "missing-letter": letter}, {"rhyme-match"}, 50)
    assert rhymes("cake", "mistake") and not rhymes("cake", "bike")


# --- the whole book ------------------------------------------------------------------------

@pytest.fixture
def quality_book(tmp_path, monkeypatch):
    service, category = book_kit.install(tmp_path / "books", monkeypatch)
    book = book_kit.new_book(service, category)
    service.accept_response(book.project_id, Stage.PLAN, json.dumps({
        "schema_version": 2, "sections": [
            {"title": "Short A Words", "pages": 6}, {"title": "Short I Words", "pages": 6},
            {"title": "Short O Words", "pages": 6}]}))
    service.accept_response(book.project_id, Stage.INTRO,
                            json.dumps({"heading": "Hello", "paragraphs": ["Have fun."]}))
    plan = json.loads((book.path / "plan.json").read_text(encoding="utf-8"))
    return service, book, plan


def test_a_fill4_book_checks_mixes_and_keeps_answers(quality_book):
    service, book, plan = quality_book
    runtime = service._category_for_project(book.path).runtime
    prompt = service.get_prompt(book.project_id, Stage.CONTENT, batch_number=1)
    assert "What each activity does" in prompt and "Studio mixes the right column" in prompt
    assert "every item: it has exactly one right answer" in prompt

    counter = {}
    first = book_kit.batch(plan["pages"][:8], counter)
    service.accept_response(book.project_id, Stage.CONTENT, json.dumps(first), batch_number=1)
    saved = json.loads((book.path / "content" / "batch-01.json").read_text(encoding="utf-8"))
    rhyme_slots = [slot for page in saved["pages"] for slot in page["slots"]
                   if slot["block"]["id"] == "rhyme-match"]
    for slot in rhyme_slots:
        pairs = dict(item.split(" - ") for item in slot["key"].split("; "))
        assert all(pairs[left] != right for left, right in
                   zip(slot["content"]["left"], slot["content"]["right"]))

    # The next batch sees page 1-8 and may not copy them.
    prompt = service.get_prompt(book.project_id, Stage.CONTENT, batch_number=2)
    assert "Already used on earlier pages" in prompt and "p1 " in prompt
    copied = book_kit.batch(plan["pages"][8:16])            # same counters: same items again
    with pytest.raises(StudioError) as error:
        service.accept_response(book.project_id, Stage.CONTENT, json.dumps(copied),
                                batch_number=2)
    assert any("repeats page" in line for line in error.value.details)
    fresh = book_kit.batch(plan["pages"][8:16], counter)
    service.accept_response(book.project_id, Stage.CONTENT, json.dumps(fresh), batch_number=2)
    service.accept_response(book.project_id, Stage.CONTENT,
                            json.dumps(book_kit.batch(plan["pages"][16:], counter)),
                            batch_number=3)

    # A fresh Studio reads the kept keys back for the answer key.
    service.reload_guided_registry()
    runtime = service._category_for_project(book.path).runtime
    runtime._complete(book.path, runtime._meta(book.path))     # what a build reads first
    slot = rhyme_slots[0]
    assert runtime.blocks.answer("rhyme-match", slot["content"]) == slot["key"]


def test_a_bad_batch_is_refused_with_reasons_the_writer_can_act_on(quality_book):
    service, book, plan = quality_book
    bad = book_kit.batch(plan["pages"][:8])
    for page in bad["pages"]:
        for slot in page["slots"]:
            block = slot["block"]["id"]
            if block == "rhyme-match":
                slot["content"]["right"] = list(reversed(slot["content"]["right"]))
            elif block == "classic-read-passage":
                slot["content"]["questions"][0] = "Draw the cat and the hat."
            elif block == "fill-the-blank":
                slot["content"]["instruction"] = "Sort the words into groups."
    with pytest.raises(StudioError) as error:
        service.accept_response(book.project_id, Stage.CONTENT, json.dumps(bad), batch_number=1)
    details = " ".join(error.value.details)
    assert "do not rhyme" in details and "no drawing area" in details
    assert "no groups to sort into" in details
    assert not (book.path / "content" / "batch-01.json").exists()


def test_book_promises_reserve_slots_and_reach_the_prompt(quality_book):
    service, book, plan = quality_book
    runtime = service._category_for_project(book.path).runtime
    status = runtime.save_promises(
        service, book.project_id,
        "3 x Choice Question: one real CVC word and two made-up words\n"
        "40 x Rhyme Match: word families only")
    choice, rhyme = status["report"]
    assert choice["reserved"] == min(3, sum(slot["block"]["id"] == "choice-question"
                                           for page in plan["pages"] for slot in page["slots"]))
    assert rhyme["reserved"] < 40                 # shows the shortfall before any writing
    with pytest.raises(StudioError) as error:
        runtime.save_promises(service, book.project_id, "3 x Drawing Time: anything")
    assert "not an activity in this book's format" in error.value.details[0]
    page = choice["pages"][0]
    batch = (page - 1) // 8 + 1
    assert "one real CVC word and two made-up words" in service.get_prompt(
        book.project_id, Stage.CONTENT, batch_number=batch)
