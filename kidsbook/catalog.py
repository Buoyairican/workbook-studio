"""One record per block: what it teaches, when to use it, what fields it takes.

Before this module the block list lived in five places that could disagree:
`profiles.ALL_BLOCKS`, the renderer registry, the JSON schema, the height
table, and a hand-written contract dict in `content.py` that covered only the
first seventeen blocks. Thirty coding blocks were added to four of those five
and not to the contracts — so the writing model was handed a block name, no
field list and no description, and invented a page from the name alone. That
is where "Continue the Pattern / Follow the star-heart pattern path" over four
in-order arrows came from. It was never a model failure; the model was never
told what the block was.

`selftest()` now fails loudly if any block is missing from any of the five,
and it runs on import. A block that cannot be described cannot ship.

`domains` and `demand` are what makes block choice non-static: stage 0 hands
this catalogue to a model, which picks the working set for *this* niche
instead of the pipeline handing every 7-9 book all fifty blocks whether it is
about loops or long vowels.
"""
from __future__ import annotations

from dataclasses import dataclass

# Controlled vocabulary. `any` means the block carries any subject matter you
# put in it; the rest are the subjects a block is actually good at.
DOMAINS = ("any", "math", "literacy", "logic", "coding", "science",
           "motor", "life-skills")

FAMILIES = ("teaching", "practice", "puzzle", "reasoning", "coding",
            "creative", "motor", "review")


@dataclass(frozen=True)
class BlockSpec:
    name: str
    family: str
    domains: tuple[str, ...]
    demand: int              # 1 easiest .. 5 hardest, within its age band
    teaches: str             # one line, shown to the selector and the planner
    when: str                # when this block is the right choice
    avoid: str               # when it is the wrong one
    contract: str            # exact fields, shown to the writer in stage 2
    generated: bool = False  # the puzzle itself is built in code from `seed`

    def line(self) -> str:
        return (f"| `{self.name}` | {self.family} | "
                f"{', '.join(self.domains)} | {self.demand} | {self.teaches} |")


def _s(name, family, domains, demand, teaches, when, avoid, contract,
       generated=False) -> BlockSpec:
    return BlockSpec(name, family, tuple(domains), demand, teaches, when,
                     avoid, contract.strip(), generated)


SPECS: dict[str, BlockSpec] = {}


def _add(*specs: BlockSpec) -> None:
    for s in specs:
        SPECS[s.name] = s


# ============================================================ teaching + prose
_add(
    _s("explain", "teaching", ["any"], 2,
       "states a rule or idea in the child's own vocabulary",
       "the page introduces something the child has not met yet",
       "activity books, and any page that already has an example on it",
       "`explain` — heading, body (<=EXPLAIN chars), highlight?"),
    _s("example", "teaching", ["any"], 2,
       "walks one worked example step by step",
       "straight after an `explain`, or before the first practice of a skill",
       "when the skill has no steps to show",
       "`example` — heading, prompt?, steps (2-4 short strings), result?"),
    _s("tip-callout", "teaching", ["any"], 1,
       "one short reminder in a box",
       "as the light second block beside something heavy",
       "as the only teaching on a page — it is too small to carry one",
       "`tip-callout` — tip (<=220 chars), heading?, icon?"),
    _s("mini-review", "review", ["any"], 2,
       "recaps a section and asks the child to reflect on it",
       "roughly every ten pages of a teaching or reference book",
       "activity books, and two reviews close together",
       "`mini-review` — heading, recap, questions (exactly 2), badge?, "
       "answer_lines"),
    _s("celebrate-done", "review", ["any"], 1,
       "marks the end of a section with a badge",
       "the last page of a section in a book for under-sevens",
       "more than once every fifteen pages; it teaches nothing",
       "`celebrate-done` — message (<=160 chars), icon?"),
)

# ============================================================ core practice
_add(
    _s("problem-grid", "practice", ["math", "literacy", "any"], 2,
       "a grid of short questions with writing space",
       "drilling a skill that has already been explained",
       "when the questions need more than about forty characters each",
       "`problem-grid` — heading, instruction?, problems (4-PROBLEMS short "
       "strings), answer_lines (1-3)"),
    _s("count-objects", "practice", ["math"], 1,
       "counting a drawn group and writing the total",
       "early number work; `count` is exactly the answer the child writes",
       "any page where the answer is not a count of drawn objects",
       "`count-objects` — heading, instruction?, groups (1-GROUPS of {icon, "
       "count 1-20, label?})\n"
       "  The renderer draws exactly `count` objects, so `count` must equal "
       "the number the child is meant to write. Read your own label back and "
       "count it before you send."),
    _s("match-columns", "practice", ["any"], 2,
       "drawing lines between two lists",
       "pairing things: word to meaning, number to quantity, cause to effect",
       "when either side repeats an entry — two lines to one label has no answer",
       "`match-columns` — heading, instruction?, left (3-MATCH), right "
       "(3-MATCH)\n"
       "  Same length both sides, no repeats in either column."),
    _s("sequence-fill", "practice", ["math", "literacy"], 2,
       "filling gaps in a run of numbers, letters or words",
       "skip counting, alphabet order, days, any ordered series",
       "when the missing item is not forced by the ones around it",
       "`sequence-fill` — heading, instruction?, sequences (1-SEQ of {items}); "
       "a `null` item is a blank the child fills in"),
    _s("sort-boxes", "practice", ["any"], 2,
       "writing each item into one of two labelled boxes",
       "any two-way classification: even/odd, hard/soft, past/present",
       "when an item genuinely belongs in both boxes",
       "`sort-boxes` — heading, instruction?, left_label, right_label, items "
       "(4-SORT)"),
    _s("trace", "motor", ["motor", "literacy", "math"], 1,
       "pencil control over dashed guide text",
       "letter, number and shape formation for under-sevens",
       "any band above 4-6, where it reads as babyish",
       "`trace` — heading, instruction?, lines (1-TRACE of {text <=24 chars})\n"
       "  The renderer decides how many times each phrase repeats across the "
       "line. If the heading names five letters, send five lines."),
    _s("read-passage", "practice", ["literacy", "science", "any"], 3,
       "a short passage with comprehension questions",
       "reading books, and any subject that can carry a two-sentence story",
       "the 4-6 band, and pages that already carry a lot of words",
       "`read-passage` — heading, passage (<=PASSAGE chars), questions (2-3), "
       "answer_lines"),
    _s("draw-frame", "creative", ["any"], 1,
       "an empty framed box with a drawing instruction",
       "giving a busy page one open-ended, no-wrong-answer task",
       "more than a few times per book; it carries no skill on its own",
       "`draw-frame` — heading, instruction, frame_label?"),
    _s("build-a-story", "creative", ["literacy"], 3,
       "a fill-in-the-blanks story the child completes",
       "vocabulary and parts of speech, or a break in a long drill run",
       "when you want one correct answer — every blank here is the child's own",
       "`build-a-story` — heading, instruction?, template (<=500 chars), "
       "blanks (3-8 hint words)\n"
       "  `template` carries the literal characters `{}` at each blank, in "
       "order, exactly as many as there are entries in `blanks`. Each blank "
       "is a hint printed under the line (\"a silly animal\"), not an answer."),
    _s("spinner-choice", "practice", ["math", "any"], 2,
       "a paper spinner the child uses to pick a task",
       "adding replay value to a drill; it fills a page on its own",
       "pairing with any other tall block — it is the tallest in the set",
       "`spinner-choice` — heading, segments (4-8 of {icon, label <=24 chars}), "
       "prompt (<=160 chars), answer_lines?"),
)

# ============================================================ classic puzzles
_add(
    _s("maze-path", "puzzle", ["any"], 2,
       "a drawn maze from a start icon to an end icon",
       "a reward page, or a themed break between skill runs",
       "when you need the page to teach the book's skill",
       "`maze-path` — heading, goal (<=60 chars), size (5-9), start_icon?, "
       "end_icon?, seed?\n"
       "  The renderer draws and guarantees the maze. Never describe a path."),
    _s("spot-the-difference", "puzzle", ["any"], 2,
       "comparing two grids and circling what changed",
       "visual discrimination, and a light break page",
       "when `icon` and `alt_icon` are hard to tell apart in black and white",
       "`spot-the-difference` — heading, instruction?, icon, count (6-16), "
       "changed (1-4), alt_icon (a DIFFERENT icon from `icon`)"),
    _s("code-breaker", "puzzle", ["literacy", "logic"], 3,
       "decoding a word from a symbol key",
       "spelling, sight words, or a themed secret-message page",
       "when `answer` uses a letter the key does not define",
       "`code-breaker` — heading, instruction?, key (3-10 of {symbol: 1-3 "
       "typed ASCII characters, value <=3}), answer (<=20 chars), reveal?\n"
       "  Every character of `answer` must appear as a `value` in `key`.\n"
       "  `symbol` is typed characters only — @ # + = % / & ? and the like. "
       "Not a star, a heart or any other picture character: the interior "
       "font has no glyph for those, and one of them drags a whole second "
       "font into the printed book."),
    _s("word-search", "puzzle", ["literacy", "any"], 2,
       "finding themed words hidden in a letter grid",
       "vocabulary revision and end-of-section reward pages",
       "words longer than the grid, or more than eight of them",
       "`word-search` — heading, instruction?, words (4-8, letters only, "
       "3-9 chars each), size (8-12), seed\n"
       "  The renderer places every word across, down or diagonally and fills "
       "the rest with letters. If a word cannot be placed the page is "
       "rejected, so keep them short.",
       generated=True),
    _s("mirror-draw", "puzzle", ["motor", "math", "science"], 2,
       "drawing the mirror image of half a shape",
       "symmetry, and pencil control that is not letter formation",
       "the 10-12 band, where it is too easy to be interesting",
       "`mirror-draw` — heading, instruction?, size (5-8), seed\n"
       "  The renderer generates the left half and the mirror line.",
       generated=True),
)

# ============================================================ reasoning / IQ
_add(
    _s("odd-one-out", "reasoning", ["any", "logic"], 2,
       "spotting the item that breaks a rule",
       "visual discrimination and category work at any age",
       "when the odd item is not clearly different from the rest",
       "`odd-one-out` — heading, instruction?, rows (2-4 of {items (3-5 icon "
       "names), odd_index})\n"
       "  Every item except the one at `odd_index` must be the SAME icon. If "
       "all five differ there is no answer, and the page prints as a row of "
       "identical shapes.\n"
       "  Pick an odd icon with a clearly different OUTLINE from the rest, "
       "not just a different name. These print small, in black and white, "
       "with no colour to help: cat against dog is a hard page for the wrong "
       "reason, cat against star is a fair one."),
    _s("what-comes-next", "reasoning", ["any", "math", "logic"], 2,
       "continuing a repeating picture pattern",
       "pattern recognition, the foundation of both algebra and loops",
       "sequences that do not repeat — there is then no single right answer",
       "`what-comes-next` — heading, instruction?, pattern (4-8 icon names), "
       "blanks (1-2)\n"
       "  `pattern` must be a repeating unit of 2 or 3 icons repeated to "
       "length (star, heart, star, heart, ...). The renderer hides the last "
       "`blanks` of them."),
    _s("matrix-reasoning", "reasoning", ["logic", "any"], 4,
       "the classic IQ-test matrix: find the missing cell",
       "pure reasoning that needs no reading and no arithmetic",
       "the 4-6 band, which cannot yet hold two rules at once",
       "`matrix-reasoning` — heading, instruction?, symbols (3-4 DIFFERENT "
       "icon names), seed\n"
       "  The renderer builds a grid where each icon appears exactly once in "
       "every row and column, blanks the last cell, and prints four lettered "
       "options. You choose only the pictures and the seed.",
       generated=True),
    _s("analogy-pairs", "reasoning", ["any", "literacy", "logic"], 4,
       "A is to B as C is to what",
       "relational thinking in any subject — words, numbers or objects",
       "the 4-6 band, and analogies that hold on more than one relation",
       "`analogy-pairs` — heading, instruction?, questions (2-4 of {a, b, c, "
       "options (3-4 short strings), answer_index})\n"
       "  Exactly one option may fit the relation between `a` and `b`. The "
       "answer is never printed on the page."),
    _s("true-or-false", "reasoning", ["any", "science", "logic"], 2,
       "judging statements about what the book has taught",
       "checking understanding without asking for writing",
       "statements that are a matter of opinion",
       "`true-or-false` — heading, instruction?, statements (4-6 of {text "
       "<=90 chars, true})\n"
       "  Mix true and false statements. `true` is the answer key and is "
       "never printed."),
    _s("venn-sort", "reasoning", ["logic", "science", "any"], 4,
       "sorting into two overlapping groups",
       "teaching that a thing can be two things at once",
       "the 4-6 band; overlap is the part they cannot see yet",
       "`venn-sort` — heading, instruction?, left_label, right_label, items "
       "(5-8 of {text <=20 chars, region: left|right|both})\n"
       "  At least one item in each of the three regions, or a region prints "
       "empty."),
    _s("logic-grid", "reasoning", ["logic"], 5,
       "a deduction grid solved from negative clues",
       "the hardest reasoning page in the set, for 10-12 or strong 7-9",
       "anything under 9 years old",
       "`logic-grid` — heading, instruction?, category_names, category_things, "
       "names (3-4 short names), things (3-4 short nouns), seed\n"
       "  The renderer picks the solution and generates clues that are proven "
       "to give exactly one answer. You supply only the cast.",
       generated=True),
    _s("logic-story", "reasoning", ["logic", "literacy", "any"], 4,
       "a short scenario with questions that need inference, not recall",
       "reading books that want more than 'what colour was the hat'",
       "the 4-6 band, and any question answerable by copying a sentence",
       "`logic-story` — heading, passage (<=PASSAGE chars), questions (2-3), "
       "answers (one per question — the answer key, never printed), "
       "answer_lines?"),
)

# ============================================================ number puzzles
_add(
    _s("number-pyramid", "puzzle", ["math"], 3,
       "adding pairs upward through a pyramid",
       "addition fluency that does not look like another sum grid",
       "before the child can add two two-digit numbers",
       "`number-pyramid` — heading, instruction?, base (3-5 numbers, each "
       "1-20)\n"
       "  The renderer computes every cell above the base and prints them "
       "blank. Keep the base small: the top grows fast."),
    _s("magic-square", "puzzle", ["math", "logic"], 4,
       "filling a square so every row and column hits the same total",
       "addition plus a real constraint to reason about",
       "the 4-6 band",
       "`magic-square` — heading, instruction?, seed\n"
       "  Fully generated: the renderer picks the square, prints the target "
       "total, and blanks three or four recoverable cells.",
       generated=True),
    _s("mini-sudoku", "puzzle", ["logic", "math"], 4,
       "a 4x4 sudoku with a proven single solution",
       "constraint reasoning; works with digits or pictures",
       "the 4-6 band unless you set `symbols` to pictures",
       "`mini-sudoku` — heading, instruction?, symbols? (4 icon names — omit "
       "for digits 1-4), clues (5-10), seed\n"
       "  The renderer generates the grid and removes clues only while the "
       "puzzle still has exactly one solution.",
       generated=True),
    _s("symbol-equation", "puzzle", ["math", "logic"], 4,
       "picture algebra: two unknowns solved from two equations",
       "the first taste of algebra, years before the letters arrive",
       "the 4-6 band",
       "`symbol-equation` — heading, instruction?, icon_a, icon_b (two "
       "DIFFERENT icons), seed\n"
       "  The renderer picks values and prints the equations. Both icons "
       "must be easy to tell apart in black and white.",
       generated=True),
    _s("balance-scale", "puzzle", ["math", "science", "logic"], 3,
       "reading a balance to work out how many small ones equal one big one",
       "proportional reasoning and early multiplication",
       "when either icon is hard to count in a row",
       "`balance-scale` — heading, instruction?, icon_big, icon_small (two "
       "DIFFERENT icons), seed",
       generated=True),
    _s("function-machine", "puzzle", ["math", "logic"], 3,
       "a machine that changes each number by a hidden rule",
       "spotting a rule from examples — inference, not calculation",
       "rules that produce negatives or numbers over 200",
       "`function-machine` — heading, instruction?, op (add|subtract|multiply), "
       "value (1-10), inputs (3-5 different numbers), blanks (1-2), "
       "hide_rule?\n"
       "  The renderer computes the outputs and hides the last `blanks` of "
       "them. With `hide_rule` true the rule is hidden instead and the child "
       "works it out."),
    _s("count-and-compare", "practice", ["math"], 1,
       "counting two or three groups and circling the biggest",
       "the 4-6 band, where comparing is harder than counting",
       "groups whose counts are equal, or differ by only one at this age",
       "`count-and-compare` — heading, instruction?, groups (2-3 of {icon, "
       "count 1-12}) — every count different, every icon different"),
)

# ============================================================ coding: 4-6
_CODING_NOTE = (
    "\n  Grid coordinates are [column, row] with row 0 at the TOP, so `up` "
    "subtracts from the row. Every cell a character visits must stay inside "
    "the grid, and the pipeline rejects the page if it does not.")

_add(
    _s("sequence-cards", "coding", ["coding", "logic"], 3,
       "putting scrambled move cards into the order that reaches a goal",
       "the first idea of an algorithm: order changes the outcome",
       "fewer than three cards, or a goal the steps do not reach",
       "`sequence-cards` — heading, instruction?, size (3-5), start, goal, "
       "steps (3-4 directions IN THE CORRECT ORDER), character?\n"
       "  Send the steps in the RIGHT order. The renderer scrambles the cards "
       "on the page and prints an empty number box on each one, so the child "
       "does the ordering. `steps` must walk `start` to `goal` exactly."
       + _CODING_NOTE),
    _s("follow-the-arrows", "coding", ["coding", "math"], 2,
       "walking a character along arrows to find where it lands",
       "the core skill every other grid block builds on",
       "paths that leave the grid",
       "`follow-the-arrows` — heading, instruction?, size (3-5), start, steps "
       "(2-6 directions), character?" + _CODING_NOTE),
    _s("debug-the-path", "coding", ["coding", "logic"], 4,
       "finding the one wrong arrow in a path that misses the goal",
       "debugging, once the child can follow a path reliably",
       "paths that already reach the goal — there is then no bug",
       "`debug-the-path` — heading, instruction?, size (3-5), start, goal, "
       "steps (3-6 directions), bad_index, character?\n"
       "  The path as written must MISS the goal, and changing the single "
       "step at `bad_index` must be enough to reach it. The renderer does not "
       "mark the bad step — that is the answer." + _CODING_NOTE),
    _s("count-the-steps", "coding", ["coding", "math"], 2,
       "tallying how many moves go each way",
       "counting practice inside a coding book",
       "more than eight steps, which turns it into a chore",
       "`count-the-steps` — heading, instruction?, steps (2-8 directions), "
       "character?\n"
       "  The renderer prints a tally box per direction plus a total, so the "
       "page asks for four small answers, not one obvious one."),
    _s("same-or-different-path", "coding", ["coding", "logic"], 3,
       "deciding whether two routes end in the same place",
       "showing that different code can give the same result",
       "identical paths, which give the answer away",
       "`same-or-different-path` — heading, instruction?, size (3-5), start, "
       "path_a (2-5), path_b (2-5), character?\n"
       "  The renderer prints an empty grid with only the start marked — it "
       "never shades either route, because that is the answer."
       + _CODING_NOTE),
    _s("path-choice", "coding", ["coding", "logic"], 3,
       "picking which of two routes reaches the goal",
       "reading code for its result rather than running it step by step",
       "when both routes work, or neither does",
       "`path-choice` — heading, instruction?, size (3-5), start, goal, "
       "path_a, path_b, character?\n"
       "  Exactly one path must reach the goal." + _CODING_NOTE),
    _s("pattern-repeat", "coding", ["coding", "math", "logic"], 2,
       "continuing a repeating unit — a loop, before the word `loop`",
       "the page before you introduce loops",
       "units that use the same icon twice",
       "`pattern-repeat` — heading, instruction?, unit (2-3 DIFFERENT icons), "
       "repeats (2-5), blanks (1-3)\n"
       "  The renderer prints the unit `repeats` times and then `blanks` empty "
       "slots for the child to keep it going."),
    _s("loop-count", "coding", ["coding", "math"], 2,
       "counting the total when one action repeats",
       "introducing repetition as multiplication",
       "counts above six at this age",
       "`loop-count` — heading, instruction?, icon, action_label?, times "
       "(2-6), answer_lines?"),
    _s("sort-by-rule", "coding", ["coding", "logic", "science"], 3,
       "putting each picture in the yes or no bin",
       "conditions, and classification generally",
       "items that are all yes or all no",
       "`sort-by-rule` — heading, instruction?, rule (<=80 chars), items (6-10 "
       "of {icon, fits}), bin_yes?, bin_no?\n"
       "  Mix `fits` true and false, and use mostly different icons. `fits` is "
       "the answer key and is never printed."),
    _s("match-action-result", "coding", ["coding", "science", "life-skills"], 2,
       "linking an action to what it causes",
       "cause and effect, the intuition behind if/then",
       "rows that repeat a picture on either side",
       "`match-action-result` — heading, instruction?, pairs (3-5 of "
       "{action_icon, action_label?, result_icon, result_label?})\n"
       "  Every action icon and every result icon must be unique, or two "
       "lines are equally right."),
    _s("build-the-order", "coding", ["coding", "life-skills", "any"], 2,
       "numbering everyday steps into the right sequence",
       "algorithms with no grid: getting dressed, making toast",
       "steps whose order genuinely does not matter",
       "`build-the-order` — heading, instruction?, steps (3-4 of {icon, text "
       "<=40 chars}) — send them SCRAMBLED as they should be printed"),
    _s("maze-arrows", "coding", ["coding"], 2,
       "a maze the child solves and then writes as arrows",
       "connecting a drawn route to a written program",
       "pairing with another tall block; it fills a page alone",
       "`maze-arrows` — heading, instruction?, size (4-6), seed, character?"),
)

# ============================================================ coding: 7-12
_add(
    _s("command-sequence", "coding", ["coding"], 3,
       "running forward / turn-left / turn-right and reporting where it stops",
       "the step up from absolute arrows to a facing-relative robot",
       "programs that walk off the grid",
       "`command-sequence` — heading, instruction?, size (4-6), start, facing "
       "(up|down|left|right), commands (3-7), character?, answer_lines?\n"
       "  `facing` is required and the renderer draws it, because `forward` "
       "is meaningless without it." + _CODING_NOTE),
    _s("predict-output", "coding", ["coding"], 4,
       "predicting the end state without walking the grid",
       "after `command-sequence`, to push from tracing to predicting",
       "programs longer than six commands",
       "`predict-output` — heading, instruction?, size (4-6), start, facing, "
       "commands (3-6), character?" + _CODING_NOTE),
    _s("write-the-code", "coding", ["coding"], 4,
       "writing a program of your own to reach a goal",
       "the payoff page after a run of tracing pages",
       "when start and goal are the same cell",
       "`write-the-code` — heading, instruction?, size (4-6), start, "
       "goal_cell, facing, goal (<=60 chars, the words), character?, "
       "word_bank?\n"
       "  The renderer draws the goal on the grid, so `goal_cell` is required."
       + _CODING_NOTE),
    _s("loop-block", "coding", ["coding", "math"], 3,
       "counting how many commands a repeat block actually runs",
       "loops as multiplication",
       "an empty command list",
       "`loop-block` — heading, instruction?, times (2-6), commands (1-4), "
       "answer_lines?"),
    _s("nested-loop", "coding", ["coding", "math"], 4,
       "a loop inside a loop",
       "after `loop-block` is solid",
       "products under four, which are not worth two loops",
       "`nested-loop` — heading, instruction?, outer_times (2-4), inner_times "
       "(2-4), command, answer_lines?"),
    _s("debug-the-loop", "coding", ["coding", "logic"], 4,
       "finding why a loop does the wrong thing",
       "once loops are understood well enough to be broken",
       "early loop pages",
       "`debug-the-loop` — heading, instruction?, times (2-6), commands (1-4), "
       "answer_note (the answer key — never printed), answer_lines?"),
    _s("bug-hunt", "coding", ["coding", "logic"], 4,
       "finding the one command that stops a program reaching its goal",
       "debugging with a facing-relative robot",
       "programs that already work",
       "`bug-hunt` — heading, instruction?, size (4-6), start, facing, "
       "goal_cell, commands (3-7), bad_index, answer_note?\n"
       "  The program must MISS the goal, and swapping the command at "
       "`bad_index` must be enough to reach it. The bad command is not marked "
       "on the page." + _CODING_NOTE),
    _s("if-then-rule", "coding", ["coding", "logic", "science"], 3,
       "applying one IF/THEN rule to a tray of items",
       "introducing conditions",
       "items that all match or all fail",
       "`if-then-rule` — heading, instruction?, condition (<=60), then_action "
       "(<=60), items (5-8 of {icon, matches})\n"
       "  `matches` is the answer key. Mix true and false."),
    _s("condition-sort", "coding", ["coding", "logic"], 3,
       "routing items down the yes or no branch of a condition",
       "after `if-then-rule`, when branching is the point",
       "the same page as `sort-by-rule`; they are the same shape",
       "`condition-sort` — heading, instruction?, condition (<=60), items "
       "(6-10 of {icon, matches}), path_yes?, path_no?"),
    _s("flowchart-fill", "coding", ["coding", "logic", "life-skills"], 3,
       "choosing the missing step in a flowchart",
       "reading a process as a diagram",
       "when more than one option truly fits the gap",
       "`flowchart-fill` — heading, instruction?, steps (3-5 short strings), "
       "blank_index, options (3-4 short strings), answer_index\n"
       "  The child picks from `options`; the correct one is at "
       "`answer_index` and is never marked on the page."),
    _s("trace-the-flowchart", "coding", ["coding", "logic"], 3,
       "following a flowchart through a yes/no decision",
       "branching as a picture rather than as words",
       "charts with more than one decision at this age",
       "`trace-the-flowchart` — heading, instruction?, steps (2-4), decision "
       "(<=60), yes_path?, no_path?"),
    _s("algorithm-order", "coding", ["coding", "life-skills", "any"], 3,
       "numbering the written steps of a task into order",
       "algorithms in words, for children past picture cards",
       "steps whose order does not matter",
       "`algorithm-order` — heading, instruction?, goal (<=60), steps (3-5 "
       "<=50 chars) — send them SCRAMBLED"),
    _s("variable-box", "coding", ["coding", "math"], 4,
       "tracking one value as it is changed step by step",
       "variables, and mental arithmetic in disguise",
       "steps that take the value below zero",
       "`variable-box` — heading, instruction?, label (<=20), start_value "
       "(0-20), steps (2-5 of {op: add|subtract|multiply, value 1-10})\n"
       "  The renderer prints each step as words and computes the answer key, "
       "so no intermediate value may go below zero."),
    _s("compare-paths", "coding", ["coding", "logic"], 3,
       "deciding which of two programs is shorter or better",
       "efficiency, once both programs are readable",
       "programs of equal length",
       "`compare-paths` — heading, instruction?, goal (<=60), path_a (2-8), "
       "path_b (2-8), answer_lines?"),
    _s("code-review", "coding", ["coding", "logic"], 4,
       "judging whether a program reaches its goal",
       "a quick yes/no check between heavier pages",
       "when the program cannot be judged without a grid",
       "`code-review` — heading, instruction?, commands (3-6), reaches_goal, "
       "answer_note?\n"
       "  `reaches_goal` is the answer key and is never printed."),
)


# --------------------------------------------------------------- rendering
def contract(name: str, limits) -> str:
    """The stage-2 field contract, with the trim's real payload caps in it."""
    spec = SPECS[name]
    text = spec.contract
    for token, value in (
        ("EXPLAIN", limits.explain_max_chars),
        ("PROBLEMS", limits.problems_max),
        ("MATCH", limits.match_max),
        ("SEQ", limits.sequences_max),
        ("TRACE", limits.trace_lines_max),
        ("SORT", limits.sort_items_max),
        ("GROUPS", limits.count_groups_max),
        ("PASSAGE", limits.passage_max_chars),
    ):
        text = text.replace(token, str(value))
    return "- " + text


def selection_table(names: list[str], trim=None) -> str:
    """The catalogue as a markdown table, for the stage-0 selector."""
    from . import budget
    rows = []
    for n in names:
        s = SPECS[n]
        height = f"{budget.block_min_in(n, trim):.1f}in" if trim else "-"
        rows.append(f"| `{s.name}` | {s.family} | {', '.join(s.domains)} | "
                    f"{s.demand} | {height} | {s.teaches} | {s.when} | "
                    f"{s.avoid} |")
    return ("| block | family | good for | demand | height | teaches | "
            "use when | avoid when |\n|---|---|---|---|---|---|---|---|\n"
            + "\n".join(rows))


def planner_lines(names: list[str]) -> str:
    """A compact list for the stage-1 planner: name plus what it teaches."""
    return "\n".join(f"- `{n}` — {SPECS[n].teaches}" for n in names)


def by_domain(domain: str) -> list[str]:
    return [n for n, s in SPECS.items()
            if domain in s.domains or "any" in s.domains]


# ------------------------------------------------------------- consistency
def selftest() -> list[str]:
    """Every block must exist in every table that governs it."""
    from .profiles import ALL_BLOCKS
    from . import budget

    problems: list[str] = []
    catalogued = set(SPECS)
    declared = set(ALL_BLOCKS)

    for missing in sorted(declared - catalogued):
        problems.append(f"{missing!r} is in profiles.ALL_BLOCKS but has no "
                        f"catalog entry, so the writer would be given the "
                        f"block name and no field contract")
    for extra in sorted(catalogued - declared):
        problems.append(f"{extra!r} has a catalog entry but is not in "
                        f"profiles.ALL_BLOCKS, so no book can ever use it")
    for name, spec in SPECS.items():
        if spec.family not in FAMILIES:
            problems.append(f"{name!r}: unknown family {spec.family!r}")
        for d in spec.domains:
            if d not in DOMAINS:
                problems.append(f"{name!r}: unknown domain {d!r}")
        if not (1 <= spec.demand <= 5):
            problems.append(f"{name!r}: demand {spec.demand} out of range")
        if name not in budget.BLOCK_MIN_IN:
            problems.append(f"{name!r}: no height in budget.BLOCK_MIN_IN, so "
                            f"the planner cannot budget a page with it")
    return problems


def assert_consistent() -> None:
    problems = selftest()
    if problems:
        raise RuntimeError(
            "block catalog is inconsistent:\n"
            + "\n".join(f"  - {p}" for p in problems))


# Run on import. A block that exists in one table and not another is the
# failure mode this module was written for, and it is silent at runtime:
# the page renders, validates and prints, and only a human reading the book
# notices that it asks nothing.
assert_consistent()
