"""Update native clocks without replacing the slide's animation tree."""

import re
from collections import defaultdict
from copy import deepcopy
from itertools import pairwise

from lxml import etree as ET

from .common import NS, add, q
from .extras import find_hint, hint_table, sign_hint
from .read_timing import child_times, cues, delay, iteration, number

CLOCK = re.compile(r",(duration|delay)=([0-9]*\.?[0-9]+)(?=[,}])")
FRAMES = re.compile(r"keyframes=\{([0-9.,/-]+)\}")


def parse(line):
    fields = CLOCK.findall(line)
    values = {key: float(seconds) * 1000 for key, seconds in fields}
    if len(fields) != len(values) or not 1 <= values.get("duration", 0) <= 3600000:
        return None
    if values.get("delay", 0) > 3600000:
        return None
    return CLOCK.sub("", line), values["duration"], values.get("delay", 0)


def move_clock(node, delta):
    if not delta:
        return True
    previous = delay(node)
    if not previous.isdigit() or int(previous) + delta < 0:
        return False
    cond = node.find("p:stCondLst/p:cond", NS)
    if cond is None:
        conds = ET.Element(q("stCondLst"))
        node.insert(0, conds)
        cond = add(conds, "cond")
    cond.set("delay", str(int(previous) + delta))
    return True


def stretch(node, factor):
    for clock in [node, *node.findall("p:childTnLst/*/p:cBhvr/p:cTn", NS)]:
        ms = clock.get("dur", "")
        # Visibility switches are instantaneous even on a slow exit.
        switch = clock is not node and clock.getparent().getparent().tag == q("set")
        start = delay(clock) if clock is not node else "0"
        old = int(start) if start.isdigit() else 0
        new = round(old * factor)
        if ms.isdigit():
            # Round shared endpoints once so adjacent legs cannot overlap or
            # drift apart. A final visibility switch must end on that boundary.
            end = round((old + int(ms)) * factor)
            if switch and old:
                new = max(0, end - int(ms))
            elif not switch:
                if end <= new:
                    return False
                clock.set("dur", str(end - new))
        if not move_clock(clock, new - old):
            return False
    return True


def same_effect(a, b, factor):
    if a == b:
        return True
    if factor == 1 or FRAMES.sub("", a) != FRAMES.sub("", b):
        return False
    left, right = FRAMES.search(a), FRAMES.search(b)
    if not left or not right:
        return False
    rows = left[1].split(",")
    other = right[1].split(",")
    if len(rows) != len(other):
        return False
    for row, expected in zip(rows, other):
        t, _, pose = row.partition("/")
        u, _, target = expected.partition("/")
        if pose != target or abs(float(t) - float(u) * factor) > 0.000501:
            return False
    return True


def current_delay(node, ids, previous):
    # A modified predecessor may already have moved this effect by the
    # requested amount. Re-evaluate dependent groups in document order.
    chain = [node]
    for parent in node.iterancestors(q("cTn")):
        if parent.getparent().tag == q("seq"):
            break
        chain.append(parent)
    if not any(
        child.get("nodeType") in ("afterEffect", "afterGroup")
        or child.find("p:stCondLst/p:cond/p:tn", NS) is not None
        for child in chain[:-1]
    ):
        return previous
    step = chain[-1]
    auto = step.find("p:stCondLst/p:cond[@evt='onBegin']", NS)
    total = number(auto.get("delay") if auto is not None else delay(step))
    for cur, parent in pairwise(chain):
        total += next(start for child, start, _ in child_times(parent, ids) if child is cur)
    return total


def retime(root, ids, ratio, before, after):
    """Only accept an in-place edit if parsing it back reproduces all cues."""
    if len(before) != len(after):
        return None
    old, new = list(map(parse, before)), list(map(parse, after))
    if any(not a or not b or a[0] != b[0] for a, b in zip(old, new)):
        return None
    trial = deepcopy(root)
    refs = []
    if cues(trial, ids, ratio, [], refs) != before:
        return None
    groups = defaultdict(list)
    for i, ref in enumerate(refs):
        groups[ref].append(i)
    hints = hint_table(trial, nodes=True)
    for node, indices in groups.items():
        i = indices[0]
        delta = round(new[i][2] - current_delay(node, ids, old[i][2]))
        if not delta and all(old[j] == new[j] for j in indices):
            continue
        info = find_hint(hints, node)
        if not move_clock(node, delta):
            return None
        if new[i][1] != old[i][1] and not stretch(node, new[i][1] / old[i][1]):
            return None
        if len(indices) > 1 and node.find(q("iterate")) is not None:
            # One native text animation drives multiple TeX cues. Keep it
            # native when the edited cues are still regularly spaced.
            gap = new[indices[1]][2] - new[i][2]
            if gap < 0:
                return None
            if abs(iteration(node, ids, new[i][1])[1] - gap) > 0.5:
                it = node.find(q("iterate"))
                for child in list(it):
                    it.remove(child)
                add(it, "tmAbs", val=round(gap))
        if info is not None:
            sign_hint(info, node)
    check = list(map(parse, cues(trial, ids, ratio, [])))
    if len(check) != len(new):
        return None
    for x, y, prev in zip(check, new, old):
        if not x or abs(x[1] - y[1]) > 0.5 or abs(x[2] - y[2]) > 0.5:
            return None
        if not same_effect(x[0], y[0], y[1] / prev[1]):
            return None
    return trial
