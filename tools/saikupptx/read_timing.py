"""Read PowerPoint timing without relying on slide filenames or XML prefixes."""

import re
from copy import deepcopy

from lxml import etree as ET

from .changes import read_change
from .common import FILTERS, NS, OPPOSITE, num, q
from .extras import find_hint, hint_table, options
from .read_motion import (
    delay,
    easing,
    motion_options,
    number,
    path_values,
    points,
    speed,
)


def local(node):
    return ET.QName(node).localname


def transition(root, warnings):
    for t in root.findall(".//p:transition", NS):
        if not len(t):
            continue
        child = t[0]
        name = local(child)
        kind, direction = read_change(root, child) or (None, "right")
        if not kind:
            warnings.append(f"画面切り替え {name} → fade")
            kind = "fade"
        if kind == "morph" and child.get("option") in ("byChar", "byWord"):
            warnings.append("変形の文字・単語の対応付けをオブジェクト単位に近似")
        sec = number(t.get(q("p14:dur")), {"slow": 2000, "med": 1000}.get(t.get("spd"), 500)) / 1000
        if "advTm" in t.attrib:
            warnings.append("自動ページ送りは元の PPTX で保持")
        return f"transition={kind},duration={num(min(3600, max(0.001, sec)))},direction={direction}"
    return ""


def iteration(tn, ids, ms):
    it = tn.find(q("iterate"))
    if it is None or it.get("type") not in ("lt", "wd"):
        return [], 0
    tgt = tn.find(".//p:cBhvr/p:tgtEl/p:spTgt", NS)
    if tgt is None:
        return [], 0
    keys = [key for key in ids if key.startswith(tgt.get("spid", "") + ".c")]
    if it.get("backwards") in ("1", "true"):
        keys.reverse()
    interval = it.find(q("tmAbs"))
    pct = it.find(q("tmPct"))
    gap = number(interval.get("val")) if interval is not None else 0
    if pct is not None:
        value = pct.get("val", "0")
        gap = ms * (number(value[:-1]) / 100 if value.endswith("%") else number(value) / 100000)
    return keys, max(0, gap)


def child_times(tn, ids):
    # Explicit onEnd/onBegin references take precedence over an inferred
    # "after previous". Resolve only earlier siblings on this local clock.
    times = {}
    elapsed = 0
    for child in tn.findall("p:childTnLst/*/p:cTn", NS) + tn.findall("p:childTnLst/*/p:cBhvr/p:cTn", NS):
        cond = child.find("p:stCondLst/p:cond", NS)
        ref = child.find("p:stCondLst/p:cond/p:tn", NS)
        start = number(delay(child))
        if ref is not None and ref.get("val") in times and cond.get("evt") in ("onBegin", "onEnd"):
            begin, finish = times[ref.get("val")]
            start += finish if cond.get("evt") == "onEnd" else begin
        elif child.get("nodeType") in ("afterEffect", "afterGroup"):
            start += elapsed
        end = start + duration(child, ids)
        times[child.get("id")] = start, end
        elapsed = max(end, elapsed)
        yield child, start, end


def duration(tn, ids=None):
    if tn.get("dur") and tn.get("dur") != "indefinite":
        ms = number(tn.get("dur"))
    else:
        ms = max((end for _, _, end in child_times(tn, ids)), default=0)
    if ids:
        keys, gap = iteration(tn, ids, ms)
        ms += max(0, len(keys) - 1) * gap
    ms *= (2 if tn.get("autoRev") in ("1", "true") else 1) * number(tn.get("repeatCount"), 1000) / 1000
    return ms / speed(tn)


def effect(tn, ratio, warnings, hints, ids, positions=None):
    behaviors = tn.findall("p:childTnLst/*[p:cBhvr]", NS)
    if not behaviors:
        return
    target = tn.find(".//p:cBhvr/p:tgtEl/p:spTgt", NS)
    if target is None:
        warnings.append("図形以外を対象とする効果を省略")
        return
    spid = target.get("spid")
    span = target.find("p:txEl/p:pRg", NS)
    chars = target.find("p:txEl/p:charRg", NS)
    if chars is not None and f"{spid}.c{chars.get('st')}-{chars.get('end')}" in ids:
        spid += f".c{chars.get('st')}-{chars.get('end')}"
    elif span is not None and f"{spid}.p{span.get('st')}" in ids:
        spid += ".p" + span.get("st")
    elif len(target) and not iteration(tn, ids, 0)[0]:
        warnings.append(f"図形 {spid} 内の部分指定は図形全体に適用")
    kinds = {local(el): el for el in behaviors}
    filt = kinds.get("animEffect")
    motion = kinds.get("animMotion")
    scale = kinds.get("animScale")
    klass = tn.get("presetClass")
    if not klass:
        if filt is not None:
            klass = "exit" if filt.get("transition") == "out" else "entr"
        elif "set" in kinds and not ({"animMotion", "animRot", "animScale"} & kinds.keys()):
            v = kinds["set"].find("p:to/p:strVal", NS)
            klass = "exit" if v is not None and v.get("val") == "hidden" else "entr"
    ops = []
    primary = next((b for b in behaviors if local(b) != "set"), behaviors[0])
    clock = primary.find("p:cBhvr/p:cTn", NS)
    single = sum(local(b) != "set" for b in behaviors) <= 1
    rep = tn.get("repeatCount", clock.get("repeatCount", "1000") if single else "1000")
    count = max(1, min(99, round(number(rep, 1000) / 1000)))
    # A local auto-reverse on an animScale is the return leg of a pulse.
    reverse = tn.get("autoRev", clock.get("autoRev") if single and scale is None else None) in ("1", "true")
    ms = duration(tn) / count / (2 if reverse else 1)
    seconds = min(3600, max(0.001, ms / 1000))
    hint = find_hint(hints, tn)
    if hint is not None:
        try:
            ops = options(hint if isinstance(hint, str) else hint.text, seconds)
            # The referenced shape might have been deleted or renamed in PowerPoint.
            if any(op.startswith(("to=", "follow=")) and op.split("=")[1] not in ids.values() for op in ops):
                ops = []
        except (ValueError, TypeError, OverflowError, RecursionError):
            warnings.append(f"図形 {spid} の復元情報が不正。標準の効果を使用")
    origin = (positions or {}).get(spid, (0, 0))
    end = origin
    if ops:
        if motion is not None and klass not in ("entr", "exit"):
            try:
                end = points(motion.get("path", ""))[-1]
            except (ValueError, IndexError):
                pass
    elif klass in ("entr", "exit"):
        entering = klass == "entr"
        name = {1: "appear" if entering else "disappear", 2: "fly", 23: "zoom", 42: "rise", 47: "sink"}.get(
            number(tn.get("presetID"))
        )
        direction = None
        if name == "fly":
            subtype = int(number(tn.get("presetSubtype")))
            sides = [(1, "up"), (4, "down"), (2, "right"), (8, "left")]
            if subtype in (1, 2, 3, 4, 6, 8, 9, 12):
                direction = "-".join(OPPOSITE[d] if entering else d for bit, d in sides if subtype & bit)
        if filt is not None:
            spec = filt.get("filter", "")
            m = re.fullmatch(r"wipe\((up|right|down|left)\)", spec)
            if m:
                # PowerPoint names the edge where the wipe starts. An exit of
                # the player is the entrance played backwards.
                direction = OPPOSITE[m[1]] if entering else m[1]
            if name not in ("rise", "sink", "fly", "zoom"):
                name = next((k for k, v in FILTERS.items() if v[1].split("(")[0] == spec.split("(")[0]), None)
        if scale is not None and name == "fade":
            name = "faded-zoom"
        if motion is not None and name not in ("rise", "sink"):
            try:
                p = path_values(motion)
                x, y = p[0] if entering else p[-1]
                sign = -1 if entering else 1
                axes = []
                if abs(y) > 1e-7:
                    axes.append("down" if y * sign > 0 else "up")
                if abs(x) > 1e-7:
                    axes.append("right" if x * sign > 0 else "left")
                direction = "-".join(axes) or direction
                name = "float" if filt is not None else "fly"
            except (IndexError, ValueError):
                warnings.append(f"図形 {spid} の移動方向を近似")
        if not name:
            if len(kinds) == 1 and "set" in kinds:
                name = "appear" if entering else "disappear"
            else:
                warnings.append(f"図形 {spid} の開始・終了効果 → fade")
                name = "fade"
        ops.append(("in=" if entering else "out=") + name)
        if direction:
            ops.append("direction=" + direction)
    else:
        ops, end = motion_options(tn, behaviors, ms, ratio, origin, warnings, spid)
        if not ops:
            warnings.append(f"図形 {spid} の強調効果 → pulse")
            ops.append("emphasis=pulse")
    ops.append("duration=" + num(seconds))
    if not any(s.startswith(("ease=", "bezier=")) for s in ops):
        ops.append(easing(clock, tn))
    if positions is not None and not reverse and tn.get("fill") != "remove":
        positions[spid] = end
    if rep == "indefinite":
        ops.append("repeat=until-click" if tn.find("p:endCondLst", NS) is not None else "repeat=until-end")
    elif count > 1:
        ops.append(f"repeat={count}")
    if reverse:
        ops.append("reverse")
    if not any(s.startswith("finish=") for s in ops):
        after = tn.find("p:subTnLst/p:set/p:cBhvr/p:cTn[@afterEffect]", NS)
        gone = tn.find("p:subTnLst/p:set/p:to/p:strVal[@val='hidden']", NS)
        if after is not None and gone is not None and klass != "exit":
            # After animation: hide, or hide on the next mouse click.
            ops.append("finish=next-hide" if after.get("masterRel") == "nextClick" else "finish=hide")
        elif tn.get("fill") == "remove" and (rep != "indefinite" or tn.find("p:endCondLst", NS) is None):
            ops.append("finish=reset")
        elif klass != "exit" and tn.find("p:childTnLst/p:set/p:to/p:strVal[@val='hidden']", NS) is not None:
            ops.append("finish=hide")
    return spid, ops


def cues(root, ids, ratio, warnings, references=None):
    from .model_turn import is_turn

    lines = []
    read_models = set()
    hints = hint_table(root, nodes=True)

    def targets(tn):
        # One PowerPoint effect can animate several shapes. Keep their
        # clocks together, but never transfer a behavior to the first shape.
        groups = {}
        for behavior in tn.findall("p:childTnLst/*[p:cBhvr]", NS):
            target = behavior.find("p:cBhvr/p:tgtEl/p:spTgt", NS)
            if target is not None:
                key = tuple((el.tag, tuple(sorted(el.attrib.items()))) for el in target.iter())
                groups.setdefault(key, []).append(behavior)
        if len(groups) <= 1:
            yield tn
            return
        for group in groups.values():
            sub = ET.Element(q("cTn"), attrib=tn.attrib)
            for el in tn:
                if el.tag != q("childTnLst"):
                    sub.append(deepcopy(el))
            children = ET.SubElement(sub, q("childTnLst"))
            for el in group:
                children.append(deepcopy(el))
            yield sub

    def walk(tn, offset):
        if tn.find("p:childTnLst/*/p:cBhvr", NS) is not None:
            for sub in targets(tn):
                if is_turn(sub):
                    # Model playback already represents this as turn={...}.
                    # A second cue here would spin the whole bounding box.
                    read_models.add(tn)
                    continue
                result = effect(sub, ratio, warnings, hints if sub is tn else {}, ids, positions)
                if not result:
                    continue
                keys, gap = iteration(sub, ids, duration(sub))
                if keys:
                    for i, key in enumerate(keys):
                        yield (offset + i * gap, key, result[1].copy(), tn)
                else:
                    if (
                        tn.find("p:iterate[@type='lt']", NS) is not None
                        or tn.find("p:iterate[@type='wd']", NS) is not None
                    ):
                        warnings.append(f"図形 {result[0]} の文字・単語ごとの効果をまとめて表示")
                    yield (offset, *result, tn)
        for child, start, _ in child_times(tn, ids):
            if child.getparent().tag != q("cBhvr"):
                yield from walk(child, offset + start)

    for seq in root.findall(".//p:seq/p:cTn", NS):
        if seq.get("nodeType") not in ("interactiveSeq", "mainSeq", None):
            continue
        positions = {}
        trigger = None
        if seq.get("nodeType") == "interactiveSeq":
            target = seq.find("p:stCondLst/p:cond/p:tgtEl/p:spTgt", NS)
            trigger = ids.get(target.get("spid")) if target is not None else None
            if not trigger:
                warnings.append("クリック対象が見つからない操作を省略")
                continue
        for step in seq.findall("p:childTnLst/*/p:cTn", NS):
            first = True
            begin = step.find("p:stCondLst/p:cond[@evt='onBegin']", NS)
            initial = number(begin.get("delay")) if begin is not None else number(delay(step))
            for ms, spid, ops, node in walk(step, initial):
                if spid not in ids:
                    warnings.append(f"効果の対象 {spid} が見つかりません")
                    continue
                automatic = begin is not None
                click = first and (
                    trigger
                    or (delay(step) == "indefinite" and not automatic)
                    or step.get("nodeType") == "clickEffect"
                    or step.find(".//p:cTn[@nodeType='clickEffect']", NS) is not None
                )
                first = False
                ops.insert(0, "start=click" if click else "start=with")
                if trigger:
                    ops.append("trigger=" + trigger)
                if ms:
                    ops.append("delay=" + num(min(3600, max(0, ms / 1000))))
                if references is not None:
                    references.append(node)
                lines.append(r"\saikuplay{" + ids[spid] + "}{" + ",".join(ops) + "}")
    if not lines and not read_models and root.find(".//p:cBhvr", NS) is not None:
        warnings.append("未対応のタイミング構造。元の PPTX に動作を保持")
    if any(
        root.find(".//p:" + kind, NS) is not None
        for kind in ("video", "audio", "cmd", "videoFile", "audioFile")
    ):
        warnings.append("メディア再生は元の PPTX に保持")
    return lines
