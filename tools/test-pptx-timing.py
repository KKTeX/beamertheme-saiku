#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "python-pptx>=1.0.2"]
# ///
"""uv run tools/test-pptx-timing.py. No PowerPoint, cloud or GUI automation."""

import json
import math
import os
import re
import subprocess
from bisect import bisect_right
from copy import deepcopy
from itertools import accumulate, pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from saikupptx.common import NS, add, dump, q, xml
from saikupptx.read_timing import cues, points, transition
from saikupptx.retime import retime
from saikupptx.timing import retime_morph

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
BUILD = ROOT / "build/tests/pptx-timing"
PROBE = r"""\documentclass{beamer}
\usepackage{saiku}
\setbeamertemplate{navigation symbols}{}
\begin{document}
\begin{frame}
\saikuanimate[id=beam,move={480,0},bezier={.1,.8,.3,1},duration=1.2,emphasis=spin,angle=180]{B}
\saikuanimate[id=spring,move={300,0},ease=spring,duration=1.2,emphasis=grow,scale=1.6]{S}
\saikuanimate[id=joint,ease=linear,keyframes={0/0/0/0/1,0.35/120/-70/45/1.35,1.2/340/0/180/.8}]{J}
\saikuanimate[id=smooth,move={480,0},duration=1.2]{M}
\saikuanimate[id=arc,path=arc,dx=324,dy=0,duration=1.2]{A}
\saikuanimate[id=brake,move={400,50},ease=out,duration=1.2,emphasis=spin,angle=-140]{D}
\saikuanimate[id=pivot,emphasis=spin,angle=90,pivot={0,.5},duration=1.2,ease=linear]{pivot}
\end{frame}
\begin{frame}[saiku={animation={transition=morph,duration=.827}}]
\saikuobject{beam}{B}
\end{frame}
\end{document}
"""


def compile_pdf(folder, name, source):
    (folder / (name + ".tex")).write_text(source)
    subprocess.run(
        [
            "latexmk",
            "-lualatex",
            "-halt-on-error",
            "-interaction=nonstopmode",
            "-no-shell-escape",
            name + ".tex",
        ],
        cwd=folder,
        env=dict(os.environ, TEXINPUTS=str(ROOT / "tex") + os.pathsep + os.getenv("TEXINPUTS", "")),
        check=True,
        stdout=subprocess.PIPE,
    )
    return folder / (name + ".pdf")


def sample(node, ratio=0.75):
    # Independent reconstruction for this fixture's straight path segments,
    # rotation, scale and symmetric ramp. No saiku extension is consulted.
    legs = []
    for el in node.find(q("childTnLst")):
        clock = el.find("p:cBhvr/p:cTn", NS)
        start = clock.find("p:stCondLst/p:cond", NS)
        at = int(start.get("delay")) if start is not None else 0
        length = int(clock.get("dur"))
        ramp = int(clock.get("accel", 0)) / 100000
        assert clock.get("accel") == clock.get("decel")
        path = None
        if el.tag == q("animMotion"):
            line = [(x * 960, y * 960 * ratio) for x, y in points(el.get("path"))]
            distance = list(accumulate((math.dist(a, b) for a, b in pairwise(line)), initial=0))
            path = line, distance
            fields = []
        elif el.tag == q("animRot"):
            # PowerPoint adds up turns and sizes "by". A turn "from" and "to" replaces the one before.
            assert el.get("from") is None and el.get("to") is None
            fields = [(2, int(el.get("by")) / 60000)]
        else:
            assert el.tag == q("animScale")
            assert el.find(q("from")) is None and el.find(q("to")) is None
            fields = [(3, int(el.find(q("by")).get("x")) / 100000)]
        legs.append((at, length, ramp, fields, path))
    result = []
    for ms in range(0, 1201, 5):
        pose = [0, 0, 0, 1]
        for at, length, ramp, fields, path in legs:
            if ms < at:
                continue
            t = min(1, (ms - at) / length)
            v = min(t, 1 - t)
            progress = (v * v / (2 * ramp) if v < ramp else v - ramp / 2) / (1 - ramp)
            u = progress if t <= 0.5 else 1 - progress
            if path:
                line, distance = path
                d = distance[-1] * u
                i = min(len(line) - 2, bisect_right(distance, d) - 1)
                u = (d - distance[i]) / (distance[i + 1] - distance[i] or 1)
                pose[:2] = [a + (b - a) * u for a, b in zip(line[i], line[i + 1])]
            for k, by in fields:
                pose[k] = pose[k] + by * u if k == 2 else pose[k] * (1 + (by - 1) * u)
        result.append(pose)
    return result


def errors(actual, expected):
    assert len(actual) == len(expected) == 241
    pairs = list(zip(actual, expected))
    return [
        max(math.dist(a[:2], b[:2]) for a, b in pairs),
        max(abs(math.remainder(a[2] - b[2], 360)) for a, b in pairs),
        max(abs(a[3] - b[3]) for a, b in pairs),
    ]


def without_hints(root):
    slide = deepcopy(root)
    slide.remove(slide.find(q("extLst")))
    return slide


def read(slide, ids):
    warnings = []
    lines = cues(slide, ids, 0.75, warnings)
    assert not warnings, warnings
    return lines


def edited(slide, ids):
    original = dump(slide)
    clone = deepcopy(slide)
    mapping = {}
    for i, tn in enumerate(clone.iter(q("cTn")), 101):
        mapping[tn.get("id")] = str(i)
        tn.set("id", str(i))
    for ref in clone.iter(q("tn")):
        ref.set("val", mapping[ref.get("val")])
    first = clone.find(".//p:cTn[@presetClass]", NS)
    first.find("p:stCondLst/p:cond", NS).set("delay", "73")
    joint = clone.findall(".//p:cTn[@presetClass]", NS)[2]
    for clock in joint.findall(".//p:cBhvr/p:cTn", NS):
        clock.set("dur", str(2 * int(clock.get("dur"))))
        for cond in clock.iter(q("cond")):
            cond.set("delay", str(2 * int(cond.get("delay"))))
    lines = read(clone, ids)
    assert "bezier=" in lines[0] and "delay=0.073" in lines[0]
    assert "0.7/120/-70/45/1.35/1,2.4/340/0/180/0.8/1" in lines[2]
    assert "duration=2.4" in lines[2]
    joint.find(".//p:animRot/p:cBhvr/p:cTn", NS).set("dur", "600")
    # A real path edit or timing change within a single leg invalidates
    # even portable hints. Other shapes keep their analytical curves.
    last = first.findall(".//p:animMotion", NS)[-1]
    last.set("path", last.get("path").split(" L ")[0] + " L 0.625 0 E")
    lines = read(clone, ids)
    assert "bezier=" not in lines[0] and "1.2/600/0/180/1/1" in lines[0]
    assert "ease=spring" in lines[1]
    assert "0.6/" in lines[2]
    for root in (slide, without_hints(slide)):
        before = read(root, ids)
        after = [s.replace("duration=1.2", "duration=1.753,delay=0.031") for s in before]
        out = retime(root, ids, 0.75, before, after)
        assert out is not None
        result = read(out, ids)
        assert all("duration=1.753" in s and "delay=0.031" in s for s in result)
        assert "1.753/340" in result[2]
        for node in out.findall(".//p:cTn[@presetClass]", NS):
            for tag in ("animMotion", "animRot", "animScale"):
                end = 0
                for clock in node.findall(f"p:childTnLst/p:{tag}/p:cBhvr/p:cTn", NS):
                    cond = clock.find("p:stCondLst/p:cond", NS)
                    assert (int(cond.get("delay")) if cond is not None else 0) == end
                    end += int(clock.get("dur"))
                assert end in (0, 1753)
        assert (
            retime(root, ids, 0.75, before, [s.replace("start=with", "start=click") for s in before]) is None
        )
    assert original == dump(slide)


def native():
    # Independent clocks and targets in the same effect. Child "onEnd"
    # references beat the generic after-effect delay.
    slide = xml(b"""<sld xmlns="http://schemas.openxmlformats.org/presentationml/2006/main">
      <timing><tnLst><seq><cTn id="1" nodeType="mainSeq"><childTnLst><par><cTn id="2">
      <stCondLst><cond delay="indefinite"/><cond evt="onBegin" delay="81"><tn val="1"/></cond></stCondLst>
      <childTnLst>
        <par><cTn id="3" presetClass="path"><childTnLst>
          <animMotion path="M 0 0 l 0.25 0 l 0 0.25 E"><cBhvr><cTn id="4" dur="1000" spd="200%"/>
             <tgtEl><spTgt spid="5"/></tgtEl></cBhvr></animMotion>
          <animRot by="5400000"><cBhvr><cTn id="5" dur="250"><stCondLst><cond delay="250"/></stCondLst></cTn>
             <tgtEl><spTgt spid="5"/></tgtEl></cBhvr></animRot>
          <animScale><cBhvr><cTn id="6" dur="500"/><tgtEl><spTgt spid="5"/></tgtEl></cBhvr>
             <by x="150%" y="150%"/></animScale>
          <animRot by="-5400000"><cBhvr><cTn id="7" dur="750" accel="100%"/>
             <tgtEl><spTgt spid="6"/></tgtEl></cBhvr></animRot>
        </childTnLst></cTn></par>
        <par><cTn id="8" presetClass="emph" repeatCount="2000" autoRev="1">
          <stCondLst><cond evt="onEnd" delay="40"><tn val="3"/></cond></stCondLst>
          <childTnLst><animRot by="10800000"><cBhvr><cTn id="9" dur="200"/>
             <tgtEl><spTgt spid="6"/></tgtEl></cBhvr></animRot></childTnLst>
        </cTn></par>
        <par><cTn id="10" presetClass="entr" nodeType="afterEffect">
          <childTnLst><animEffect filter="fade" transition="in"><cBhvr><cTn id="11" dur="500"/>
             <tgtEl><spTgt spid="7"/></tgtEl></cBhvr></animEffect></childTnLst>
        </cTn></par>
      </childTnLst></cTn></par></childTnLst></cTn></seq></tnLst></timing></sld>""")
    ids = {"5": "a", "6": "b", "7": "c"}
    lines = read(slide, ids)
    assert len(lines) == 4 and all("start=with" in line for line in lines)
    assert "0.25/210/0/0/1.25/1" in lines[0] and "0.5/240/180/90/1.5/1" in lines[0]
    assert "angle=-90,bezier=" in lines[1] and "delay=0.081" in lines[1]
    assert "duration=0.2,repeat=2,reverse,delay=0.871" in lines[2]
    assert "delay=1.671" in lines[3]
    after = lines.copy()
    after[2] = after[2].replace("duration=0.2", "duration=0.3")
    after[3] = after[3].replace("delay=1.671", "delay=2.071")
    changed = retime(slide, ids, 0.75, lines, after)
    assert changed is not None and read(changed, ids) == after
    assert changed.find(".//p:cond[@evt='onEnd']/p:tn", NS).get("val") == "3"
    assert points("M 0 0 L 1 1 c 0 1 1 0 1 1 e")[-1] == (2, 2)
    assert len(points("M 0 0 C .1 0 .2 .3 .4 -.2 E")) == 33


def check(folder):
    before = compile_pdf(folder, "probe", PROBE)
    pptx = folder / "probe.pptx"
    subprocess.run(
        [
            "uv",
            "run",
            TOOLS / "saiku-pptx.py",
            "export",
            before,
            pptx,
            "--width",
            "1920",
            "--png-only",
            "--strict",
        ],
        check=True,
    )
    with ZipFile(pptx) as package:
        slide, next_slide = [xml(package.read(f"ppt/slides/slide{i}.xml")) for i in (1, 2)]
    ids = {
        el.get("id"): el.get("name")[2:] for el in slide.iter(q("cNvPr")) if el.get("name").startswith("!!")
    }
    assert set(ids.values()) == {"beam", "spring", "joint", "smooth", "arc", "brake", "pivot"}
    assert next_slide.find(".//p:cNvPr[@name='!!beam']", NS) is not None
    assert next_slide.find(".//mc:Fallback/p:transition/p:fade", NS) is not None
    morph = next_slide.find(".//p159:morph", NS)
    assert morph.get("option") == "byObject"
    assert transition(next_slide, []) == "transition=morph,duration=0.827,direction=right"
    morph.set("option", "byWord")
    warnings = []
    assert "transition=morph" in transition(next_slide, warnings) and warnings
    morph.getparent().set("advTm", "5700")
    add(morph.getparent(), "sndAc")
    assert retime_morph(next_slide, {"transition": {"type": "morph", "duration": 1.753}})
    assert morph.getparent().get("advTm") == "5700" and morph.getparent().find(q("sndAc")) is not None
    assert morph.get("option") == "byWord" and "duration=1.753" in transition(next_slide, [])
    assert next_slide.find(".//mc:Fallback/p:transition", NS).get("spd") == "slow"
    assert not retime_morph(next_slide, {"transition": {"type": "fade", "duration": 0.3}})
    for scale in slide.iter(q("animScale")):
        assert [a.text for a in scale.iter(q("attrName"))] == ["ScaleX", "ScaleY"]
    edited(slide, ids)
    stripped = without_hints(slide)
    lines = read(stripped, ids)
    assert len(lines) == 7
    text = re.sub(r"\\saikuanimate\[id=(\w+),.*?\]\{(\w+)\}", r"\\saikuobject{\1}{\2}", PROBE)
    text = text.replace(r"\end{frame}", "\n".join(lines) + "\n" + r"\end{frame}", 1)
    after = compile_pdf(folder, "reimport", text)
    output = folder / "samples.json"
    subprocess.run(["node", TOOLS / "test-pptx-timing.mjs", output, before, after], check=True)
    reference, restored = json.loads(output.read_text())
    assert set(reference) == set(restored) == set(ids.values())
    for node in stripped.findall(".//p:cTn[@presetClass]", NS):
        ident = ids[node.find(".//p:spTgt", NS).get("spid")]
        if ident in ("smooth", "arc"):
            clocks = node.findall("p:childTnLst/p:animMotion/p:cBhvr/p:cTn", NS)
            assert len(clocks) > 1 and all(
                "accel" not in c.attrib and "decel" not in c.attrib for c in clocks
            )
        native = errors(sample(node), reference[ident])
        player = errors(restored[ident], reference[ident])
        print(f"{ident:8} XML {[round(x, 6) for x in native]}   reimport {[round(x, 6) for x in player]}")
        for dx, dr, ds in (native, player):
            assert dx < 0.33 and dr < 0.16 and ds < 0.0011


def counting(folder):
    """A counted number rests at its last value. Its step stays, and nothing pulses in its place."""
    source = r"""\documentclass{beamer}
\usepackage{saiku}
\begin{document}
\begin{frame}\saikucount[duration=2]{0}{30}\end{frame}
\end{document}
"""
    pptx, report = folder / "count.pptx", folder / "count.json"
    subprocess.run(
        ["uv", "run", TOOLS / "saiku-pptx.py", "export", compile_pdf(folder, "count", source), pptx]
        + ["--editable", "--report", report],
        check=True,
    )
    warnings = [w for page in json.loads(report.read_text()) for w in page["warnings"]]
    assert len(warnings) == 1 and "count" in warnings[0], warnings
    with ZipFile(pptx) as package:
        slide = xml(package.read("ppt/slides/slide1.xml"))
    assert len(slide.findall(".//p:cTn[@presetClass]", NS)) == 1
    sizes = [by.get("x") for by in slide.findall(".//p:animScale/p:by", NS)]
    assert sizes and set(sizes) == {"100000"}, sizes


if __name__ == "__main__":
    native()
    BUILD.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=BUILD) as folder:
        check(Path(folder))
        counting(Path(folder))
