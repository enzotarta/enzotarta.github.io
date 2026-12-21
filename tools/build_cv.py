#!/usr/bin/env python3
"""Build assets/pdf/cv.pdf from cv.md.

Strips the Jekyll YAML frontmatter, parses the markdown with mistune (3.x),
renders it to LaTeX through a custom renderer, splices the result into
tools/cv_template.tex at the __BODY__ marker, and runs pdflatex.
Before that it rewrites _data/cv_counts.yml, the supervision numbers and the
Ph.D. committees sentence that cv.md and llms.txt print (see write_counts).

Usage:  python3 tools/build_cv.py
"""

from __future__ import annotations
import csv
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import mistune
import yaml
from mistune.core import BaseRenderer

ROOT = Path(__file__).resolve().parent.parent
SRC_MD = ROOT / "cv.md"
TEMPLATE = ROOT / "tools" / "cv_template.tex"
BUILD_DIR = ROOT / "tools" / "build"
OUT_PDF = ROOT / "assets" / "pdf" / "cv.pdf"
TEAM_CSV = ROOT / "_data" / "team.csv"
COUNTS_YML = ROOT / "_data" / "cv_counts.yml"
# team.csv roles counted as Master's-level students
MASTERS_ROLES = {"Stage M2", "Stage M1", "PRIM project", "Research path student", "Free stage"}


_LATEX_REPL = {
    "\\": r"\textbackslash{}",
    "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}",
    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
}


def latex_escape(s: str) -> str:
    out = "".join(_LATEX_REPL.get(c, c) for c in s)
    return (out
            .replace("\u2014", "---").replace("\u2013", "--")
            .replace("“", "``").replace("”", "''")
            .replace("‘", "`").replace("’", "'")
            .replace("\u2026", r"\ldots{}"))


class LatexRenderer(BaseRenderer):
    NAME = "latex"

    def render_token(self, token, state):
        method = getattr(self, token["type"], None)
        if not method:
            return ""
        return method(token, state)

    def render_tokens(self, tokens, state):
        return "".join(self.render_token(t, state) for t in tokens)

    def render_children(self, token, state):
        children = token.get("children") or []
        return self.render_tokens(children, state)

    # --- inline ---
    def text(self, token, state):
        return latex_escape(token.get("raw", ""))

    def emphasis(self, token, state):
        return r"\textit{" + self.render_children(token, state) + "}"

    def strong(self, token, state):
        return r"\textbf{" + self.render_children(token, state) + "}"

    def link(self, token, state):
        url = token["attrs"]["url"]
        body = self.render_children(token, state)
        url_safe = url.replace("#", r"\#").replace("%", r"\%")
        return r"\href{" + url_safe + "}{" + body + "}"

    def codespan(self, token, state):
        return r"\texttt{" + latex_escape(token.get("raw", "")) + "}"

    def linebreak(self, token, state):
        return r"\\ "

    def softbreak(self, token, state):
        return " "

    def inline_html(self, token, state):
        return ""

    # --- blocks ---
    def paragraph(self, token, state):
        return self.render_children(token, state) + "\n\n"

    def heading(self, token, state):
        level = token["attrs"]["level"]
        body = self.render_children(token, state)
        body = re.sub(r"\s*\{#[^}]+\}\s*$", "", body)  # strip kramdown id
        if level == 1:
            return ""
        if level == 2:
            return f"\n\\cvsection{{{body}}}\n"
        return f"\n\\subsection*{{{body}}}\n"

    def block_text(self, token, state):
        return self.render_children(token, state)

    def block_code(self, token, state):
        return "\\begin{verbatim}\n" + token.get("raw", "") + "\n\\end{verbatim}\n"

    def block_quote(self, token, state):
        return "\\begin{quote}\n" + self.render_children(token, state) + "\\end{quote}\n"

    def block_html(self, token, state):
        return ""

    def thematic_break(self, token, state):
        return "\\par\\hrule\\par\n"

    def blank_line(self, token, state):
        return ""

    def list(self, token, state):
        env = "enumerate" if token.get("attrs", {}).get("ordered") else "itemize"
        body = self.render_children(token, state)
        return f"\\begin{{{env}}}\n{body}\\end{{{env}}}\n\n"

    def list_item(self, token, state):
        body = self.render_children(token, state).strip()
        return f"\\item {body}\n"

    # --- tables (2-col "title | date") ---
    def table(self, token, state):
        rows = []
        for child in token.get("children", []):
            if child["type"] in ("table_head", "table_body"):
                for tr in child.get("children", []):
                    cells = [self.render_children(td, state).strip()
                             for td in tr.get("children", [])]
                    rows.append((child["type"], cells))

        body = [r[1] for r in rows if r[0] == "table_body"]

        out = ["\\begin{cventries}"]
        for cells in body:
            if len(cells) == 1 or (len(cells) >= 2 and cells[-1] == ""):
                out.append(f"\\cvgroup{{{cells[0]}}}")
            else:
                left = cells[0]
                right = cells[-1]
                out.append(f"\\cventry{{{left}}}{{{right}}}")
        out.append("\\end{cventries}\n")
        return "\n".join(out)

    def table_head(self, token, state): return ""
    def table_body(self, token, state): return ""
    def table_row(self, token, state):  return ""
    def table_cell(self, token, state): return self.render_children(token, state)


def strip_frontmatter(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return text[end + 4 :].lstrip("\n")
    return text


def strip_kramdown_ids(text: str) -> str:
    # remove {#anchor} markers at end of heading lines (kramdown-only syntax)
    return re.sub(r"^(#+\s.+?)\s*\{#[\w-]+\}\s*$", r"\1", text, flags=re.M)


_SITE_DATA_TAG = re.compile(r"\{\{\s*site\.data\.([\w.]+)\s*(\|\s*size\s*)?\}\}")


def _load_data(path: Path):
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def resolve_site_data(text: str) -> str:
    """Substitute the {{ site.data.x.y }} (optionally `| size`) tags that Jekyll
    renders on the web page, reading the same files under _data/."""
    def lookup(m: re.Match) -> str:
        node, value = ROOT / "_data", None
        for part in m.group(1).split("."):
            if value is not None:
                value = value[part]
            elif (node / part).is_dir():
                node = node / part
            else:
                matches = [node / f"{part}{ext}" for ext in (".json", ".yml", ".yaml")]
                found = next((p for p in matches if p.exists()), None)
                if found is None:
                    raise SystemExit(f"cv.md: no data file for {m.group(0)}")
                value = _load_data(found)
        if m.group(2):
            value = len(value)
        return str(value)
    return _SITE_DATA_TAG.sub(lookup, text)


# --- supervision counts ------------------------------------------------------
# The Supervision sentence of cv.md (and llms.txt) reads its numbers from
# _data/cv_counts.yml, rewritten on every build: Ph.D. and postdoc numbers come
# from the lists printed in cv.md itself, the others from _data/team.csv. The
# sentence opening the Ph.D. Examination Committees section is written the same
# way, from the entries listed under it.

def _bullet_names(text: str, label: str, required: bool = True) -> list[str]:
    """Comma-separated names after '- **<label>** ...:' in cv.md."""
    m = re.search(r"^- \*\*" + re.escape(label) + r"\*\*[^:\n]*:(.*)$", text, flags=re.M)
    if m is None:
        if required:
            raise SystemExit(f"cv.md: no '- **{label}**: ...' list to count")
        return []
    return [n.strip() for n in m.group(1).split(",") if n.strip()]


def _table_rows(text: str, first_header: str) -> int:
    """Body rows of the markdown table whose first header cell is first_header."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.lstrip().startswith("|") and cells[0] == first_header:
            rows = 0
            for body in lines[i + 2:]:  # skip the header and the |:---| line
                if not body.lstrip().startswith("|"):
                    break
                rows += 1
            return rows
    raise SystemExit(f"cv.md: no table with a '{first_header}' column to count")


# Role as written in a committee entry -> name used in the sentence, in the
# order the sentence lists them. "... and jury president" may follow any role.
COMMITTEE_ROLES = {
    "thesis reviewer": "thesis reviewer",
    "thesis opponent": "faculty opponent",
    "examiner": "examiner",
    "committee member": "committee member",
}
PRESIDENT = " and jury president"

COUNTRIES = set("""
Albania|Algeria|Argentina|Armenia|Australia|Austria|Azerbaijan|Bangladesh|Belarus|Belgium
Bolivia|Brazil|Bulgaria|Cameroon|Canada|Chile|China|Colombia|Costa Rica|Croatia|Cuba|Cyprus
Czech Republic|Czechia|Denmark|Ecuador|Egypt|Estonia|Ethiopia|Finland|France|Georgia|Germany
Ghana|Greece|Hong Kong|Hungary|Iceland|India|Indonesia|Iran|Iraq|Ireland|Israel|Italy
Ivory Coast|Japan|Jordan|Kazakhstan|Kenya|Kuwait|Latvia|Lebanon|Liechtenstein|Lithuania
Luxembourg|Macau|Malaysia|Malta|Mexico|Moldova|Monaco|Montenegro|Morocco|Nepal|Netherlands
New Zealand|Nigeria|North Macedonia|Norway|Oman|Pakistan|Palestine|Peru|Philippines|Poland
Portugal|Qatar|Romania|Russia|Rwanda|San Marino|Saudi Arabia|Senegal|Serbia|Singapore
Slovakia|Slovenia|South Africa|South Korea|Spain|Sri Lanka|Sweden|Switzerland|Taiwan
Thailand|Tunisia|Turkey|Uganda|Ukraine|United Arab Emirates|United Kingdom|United States
Uruguay|Uzbekistan|Venezuela|Vietnam
""".strip().replace("\n", "|").split("|"))
COUNTRY_ALIASES = {"UK": "United Kingdom", "USA": "United States", "Korea": "South Korea",
                   "Czechia": "Czech Republic", "UAE": "United Arab Emirates",
                   "Türkiye": "Turkey", "The Netherlands": "Netherlands"}


def _in_words(n: int) -> str:
    small = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
             "fourteen fifteen sixteen seventeen eighteen nineteen").split()
    if n < 20:
        return small[n]
    if n > 99:
        return str(n)
    tens = "twenty thirty forty fifty sixty seventy eighty ninety".split()[n // 10 - 2]
    return tens + (f"-{small[n % 10]}" if n % 10 else "")


def committees_sentence(md_text: str) -> str:
    """Count the entries of the Ph.D. Examination Committees section, each written
    '- **Name**, *Title*. Role, University, Country, Date'."""
    section = re.search(r"^## Ph\.D\. Examination Committees[^\n]*\n(.*?)(?=^## |\Z)",
                        md_text, flags=re.M | re.S)
    entries = re.findall(r"^[-*] .*$", section.group(1), flags=re.M) if section else []
    if not entries:
        raise SystemExit("cv.md: no entry under '## Ph.D. Examination Committees' to count")

    total = dict.fromkeys(COMMITTEE_ROLES, 0)
    presidents = dict.fromkeys(COMMITTEE_ROLES, 0)
    countries = set()
    for entry in entries:
        m = re.match(r"[-*] \*\*.+?\*\*,\s*\*.+?\*\.\s*([^,]+),\s*(.+)$", entry)
        if m is None:
            raise SystemExit("cv.md: committee entry not written '- **Name**, *Title*. Role, "
                             f"University, Country, Date':\n  {entry}")
        role = m.group(1).strip().lower()
        president = role.endswith(PRESIDENT)
        role = role.removesuffix(PRESIDENT)
        if role not in total:
            raise SystemExit(f"cv.md: unknown committee role '{m.group(1)}' (use one of: "
                             f"{', '.join(COMMITTEE_ROLES)}, optionally followed by "
                             f"'{PRESIDENT.strip()}'):\n  {entry}")
        total[role] += 1
        presidents[role] += president
        # "X, Sweden and Y, Finland": a joint thesis counts for both countries.
        places = [p.strip() for p in re.split(r",| and ", m.group(2))]
        found = {COUNTRY_ALIASES.get(p, p) for p in places} & COUNTRIES
        if not found:
            raise SystemExit("cv.md: no known country in this committee entry (check the "
                             f"spelling or add it to COUNTRIES in tools/build_cv.py):\n  {entry}")
        countries |= found

    parts = []
    for role, label in COMMITTEE_ROLES.items():
        n, p = total[role], presidents[role]
        if n:
            part = f"{_in_words(n)} as {label}"
            if p == n:
                part += PRESIDENT
            elif p:
                part += f" ({_in_words(p)} also as jury president)"
            parts.append(part)
    n, c = len(entries), len(countries)
    return (f"{_in_words(n).capitalize()} Ph.D. committee{'s' * (n > 1)} in {_in_words(c)} "
            f"countr{'ies' if c > 1 else 'y'}: {', '.join(parts)}.")


def write_counts(md_text: str) -> dict:
    with TEAM_CSV.open(encoding="utf-8") as f:
        team = list(csv.DictReader(f))
    counts = {
        "phd_graduates": _table_rows(md_text, "Ph.D. graduate"),
        "phd_in_progress": len(_bullet_names(md_text, "Ph.D. students in progress"))
        + len(_bullet_names(md_text, "Official thesis director", required=False)),
        "postdocs": len(_bullet_names(md_text, "Postdocs")),
        "research_engineers": sum(r["role"] == "Research Engineer" for r in team),
        "masters_students": sum(r["role"] in MASTERS_ROLES for r in team),
        "committees_sentence": committees_sentence(md_text),
    }
    COUNTS_YML.write_text(
        "# Generated by tools/build_cv.py from cv.md and _data/team.csv; do not edit.\n"
        + yaml.safe_dump(counts, sort_keys=False, width=1000),
        encoding="utf-8",
    )
    return counts


def render_latex_body(md_path: Path) -> str:
    raw = strip_kramdown_ids(strip_frontmatter(md_path.read_text(encoding="utf-8")))
    raw = resolve_site_data(raw)
    md = mistune.create_markdown(renderer=LatexRenderer(), plugins=["table"])
    return md(raw)


def run_pdflatex(tex_path: Path) -> None:
    for _ in range(2):
        proc = subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex_path.name],
            cwd=tex_path.parent,
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            sys.stderr.write(proc.stdout[-4000:] + "\n" + proc.stderr[-2000:] + "\n")
            raise SystemExit(f"pdflatex failed (exit {proc.returncode})")


def main() -> None:
    counts = write_counts(SRC_MD.read_text(encoding="utf-8"))
    print(f"Wrote {COUNTS_YML.relative_to(ROOT)}: {counts}")
    body = render_latex_body(SRC_MD)
    template = TEMPLATE.read_text(encoding="utf-8")
    if "__BODY__" not in template:
        raise SystemExit("Template missing __BODY__ marker")
    full = template.replace("__BODY__", body)

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    tex = BUILD_DIR / "cv.tex"
    tex.write_text(full, encoding="utf-8")

    run_pdflatex(tex)

    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(BUILD_DIR / "cv.pdf", OUT_PDF)
    print(f"Wrote {OUT_PDF.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
