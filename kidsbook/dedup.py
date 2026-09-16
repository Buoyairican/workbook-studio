"""Cross-book deduplication gate.

Compares a book's prose against a persistent catalog of every published book.
Two gate points:

  check   — after plan + intro, before batch generation (cheap rejection)
  publish — on finished output, hard-block + catalog update

Metrics (all three reported on every run):

  LCR          longest common run of consecutive normalized words
  Containment  |A ∩ B| / min(|A|, |B|) on word 3-grams
  Jaccard      |A ∩ B| / |A ∪ B| on word 3-grams (informational)
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# ---------------------------------------------------------- normalization
NORM_VERSION = 1
NORM_RULES = (
    "v1: lowercase; collapse whitespace to single space; strip leading/"
    "trailing space; strip trailing characters in set .!?,;:"
)


def normalize(s: str) -> str:
    t = re.sub(r"\s+", " ", s.lower().strip())
    return t.rstrip(".!?,;:").strip()


def words(s: str) -> list[str]:
    return normalize(s).split()


def word_ngrams(text: str, n: int = 3) -> set[str]:
    w = words(text)
    return {" ".join(w[i : i + n]) for i in range(len(w) - n + 1)}


# ------------------------------------------------------------- metrics
def longest_common_run(a: list[str], b: list[str]) -> tuple[int, str]:
    best = 0
    best_start = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while (
                i + k < len(a)
                and j + k < len(b)
                and a[i + k] == b[j + k]
            ):
                k += 1
            if k > best:
                best = k
                best_start = i
    matched = " ".join(a[best_start : best_start + best]) if best else ""
    return best, matched


def containment(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


# ------------------------------------------- thresholds (provisional)
INTRO_LCR_FAIL = 7
INTRO_CONTAINMENT_FAIL = 0.30
HEADING_EXACT_WARN_RATIO = 0.15
HEADING_EXACT_FAIL_RATIO = 0.40
INSTRUCTION_EXACT_WARN = 10
INSTRUCTION_EXACT_FAIL = 15
DOC_JACCARD_FAIL = 0.08


# ---------------------------------------------------------- data types
@dataclass
class Finding:
    level: str          # "FAIL" or "WARN"
    bucket: str
    book_a: str
    book_b: str
    message: str
    lcr: int | None = None
    containment_score: float | None = None
    jaccard_score: float | None = None

    def line(self) -> str:
        scores = []
        if self.lcr is not None:
            scores.append(f"LCR={self.lcr}")
        if self.containment_score is not None:
            scores.append(f"containment={self.containment_score:.4f}")
        if self.jaccard_score is not None:
            scores.append(f"jaccard={self.jaccard_score:.4f}")
        score_str = f" ({', '.join(scores)})" if scores else ""
        return (
            f"[{self.level:4s}] {self.bucket}: "
            f"{self.book_a} \u2194 {self.book_b}{score_str}\n"
            f"       {self.message}"
        )


@dataclass
class BookEntry:
    added: str
    niche: str
    intro_paragraphs: list[str]
    section_titles: list[str]
    headings: list[str]
    instructions: list[str]
    explains: list[str]

    def to_dict(self) -> dict:
        return {
            "added": self.added,
            "niche": self.niche,
            "intro_paragraphs": self.intro_paragraphs,
            "section_titles": self.section_titles,
            "headings": self.headings,
            "instructions": self.instructions,
            "explains": self.explains,
        }

    @classmethod
    def from_dict(cls, d: dict) -> BookEntry:
        return cls(
            added=d["added"],
            niche=d["niche"],
            intro_paragraphs=d.get("intro_paragraphs", []),
            section_titles=d.get("section_titles", []),
            headings=d.get("headings", []),
            instructions=d.get("instructions", []),
            explains=d.get("explains", []),
        )


@dataclass
class Catalog:
    norm_version: int = NORM_VERSION
    recurring_phrases: list[str] = field(default_factory=list)
    books: dict[str, BookEntry] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Catalog:
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        stored = data.get("norm_version", 1)
        if stored != NORM_VERSION:
            raise ValueError(
                f"catalog norm_version is {stored}, current is {NORM_VERSION}"
                " \u2014 re-score or migrate before comparing"
            )
        books = {
            k: BookEntry.from_dict(v) for k, v in data.get("books", {}).items()
        }
        return cls(
            norm_version=data.get("norm_version", NORM_VERSION),
            recurring_phrases=data.get("recurring_phrases", []),
            books=books,
        )

    def save(self, path: Path) -> None:
        data = {
            "version": 1,
            "norm_version": self.norm_version,
            "norm_rules": NORM_RULES,
            "recurring_phrases": self.recurring_phrases,
            "books": {k: v.to_dict() for k, v in self.books.items()},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def add_book(self, key: str, entry: BookEntry) -> None:
        self.books[key] = entry
        self._refresh_recurring()

    def _refresh_recurring(self) -> None:
        freq: dict[str, int] = defaultdict(int)
        for entry in self.books.values():
            book_grams: set[str] = set()
            for text in (
                entry.intro_paragraphs
                + entry.headings
                + entry.instructions
                + entry.explains
            ):
                book_grams |= word_ngrams(text)
            for g in book_grams:
                freq[g] += 1
        self.recurring_phrases = sorted(
            g for g, c in freq.items() if c >= 2
        )


# ------------------------------------------------------- extraction
def extract_from_workspace(ws) -> BookEntry:
    meta = ws.meta
    plan = ws.load_plan()
    intro = ws.load_intro()

    headings: list[str] = []
    instructions: list[str] = []
    explains: list[str] = []

    for f in sorted(ws.content_dir.glob("batch-*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        for page in data["pages"]:
            for block in page["blocks"]:
                if "heading" in block:
                    headings.append(normalize(block["heading"]))
                if "instruction" in block:
                    instructions.append(normalize(block["instruction"]))
                if "body" in block:
                    explains.append(normalize(block["body"]))
                if "tip" in block:
                    explains.append(normalize(block["tip"]))

    return BookEntry(
        added=date.today().isoformat(),
        niche=meta["niche"],
        intro_paragraphs=[normalize(p) for p in intro["paragraphs"]],
        section_titles=[normalize(s["title"]) for s in plan["sections"]],
        headings=headings,
        instructions=instructions,
        explains=explains,
    )


def extract_early(ws) -> BookEntry:
    meta = ws.meta
    plan = ws.load_plan()
    intro = ws.load_intro()

    return BookEntry(
        added=date.today().isoformat(),
        niche=meta["niche"],
        intro_paragraphs=[normalize(p) for p in intro["paragraphs"]],
        section_titles=[normalize(s["title"]) for s in plan["sections"]],
        headings=[],
        instructions=[],
        explains=[],
    )


# ------------------------------------------------ cross-book checks
def _check_intros(
    cur: BookEntry, cur_key: str, other: BookEntry, other_key: str
) -> list[Finding]:
    findings: list[Finding] = []
    for i, pa in enumerate(cur.intro_paragraphs):
        for j, pb in enumerate(other.intro_paragraphs):
            wa, wb = words(pa), words(pb)
            lcr_val, lcr_text = longest_common_run(wa, wb)
            ng_a, ng_b = word_ngrams(pa), word_ngrams(pb)
            cont = containment(ng_a, ng_b)
            jac = jaccard(ng_a, ng_b)

            if lcr_val >= INTRO_LCR_FAIL:
                findings.append(Finding(
                    level="FAIL", bucket="intro",
                    book_a=cur_key, book_b=other_key,
                    message=(
                        f"para {i+1} \u2194 para {j+1}: "
                        f'{lcr_val} consecutive words: "{lcr_text}"'
                    ),
                    lcr=lcr_val,
                    containment_score=cont,
                    jaccard_score=jac,
                ))
            elif cont > INTRO_CONTAINMENT_FAIL:
                findings.append(Finding(
                    level="FAIL", bucket="intro",
                    book_a=cur_key, book_b=other_key,
                    message=f"para {i+1} \u2194 para {j+1}: high containment",
                    lcr=lcr_val,
                    containment_score=cont,
                    jaccard_score=jac,
                ))
    return findings


def _check_headings(
    cur: BookEntry, cur_key: str, other: BookEntry, other_key: str
) -> list[Finding]:
    findings: list[Finding] = []
    ha = set(cur.headings + cur.section_titles)
    hb = set(other.headings + other.section_titles)
    if not ha or not hb:
        return findings

    shared = ha & hb
    denom = max(len(ha), len(hb))
    ratio = len(shared) / denom if denom else 0

    if ratio >= HEADING_EXACT_FAIL_RATIO:
        sample = ", ".join(f'"{s}"' for s in sorted(shared)[:5])
        findings.append(Finding(
            level="FAIL", bucket="headings",
            book_a=cur_key, book_b=other_key,
            message=f"{len(shared)}/{denom} = {ratio:.1%} shared (e.g. {sample})",
        ))
    elif ratio >= HEADING_EXACT_WARN_RATIO:
        sample = ", ".join(f'"{s}"' for s in sorted(shared)[:5])
        findings.append(Finding(
            level="WARN", bucket="headings",
            book_a=cur_key, book_b=other_key,
            message=f"{len(shared)}/{denom} = {ratio:.1%} shared (e.g. {sample})",
        ))
    return findings


def _check_instructions(
    cur: BookEntry, cur_key: str, other: BookEntry, other_key: str
) -> list[Finding]:
    findings: list[Finding] = []
    if not cur.instructions or not other.instructions:
        return findings

    shared = set(cur.instructions) & set(other.instructions)
    n = len(shared)

    if n >= INSTRUCTION_EXACT_FAIL:
        sample = ", ".join(f'"{s}"' for s in sorted(shared)[:5])
        findings.append(Finding(
            level="FAIL", bucket="instructions",
            book_a=cur_key, book_b=other_key,
            message=f"{n} shared instruction lines (e.g. {sample})",
        ))
    elif n >= INSTRUCTION_EXACT_WARN:
        sample = ", ".join(f'"{s}"' for s in sorted(shared)[:5])
        findings.append(Finding(
            level="WARN", bucket="instructions",
            book_a=cur_key, book_b=other_key,
            message=f"{n} shared instruction lines (e.g. {sample})",
        ))
    return findings


def _check_doc_level(
    cur: BookEntry, cur_key: str, other: BookEntry, other_key: str
) -> list[Finding]:
    findings: list[Finding] = []
    all_a = " ".join(
        cur.intro_paragraphs + cur.headings + cur.instructions + cur.explains
    )
    all_b = " ".join(
        other.intro_paragraphs
        + other.headings
        + other.instructions
        + other.explains
    )

    ng_a = word_ngrams(all_a)
    ng_b = word_ngrams(all_b)
    jac = jaccard(ng_a, ng_b)

    if jac > DOC_JACCARD_FAIL:
        findings.append(Finding(
            level="FAIL", bucket="doc-level",
            book_a=cur_key, book_b=other_key,
            message="aggregate word 3-gram Jaccard too high",
            jaccard_score=jac,
        ))
    return findings


def check_cross(
    current: BookEntry,
    current_key: str,
    catalog: Catalog,
    *,
    early: bool = False,
) -> list[Finding]:
    findings: list[Finding] = []
    for other_key, other in catalog.books.items():
        if other_key == current_key:
            continue
        findings.extend(_check_intros(current, current_key, other, other_key))
        findings.extend(
            _check_headings(current, current_key, other, other_key)
        )
        if not early:
            findings.extend(
                _check_instructions(current, current_key, other, other_key)
            )
            findings.extend(
                _check_doc_level(current, current_key, other, other_key)
            )
    return findings


# ------------------------------------------------ intra-book checks
def check_intra(current: BookEntry, current_key: str) -> list[Finding]:
    findings: list[Finding] = []

    paras = current.intro_paragraphs
    for i in range(len(paras)):
        for j in range(i + 1, len(paras)):
            wa, wb = words(paras[i]), words(paras[j])
            lcr_val, lcr_text = longest_common_run(wa, wb)
            if lcr_val >= INTRO_LCR_FAIL:
                ng_a, ng_b = word_ngrams(paras[i]), word_ngrams(paras[j])
                findings.append(Finding(
                    level="FAIL", bucket="intro (self)",
                    book_a=current_key, book_b=current_key,
                    message=(
                        f"para {i+1} \u2194 para {j+1}: "
                        f'{lcr_val} consecutive words: "{lcr_text}"'
                    ),
                    lcr=lcr_val,
                    containment_score=containment(ng_a, ng_b),
                    jaccard_score=jaccard(ng_a, ng_b),
                ))

    all_headings = current.headings + current.section_titles
    if all_headings:
        counts = Counter(all_headings)
        dupes = {h: c for h, c in counts.items() if c > 1}
        n_dupe = sum(c - 1 for c in dupes.values())
        ratio = n_dupe / len(all_headings) if all_headings else 0
        if ratio >= HEADING_EXACT_FAIL_RATIO:
            sample = ", ".join(
                f'"{h}" (\u00d7{c})' for h, c in sorted(dupes.items())[:5]
            )
            findings.append(Finding(
                level="FAIL", bucket="headings (self)",
                book_a=current_key, book_b=current_key,
                message=(
                    f"{n_dupe}/{len(all_headings)} = {ratio:.1%} "
                    f"duplicate headings (e.g. {sample})"
                ),
            ))
        elif ratio >= HEADING_EXACT_WARN_RATIO:
            sample = ", ".join(
                f'"{h}" (\u00d7{c})' for h, c in sorted(dupes.items())[:5]
            )
            findings.append(Finding(
                level="WARN", bucket="headings (self)",
                book_a=current_key, book_b=current_key,
                message=(
                    f"{n_dupe}/{len(all_headings)} = {ratio:.1%} "
                    f"duplicate headings (e.g. {sample})"
                ),
            ))

    if current.instructions:
        counts = Counter(current.instructions)
        dupes = {h: c for h, c in counts.items() if c > 1}
        n_dupe = sum(c - 1 for c in dupes.values())
        if n_dupe >= INSTRUCTION_EXACT_FAIL:
            sample = ", ".join(
                f'"{h}" (\u00d7{c})' for h, c in sorted(dupes.items())[:5]
            )
            findings.append(Finding(
                level="FAIL", bucket="instructions (self)",
                book_a=current_key, book_b=current_key,
                message=f"{n_dupe} repeated instruction lines (e.g. {sample})",
            ))
        elif n_dupe >= INSTRUCTION_EXACT_WARN:
            sample = ", ".join(
                f'"{h}" (\u00d7{c})' for h, c in sorted(dupes.items())[:5]
            )
            findings.append(Finding(
                level="WARN", bucket="instructions (self)",
                book_a=current_key, book_b=current_key,
                message=f"{n_dupe} repeated instruction lines (e.g. {sample})",
            ))

    return findings


# ------------------------------------------------ baseline scoring
def score_text(
    paragraphs: list[str], catalog: Catalog
) -> list[dict]:
    normed = [normalize(p) for p in paragraphs]
    results: list[dict] = []
    for book_key, entry in catalog.books.items():
        pair_result: dict = {"book": book_key, "pairs": []}
        for i, pa in enumerate(normed):
            for j, pb in enumerate(entry.intro_paragraphs):
                wa, wb = words(pa), words(pb)
                lcr_val, lcr_text = longest_common_run(wa, wb)
                ng_a, ng_b = word_ngrams(pa), word_ngrams(pb)
                cont = containment(ng_a, ng_b)
                jac = jaccard(ng_a, ng_b)
                pair_result["pairs"].append({
                    "ref_para": i + 1,
                    "catalog_para": j + 1,
                    "lcr": lcr_val,
                    "lcr_text": lcr_text,
                    "containment": round(cont, 4),
                    "jaccard": round(jac, 4),
                })
        pair_result["max_lcr"] = max(
            (p["lcr"] for p in pair_result["pairs"]), default=0
        )
        pair_result["max_containment"] = max(
            (p["containment"] for p in pair_result["pairs"]), default=0.0
        )
        results.append(pair_result)
    return results


def score_headings(
    headings: list[str], catalog: Catalog
) -> list[dict]:
    normed = {normalize(h) for h in headings}
    results: list[dict] = []
    for book_key, entry in catalog.books.items():
        hb = set(entry.headings + entry.section_titles)
        shared = normed & hb
        denom = max(len(normed), len(hb)) if normed and hb else 0
        ratio = len(shared) / denom if denom else 0.0
        results.append({
            "book": book_key,
            "shared_count": len(shared),
            "denom": denom,
            "ratio": round(ratio, 4),
            "shared": sorted(shared)[:10],
        })
    return results


# ------------------------------------------------ plan summary for intro brief
def plan_summary(plan: dict) -> str:
    pages = plan.get("pages", [])
    sections = plan.get("sections", [])
    if not pages:
        return ""

    opening_skill = pages[0].get("skill", "unknown")
    closing_skill = pages[-1].get("skill", "unknown")

    section_sizes: list[tuple[str, int]] = []
    for i, sec in enumerate(sections):
        start = sec["first_page"]
        end = (
            sections[i + 1]["first_page"]
            if i + 1 < len(sections)
            else pages[-1]["page"] + 1
        )
        section_sizes.append((sec["title"], end - start))

    largest = (
        max(section_sizes, key=lambda x: x[1]) if section_sizes else ("", 0)
    )

    min_diff = pages[0].get("difficulty", 1)
    max_diff = pages[-1].get("difficulty", 5)

    lines = [
        f"- Opens with: {opening_skill}",
        f"- Builds to: {closing_skill}",
        f"- {len(sections)} sections, difficulty {min_diff} \u2192 {max_diff}",
        f'- Largest section: "{largest[0]}" ({largest[1]} pages)',
    ]
    if min_diff <= 1:
        lines.append("- No prerequisite \u2014 starts from scratch")

    return "\n".join(lines)


def banned_phrase_block(catalog: Catalog, limit: int = 30) -> str | None:
    if not catalog.recurring_phrases:
        return None
    phrases = catalog.recurring_phrases[:limit]
    return "\n".join(f"- {p}" for p in phrases)
