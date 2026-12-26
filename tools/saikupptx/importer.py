"""Produce a compilable layered Beamer project, and patch its original PPTX."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .changes import write_change
from .common import NS, dump, num, q, xml
from .drawing_style import use_theme
from .exporter import check, extract
from .extras import extract_source, write_hints
from .frames import arrange, frame_order
from .marks import detach_marks, expand, restore_marks, write_records
from .model_playback import detach_playback, restore_playback
from .objects import content, definitions, read_sources, sync_text, write_sources
from .office import placeholder, theme
from .read_timing import cues, transition
from .render import (
    OFFICE,
    read_package,
    relfile,
    render,
    resolve,
    shape_nodes,
    spid,
    text_layers,
    write_package,
)
from .retime import retime
from .timing import Timing, retime_morph
from .timing import transition as write_transition


def links(parts, names, name):
    if relfile(name) not in parts:
        return {}
    result = {}
    for rel in xml(parts[relfile(name)]):
        if rel.get("Type") == OFFICE + "slide" and rel.get("TargetMode") != "External":
            target = resolve(name, rel)
            if target in names:
                result[rel.get("Id")] = names.index(target) + 1
    return result


def model(parts, names, w, h, flat=()):
    sheets, texts, reports = [], [], []
    page = len(names)
    for n, name in enumerate(names, 1):
        root = xml(parts[name])
        warnings = []
        if root.get("show") in ("false", "0"):
            warnings.append("非表示スライドを TeX では表示")
        jumps = links(parts, names, name)
        shapes = shape_nodes(root)
        split = text_layers(root) if name not in flat else {}
        ids, layers, runs = {}, [], {}
        for shape in shapes:
            key = spid(shape)
            label = shape.find(".//" + q("cNvPr")).get("name", "")
            # The only OOXML text allowed in TeX is a validated identifier.
            ident = label[2:] if re.fullmatch(r"!![a-zA-Z0-9_.-]{1,48}", label) else "s" + key
            if ident in ids.values():
                ident = "obj" + key
                while ident in ids.values():
                    ident = "x" + ident
            ids[key] = ident
            for child in shape.findall(".//p:cNvPr", NS)[1:]:
                childkey = child.get("id")
                if childkey == key:  # AlternateContent fallback for the same shape.
                    continue
                if root.find(".//p:spTgt[@spid='" + str(int(childkey)) + "']", NS) is not None:
                    ids[childkey] = ident
                    warnings.append(f"グループ {ident} の子の効果をグループ全体に適用")
            runs[key] = [el.text or "" for el in content(shape, "a:t")]
            if name in flat:
                continue
            action = shape.find(".//a:hlinkClick", NS)
            jump = ""
            if action is not None:
                ref = action.get(q("r:id"))
                if ref in jumps:
                    jump = ",jump=" + str(jumps[ref])
                elif action.get("action", "").endswith("lastslideviewed"):
                    jump = ",jump=return"
                else:
                    warnings.append(f"{ident} の外部リンクまたは操作は元の PPTX で保持")
            page += 1
            line = rf"\saikuPlace{{0}}{{0}}{{{page}}}{{id={ident}{jump}}}"
            if any("model3d" in str(node.tag).lower() for node in shape.iter()):
                from .model import model_line

                if mesh := model_line(parts, name, shape, ident, jump, page, w, h, warnings):
                    line = mesh
            if (
                label == "saiku.internal-link"
                and jump.startswith(",jump=")
                and jump[6:].isdigit()
                and shape.find("p:spPr/a:xfrm/a:off", NS) is not None
                and shape.find("p:spPr/a:xfrm/a:ext", NS) is not None
            ):
                # A transparent PowerPoint hit area has no ink and would
                # otherwise disappear from the PDF.js layer list.
                transform = shape.find("p:spPr/a:xfrm", NS)
                origin, size = transform.find(q("a:off")), transform.find(q("a:ext"))
                x, y, dx, dy = (
                    num(int(value) * 960 / w)
                    for value in (origin.get("x"), origin.get("y"), size.get("cx"), size.get("cy"))
                )
                line = rf"\saikuLink{{{x}}}{{{y}}}{{{dx}}}{{{dy}}}{{{jump[6:]}}}"
            layers.append((ident, key, line))
            for index in split.get(key, []):
                page += 1
                sub = f"{key}.p{index}" if isinstance(index, int) else f"{key}.c{index[0]}-{index[1]}"
                ids[sub] = "s" + sub
                layers.append((ids[sub], sub, rf"\saikuPlace{{0}}{{0}}{{{page}}}{{id={ids[sub]}{jump}}}"))
        try:
            t = transition(root, warnings)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
            t = ""
            warnings.append("画面切り替えを元の PPTX に保存")
        start = r"\begin{frame}[plain" + (",saiku={animation={" + t + "}}" if t else "") + "]"
        try:
            effects = cues(root, ids, h / w, warnings) if name not in flat else []
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError, RecursionError):
            effects = []
            warnings.append("読み取れないアニメーションを元の PPTX に保存")
        if name in flat:
            warnings.append("図形の分離に失敗したため、このページをまとめて描画")
        sheets.append((start, layers, effects))
        texts.append({k: v for k, v in runs.items() if v})
        reports.append(
            {
                "page": n,
                "layers": len(layers),
                "events": len(effects),
                "warnings": list(dict.fromkeys(warnings)),
            }
        )
    return sheets, texts, reports


def document(sheets, w, h, editable=False):
    lines = [
        r"\documentclass{beamer}",
        r"\usepackage{saiku}",
        r"\usepackage{tikz}",
        r"\saikusetup{geometry={paper={"
        + num(w / 12700)
        + ","
        + num(h / 12700)
        + r"},design-width=960,margin=0}}",
        r"\setbeamertemplate{navigation symbols}{}",
        r"\newcommand{\saikuArt}[1]{\includegraphics[page=#1,width=\paperwidth,height=\paperheight]{layers.pdf}}",
        r"% x, y (right, down), PDF page, object settings",
        r"\newcommand{\saikuPlace}[4]{\node[xshift=#1\saikuunit,yshift=-#2\saikuunit] at (current page.north west)",
        r"  {\saikuanimate[#4]{\saikuArt{#3}}};}",
        r"\newcommand{\saikuLink}[5]{\node[xshift=#1\saikuunit,yshift=-#2\saikuunit] at (current page.north west)",
        r"  {\hyperlink{saikuslide#5}{\phantom{\rule{#3\saikuunit}{#4\saikuunit}}}};}",
        r"\begin{document}",
    ]
    # The imported rectangle already includes the source PDF's link margin.
    if any(line.startswith(r"\saikuLink{") for _, layers, _ in sheets for _, _, line in layers):
        lines.insert(-1, r"\hypersetup{pdflinkmargin=0pt}")
    if editable:
        lines.insert(-1, definitions(w, h))
    for n, (start, layers, effects) in enumerate(sheets, 1):
        lines += [
            "",
            start,
            r"\begin{tikzpicture}[remember picture,overlay,every node/.style={anchor=north west,inner sep=0pt,outer sep=0pt}]",
            rf"\node at (current page.north west) {{\hypertarget{{saikuslide{n}}}{{}}\saikuArt{{{n}}}}};",
        ]
        lines += [line for _, _, line in layers]
        lines += [r"\end{tikzpicture}", *effects, r"\end{frame}"]
    return "\n".join([*lines, r"\end{document}", ""])


def convert(src, dest, strict, editable=False):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("Use a new or empty project directory")
    parts, names, w, h = read_package(src)
    detach_playback(parts, names)
    detach_marks(parts, names)
    use_theme(theme(parts, names[0]))
    with TemporaryDirectory(dir=dest.parent) as temp:
        folder = Path(temp)
        approximate_pages = set()
        flat = render(parts, names, folder / "layers.pdf", strict=strict, approximate_pages=approximate_pages)
        sheets, texts, report = model(parts, names, w, h, flat)
        for i, name in enumerate(names):
            if name in approximate_pages:
                report[i]["warnings"].append("Impress で描画できないため文字・画像・基本図形を近似配置")
        write_sources(folder, parts, names, w, sheets, report)
        check(report, strict)
        extract_source(parts, folder)
        (folder / "main.tex").write_text(document(sheets, w, h, editable), encoding="utf8")
        (folder / "project.json").write_text(
            json.dumps(
                {
                    "editable": editable,
                    "theme": True,
                    "flat": sorted(flat),
                    "approximate": sorted(approximate_pages),
                    "layout": hashlib.sha256((folder / "layout.tex").read_bytes()).hexdigest(),
                },
                indent=2,
            )
            + "\n",
            encoding="utf8",
        )
        (folder / "text.json").write_text(
            json.dumps(texts, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
        shutil.copyfile(src, folder / "original.pptx")
        dest.mkdir(exist_ok=True)
        for path in folder.iterdir():
            path.replace(dest / path.name)
    return report


def split_tex(source):
    # Only rewrite the parts the user changed. Refuse unrelated TeX edits
    # instead of silently returning the original with changes missing.
    starts = re.findall(r"^\\begin\{frame\}.*$", source, re.MULTILINE)
    cues_by_slide = []
    for frame in source.split(r"\begin{frame}")[1:]:
        cues_by_slide.append(re.findall(r"^\\saikuplay\{.*$", frame, re.MULTILINE))
    offsets = {}

    def place(m):
        offsets[int(m[3])] = (float(m[1]), float(m[2]))
        return r"\saikuPlace{0}{0}{" + m[3] + "}"

    body = re.sub(
        r"^\\saikuPlace\{(-?\d+\.?\d*)\}\{(-?\d+\.?\d*)\}\{(\d+)\}", place, source, flags=re.MULTILINE
    )
    body = re.sub(r"^\\saikuplay\{.*\n", "", body, flags=re.MULTILINE)
    body = re.sub(
        r"^\\begin\{frame\}\[plain(?:,saiku=\{animation=\{[a-zA-Z0-9=.,-]*\}\})?\]$",
        "FRAME",
        body,
        flags=re.MULTILINE,
    )
    return body, starts, cues_by_slide, offsets


def patch_timing(root, page, mapping, change_effects, change_transition, width, height):
    if change_effects:
        ids = {i: mapping[l["id"]] for i, l in enumerate(page["layers"]) if l.get("id") in mapping}
        if any(e["layer"] not in ids for e in page["events"]):
            raise ValueError("Cannot match animation to a native object")
        # synthesize the model action here as on export. It is absent from
        # the 2D cue list, and replacing the timing tree would lose it.
        from .model_turn import find_turn, schedule

        for index, key in ids.items():
            if page["layers"][index].get("model") and find_turn(root, key) is not None:
                schedule(page, index)
        played, shapes, records = expand(root, page, ids, width, height)
        builder = Timing(played, shapes)
        timing = builder.build()
        for el in root.findall(q("timing")):
            root.remove(el)
        if timing is not None:
            ext = root.find(q("extLst"))
            root.insert(root.index(ext) if ext is not None else len(root), timing)
        write_hints(root, builder.hints)
        write_records(root, records, builder.companions, page["transition"])
    if change_transition and not retime_morph(root, page):
        for el in list(root):
            if el.tag == q("transition") or (
                el.tag == q("mc:AlternateContent") and el.find(".//p:transition", NS) is not None
            ):
                root.remove(el)
        t = write_transition(page)
        if t is not None:
            at = next((i for i, el in enumerate(root) if el.tag in (q("timing"), q("extLst"))), len(root))
            root.insert(at, t)
        if not change_effects:
            for old in root.iter(q("k:change")):
                table = old.getparent()
                table.remove(old)
                write_change(table, page["transition"])
                break


def apply_text(shape, values):
    if not isinstance(values, list) or not all(isinstance(t, str) for t in values):
        raise ValueError("Expected an array of strings for each shape")
    for el, value in zip(content(shape, "a:t"), values, strict=True):
        el.text = value


def read_text(src, texts):
    current = json.loads((src / "text.json").read_text(encoding="utf8"))
    if not isinstance(current, list) or len(current) != len(texts):
        raise ValueError("Keep the original number of slides in text.json")
    for old, new in zip(texts, current):
        if not isinstance(new, dict) or old.keys() != new.keys():
            raise ValueError("Keep shape IDs in text.json")
        for key, values in new.items():
            if (
                not isinstance(values, list)
                or len(values) != len(old[key])
                or not all(isinstance(v, str) for v in values)
            ):
                raise ValueError(f"Keep the original text runs for shape {key} in text.json")
    return current


def settings(src):
    path = src / "project.json"
    conf = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
    if "layout" in conf:
        if not (src / "objects.tex").is_file():
            raise ValueError("Missing objects.tex")
        if conf["layout"] != hashlib.sha256((src / "layout.tex").read_bytes()).hexdigest():
            raise ValueError("Use export main.tex --editable to include edits to layout.tex")
    return conf


def refresh(src, strict):
    # Render the original positions, so main.tex offsets are applied once.
    parts, names, w, h = read_package(src / "original.pptx")
    detach_playback(parts, names)
    detach_marks(parts, names)
    conf = settings(src)
    # Older projects were written with the Office colours.
    use_theme(theme(parts, names[0]) if conf.get("theme") else None)
    flat = conf.get("flat", [])
    _, texts, report = model(parts, names, w, h, flat)
    current = read_text(src, texts)
    sync = {}
    read_sources(src, parts, names, w, current, synced=conf.get("synced"), sync=sync)
    check(report, strict)
    for name, old, new in zip(names, texts, current, strict=True):
        if old == new:
            continue
        root = xml(parts[name])
        split = text_layers(root)
        for shape in shape_nodes(root):
            key = spid(shape)
            if old.get(key) != new.get(key):
                apply_text(shape, new[key])
        if text_layers(root) != split:
            raise ValueError("Animated text ranges changed. Use update and import the new PPTX.")
        parts[name] = dump(root)
    with TemporaryDirectory(dir=src) as tmp:
        out = Path(tmp) / "layers.pdf"
        approx = set()
        if render(parts, names, out, flat=flat, strict=strict, approximate_pages=approx) != set(flat):
            raise ValueError("Layer count changed. Use update and re-import the PPTX.")
        for i, name in enumerate(names):
            if name in approx:
                report[i]["warnings"].append("文字・画像・基本図形を近似配置")
        if sync and sync != conf.get("synced"):
            obj = src / "objects.tex"
            new = Path(tmp) / "objects.tex"
            new.write_text(sync_text(obj.read_text(encoding="utf8"), sync), encoding="utf8")
            conf["synced"] = sync
            for filename, data in (("text.json", current), ("project.json", conf)):
                (Path(tmp) / filename).write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
                )
            for filename in ("objects.tex", "text.json", "project.json"):
                (Path(tmp) / filename).replace(src / filename)
        out.replace(src / "layers.pdf")
    return report


def update(src, dest, strict, rebuild_slides=()):
    original = src / "original.pptx"
    if original.resolve() == dest:
        raise ValueError("Do not overwrite the project original")
    parts, names, w, h = read_package(original)
    playback = detach_playback(parts, names)
    marked = detach_marks(parts, names)
    conf = settings(src)
    use_theme(theme(parts, names[0]) if conf.get("theme") else None)
    flat = conf.get("flat", [])
    sheets, texts, report = model(parts, names, w, h, flat)
    current = read_text(src, texts)
    modified = read_sources(src, parts, names, w, current, synced=conf.get("synced"))
    tex = src / "main.tex"
    baseline = document(sheets, w, h, conf.get("editable", False))
    source = tex.read_text(encoding="utf8")
    replace = {i - 1 for i in rebuild_slides}
    if not replace.issubset(range(len(names))):
        raise ValueError("Use original slide numbers, starting at 1")
    source, order = frame_order(source, baseline, replace)
    if not replace.issubset(order):
        raise ValueError("Keep the slide anchor for every slide selected for rebuilding")
    if r"\saikumodel" in baseline:
        from .model import reconcile_models

        source, models_edited = reconcile_models(parts, names, baseline, source)
        modified |= models_edited
    base, starts, effects, _ = split_tex(baseline)
    body, changed, actions, offsets = split_tex(source)
    if body != base:
        raise ValueError("Unrecognized TeX changes. Use export main.tex to include arbitrary edits.")
    pages = None
    index = len(names)
    for n, (name, text, new) in enumerate(zip(names, texts, current, strict=True)):
        root = xml(parts[name])
        edited = False
        split = text_layers(root)
        mapping = {ident: key for ident, key, _ in sheets[n][1]}
        rebuild = effects[n] != actions[n]
        if rebuild and name not in marked:
            ids = {key: ident for ident, key, _ in sheets[n][1]}
            adjusted = retime(root, ids, h / w, effects[n], actions[n])
            if adjusted is not None:
                root = adjusted
                rebuild = False
                edited = True
                report[n]["timing"] = "retimed"
        for shape in shape_nodes(root):
            if name in flat:
                key = spid(shape)
                if text.get(key) != new.get(key):
                    apply_text(shape, new[key])
                    edited = True
                continue
            index += 1
            x, y = offsets.get(index, (0, 0))
            for _ in split.get(spid(shape), []):
                index += 1
                if offsets[index] != (x, y):
                    raise ValueError("Move all text layers and their background together, or use export")
            if x or y:
                # Keep the fallback picture aligned with the Office equation.
                alternatives = [shape] if shape.tag != q("mc:AlternateContent") else shape.findall("*/*")
                for alternative in alternatives:
                    placeholder(parts, name, alternative)
                    pos = alternative.find("p:xfrm/a:off", NS)
                    if pos is None:
                        pos = alternative.find(".//a:xfrm/a:off", NS)
                    if pos is None:
                        raise ValueError("Cannot shift a shape inheriting its position. Use export.")
                    for axis, v in (("x", x), ("y", y)):
                        pos.set(axis, str(int(pos.get(axis)) + round(v * w / 960)))
                edited = True
            key = spid(shape)
            if text.get(key) != new.get(key):
                apply_text(shape, new[key])
                edited = True
        if starts[n] != changed[n] or rebuild:
            if pages is None:
                with TemporaryDirectory() as tmp:
                    _, pages = extract(tex, Path(tmp), 1600)
                if len(pages) != len(order):
                    raise ValueError("Slide count changed")
            page = pages[order.index(n)]
            if rebuild and text_layers(root) != split:
                raise ValueError(
                    "Text ranges changed. Update text first and import the result before changing effects."
                )
            patch_timing(root, page, mapping, rebuild, starts[n] != changed[n], w, h)
            if rebuild:
                report[n]["events"] = len(page["events"])
                report[n]["timing"] = "rebuilt"
            report[n]["warnings"] = list(dict.fromkeys(report[n]["warnings"] + page["warnings"]))
            edited = True
        else:
            report[n]["warnings"] = []
        if edited:
            if name in marked and not rebuild:
                restore_marks(root, marked[name])
            parts[name] = dump(root)
            modified = True
        elif name in marked:
            parts[name] = marked[name]
    if playback:
        restore_playback(
            parts, playback, {name: data["warnings"] for name, data in zip(names, report, strict=True)}
        )
    modified |= arrange(parts, names, order, report, tex, (w, h), replace)
    report = [dict(report[idx], page=i + 1) for i, idx in enumerate(order)]
    check(report, strict)
    if modified:
        write_package(dest, parts)
    else:
        shutil.copyfile(original, dest)
    return report
