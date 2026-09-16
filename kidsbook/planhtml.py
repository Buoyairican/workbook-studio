"""plan.html — one screen showing what the pipeline decided.

There is no human approval gate, so a bad plan ships silently: a book with a
broken difficulty ramp still renders perfectly. This page is the mitigation.
It costs nothing and the pipeline never waits for anyone to read it.
"""
from __future__ import annotations

from html import escape

from .fit import FitReport

CSS = """
:root{--ink:#111;--soft:#666;--line:#dcdcdc;--warn:#8a4b00;--warnbg:#fff4e2}
*{box-sizing:border-box}
body{margin:0;padding:2.2rem 2rem 4rem;font:15px/1.55 ui-sans-serif,system-ui,
  -apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:#fafafa}
h1{font-size:1.5rem;margin:0 0 .2rem}
.sub{color:var(--soft);margin-bottom:1.4rem}
.meta{display:flex;flex-wrap:wrap;gap:.5rem 1.6rem;margin-bottom:1.4rem;
  padding:.9rem 1.1rem;background:#fff;border:1px solid var(--line);border-radius:10px}
.meta div{font-size:.9rem}.meta b{display:block;color:var(--soft);font-weight:600;
  font-size:.72rem;letter-spacing:.06em;text-transform:uppercase}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);
  border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:.5rem .7rem;border-bottom:1px solid var(--line);
  font-size:.88rem;vertical-align:top}
th{background:#f3f3f3;font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;
  color:var(--soft)}
tr:last-child td{border-bottom:none}
td.n{font-variant-numeric:tabular-nums;color:var(--soft);width:3.2rem}
code{background:#f1f1f1;border-radius:4px;padding:.05rem .3rem;font-size:.82rem}
.ramp{display:inline-block;height:.55rem;background:var(--ink);border-radius:2px;
  vertical-align:middle}
.sec{background:#f7f7f7;font-weight:600}
.warn{background:var(--warnbg);color:var(--warn)}
.notice{margin:1.2rem 0;padding:.8rem 1rem;border-radius:8px;background:var(--warnbg);
  color:var(--warn);border:1px solid #f0d9b5;font-size:.9rem}
"""


def render(plan: dict, meta: dict, fit_report: FitReport | None = None) -> str:
    e = lambda x: escape(str(x), quote=False)  # noqa: E731
    sections = {s["first_page"]: s["title"] for s in plan.get("sections", [])}
    adjusted = fit_report.adjusted if fit_report else {}
    unfitted = set(fit_report.unfitted) if fit_report else set()

    rows = []
    for entry in plan["pages"]:
        n = entry["page"]
        if n in sections:
            rows.append(f'<tr class="sec"><td class="n"></td>'
                        f'<td colspan="4">{e(sections[n])}</td></tr>')
        note = adjusted.get(n, "")
        cls = ' class="warn"' if n in unfitted else ""
        rows.append(
            f"<tr{cls}><td class=\"n\">{n}</td>"
            f'<td><code>{e(" + ".join(entry["blocks"]))}</code></td>'
            f'<td>{e(entry["skill"])}<br><span style="color:#666">'
            f'{e(entry["brief"])}</span></td>'
            f'<td><span class="ramp" style="width:{entry["difficulty"] * 12}px"></span> '
            f'{entry["difficulty"]}</td>'
            f"<td>{e(note)}</td></tr>"
        )

    notice = ""
    if fit_report and fit_report.unfitted:
        notice = (f'<div class="notice">{len(fit_report.unfitted)} page(s) reached the '
                  f"bottom of the density ladder and may still be clipped: "
                  f"{sorted(fit_report.unfitted)}. Highlighted below.</div>")

    meta_html = "".join(f"<div><b>{e(k)}</b>{e(v)}</div>" for k, v in meta.items())
    fit_line = fit_report.summary() if fit_report else "not fitted"

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Plan — {e(meta.get('title', ''))}</title><style>{CSS}</style></head><body>
<h1>{e(meta.get('title', ''))}</h1>
<div class="sub">{e(plan.get('book_type', ''))} book &middot; age band
{e(plan.get('age_band', ''))} &middot; {len(plan['pages'])} content pages &middot;
TOC titled &ldquo;{e(plan.get('toc_title', ''))}&rdquo;</div>
<div class="meta">{meta_html}<div><b>fitting</b>{e(fit_line)}</div></div>
{notice}
<table><thead><tr><th></th><th>blocks</th><th>skill / brief</th>
<th>difficulty</th><th>density</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
</body></html>"""
