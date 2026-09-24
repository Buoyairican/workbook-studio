"""Measure the V2 block size of every classic block and record it.

For each of the original engine's blocks this starts at the size that holds
the height the classic engine measured for it (``kidsbook.budget``), tries
larger sizes and then smaller ones, and keeps the first size whose print proof
(``GuidedManager._proof_block_package``) passes at one reader age or more.  The result is ``workbook_studio/classic_sizes.json``, which
``classic_blocks.classic_package`` reads.

    python -B scripts/classic_sizes.py            # write the file
    python -B scripts/classic_sizes.py --check    # fail if it is out of date
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kidsbook import config as C  # noqa: E402
from kidsbook.budget import block_min_in  # noqa: E402
from workbook_studio.block_packages import validate_block_package  # noqa: E402
from workbook_studio.format_v2_layout import CURRENT_LAYOUT_REVISION, slot_grid_in  # noqa: E402
from workbook_studio.classic_blocks import CLASSIC_IDS, SIZES_FILE, classic_package  # noqa: E402
from workbook_studio.guided_manager import GuidedManager  # noqa: E402
from workbook_studio.models import StudioError  # noqa: E402


SIZES = ("one_fifth", "one_third", "full")


def preferred(block_id: str) -> str:
    """The smallest size whose slot holds the height the classic engine measured.

    Starting from the smallest size that merely passes squeezes big graphics
    (mazes, grids, spinners) into a strip; the classic engine's own measured
    natural height (``kidsbook.budget``) says how much room the activity wants.
    """
    natural = block_min_in(block_id, C.get_trim("6x9"))
    _, grid = slot_grid_in("6x9", CURRENT_LAYOUT_REVISION)
    for size, units in (("one_fifth", 3), ("one_third", 5)):
        if grid * units / 15 >= natural * 0.85:
            return size
    return "full"


def measure(block_id: str) -> tuple[str, str | None, str]:
    last = ""
    start = SIZES.index(preferred(block_id))
    # The preferred size first, then larger, then (if the activity is sparse) smaller.
    for size in SIZES[start:] + tuple(reversed(SIZES[:start])):
        try:
            package = validate_block_package(classic_package(block_id, size))
            report = GuidedManager._proof_block_package(package)
            return block_id, size, ", ".join(report["age_bands"])
        except StudioError as exc:
            last = "; ".join(exc.details[:2]) or exc.message
        except Exception as exc:          # a classic block that cannot become a package
            return block_id, None, f"{type(exc).__name__}: {exc}"
    return block_id, None, last


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    with ProcessPoolExecutor(args.jobs) as pool:
        results = list(pool.map(measure, CLASSIC_IDS))
    sizes = {block_id: size for block_id, size, _ in results if size}
    for block_id, size, note in results:
        print(f"{block_id:24} {size or 'NOT AVAILABLE':10} {note}")
    text = json.dumps(sizes, indent=2, sort_keys=True) + "\n"
    if args.check:
        current = SIZES_FILE.read_text(encoding="utf-8") if SIZES_FILE.exists() else ""
        if current != text:
            print("classic_sizes.json is out of date; run scripts/classic_sizes.py")
            return 1
        return 0
    SIZES_FILE.write_text(text, encoding="utf-8")
    print(f"{len(sizes)} of {len(CLASSIC_IDS)} classic blocks sized")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
