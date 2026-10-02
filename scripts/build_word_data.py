"""Build workbook_studio/word_data/words.tsv.gz from SCOWL (levels 10-70) and CMUdict.

Download SCOWL 2020.12.07 (http://wordlist.aspell.net/, unpacked as scowl-2020.12.07)
and cmudict.dict (https://github.com/cmusphinx/cmudict) into one folder, then run
    python scripts/build_word_data.py <that folder> workbook_studio/word_data/words.tsv.gz
"""
import gzip, re, sys
from pathlib import Path

here = Path(sys.argv[1]); out = Path(sys.argv[2])
final = here / "scowl-2020.12.07" / "final"
families = ("english-words", "american-words", "british-words", "canadian-words",
            "australian-words", "english-contractions")
levels = {}
for path in sorted(final.iterdir()):
    family, _, level = path.name.rpartition(".")
    if family not in families or not level.isdigit() or int(level) > 70:
        continue
    for line in path.read_text(encoding="latin-1").splitlines():
        word = line.strip()
        if not word or word != word.lower() or word.endswith("'s"):
            continue
        levels[word] = min(levels.get(word, 99), int(level))

sounds = {}
for line in (here / "cmudict.dict").read_text(encoding="utf-8").splitlines():
    line = line.split("#")[0].strip()
    if not line:
        continue
    head, _, pron = line.partition(" ")
    word = re.sub(r"\(\d+\)$", "", head)
    if word in levels:
        sounds.setdefault(word, []).append(pron.strip())

rows = [f"{word}\t{levels[word]}\t{'|'.join(sounds.get(word, []))}" for word in sorted(levels)]
out.parent.mkdir(parents=True, exist_ok=True)
with gzip.GzipFile(out, "wb", mtime=0) as stream:
    stream.write(("\n".join(rows) + "\n").encode("utf-8"))
print(len(rows), "words,", sum(1 for w in levels if w in sounds), "with sounds,", out.stat().st_size, "bytes")
