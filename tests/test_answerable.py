"""Regression tests for the pages that shipped unanswerable.

Each test below reproduces one page from the first coding book and asserts
that the pipeline now rejects it. They are written from the printed pages,
not from the code, so they stay meaningful if the internals move.
"""
import pytest

from kidsbook import logic, schema
from kidsbook.schema import SchemaError


def _validate(block):
    schema.validate("batch", {"pages": [{"page": 5, "blocks": [block]}]})


# ---------------------------------------------------------------- icons
def test_unknown_icon_name_is_rejected():
    """The two pages that printed as rows of identical empty circles.

    `icons.resolve` falls back to `circle`, so an invented name rendered as
    a puzzle with no distinguishable pieces and nothing reported it.
    """
    with pytest.raises(SchemaError):
        _validate({"block": "odd-one-out", "heading": "Which Does Not Belong?",
                   "rows": [{"items": ["robot", "robot", "spaceship"],
                             "odd_index": 2}]})


def test_odd_one_out_needs_a_majority():
    """"Which does not belong?" over three different pictures has no answer."""
    problems = logic.validate_block(
        {"block": "odd-one-out", "heading": "Which Does Not Belong?",
         "rows": [{"items": ["star", "heart", "apple"], "odd_index": 1}]})
    assert problems and "SAME picture" in problems[0]


# ------------------------------------------------------------ grid paths
def test_path_off_the_top_of_the_grid_is_rejected():
    """The "Same Place or Not?" page: start at the top-left, first move up."""
    problems = logic.validate_block(
        {"block": "same-or-different-path", "heading": "Same Place or Not?",
         "size": 4, "start": [0, 0],
         "path_a": ["right", "up", "right"],
         "path_b": ["up", "right", "right"]})
    assert any("walks off" in p for p in problems)


def test_identical_paths_are_rejected():
    problems = logic.validate_block(
        {"block": "same-or-different-path", "size": 4, "start": [1, 1],
         "path_a": ["right", "down"], "path_b": ["right", "down"]})
    assert any("identical" in p for p in problems)


# -------------------------------------------------------- sequence-cards
def test_sequence_cards_requires_a_goal_the_steps_reach():
    """"Put these cards in order" needs somewhere the order has to reach."""
    with pytest.raises(SchemaError):
        _validate({"block": "sequence-cards", "heading": "Robot Commands",
                   "instruction": "Put these cards in order.",
                   "steps": ["up", "right", "right", "down"]})

    # start bottom-left, up / right / right / down lands on column 2, row 3
    problems = logic.validate_block(
        {"block": "sequence-cards", "heading": "Robot Commands",
         "size": 4, "start": [0, 3], "goal": [2, 3],
         "steps": ["up", "right", "right", "down"]})
    assert not problems

    problems = logic.validate_block(
        {"block": "sequence-cards", "heading": "Robot Commands",
         "size": 4, "start": [0, 3], "goal": [0, 0],
         "steps": ["up", "right", "right", "down"]})
    assert any("do not reach" in p for p in problems)


def test_cards_are_printed_scrambled_and_unnumbered():
    """The cards arrived numbered 1-4 in the answer order, so there was
    nothing left to order."""
    from kidsbook import blocks, config as C
    from kidsbook.density import Density
    from kidsbook.profiles import get_profile

    data = {"block": "sequence-cards", "heading": "Robot Commands",
            "size": 4, "start": [0, 3], "goal": [3, 3], "seed": 12,
            "steps": ["up", "right", "right", "down"]}
    html = blocks.render_block(
        data, get_profile("4-6").scaled_for(C.get_trim("6x9")), Density())
    assert "seq-card-box" in html          # an empty box to write the number in
    assert "seq-card-num" not in html      # not the answer, pre-printed
    assert logic.scramble(4, 12) != [0, 1, 2, 3]


# -------------------------------------------------- answers on the page
def test_debug_the_path_does_not_mark_the_broken_step():
    from kidsbook import blocks, config as C
    from kidsbook.density import Density
    from kidsbook.profiles import get_profile

    data = {"block": "debug-the-path", "heading": "Find the Wrong Step",
            "size": 4, "start": [0, 3], "goal": [3, 3], "bad_index": 1,
            "steps": ["up", "left", "right", "down"]}
    html = blocks.render_block(
        data, get_profile("4-6").scaled_for(C.get_trim("6x9")), Density())
    assert "arrow-step--bad" not in html


def test_debug_the_path_must_actually_be_broken():
    problems = logic.validate_block(
        {"block": "debug-the-path", "size": 4, "start": [0, 3],
         "goal": [3, 3], "bad_index": 0,
         "steps": ["right", "right", "right"]})
    assert any("already reaches the goal" in p for p in problems)


def test_debug_the_path_must_be_fixable_at_bad_index():
    problems = logic.validate_block(
        {"block": "debug-the-path", "size": 4, "start": [0, 0],
         "goal": [3, 3], "bad_index": 0, "steps": ["right", "right"]})
    assert any("cannot reach the goal" in p for p in problems)


def test_flowchart_no_longer_prints_its_own_answer():
    with pytest.raises(SchemaError):
        _validate({"block": "flowchart-fill", "heading": "Fill In the Step",
                   "steps": ["Start", "Wake up", "?", "School"],
                   "blank_index": 2, "answer_hint": "Get dressed"})


# ---------------------------------------------------------- sorting rules
def test_a_sort_needs_items_on_both_sides():
    problems = logic.validate_block(
        {"block": "sort-by-rule", "rule": "round things",
         "items": [{"icon": "circle", "fits": True},
                   {"icon": "star", "fits": True},
                   {"icon": "apple", "fits": True},
                   {"icon": "sun", "fits": True},
                   {"icon": "egg", "fits": True},
                   {"icon": "cherry", "fits": True}]})
    assert any("both sides" in p for p in problems)


def test_path_choice_needs_exactly_one_working_path():
    problems = logic.validate_block(
        {"block": "path-choice", "size": 4, "start": [0, 0], "goal": [2, 0],
         "path_a": ["right", "right"], "path_b": ["right", "right"]})
    assert any("exactly one" in p for p in problems)


# ------------------------------------------------------ pattern integrity
def test_what_comes_next_must_repeat():
    problems = logic.validate_block(
        {"block": "what-comes-next", "blanks": 1,
         "pattern": ["star", "heart", "apple", "bird", "cat"]})
    assert any("does not repeat" in p for p in problems)


# ------------------------------------------------- generated puzzle proofs
def test_generated_sudoku_has_exactly_one_solution():
    for seed in range(12):
        puzzle = logic.mini_sudoku(seed)["puzzle"]
        assert logic._sudoku4_solve(puzzle, limit=3) == 1


def test_generated_magic_square_adds_up():
    for seed in range(12):
        m = logic.magic_square(seed)
        g, total = m["grid"], m["total"]
        assert all(sum(r) == total for r in g)
        assert all(sum(g[r][c] for r in range(3)) == total for c in range(3))


def test_generated_logic_grid_has_one_solution():
    import itertools
    for seed in range(12):
        g = logic.logic_grid(seed, 3)
        alive = [p for p in itertools.permutations(range(3))
                 if all(p[i] != j for i, j in g["clues"])]
        assert alive == [tuple(g["truth"])]


def test_matrix_reasoning_answer_is_in_the_options():
    for seed in range(12):
        m = logic.matrix_puzzle(3, seed)
        assert m["options"][m["answer_option"]] == m["answer"]


# ------------------------------------------------------------- catalogue
def test_every_block_is_fully_described():
    from kidsbook import catalog
    assert catalog.selftest() == []


def test_every_block_has_a_field_contract():
    """The hole that produced the nonsense pages: thirty blocks the writing
    model was never given a contract for."""
    from kidsbook import content
    from kidsbook.profiles import ALL_BLOCKS
    from kidsbook.schema import BlockLimits
    contracts = content._contracts(BlockLimits())
    assert sorted(contracts) == sorted(ALL_BLOCKS)


# ---------------------------------------------------------------- typography
def test_code_breaker_symbols_stay_inside_the_interior_font():
    """Comic Neue covers Latin-1 and little else.

    A star or a heart in a `symbol` field does not print as a star: Chromium
    substitutes a fallback for that one glyph and embeds a second font in the
    interior, which shows up in the PDF and in KDP's font report.
    """
    with pytest.raises(SchemaError):
        _validate({"block": "code-breaker", "heading": "Secret Code",
                   "key": [{"symbol": "\u2605", "value": "C"},
                           {"symbol": "\u25cf", "value": "A"},
                           {"symbol": "+", "value": "T"}],
                   "answer": "CAT"})

    _validate({"block": "code-breaker", "heading": "Secret Code",
               "key": [{"symbol": "@", "value": "C"},
                       {"symbol": "#", "value": "A"},
                       {"symbol": "+", "value": "T"}],
               "answer": "CAT"})


def test_no_renderer_emits_a_glyph_comic_neue_lacks():
    """Guards the whole block set, not just the one field that broke."""
    import random
    import re

    from kidsbook import blocks as B, config as C, mock
    from kidsbook.density import Density
    from kidsbook.profiles import ALL_BLOCKS, PROFILES

    fonttools = pytest.importorskip("fontTools.ttLib")
    cmap = set(fonttools.TTFont(
        C.FONT_DIR / "ComicNeue-Regular.ttf").getBestCmap())

    rng = random.Random(4)
    profiles = {b: p.scaled_for(C.get_trim("6x9")) for b, p in PROFILES.items()}
    for name in ALL_BLOCKS:
        profile = next(p for p in profiles.values() if name in p.blocks)
        for i in range(4):
            html = B.render_block(mock._block(name, i, rng, "counting"),
                                  profile, Density())
            text = re.sub(r"<[^>]+>", " ", html)
            text = re.sub(r"&[a-z]+;", " ", text)
            missing = {c for c in text if ord(c) > 127 and ord(c) not in cmap}
            assert not missing, (
                f"{name} emits {sorted(missing)}, which pulls a second font "
                f"into the interior")
