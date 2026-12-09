"""Generate the .bib files in publications/ from publications/publications.xlsx.

One row per publication. The "list" column says where it appears on the site
(paper, preprint, patent or dataset). Authors are separated by ";" (by ","
when the cell has no ";"). A BibTeX entry pasted in the "bibtex" column fills
every column that is left empty.
"""

from __future__ import annotations
import re
import unicodedata
from pathlib import Path

import bibtexparser
from bibtexparser.bparser import BibTexParser

LISTS = {"paper": "main", "preprint": "preprints", "patent": "patents", "dataset": "datasets"}
CORE = ["list", "year", "title", "authors", "venue", "type", "badge", "url", "doi", "key"]
EXTRA = ["pages", "volume", "number", "publisher", "organization", "month", "note",
         "editor", "address", "issn", "keywords", "venue_field"]
COLUMNS = CORE + EXTRA + ["bibtex"]

# Which BibTeX field holds the venue, by entry type (anything else: howpublished)
VENUE_FIELD = {"article": "journal", "inproceedings": "booktitle", "incollection": "booktitle",
               "inbook": "booktitle", "conference": "booktitle", "phdthesis": "school",
               "mastersthesis": "school", "techreport": "institution"}
DEFAULT_TYPE = {"patent": "misc", "dataset": "misc", "preprint": "article"}
HEADER = ("% Generated from publications.xlsx by tools/build_publications.py.\n"
          "% Edit the spreadsheet, not this file.\n\n")


def text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", " ", str(v)).strip()


def read_rows(path: Path) -> list[tuple[int, dict]]:
    from openpyxl import load_workbook
    ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [text(h).lower() for h in next(rows)]
    out = []
    for n, values in enumerate(rows, start=2):
        row = {h: text(v) for h, v in zip(header, values) if h in COLUMNS}
        if any(row.values()):
            out.append((n, row))
    return out


def parse_pasted(raw: str, n: int) -> tuple[str, str, dict]:
    parser = BibTexParser(common_strings=True)
    parser.ignore_nonstandard_types = False
    entries = bibtexparser.loads(raw, parser=parser).entries
    if len(entries) != 1:
        raise ValueError(f"row {n}: the bibtex cell must hold exactly one entry")
    e = dict(entries[0])
    return e.pop("ENTRYTYPE").lower(), e.pop("ID"), {k.lower(): text(v) for k, v in e.items()}


def split_authors(cell: str) -> list[str]:
    sep = ";" if ";" in cell else ","
    return [a.strip() for a in cell.split(sep) if a.strip()]


def make_key(authors: list[str], year: str, title: str, taken: set[str]) -> str:
    def ascii_word(s):
        s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z]", "", s.lower())
    last = ascii_word(authors[0].split(",")[0].split()[-1]) if authors else "anon"
    words = [ascii_word(w) for w in title.split()]
    first = next((w for w in words if len(w) > 3), words[0] if words else "x")
    key, i = f"{last}{year}{first}", 0
    while key in taken:
        i += 1
        key = f"{last}{year}{first}{chr(ord('a') + i)}"
    return key


def row_to_entry(n: int, row: dict, taken: set[str]) -> tuple[str, str]:
    lst = row.get("list", "").lower()
    if lst not in LISTS:
        raise ValueError(f"row {n}: list must be one of {', '.join(LISTS)}, not '{row.get('list', '')}'")

    typ, key, fields = "", "", {}
    if row.get("bibtex"):
        typ, key, fields = parse_pasted(row["bibtex"], n)

    if row.get("authors"):
        fields["author"] = " and ".join(split_authors(row["authors"]))
    for col, field in (("title", "title"), ("year", "year"), ("url", "url"), ("doi", "doi"),
                       ("badge", "badge")):
        if row.get(col):
            fields[field] = row[col]
    for col in EXTRA:
        if col != "venue_field" and row.get(col):
            fields[col] = row[col]

    typ = row.get("type", "").lower() or typ
    if not typ:
        venue = row.get("venue", "").lower()
        typ = DEFAULT_TYPE.get(lst) or ("article" if re.search(r"transactions|journal|letters", venue) else "inproceedings")
    if row.get("venue"):
        fields[row.get("venue_field") or VENUE_FIELD.get(typ, "howpublished")] = row["venue"]

    if not fields.get("title"):
        raise ValueError(f"row {n}: title is empty")
    key = row.get("key") or key or make_key(
        [a.strip() for a in fields.get("author", "").split(" and ") if a.strip()],
        fields.get("year", ""), fields["title"], taken)
    if key in taken:
        raise ValueError(f"row {n}: key '{key}' is used twice")
    taken.add(key)

    order = ["title", "author", *VENUE_FIELD.values(), "howpublished", "year"]
    names = [f for f in order if f in fields] + [f for f in fields if f not in order]
    body = ",\n".join(f"  {f} = {{{fields[f]}}}" for f in dict.fromkeys(names))
    return LISTS[lst], f"@{typ}{{{key},\n{body}\n}}\n"


def write_bibs(sheet: Path, out_dir: Path) -> dict[str, int]:
    """Write one .bib file per list; return the number of entries in each."""
    out = {name: [] for name in LISTS.values()}
    taken: set[str] = set()
    for n, row in read_rows(sheet):
        name, entry = row_to_entry(n, row, taken)
        out[name].append(entry)
    for name, entries in out.items():
        (out_dir / f"{name}.bib").write_text(HEADER + "\n".join(entries), encoding="utf-8")
    return {name: len(entries) for name, entries in out.items()}
