#!/usr/bin/env python3
"""Compile each team member's papers and news into _data/team_achievements.yml.

People in _data/team.csv are matched to the author lists of the published
papers in _data/publications/main.yml (preprints are left out) and to the
items of _data/news.csv. Names are compared as sets of words, ignoring
accents, case, punctuation and initials: "Muhammad Ali Salman" matches
"Muhammad Salman Ali", while "Le Trung Nguyen" does not match "Van-Tam Nguyen".
Other spellings of a name go in _data/team_aliases.yml.

A news item counts for a person when it names them and does not announce one
of their papers (those are already in their paper list).

For each person with at least one paper or news item, the output holds a
one-sentence summary, the paper list (newest first) and the news items.
The homepage shows them in the team pop-up and under each former member.

Usage:  python3 tools/build_team_achievements.py
"""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TEAM_CSV = ROOT / "_data" / "team.csv"
ALIASES_YML = ROOT / "_data" / "team_aliases.yml"
PAPERS_YML = ROOT / "_data" / "publications" / "main.yml"
NEWS_CSV = ROOT / "_data" / "news.csv"
OUT_YML = ROOT / "_data" / "team_achievements.yml"

# Short venue names; the first pattern that matches wins, so CVPR, ECCV and
# WACV come before ICCV, and ACM TOMM before IEEE TMM.
VENUES = [
    (r"Neural Information Processing Systems", "NeurIPS"),
    (r"International Conference on Learning Representations", "ICLR"),
    (r"Machine Learning and Knowledge Discovery", "ECML PKDD"),
    (r"International Conference on Machine Learning", "ICML"),
    (r"Computer Vision and Pattern Recognition", "CVPR"),
    (r"European Conference on Computer Vision", "ECCV"),
    (r"Winter Conference on Applications of Computer Vision", "WACV"),
    (r"International Conference on Computer Vision", "ICCV"),
    (r"AAAI Conference on Artificial Intelligence", "AAAI"),
    (r"British Machine Vision Conference", "BMVC"),
    (r"International Conference on Image Processing", "ICIP"),
    (r"Acoustics, Speech,? and Signal Processing", "ICASSP"),
    (r"Multimedia and Expo", "ICME"),
    (r"Visual Communications and Image Processing", "VCIP"),
    (r"Data Compression Conference", "DCC"),
    (r"International Conference on Pattern Recognition", "ICPR"),
    (r"Image Analysis and Processing", "ICIAP"),
    (r"International Joint Conference on Neural Networks", "IJCNN"),
    (r"International Conference on Artificial Neural Networks", "ICANN"),
    (r"European Workshop on Visual Information Processing", "EUVIP"),
    (r"Statistical Signal Processing Workshop", "SSP"),
    (r"Multimodal Interaction", "ICMI"),
    (r"Medical Imaging and Computer-Aided Diagnosis", "MICAD"),
    (r"Computer-Aided Design", "ICCAD"),
    (r"Trust, Security and Privacy", "TrustCom"),
    (r"INTERSPEECH", "Interspeech"),
    (r"CoLLAs", "CoLLAs"),
    (r"Transactions on Multimedia Computing", "ACM TOMM"),
    (r"Transactions on Multimedia", "IEEE TMM"),
    (r"Transactions on Circuits and Systems for Video Technology", "IEEE TCSVT"),
    (r"Transactions on Image Processing", "IEEE TIP"),
    (r"Transactions on Neural Networks and Learning Systems", "IEEE TNNLS"),
    (r"Transactions on Pattern Analysis and Machine Intelligence", "IEEE TPAMI"),
    (r"Transactions on Artificial Intelligence", "IEEE TAI"),
    (r"Transactions on Machine Learning Research", "TMLR"),
    (r"Journal of Machine Learning Research", "JMLR"),
]
# Conferences whose workshops are named after them ("CVPR Workshop")
HAS_WORKSHOPS = {"NeurIPS", "ICLR", "ICML", "CVPR", "ECCV", "WACV", "ICCV",
                 "AAAI", "ICIP", "ICASSP", "ICME"}
BADGE_NOTE = {"Oral": "oral", "Spotlight": "spotlight"}


def words(text: str) -> list[str]:
    """Lower-case ASCII words of two letters or more (initials dropped)."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [w for w in re.split(r"[^a-z]+", text) if len(w) > 1]


def name_key(name: str) -> frozenset[str]:
    return frozenset(words(name))


def short_venue(venue: str, year) -> str:
    for pattern, short in VENUES:
        if re.search(pattern, venue, re.IGNORECASE):
            if short in HAS_WORKSHOPS and re.search(r"workshop", venue, re.IGNORECASE):
                short += " Workshop"
            return f"{short} {year}"
    venue = re.sub(r"^(proceedings of )?(the )?", "", venue.strip(), flags=re.IGNORECASE)
    return f"{venue} {year}"


def join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def summary(papers: list[dict]) -> str:
    """One sentence, e.g. "5 joint papers, all as first author, including an oral at ECCV 2024." """
    n = len(papers)
    first = sum(p["first_author"] for p in papers)
    orals = [p["venue"] for p in papers if p.get("badge") == "Oral"]
    spotlights = [p["venue"] for p in papers if p.get("badge") == "Spotlight"]
    parts = []
    if orals:
        parts.append(("an oral at " if len(orals) == 1 else "orals at ") + join(orals))
    if spotlights:
        parts.append(("a spotlight at " if len(spotlights) == 1 else "spotlights at ") + join(spotlights))
    parts += [f"the {p['badge']} at {p['venue']}" for p in papers
              if p.get("badge") and p["badge"] not in BADGE_NOTE]
    if n == 1:
        text = "One joint paper" + (" as first author" if first else "")
        return text + (": " + join(parts) if parts else "") + "."
    text = f"{n} joint papers"
    if first:
        text += ", all as first author" if first == n else f", {first} as first author"
    return text + (", including " + join(parts) if parts else "") + "."


def names_in(item_words: list[str], keys: set[frozenset[str]]) -> bool:
    """True if some name appears in the text as consecutive words, in any order."""
    for key in keys:
        size = len(key)
        if size and any(frozenset(item_words[i:i + size]) == key
                        for i in range(len(item_words) - size + 1)):
            return True
    return False


def build() -> dict:
    team = list(csv.DictReader(TEAM_CSV.open(encoding="utf-8")))
    aliases = yaml.safe_load(ALIASES_YML.read_text(encoding="utf-8")) if ALIASES_YML.exists() else {}
    papers = yaml.safe_load(PAPERS_YML.read_text(encoding="utf-8")) or []
    news = list(csv.DictReader(NEWS_CSV.open(encoding="utf-8")))
    news.sort(key=lambda n: n["date"], reverse=True)

    out = {}
    for member in team:
        name = member["name"].strip()
        keys = {name_key(name)} | {name_key(a) for a in (aliases or {}).get(name, [])}
        keys.discard(frozenset())
        mine = []
        for p in papers:
            authors = p.get("authors") or []
            if not any(name_key(a) in keys for a in authors):
                continue
            entry = {"title": p["title"], "url": p.get("url") or "",
                     "venue": short_venue(p.get("venue") or "", p.get("year") or ""),
                     "first_author": name_key(authors[0]) in keys}
            if p.get("badge"):
                entry["badge"] = p["badge"]
                entry["note"] = BADGE_NOTE.get(p["badge"], p["badge"])
            mine.append(entry)
        titles = [" ".join(words(p["title"])) for p in mine]
        items = []
        for n in news:
            item_words = words(n["text"])
            if not names_in(item_words, keys):
                continue
            joined = " " + " ".join(item_words) + " "
            if any(t and f" {t} " in joined for t in titles):
                continue        # announces one of their papers: already listed
            items.append({"date": n["date"], "text": n["text"]})
        if not mine and not items:
            continue
        record = {}
        if mine:
            record["summary"] = summary(mine)
            record["papers"] = [{k: v for k, v in e.items() if k not in ("first_author", "badge")}
                                for e in mine]
        if items:
            record["news"] = items
        out[name] = record
    return out


def main() -> None:
    data = build()
    text = ("# Generated by tools/build_team_achievements.py from _data/team.csv,\n"
            "# _data/team_aliases.yml, _data/publications/main.yml and _data/news.csv.\n"
            "# Do not edit: change those files instead.\n"
            + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000))
    if not OUT_YML.exists() or OUT_YML.read_text(encoding="utf-8") != text:
        OUT_YML.write_text(text, encoding="utf-8")
    people = len(data)
    papers = sum(len(r.get("papers", [])) for r in data.values())
    print(f"Wrote {OUT_YML.relative_to(ROOT)}: {people} people, {papers} paper entries")


if __name__ == "__main__":
    main()
