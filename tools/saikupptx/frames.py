"""Map edited Beamer frames back onto existing slides and their relationships."""

import posixpath
import re
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree as ET

from .common import add, dump, q, xml
from .exporter import export
from .office import related
from .render import OFFICE, OVERRIDE, REL, read_package, relfile, resolve

MAIN = "ppt/presentation.xml"
TYPES = "[Content_Types].xml"
FRAME = re.compile(r"^\\begin\{frame\}.*?^\\end\{frame\}", re.MULTILINE | re.DOTALL)
ANCHOR = re.compile(r"\\hypertarget\{saikuslide(\d+)\}")


def frame_order(source, baseline, replace):
    """Compare existing frames in the original order. Assign temporary IDs to new ones."""
    before = FRAME.findall(baseline)
    if source == baseline:
        return source, list(range(len(before)))
    after = FRAME.findall(source)

    def outside(s):
        return [line for line in FRAME.sub("", s).splitlines() if line.strip()]

    if not after or outside(source) != outside(baseline):
        raise ValueError("Use export for changes outside frames")
    order = []
    new = count(len(before))
    for frame in after:
        anchor = ANCHOR.search(frame)
        if anchor is None:
            if r"\saikuPlace{" in frame or r"\saikuArt{" in frame:
                raise ValueError("Keep the original slide anchor")
            order.append(next(new))
            continue
        key = int(anchor[1]) - 1
        if key in order or not 0 <= key < len(before):
            raise ValueError("Expected unique original slide anchors")
        order.append(key)
        if key not in replace:
            before[key] = frame
    frames = iter(before)
    return FRAME.sub(lambda _: next(frames), baseline), order


def reachable(parts, start):
    seen = set()
    work = list(start)
    while work:
        name = work.pop()
        if name in seen or name not in parts:
            continue
        seen.add(name)
        if relfile(name) in parts:
            seen.add(relfile(name))
            work.extend(
                resolve(name, r) for r in xml(parts[relfile(name)]) if r.get("TargetMode") != "External"
            )
    return seen


def remove_slides(names, root, ids, rels, removed):
    if root.find(q("custShowLst")) is not None or root.find(".//" + q("p14:sectionLst")) is not None:
        raise ValueError("Remove slides belonging to sections or custom shows in PowerPoint")
    rids = {ids[n].get(q("r:id")) for n in removed}
    for rel in list(rels):
        if rel.get("Id") in rids:
            rels.remove(rel)
    return {names[n] for n in removed}


def clean_parts(parts, types, obsolete):
    for name in obsolete:
        del parts[name]
    for entry in list(types):
        if entry.get("PartName", "").lstrip("/") in obsolete:
            types.remove(entry)


def build_slides(parts, names, ids, rels, types, order, added, replace, report, tex, size):
    # Only inserted and explicitly requested slides get new visual content.
    selected = set(added) | {i for i, key in enumerate(order) if key in replace}
    with TemporaryDirectory() as folder:
        scratch = Path(folder) / "added.pptx"
        rendered = export(tex, scratch, 2560, editable=True, canvas=size, selected=selected)
        generated, slides, *_ = read_package(scratch)
    if len(slides) != len(order):
        raise ValueError("Use one PDF page per inserted frame, or use export for overlays")
    layout = next((p for name in names if (p := related(parts, name, "slideLayout"))), None)
    if not layout:
        raise ValueError("No slide layout available for new slides")
    serial = count(1)
    rid = count(1)
    next_id = count(max(int(node.get("id")) for node in ids) + 1)
    for pos in added:
        name = next(s for i in serial if (s := f"ppt/slides/slide{i}.xml") not in parts)
        names.append(name)
        parts[name] = b""
        existing = {r.get("Id") for r in rels}
        key = next(s for i in rid if (s := f"rId{i}") not in existing)
        ET.SubElement(rels, REL, Id=key, Type=OFFICE + "slide", Target=name[4:])
        add(ids, "sldId", id=next(next_id), **{"r:id": key})
        report.append(rendered[pos])
    mapping = {slide: names[key] for slide, key in zip(slides, order, strict=True)}
    src_types = xml(generated[TYPES])
    defaults = {e.get("Extension"): e.get("ContentType") for e in src_types if e.get("Extension")}
    overrides = {e.get("PartName"): e.get("ContentType") for e in src_types if e.get("PartName")}
    registered = {e.get("Extension").lower(): e.get("ContentType") for e in types if e.get("Extension")}

    def copy_part(old, new):
        parts[new] = generated[old]
        ext = old.rsplit(".", 1)[-1].lower()
        mime = overrides.get("/" + old) or defaults[ext]
        if new.startswith("ppt/media/"):
            if ext not in registered:
                types.insert(
                    0, ET.Element(OVERRIDE.replace("Override", "Default"), Extension=ext, ContentType=mime)
                )
                registered[ext] = mime
            if mime == registered[ext]:
                return
        ET.SubElement(types, OVERRIDE, PartName="/" + new, ContentType=mime)

    media = {}
    for pos in sorted(selected):
        old = slides[pos]
        name = mapping[old]
        root = xml(generated[old])
        links = xml(generated[relfile(old)])
        original_layout = None
        if order[pos] in replace:
            original_layout = related(parts, name, "slideLayout")
            orig = xml(parts[name])
            if "show" in orig.attrib:
                root.set("show", orig.get("show"))
            title = orig.find(q("cSld")).get("name")
            if title:
                root.find(q("cSld")).set("name", title)
            report[order[pos]] = dict(rendered[pos], rebuilt=True)
        else:
            copy_part(old, name)
        root.set("showMasterSp", "0")
        parts[name] = dump(root)
        for rel in links:
            if rel.get("TargetMode") == "External":
                continue
            target = resolve(old, rel)
            if rel.get("Type") == OFFICE + "slideLayout":
                new = original_layout or layout
            elif target in mapping:
                new = mapping[target]
            elif target.startswith("ppt/media/"):
                if target not in media:
                    suffix = Path(target).suffix
                    new = next(s for i in serial if (s := f"ppt/media/saiku{i}{suffix}") not in parts)
                    copy_part(target, new)
                    media[target] = new
                new = media[target]
            else:
                raise ValueError("Unsupported new slide relationship: " + target)
            rel.set("Target", posixpath.relpath(new, posixpath.dirname(name)))
        if order[pos] in replace and relfile(name) in parts:
            for rel in xml(parts[relfile(name)]):
                if rel.get("Type", "").endswith(("/notesSlide", "/comments")):
                    rel.set("Id", "saikuRetained" + str(len(links)))
                    links.append(rel)
        parts[relfile(name)] = dump(links)


def arrange(parts, names, order, report, tex, size, replace):
    if not replace and order == list(range(len(names))):
        return False
    root = xml(parts[MAIN])
    ids = root.find(q("sldIdLst"))
    rels = xml(parts[relfile(MAIN)])
    types = xml(parts[TYPES])
    added = [pos for pos, n in enumerate(order) if n >= len(names)]
    removed = set(range(len(names))) - set(order)
    if removed or replace:
        before = reachable(parts, [MAIN])
    if added or replace:
        build_slides(parts, names, ids, rels, types, order, added, replace, report, tex, size)
    targets = remove_slides(names, root, ids, rels, removed) if removed else set()
    if added or removed or replace:
        parts[relfile(MAIN)] = dump(rels)
        if removed or replace:
            # Notes link back to the slide. Traverse both graphs so shared
            # pictures, charts, masters and resources on surviving pages stay.
            keep = reachable(parts, [MAIN])
            if targets & keep:
                raise ValueError("Another part links to a removed slide. Resolve the link in PowerPoint.")
            clean_parts(parts, types, before - keep)
        parts[TYPES] = dump(types)
    ids[:] = [ids[n] for n in order]
    parts[MAIN] = dump(root)
    return True
