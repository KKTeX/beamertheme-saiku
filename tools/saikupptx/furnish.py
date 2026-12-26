"""What a deck made in PowerPoint has beside its shapes: sections, a theme,
slide number fields and speaker notes."""

import colorsys
import re
import uuid
from collections import Counter
from copy import deepcopy

from lxml import etree as ET

from .common import NS, add, q
from .flow import ROOM
from .fonts import CJK

SECTIONS = "{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"
SPACE = uuid.UUID("7d0b2a52-6b8f-4c39-9d1e-0f5e3c1a7b26")


def guid(*key):
    """The same source gives the same file."""
    return "{" + str(uuid.uuid5(SPACE, "/".join(map(str, key)))).upper() + "}"


def sections(deck, toc):
    """The top level of the PDF outline becomes PowerPoint sections."""
    starts = {}
    for level, title, page, *_ in toc:
        if level == 1 and 1 <= page <= len(deck.slides) and title.strip():
            starts.setdefault(page - 1, re.sub(r"\s+", " ", title).strip()[:120])
    if not starts:
        return 0
    if 0 not in starts:
        starts[0] = "冒頭"
    root = deck.part._element
    listing = root.find(q("extLst"))
    if listing is None:
        listing = add(root, "extLst")
    ext = add(listing, "ext", uri=SECTIONS)
    outline = ET.SubElement(ext, q("p14:sectionLst"), nsmap={"p14": NS["p14"]})
    ids = [entry.get("id") for entry in root.find(q("sldIdLst"))]
    entries = sorted(starts.items())
    for n, (start, title) in enumerate(entries):
        stop = entries[n + 1][0] if n + 1 < len(entries) else len(ids)
        section = add(outline, "p14:section", name=title, id=guid("section", n, title))
        members = add(section, "p14:sldIdLst")
        for ident in ids[start:stop]:
            add(members, "p14:sldId", id=ident)
    return len(entries)


def resection(root):
    """Keep every slide in a section after slides were added, moved or removed."""
    outline = root.find(".//" + q("p14:sectionLst"))
    if outline is None:
        return
    lists = [section.find(q("p14:sldIdLst")) for section in outline]
    lists = [add(section, "p14:sldIdLst") if found is None else found for found, section in zip(lists, outline)]
    home = {node.get("id"): n for n, members in enumerate(lists) for node in members}
    for members in lists:
        members[:] = []
    current = 0
    for entry in root.find(q("sldIdLst")):
        current = max(current, home.get(entry.get("id"), current))
        add(lists[current], "p14:sldId", id=entry.get("id"))


def census(deck):
    """Colours and typefaces in use, weighted by the amount of text or shapes."""
    ink, paper, paint = Counter(), Counter(), Counter()
    faces = {(where, script): Counter() for where in ("major", "minor") for script in ("latin", "ea")}
    for slide in deck.slides:
        root = slide._element
        ground = root.find("p:cSld/p:bg/p:bgPr/a:solidFill/a:srgbClr", NS)
        paper[ground.get("val") if ground is not None else "FFFFFF"] += 1
        for shape in root.iter(q("sp"), q("cxnSp")):
            fill = shape.find("p:spPr/a:solidFill/a:srgbClr", NS)
            line = shape.find("p:spPr/a:ln/a:solidFill/a:srgbClr", NS)
            for node in (fill, line):
                if node is not None and node.find(q("a:alpha")) is None:
                    paint[node.get("val")] += 1
            where = "major" if shape.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None else "minor"
            for run in shape.iter(q("a:r")):
                props, text = run.find(q("a:rPr")), run.findtext(q("a:t")) or ""
                if props is None:
                    continue
                tone = props.find("a:solidFill/a:srgbClr", NS)
                if tone is not None:
                    ink[tone.get("val")] += len(text)
                face = props.find(q("a:latin"))
                if face is None or re.match(r"TeX |Math |Vertical |[a-z][a-z0-9]{3} ", face.get("typeface")):
                    continue
                for char in text:
                    if CJK.match(char):
                        faces[where, "ea"][face.get("typeface")] += 1
                    elif char.isalnum():
                        faces[where, "latin"][face.get("typeface")] += 1
    return ink, paper, paint, faces


def hls(value):
    return colorsys.rgb_to_hls(*(c / 255 for c in bytes.fromhex(value)))


def theme(deck):
    """New text boxes and shapes match the slides, and the palette offers their colours."""
    ink, paper, paint, faces = census(deck)
    if not ink and not paint:
        return
    part = next(
        rel.target_part for rel in deck.slide_masters[0].part.rels.values() if rel.reltype.endswith("/theme")
    )
    root = ET.fromstring(part.blob)
    ground = paper.most_common(1)[0][0]
    text = next((c for c, _ in ink.most_common() if abs(hls(c)[1] - hls(ground)[1]) > 0.35), None)
    text = text or ("000000" if hls(ground)[1] > 0.5 else "FFFFFF")
    colors = {"dk1": text, "lt1": ground}
    accents = []
    for value, _ in (ink + Counter({c: 3 * n for c, n in paint.items()})).most_common():
        _, light, vivid = hls(value)
        if value in (text, ground) or not 0.08 < light < 0.92 or vivid < 0.12:
            continue
        if all(sum(abs(a - b) for a, b in zip(bytes.fromhex(value), bytes.fromhex(old))) > 48 for old in accents):
            accents.append(value)
    colors.update({f"accent{n}": value for n, value in enumerate(accents[:6], 1)})
    scheme = root.find(".//" + q("a:clrScheme"))
    scheme.set("name", "saiku")
    for name, value in colors.items():
        slot = scheme.find(q("a:" + name))
        slot[:] = []
        add(slot, "a:srgbClr", val=value)
    fonts = root.find(".//" + q("a:fontScheme"))
    fonts.set("name", "saiku")
    for (where, script), count in faces.items():
        count = count or faces["minor" if where == "major" else "major", script]
        if count:
            fonts.find(q(f"a:{where}Font")).find(q("a:" + script)).set("typeface", count.most_common(1)[0][0])
    part._blob = ET.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


NUMBER = re.compile(r"(\s*)([1-9]\d*)(\s*(?:[/／|｜].*)?)", re.DOTALL)


def line_up(found):
    """9 and 10 share an edge or a centre. Say so, for slides that change places."""
    rows = {}
    for place, _, run, _, shape in found:
        aligned = shape.find(".//" + q("a:pPr"))
        if aligned is not None and aligned.get("algn") in ("l", "ctr", "r") and len(shape.findall(".//" + q("a:p"))) == 1:
            rows.setdefault(place, []).append((shape, aligned, int(run.find(q("a:rPr")).get("sz", 1000)) * 127))
    for row in rows.values():
        spans = []
        for shape, aligned, size in row:
            frame = shape.find("p:spPr/a:xfrm", NS)
            left, wide = int(frame.find(q("a:off")).get("x")), int(frame.find(q("a:ext")).get("cx"))
            room = max(0, wide - (wide - ROOM[1] * size) / (1 + ROOM[0]))
            kind = aligned.get("algn")
            left += {"ctr": room / 2, "r": room}.get(kind, 0)
            spans.append((left, left + wide - room, wide))
        size = row[0][2]
        spread = {
            "l": max(s[0] for s in spans) - min(s[0] for s in spans),
            "ctr": (max(s[0] + s[1] for s in spans) - min(s[0] + s[1] for s in spans)) / 2,
            "r": max(s[1] for s in spans) - min(s[1] for s in spans),
        }
        kind = min(("l", "r", "ctr"), key=spread.get)
        if spread[kind] > 0.12 * size:
            continue
        wide = max(s[2] for s in spans)
        for (shape, aligned, _), (left, right, _) in zip(row, spans):
            frame = shape.find("p:spPr/a:xfrm", NS)
            aligned.set("algn", kind)
            start = {"l": left, "ctr": (left + right - wide) / 2, "r": right - wide}[kind]
            frame.find(q("a:off")).set("x", str(round(start)))
            frame.find(q("a:ext")).set("cx", str(wide))


def slide_numbers(deck):
    """Page numbers in the margin follow the slide when it moves."""
    found, places, wrong = [], Counter(), set()
    for number, slide in enumerate(deck.slides, 1):
        for shape in slide._element.iterfind("p:cSld/p:spTree/p:sp", NS):
            off = shape.find("p:spPr/a:xfrm/a:off", NS)
            if off is None or not (
                int(off.get("y")) > 0.88 * deck.slide_height or int(off.get("y")) < 0.06 * deck.slide_height
            ):
                continue
            run = next((r for r in shape.iter(q("a:r")) if (r.findtext(q("a:t")) or "").strip()), None)
            match = run is not None and NUMBER.fullmatch(run.findtext(q("a:t")))
            if not match:
                continue
            place = round(int(off.get("y")) / 40000)
            if int(match[2]) == number:
                found.append((place, number, run, match, shape))
                places[place] += 1
            else:
                wrong.add(place)
    total = 0
    # A number in a shape has its place there.
    line_up([f for f in found if f[0] not in wrong and f[4].find("p:nvSpPr/p:cNvSpPr", NS).get("txBox")])
    for place, number, run, match, _ in found:
        # Overlays repeat a frame number. Those stay as typed.
        if place in wrong or places[place] < min(3, len(deck.slides)):
            continue
        field = ET.Element(q("a:fld"), id=guid("slidenum"), type="slidenum")
        field.append(deepcopy(run.find(q("a:rPr"))))
        add(field, "a:t").text = str(number)
        run.addprevious(field)
        for text, put in ((match[1], field.addprevious), (match[3], field.addnext)):
            if text:
                extra = deepcopy(run)
                extra.find(q("a:t")).text = text
                put(extra)
        run.getparent().remove(run)
        total += 1
    return total


SIGNS = {
    r"\textbackslash": "\\", r"\ldots": "…", r"\dots": "…", r"\LaTeX": "LaTeX", r"\TeX": "TeX",
    r"\quad": "　", r"\qquad": "　　", r"\rightarrow": "→", r"\to": "→", r"\Rightarrow": "⇒",
    r"\leftarrow": "←", r"\times": "×", r"\cdot": "·", r"\leq": "≤", r"\le": "≤", r"\geq": "≥",
    r"\ge": "≥", r"\neq": "≠", r"\approx": "≈", r"\pm": "±", r"\infty": "∞",
}  # fmt: skip


def plain_text(tex):
    """Speaker notes are read aloud: keep the words, drop the markup."""
    text = re.sub(r"\s+", " ", tex)
    text = re.sub(r"\\(?:begin|end) ?\{[^{}]*\}(?:\[[^\]]*\])?", "\n", text)
    text = re.sub(r"\\item ?(?:\[([^\]]*)\])?", lambda k: "\n" + (k[1] or "•") + " ", text)
    text = re.sub(r"\\(?:par|newline|bigskip|medskip|smallskip)(?![A-Za-z]) ?|\\\\(?:\[[^\]]*\])?", "\n", text)
    text = re.sub(r"\\[,;:! ]", " ", text)
    text = re.sub(r"\\(?:href) ?\{([^{}]*)\} ?\{([^{}]*)\}", r"\2 (\1)", text)
    text = re.sub(r"\\(?:v|h)space\*? ?\{[^{}]*\}|\\(?:color|label|index|alt) ?\{[^{}]*\}", "", text)
    text = re.sub(r"\\textcolor ?(?:\[[^\]]*\])? ?\{[^{}]*\}", "", text)
    text = re.sub(r"\\[A-Za-z]+\*? ?", lambda k: SIGNS.get(k[0].strip(), ""), text)
    text = re.sub(r"(?<!\\)[{}$]|(?<!\\)~", lambda k: " " if k[0] == "~" else "", text)
    text = re.sub(r"\\([%&#_{}$])", r"\1", text)
    text = text.replace("---", "—").replace("--", "–").replace("``", "“").replace("''", "”")
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line and line != "•")


def read_notes(path):
    """Lines written by the TeX hook: slide number, then the note in UTF-8 hex."""
    result = {}
    try:
        rows = path.read_text("ascii").splitlines()
    except OSError:
        return result
    for row in rows:
        page, _, data = row.partition(" ")
        try:
            text = plain_text(bytes.fromhex(data.replace(" ", "")).decode("utf-8"))
        except ValueError:
            continue
        if page.isdigit() and text:
            old = result.get(int(page) - 1)
            result[int(page) - 1] = old + "\n" + text if old and old != text else text
    return result


def notes(deck, texts):
    texts = {number: text for number, text in texts.items() if number < len(deck.slides)}
    for number, text in texts.items():
        deck.slides[number].notes_slide.notes_text_frame.text = text
    return len(texts)
