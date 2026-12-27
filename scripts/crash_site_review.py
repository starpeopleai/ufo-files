"""Find passages for location review. Only reviewed reports become map markers."""
from collections import defaultdict
from html import escape
from math import isfinite
import re
from urllib.parse import quote

CRASH = re.compile(r"\b(?:crash(?:ed|es|ing)?|crash[- ]land(?:ed|ing)?)\b", re.I)
OBJECT = re.compile(r"\b(?:U\.?F\.?O\.?s?|UAPs?|flying (?:saucer|disc|disk)s?|alien (?:craft|ship)|unidentified (?:flying )?(?:craft|object))\b", re.I)
# A locative phrase, including unfamiliar names. Never resolve it to coordinates automatically.
PLACE = re.compile(r"\b(?i:in|at|near|outside|over|south of|north of|east of|west of)\s+(?:(?i:the|a)\s+)?([A-ZÀ-Þ][^\W\d_]*(?:[-’'][^\W\d_]+)*(?:\s+(?:(?:de|del|la|of|the)\s+)?[A-ZÀ-Þ][^\W\d_]*(?:[-’'][^\W\d_]+)*){0,4})")
NAMED_CRASH = re.compile(r"\b([A-ZÀ-Þ][^\W\d_]+(?:\s+[A-ZÀ-Þ][^\W\d_]+){0,3})\s+(?i:(?:UFO|UAP|flying saucer)\s+crash)\b")
ALIAS = re.compile(r"\b(?:[Tt]hat[’']s|[Aa]lso called|[Aa]lso known as)\s+(?:the\s+)?([A-ZÀ-Þ][^\W\d_]*(?:\s+[A-ZÀ-Þ][^\W\d_]*){0,3})")
AREA = re.compile(r"\b(?:region|area|forest|desert|mountains?|county|province|valley|range)\b", re.I)


def transcript_rows(lines):
    """Yield original file coordinates alongside each accepted transcript segment."""
    for number, line in enumerate(lines, 1):
        fields = line.rstrip("\r\n").split("\t", 2)
        if len(fields) != 3 or fields[0].lower() == "start":
            continue
        yield number, fields[0], fields[1], fields[2]


def find_mentions(segments):
    matches = []
    previous_places = set()
    for i, segment in enumerate(segments):
        if "crash" not in segment.lower():
            continue
        for hit in CRASH.finditer(segment):
            # Keep distant claims in a long OCR paragraph independent.
            left = max(0, hit.start() - 160)
            right = min(len(segment), hit.end() + 200)
            focus = segment[left:right]
            before = segments[i-1][-180:] if i and not left else ""
            after = " ".join(s[:220] for s in segments[i+1:i+3]) if right == len(segment) else ""
            passage = " ".join(filter(None, (before, focus, after)))
            # Resolve "Where was the crash?" against the immediately preceding
            # discussion. Do not attach every place in that discussion to the hit.
            location_text = focus
            if not PLACE.search(focus):
                location_text += " " + after
            places = list(dict.fromkeys(m[1].strip() for m in PLACE.finditer(location_text)
                                        if not OBJECT.fullmatch(m[1]) and m[1] != "I"))
            for named in NAMED_CRASH.finditer(focus):
                place = re.sub(r"^(?:The|At|Near|In) ", "", named[1])
                if place not in {"The", "A", "That", "This", "Another", "Reported", "Alleged"} and place not in places:
                    places.append(place)
            if not places:
                continue
            if not OBJECT.search(passage):
                lead = " ".join(segments[max(0, i-8):i])[-850:]
                if not (OBJECT.search(lead) and CRASH.search(lead)) and not previous_places.intersection(places):
                    continue
            if re.search(r"\bwhere\b", focus, re.I) and "?" in focus:
                places.extend(m[1] for m in ALIAS.finditer(after) if m[1] not in places)
            previous_places.update(places)
            record = dict(segment=i, places=places, passage=passage,
                          precision="Regional wording" if AREA.search(passage) else "Precision needs review")
            if not matches or record != matches[-1]:
                matches.append(record)
    return matches


def locate_passages(records, path, segment_ids, clean_text):
    """Only matching TSVs need a second, streamed pass for exact timestamps and links."""
    if path.suffix.lower() != ".tsv":
        for row in records:
            i = row["segment"]
            row["locator"] = f"Segment {segment_ids[i]}" if segment_ids else f"Passage {i+1}"
        return
    wanted = defaultdict(list)
    for row in records:
        wanted[row["segment"]].append(row)
    with path.open(encoding="utf-8", errors="replace") as stream:
        rows = (r for r in transcript_rows(stream) if clean_text(r[3]))
        for i, (line, start, _, _) in enumerate(rows):
            if i not in wanted:
                continue
            try:
                ms = float(start)
            except ValueError:
                ms = -1
            for row in wanted.pop(i):
                row["line"] = line
                if isfinite(ms) and ms >= 0:
                    h, rem = divmod(int(ms / 1000), 3600)
                    row["locator"] = f"{h}:{rem//60:02}:{rem%60:02}"
                else:
                    row["locator"] = f"Line {line}"
            if not wanted:
                break
    if wanted:
        raise ValueError(f"Transcript changed during crash-site review extraction: {path}")


def write_review(directory, records, repository, revision):
    """Publish small static pages that can be reviewed without loading the corpus."""
    directory.mkdir(exist_ok=True, parents=True)
    page_size = 100
    records.sort(key=lambda r: str(r.get("createdAt") or ""), reverse=True)
    total = len(records)
    pages = max(1, (total + page_size - 1) // page_size)
    def name(n):
        return "index.html" if n == 0 else f"page-{n+1}.html"
    expected = set()
    for n in range(pages):
        navigation = []
        for number, label in ((n-1, "Previous"), (n+1, "Next")):
            if 0 <= number < pages:
                navigation.append(f'<a href="{name(number)}">{label}</a>')
        nav = f'<nav>Page {n+1} of {pages} · ' + ' · '.join(['<a href="../../">Graph builder</a>', *navigation]) + '</nav>'
        body = []
        for row in records[n*page_size:(n+1)*page_size]:
            label = escape(f"{row['source']} · {row['title']} · {row['locator']}")
            if repository and revision:
                url = f"https://github.com/{quote(repository)}/blob/{quote(revision, safe='')}/{quote(row['path'])}"
                if 'line' in row:
                    url += f"#L{row['line']}"
                label = f'<a href="{escape(url, quote=True)}">{label}</a>'
            body.append(f"<article><h2>{escape(' · '.join(row['places']))}</h2><p>{label}</p>"
                        f"<p>{escape(row['passage'])}</p><small>{row['precision']}</small></article>")
        path = directory/name(n)
        path.write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                        '<title>Crash-site mentions for review</title><style>body{max-width:70ch;margin:2rem auto;padding:0 1rem;background:#faf9f4;color:#252620;font:1rem/1.5 system-ui}article{border-top:1px solid #ccc;padding:1rem 0}h2{font-size:1.15rem}a{color:#514879}</style>'
                        f'<main><h1>Crash-site mentions for review</h1><p>{total:,} passages. Review the location, object and speaker’s qualifications before adding a marker.</p>'
                        + nav + ''.join(body) + (nav if body else '') + '</main></html>\n', encoding="utf-8")
        expected.add(path)
    for path in directory.glob("page-*.html"):
        if path not in expected:
            path.unlink()
    return {"mentions": total, "path": "crash-site-review/index.html"}
