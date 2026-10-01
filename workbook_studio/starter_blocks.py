"""Studio starter blocks: ready-made Workbook Block Packages for grades 1-8.

Each starter is an ordinary Block Lab package (schema 2) with a Studio shell,
built from the Studio components in ``block_components``.  Installing them
goes through the same validation and every-age print proof as a package
pasted into Block Lab, so a starter is never trusted more than a user block.
The benchmark books (``scripts/benchmark_formats.py``) are made from them.
"""
from __future__ import annotations

import copy
from typing import Any


def _text(maximum: int, minimum: int = 1) -> dict:
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


def _array(items: dict, minimum: int, maximum: int) -> dict:
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def _integer(minimum: int, maximum: int) -> dict:
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _package(identifier: str, label: str, size: str, subject: str, properties: dict,
             layout: dict, fixtures: tuple[dict, dict, dict], *, icon: str, prompt: str,
             answer: dict | None = None, assertions: list | None = None) -> dict:
    minimum, normal, maximum = fixtures
    return {
        "schema_version": 2, "kind": "workbook-block", "id": identifier, "version": 1,
        "label": label, "order": 10, "size": size,
        "content_prompt": f"{prompt} Subject: {subject}.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
            "additionalProperties": False, "required": ["instruction", *properties],
            "properties": {"instruction": _text(60, 3), **properties},
        },
        "assets": {"icons": [{"id": icon, "version": 1}], "fonts": []},
        "shell": {"instruction": "instruction", "icon": icon},
        "layout": layout,
        "rules": {"answer": answer or {"type": "open_response", "text": "Answers will vary."},
                  "assertions": [{"type": "nonblank", "field": "instruction"},
                                 *(assertions or [])]},
        "fixtures": {
            "minimum": {"instruction": "Do it.", **minimum},
            "normal": {"instruction": "Read it, then write your answer.", **normal},
            "maximum": {"instruction": "Read each one carefully, then write your answer.",
                        **maximum},
        },
    }


def _stack(*children: dict, gap: str = "sm", align: str | None = None) -> dict:
    style = {"gap": gap}
    if align:
        style["align"] = align
    return {"type": "stack", "style": style, "children": list(children)}


def _say(source: str, **style: str) -> dict:
    node: dict[str, Any] = {"type": "text", "source": source}
    if style:
        node["style"] = style
    return node


CELL = {"type": "box", "style": {"border": "medium", "radius": "sm"},
        "children": [{"type": "spacer", "size": "xs"}]}
COUNT_ICONS = ["apple", "star", "fish", "flower", "heart", "bird", "cat", "dog", "sun", "leaf"]

STARTER_BLOCKS: list[dict] = [
    # --- early literacy ----------------------------------------------------------
    _package(
        "word-and-line", "Word and Line", "one_fifth", "any word practice",
        {"prompt": _text(12)},
        {"type": "row", "style": {"gap": "md", "align": "center"}, "children": [
            _say("prompt", font_size="heading", font_weight="bold"),
            {"type": "handwriting_rows", "count": 1}]},
        ({"prompt": "cat"}, {"prompt": "hat"}, {"prompt": "kite and hat"}),
        icon="pencil", prompt="One word or short phrase the child copies on the line."),
    _package(
        "sound-boxes", "Sound Boxes", "one_third", "phonics",
        {"word": _text(8), "sounds": _array(_text(3), 2, 5)},
        _stack(_say("word", font_size="heading", font_weight="bold"),
               {"type": "letter_boxes", "source": "sounds"},
               gap="md", align="center"),
        ({"word": "at", "sounds": ["a", "t"]}, {"word": "cat", "sounds": ["c", "a", "t"]},
         {"word": "splash", "sounds": ["s", "p", "l", "a", "sh"]}),
        icon="bell", prompt="A word and its sounds; the child writes one sound in each box."),
    _package(
        "trace-and-write", "Trace and Write", "one_third", "handwriting",
        {"trace": _text(9)},
        {"type": "handwriting_rows", "count": 2, "trace_source": "trace"},
        ({"trace": "a"}, {"trace": "cat cat"}, {"trace": "jump jump"}),
        icon="pencil", prompt="A short word or pair of words to trace, then write again."),
    _package(
        "letter-trace", "Letter Trace", "one_fifth", "handwriting",
        {"trace": _text(8)},
        {"type": "handwriting_rows", "count": 1, "trace_source": "trace"},
        ({"trace": "A"}, {"trace": "Aa Aa"}, {"trace": "Mm Mm Mm"}),
        icon="pencil", prompt="One letter, upper and lower case, repeated to trace."),
    _package(
        "missing-letter", "Missing Letter", "one_fifth", "phonics or spelling",
        {"word": _text(10), "answer": _text(3)},
        {"type": "row", "style": {"gap": "lg", "align": "center"},
         "children": [{"type": "sentence_frame", "source": "word",
                       "style": {"font_size": "heading", "font_weight": "bold"}},
                      {"type": "handwriting_rows", "count": 1}]},
        ({"word": "c___t", "answer": "a"}, {"word": "d___g", "answer": "o"},
         {"word": "str___ng", "answer": "o"}),
        icon="key", prompt="A word with ___ where one letter is missing, and that letter. The "
        "child fills the gap, then writes the whole word.",
        answer={"type": "field", "field": "answer"}),
    _package(
        "choice-question", "Choice Question", "one_fifth", "any subject",
        {"question": _text(60), "choices": _array(_text(14), 2, 3), "answer": _integer(0, 2)},
        _stack(_say("question"),
               {"type": "choice_list", "source": "choices", "columns": 3, "marker": "circle"}),
        ({"question": "Pick one.", "choices": ["a", "b"], "answer": 0},
         {"question": "Which word rhymes with cat?", "choices": ["hat", "dog", "sun"],
          "answer": 0},
         {"question": "Which word names a person, place, or thing in this sentence?",
          "choices": ["quickly", "beautiful", "the playground"], "answer": 2}),
        icon="check", prompt="A question with 2 to 4 short choices and the index of the answer.",
        answer={"type": "indexed_choice", "choices_field": "choices", "index_field": "answer"}),
    _package(
        "rhyme-match", "Rhyme Match", "one_third", "phonics or vocabulary",
        {"left": _array(_text(10), 3, 4), "right": _array(_text(10), 3, 4)},
        {"type": "match_columns", "left": "left", "right": "right"},
        ({"left": ["a", "b", "c"], "right": ["x", "y", "z"]},
         {"left": ["cat", "sun", "pig", "bed"], "right": ["red", "wig", "hat", "run"]},
         {"left": ["mountain", "rainbow", "snowflake", "blanket"],
          "right": ["fountain", "window", "mistake", "basket"]}),
        icon="sparkles", prompt="Words on the left and their shuffled rhymes on the right."),
    _package(
        "count-and-write", "Count and Write", "one_third", "early counting",
        {"thing": {"type": "string", "minLength": 1, "maxLength": 20, "enum": COUNT_ICONS},
         "count": _integer(1, 10)},
        {"type": "count_group", "source": "thing", "count_source": "count", "answer_box": True},
        ({"thing": "apple", "count": 1}, {"thing": "star", "count": 9},
         {"thing": "fish", "count": 10}),
        icon="star", prompt=f"One picture to count ({', '.join(COUNT_ICONS)}) and how many.",
        answer={"type": "field", "field": "count"}),
    # --- math ----------------------------------------------------------------------------
    _package(
        "problem-grid", "Problem Grid", "one_third", "arithmetic",
        {"problems": _array(_text(11), 3, 6)},
        {"type": "repeat", "source": "problems", "columns": 2, "style": {"gap": "md"},
         "template": {"type": "row", "style": {"gap": "sm", "align": "center",
                                                "justify": "center"}, "children": [
             {"type": "text", "source": "$item", "style": {"font_size": "label"}},
             {"type": "box", "style": {"border": "thin", "radius": "sm"},
              "children": [{"type": "spacer", "size": "sm"}]}]}},
        ({"problems": ["1 + 1 =", "2 + 1 =", "3 + 1 ="]},
         {"problems": ["4 + 5 =", "7 + 2 =", "6 + 6 =", "9 + 3 =", "8 + 5 =", "2 + 9 ="]},
         {"problems": ["3/4 + 5/8 =", "12 x 11 =", "144 / 12 =", "2.5 x 4 =",
                       "7/8 - 1/4 =", "15% of 8 ="]}),
        icon="star", prompt="Three to six short problems, each followed by an answer box."),
    _package(
        "number-line-hop", "Number Line Hop", "one_third", "addition and subtraction to 20",
        {"question": _text(80)},
        _stack(_say("question"),
               {"type": "number_line", "start": 0, "end": 20, "step": 1, "labels": "all"},
               {"type": "answer_box", "size": "sm", "label": "Answer"}, gap="md"),
        ({"question": "3 + 2"}, {"question": "Start at 6. Hop 5 more. Where do you land?"},
         {"question": "Start at 18. Hop back 7, then forward 4. Where do you land on the "
                      "number line?"}),
        icon="ruler", prompt="A hop question the child solves on a 0-20 number line."),
    _package(
        "fact-table", "Fact Table", "one_third", "math facts or data",
        {"header": _array(_text(10), 2, 6), "rows": _array(_array(_text(10, 0), 2, 6), 2, 5)},
        {"type": "table", "header_source": "header", "rows_source": "rows"},
        ({"header": ["x", "y"], "rows": [["1", ""], ["2", ""]]},
         {"header": ["+", "1", "2", "3", "4"],
          "rows": [["1", "2", "", "4", ""], ["2", "", "4", "", "6"], ["3", "4", "", "", "7"]]},
         {"header": ["Number", "x 10", "x 100", "x 1000", "/ 10", "/ 100"],
          "rows": [["45", "", "", "", "", ""], ["300", "", "", "", "", ""],
                   ["7.5", "", "", "", "", ""], ["1200", "", "", "", "", ""],
                   ["0.06", "", "", "", "", ""]]}),
        icon="ruler", prompt="A small table; leave a cell as an empty string for the child to "
                             "fill in."),
    _package(
        "place-value", "Place Value", "one_third", "place value",
        {"numbers": _array({"type": "array", "items": _text(8, 0), "minItems": 4,
                            "maxItems": 4}, 2, 4)},
        {"type": "table", "header_source": "places", "rows_source": "numbers"},
        ({"numbers": [["42", "", "", ""], ["7", "", "", ""]]},
         {"numbers": [["346", "", "", ""], ["508", "", "", ""], ["91", "", "", ""]]},
         {"numbers": [["806", "", "", ""], ["999", "", "", ""], ["150", "", "", ""],
                      ["701", "", "", ""]]}),
        icon="key", prompt="Numbers for the child to split into hundreds, tens and ones."),
    _package(
        "word-problem", "Word Problem", "one_third", "math reasoning",
        {"question": _text(110)},
        _stack(_say("question"), {"type": "draw_box", "label": "Show your work"},
               {"type": "answer_box", "size": "sm", "label": "Answer"}),
        ({"question": "2 + 2?"},
         {"question": "Mia has 7 shells. She finds 5 more. How many shells does she have now?"},
         {"question": "A ticket costs $4 more than a snack. Two tickets and one snack cost "
                      "$29. What does one ticket cost?"}),
        icon="lightbulb", prompt="A story problem; the child shows work, then writes the answer."),
    _package(
        "compare-numbers", "Compare Numbers", "one_third", "comparing numbers",
        {"pairs": _array(_text(16), 6, 6)},
        {"type": "repeat", "source": "pairs", "columns": 2, "style": {"gap": "lg"},
         "template": {"type": "sentence_frame", "source": "$item",
                      "style": {"font_size": "heading", "text_align": "center"}}},
        ({"pairs": ["3 ___ 5", "4 ___ 4", "9 ___ 2", "1 ___ 7", "6 ___ 6", "8 ___ 3"]},
         {"pairs": ["34 ___ 43", "70 ___ 17", "25 ___ 25", "61 ___ 59", "12 ___ 21",
                    "88 ___ 80"]},
         {"pairs": ["3/4 ___ 2/3", "0.45 ___ 0.405", "-12 ___ -21", "7/8 ___ 0.875",
                    "1,009 ___ 1,090", "-3.5 ___ -3.05"]}),
        icon="check", prompt="Six number pairs with ___ for <, > or =."),
    _package(
        "pattern-next", "What Comes Next", "one_fifth", "patterns and sequences",
        {"patterns": _array(_text(40), 2, 2), "answers": _array(_text(12), 2, 2)},
        {"type": "repeat", "source": "patterns", "columns": 1, "style": {"gap": "md"},
         "template": {"type": "sentence_frame", "source": "$item",
                      "style": {"font_size": "label", "text_align": "center"}}},
        ({"patterns": ["1, 2, ___", "5, 4, ___"], "answers": ["3", "3"]},
         {"patterns": ["2, 4, 6, 8, ___", "red, blue, red, blue, ___"],
          "answers": ["10", "red"]},
         {"patterns": ["1, 1, 2, 3, 5, 8, 13, ___, ___", "100, 81, 64, 49, 36, ___"],
          "answers": ["21, 34", "25"]}),
        icon="repeat", prompt="Two number or word patterns, each ending in ___, and their "
                              "answers.",
        answer={"type": "join", "field": "answers", "separator": "; "}),
    _package(
        "tell-the-time", "Tell the Time", "one_third", "telling time",
        {"clocks": _array({"type": "object", "additionalProperties": False,
                           "required": ["hour", "minute"],
                           "properties": {"hour": _integer(1, 12), "minute": _integer(0, 59)}},
                          2, 3),
         "answers": _array(_text(5, 4), 2, 3)},
        {"type": "repeat", "source": "clocks", "columns": 3, "style": {"gap": "md"},
         "template": {"type": "stack", "style": {"gap": "sm", "align": "center"}, "children": [
             {"type": "clock_face", "hour_source": "$item.hour",
              "minute_source": "$item.minute", "hands": True},
             {"type": "answer_box", "size": "sm"}]}},
        ({"clocks": [{"hour": 1, "minute": 0}, {"hour": 2, "minute": 0}],
          "answers": ["1:00", "2:00"]},
         {"clocks": [{"hour": 3, "minute": 0}, {"hour": 7, "minute": 30},
                     {"hour": 10, "minute": 15}], "answers": ["3:00", "7:30", "10:15"]},
         {"clocks": [{"hour": 12, "minute": 45}, {"hour": 11, "minute": 55},
                     {"hour": 9, "minute": 5}], "answers": ["12:45", "11:55", "9:05"]}),
        icon="clock", prompt="Two or three clock times (hour 1-12, minute 0-59, usually "
                             "o'clock, half past or quarter times) and each time written "
                             "as h:mm, in the same order.",
        answer={"type": "join", "field": "answers", "separator": ", "}),
    _package(
        "ten-frame-count", "Ten Frame Count", "one_third", "counting to 10",
        {"counts": _array(_integer(0, 10), 2, 2)},
        {"type": "repeat", "source": "counts", "columns": 2, "style": {"gap": "md"},
         "template": {"type": "stack", "style": {"gap": "sm", "align": "center"}, "children": [
             {"type": "ten_frame", "count_source": "$item"},
             {"type": "answer_box", "size": "sm"}]}},
        ({"counts": [1, 2]}, {"counts": [4, 7]}, {"counts": [9, 10]}),
        icon="star", prompt="Two numbers from 0 to 10 to show on ten frames; the "
                            "child writes each number.",
        answer={"type": "join", "field": "counts", "separator": ", "}),
    # --- grammar and writing ---------------------------------------------------------------
    _package(
        "word-sort", "Word Sort", "one_third", "grammar, phonics or science vocabulary",
        {"words": _array(_text(13), 4, 6), "groups": _array(_text(14), 2, 3)},
        _stack({"type": "word_bank", "source": "words", "label": "Word bank"},
               {"type": "sort_columns", "source": "groups", "lines": 2}),
        ({"words": ["cat", "run", "dog", "hop"], "groups": ["Nouns", "Verbs"]},
         {"words": ["dog", "jump", "tree", "sing", "ball", "swim"], "groups": ["Nouns", "Verbs"]},
         {"words": ["evaporation", "chlorophyll", "condensation", "stamen", "root",
                    "runoff"],
          "groups": ["Plant biology", "Water cycle", "Both"]}),
        icon="leaf", prompt="Words for the child to sort into 2 or 3 labelled groups."),
    _package(
        "fill-the-blank", "Fill the Blank", "one_third", "grammar or vocabulary",
        {"sentences": _array(_text(46), 2, 3), "words": _array(_text(12), 2, 3)},
        _stack({"type": "word_bank", "source": "words"},
               {"type": "repeat", "source": "sentences", "columns": 1, "style": {"gap": "md"},
                "template": {"type": "sentence_frame", "source": "$item",
                             "style": {"font_size": "label"}}}, gap="md"),
        ({"sentences": ["I ___.", "We ___."], "words": ["run", "sat"]},
         {"sentences": ["The dog ___ over the fence.", "Birds ___ in the tree."],
          "words": ["jumped", "sang", "wrote"]},
         {"sentences": ["After the storm ___, the sun came out.",
                        "The explorers ___ their trip at dawn.",
                        "They ___ the broken tent by the river."],
          "words": ["weakened", "resumed", "abandoned"]}),
        icon="pencil", prompt="Two or three sentences with ___ blanks and a small bank of "
                              "words to use."),
    _package(
        "short-answer", "Short Answer", "one_third", "any subject",
        {"question": _text(120)},
        _stack(_say("question"), {"type": "writing_lines", "count": 3, "line_style": "solid"}),
        ({"question": "Why?"},
         {"question": "What did Sam find at the park? Use a full sentence."},
         {"question": "Explain why the character changed her mind at the end, and give one "
                      "clue from the text that shows it."}),
        icon="pencil", prompt="One open question the child answers in full sentences."),
    _package(
        "writing-prompt", "Writing Prompt", "full", "creative or opinion writing",
        {"prompt": _text(160)},
        _stack(_say("prompt", font_size="label"),
               {"type": "writing_lines", "count": 10, "line_style": "solid"}, gap="md"),
        ({"prompt": "Write."},
         {"prompt": "Write about your favorite day of the year. What makes it special?"},
         {"prompt": "Should students have homework on weekends? Give your opinion, two "
                    "reasons, and an example for each reason. End with a conclusion."}),
        icon="book-open", prompt="A writing prompt for a full page of lines."),
    # --- reading ------------------------------------------------------------------------------
    _package(
        "reading-passage", "Reading Passage", "one_third", "reading comprehension",
        {"passage": _text(300, 160)},
        _stack(_say("passage", font_size="label")),
        ({"passage": "Sam went to the park. He took his dog, Max. Max saw a duck and ran to "
                     "the pond. The duck flew up into a tall tree. Sam laughed and called "
                     "Max to come back home."},
         {"passage": "Sam went to the park with his dog, Max. Max ran to the pond and barked "
                     "at a duck. The duck flew up into a tall oak tree. Sam laughed and threw "
                     "a stick for Max instead, and Max carried it all the way home."},
         {"passage": "The water cycle moves water between land, ocean and sky. Heat from the "
                     "sun turns water into vapor, which rises and cools into clouds. When the "
                     "droplets grow heavy they fall as rain or snow, and rivers carry the "
                     "water back to the sea."}),
        icon="book-open", prompt="A short passage for young readers, 160 to 300 characters "
                                 "(3 to 4 sentences)."),
    _package(
        "long-reading-passage", "Long Reading Passage", "one_third", "reading comprehension",
        {"passage": _text(560, 300)},
        _stack(_say("passage", font_size="label")),
        ({"passage": "The water cycle moves water between land, ocean and sky. Heat from the "
                     "sun turns water into vapor, which rises and cools into clouds. When the "
                     "droplets grow heavy they fall as rain or snow, and rivers carry the "
                     "water back to the sea. Then the sun warms the sea again, and the "
                     "whole journey starts over."},
         {"passage": "The water cycle moves water between land, ocean and sky. Heat from the "
                     "sun turns water into vapor, which rises and cools into clouds. When the "
                     "droplets grow heavy they fall as rain or snow, and rivers carry water "
                     "back to the sea, where the cycle begins again. Plants help too: they "
                     "pull water from the soil and release it through their leaves."},
         {"passage": "Nora found an old map folded inside a book in her grandfather's attic. "
                     "The paper was soft and yellow, and the ink had faded to brown. It showed "
                     "a path from the red barn to the creek, marked with three small stars "
                     "and a drawing of a crooked oak. Beside the last star someone had written "
                     "a single word: 'Wait.' Nora folded the map carefully, tucked it into her "
                     "pocket, and ran down the stairs to find her brother before supper."}),
        icon="book-open", prompt="A passage for older readers, 300 to 560 characters "
                                 "(4 to 6 sentences)."),
    _package(
        "vocabulary-match", "Vocabulary Match", "one_third", "vocabulary in any subject",
        {"terms": _array(_text(14), 3, 4), "meanings": _array(_text(28), 3, 4)},
        {"type": "match_columns", "left": "terms", "right": "meanings"},
        ({"terms": ["a", "b", "c"], "meanings": ["x", "y", "z"]},
         {"terms": ["big", "fast", "happy"], "meanings": ["glad", "large", "quick"]},
         {"terms": ["evaporation", "condensation", "precipitation", "transpiration"],
          "meanings": ["vapor cools into droplets", "plants release vapor",
                       "rain or snow falls", "liquid turns into vapor"]}),
        icon="sparkles", prompt="Three to five terms and their shuffled meanings to match."),
    _package(
        "sequence-events", "Put It in Order", "one_third", "reading or science sequences",
        {"events": _array(_text(44), 3, 4)},
        {"type": "repeat", "source": "events", "columns": 1, "style": {"gap": "sm"},
         "template": {"type": "row", "style": {"gap": "md", "align": "center"},
                      "children": [CELL, {"type": "text", "source": "$item"}]}},
        ({"events": ["a", "b", "c"]},
         {"events": ["Max barked at the duck.", "Sam went to the park.",
                     "The duck flew away.", "Sam threw a stick."]},
         {"events": ["Vapor cools and forms clouds in the sky.",
                     "The sun heats water in oceans and rivers.",
                     "Droplets grow heavy and fall as rain.",
                     "Water turns into vapor and rises up high."]}),
        icon="clock", prompt="Three to five events in shuffled order to number 1, 2, 3..."),
    _package(
        "true-or-false", "True or False", "one_third", "any subject",
        {"statements": _array({"type": "array", "items": _text(44, 0), "minItems": 2,
                               "maxItems": 2}, 2, 3)},
        {"type": "table", "header_source": "tf_header", "rows_source": "statements"},
        ({"statements": [["Fish swim.", ""], ["Cats fly.", ""]]},
         {"statements": [["The sun is a star.", ""], ["Spiders have six legs.", ""],
                         ["Water freezes at 0 C.", ""]]},
         {"statements": [["Plants give off oxygen in photosynthesis.", ""],
                         ["Condensation turns liquid into water vapor.", ""],
                         ["Most fresh water on Earth is frozen in ice.", ""]]}),
        icon="check", prompt="Two to four statements; the child writes T or F beside each."),
    # --- science, thinking, projects ------------------------------------------------------
    _package(
        "draw-and-write", "Draw and Write", "full", "any subject",
        {"prompt": _text(90)},
        _stack(_say("prompt", font_size="label"), {"type": "draw_box"},
               {"type": "writing_lines", "count": 3, "line_style": "solid"}, gap="md"),
        ({"prompt": "Draw it."},
         {"prompt": "Draw a cat in a hat. Then write about your picture."},
         {"prompt": "Draw the water cycle with arrows, then label each step and write what "
                    "happens at each one."}),
        icon="sun", prompt="A drawing prompt followed by a sentence to write."),
    _package(
        "compare-organizer", "Compare and Contrast", "one_third", "reading, science or history",
        {"groups": _array(_text(16), 2, 3)},
        {"type": "sort_columns", "source": "groups", "lines": 3},
        ({"groups": ["A", "B"]}, {"groups": ["Frogs", "Both", "Toads"]},
         {"groups": ["Ancient Rome", "Both empires", "Ancient Greece"]}),
        icon="lightbulb", prompt="Two or three headings for a compare-and-contrast organizer."),
    # --- dot grid ----------------------------------------------------------------
    _package(
        "draw-each-word", "Draw Each Word", "one_third", "phonics, vocabulary or any topic",
        {"words": _array(_text(9), 8, 8)},
        {"type": "dot_grid", "columns": 12, "rows": 8, "items": [
            {"kind": "box", "at": [6.5, 4.5], "width": 12, "height": 8},
            *({"kind": "line", "from": [x, 0.5], "to": [x, 8.5]} for x in (3.5, 6.5, 9.5)),
            {"kind": "line", "from": [0.5, 4.5], "to": [12.5, 4.5]},
            *({"kind": "text", "at": [2 + 3 * (index % 4), 1.25 + 4 * (index // 4)],
               "width": 2.5, "source": "words", "index": index} for index in range(8))]},
        ({"words": ["cat", "sun", "hat", "dog", "cup", "bed", "pen", "egg"]},
         {"words": ["name", "gate", "vase", "rake", "late", "same", "cake", "face"]},
         {"words": ["butterfly", "crocodile", "dinosaurs", "astronaut", "telescope",
                    "pineapple", "chocolate", "snowflake"]}),
        icon="pencil", prompt="Eight short words the child can draw, one for each cell of a "
        "table; the child draws a matching picture under each word."),
]

_TABLE_HEADERS = {
    "place-value": ("places", ["Number", "Hundreds", "Tens", "Ones"]),
    "true-or-false": ("tf_header", ["Statement", "T or F"]),
}
# The two table starters print fixed headings: add them as constant enums so
# the writing model cannot change them and the table still reads from content.
for _block in STARTER_BLOCKS:
    if _block["id"] in _TABLE_HEADERS:
        _field, _values = _TABLE_HEADERS[_block["id"]]
        _block["content_schema"]["properties"][_field] = {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 20, "enum": _values},
            "minItems": len(_values), "maxItems": len(_values)}
        _block["content_schema"]["required"].append(_field)
        for _fixture in _block["fixtures"].values():
            _fixture[_field] = list(_values)
        _block["content_prompt"] += f" Always set {_field} to {_values}."


# Every picture a counting block may show is a declared, exact icon dependency.
for _block in STARTER_BLOCKS:
    if _block["id"] == "count-and-write":
        _block["assets"]["icons"] = [{"id": icon, "version": 1}
                                     for icon in sorted({"star", *COUNT_ICONS})]


def starter_blocks() -> list[dict]:
    """Fresh copies of every starter package, in catalogue order."""
    return copy.deepcopy(STARTER_BLOCKS)
