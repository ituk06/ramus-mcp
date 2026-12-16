"""Translate live Ramus diagram elements to editable MCP records."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from .diagram import SIDES, Arrow, Block, Diagram, inside, layout


def launch(path):
    exe = os.environ.get("RAMUS_EXECUTABLE")
    if not exe:
        if sys.platform == "darwin":
            exe = "/Applications/Ramus.app/Contents/MacOS/Ramus"
        else:
            exe = shutil.which("Ramus.exe" if os.name == "nt" else "ramus")
    if not exe or not Path(exe).is_absolute() or not Path(exe).is_file():
        raise ValueError("Set RAMUS_EXECUTABLE to the absolute Ramus executable path")
    args = [exe]
    if sys.platform == "darwin":
        args.append("--hide-splash")
    with open(os.devnull, "r+b") as null:
        proc = subprocess.Popen(
            [*args, str(path)],
            stdin=null,
            stdout=null,
            stderr=null,
            start_new_session=True,
        )
    return dict(filename=path.name, launch_requested=True, pid=proc.pid)


def graph(z, model, rows):
    def table(key):
        return [
            r
            for r, _ in rows(
                fromstring(z.read("data/" + key + ".xml"), forbid_dtd=True)
            )
        ]

    live = {
        r["ELEMENT_ID"]
        for r in table("elements")
        if r["REMOVED_BRANCH_ID"] == "2147483647"
    }
    names = {e["id"]: e["name"] for e in model["streams"]}
    links = table("Core/attribute_other_elements")
    selected = {
        r["ELEMENT_ID"]: dict(
            id=int(r["ELEMENT_ID"]), page=int(r["OTHER_ELEMENT"]), points=[]
        )
        for r in links
        if r["ATTRIBUTE_ID"] == "35" and r["ELEMENT_ID"] in live
    }
    for r in links:
        if r["ELEMENT_ID"] in selected and r["ATTRIBUTE_ID"] == "36":
            sid = int(r["OTHER_ELEMENT"])
            selected[r["ELEMENT_ID"]].update(stream_id=sid, name=names.get(sid, ""))
    for r in table("IDEF0/attribute_sector_borders"):
        if r["ELEMENT_ID"] in selected:
            s = max(int(r["BORDER_TYPE"]), int(r["FUNCTION_TYPE"]))
            selected[r["ELEMENT_ID"]][
                "source" if r["ATTRIBUTE_ID"] == "41" else "target"
            ] = dict(
                block=int(r["FUNCTION"]),
                side=SIDES[s] if s in range(4) else None,
                crosspoint=int(r["CROSSPOINT"]),
            )
    for r in sorted(
        table("IDEF0/attribute_sector_points"), key=lambda r: int(r["POSITION"])
    ):
        if r["ELEMENT_ID"] in selected:
            selected[r["ELEMENT_ID"]]["points"].append(
                [float(r[k + "_POSITION"]) for k in "XY"]
            )
    for key in ["sectors", "sector_properties"]:
        for r in table("IDEF0/attribute_" + key):
            if r["ELEMENT_ID"] in selected:
                e = selected[r["ELEMENT_ID"]]
                e["show"] = r["SHOW_TEXT"] == "1"
                if "TEXT_X" in r:
                    e["label"] = [float(r["TEXT_" + k]) for k in "XY"]
    fonts = {
        int(r["ELEMENT_ID"]): int(r["SIZE"])
        for r in table("IDEF0/attribute_fonts")
        if r["ATTRIBUTE_ID"] == "25"
    }
    return selected.values(), fonts


def extract(path, parse, rows):
    with ZipFile(path) as z:
        model = parse(z)[0]
        sectors, fonts = graph(z, model, rows)
    raw = model["blocks"]
    nodes = {b["id"] for b in raw}
    pages = {b["parent_id"] for b in raw}
    if len(pages - nodes) != 1 or len({(b["model"], b["notation"]) for b in raw}) != 1:
        raise ValueError("Expected one model and notation")
    notes = []
    blocks = {}
    for page in sorted(pages):
        group = [b for b in raw if b["parent_id"] == page]
        prev = -1
        while group:
            choice = [b for b in group if b["previous_id"] == prev]
            if len(choice) != 1:
                raise ValueError("Ambiguous block order")
            b = choice[0]
            group.remove(b)
            prev = b["id"]
            if not b["name"].strip():
                notes.append(f"Блок B{prev} без названия")
            blocks[prev] = Block(
                id=f"B{prev}",
                name=b["name"].strip() or f"?B{prev}",
                parent=f"B{page}" if page in nodes else "",
                kind=b["kind"],
                font=fonts.get(prev, 11),
                box=[b["bounds"][k] for k in ("x", "y", "width", "height")],
            )
    joints = {}
    arrows = []
    ids = []
    streams = {}
    for e in sectors:
        if e["page"] not in pages:
            if "source" in e and "target" in e:
                raise ValueError(f"Unknown page for sector {e['id']}")
            continue
        ends = [e[k] for k in ("source", "target") if k in e]
        if len(ends) == 1 and ends[0]["block"] < 0 and ends[0]["side"]:
            notes.append(
                f"Неподключённый край {e['id']} будет воссоздан по родительской странице"
            )
            continue
        if not e.get("name", "").strip():
            notes.append(f"Участок {e['id']} без названия потока")
            e["name"] = f"?S{e.get('stream_id', e['id'])}"
            e.setdefault("stream_id", -e["id"])
        if len(e["points"]) < 2 or not all(k in e for k in ("source", "target")):
            raise ValueError(f"Incomplete sector {e['id']} on populated page")
        if streams.setdefault(e["name"].strip(), e["stream_id"]) != e["stream_id"]:
            raise ValueError("Multiple streams with same name: " + e["name"])
        pts = e["points"]
        cfg = dict(name=e["name"], via=pts[1:-1], show=e.get("show", True))
        if cfg["show"] and e.get("label") and inside(e["label"]):
            cfg["label"] = e["label"]
        for key, sidekey, p in (
            ("source", "start", pts[0]),
            ("target", "end", pts[-1]),
        ):
            end = e[key]
            side = end["side"]
            if end["block"] >= 0:
                b = blocks[end["block"]]
                axis = int(side in ("left", "right"))
                f = (p[axis] - b.box[axis]) / b.box[axis + 2]
                cfg.update(
                    {key: b.id, sidekey: side, sidekey + "_fraction": max(0, min(1, f))}
                )
            elif side:
                cfg[key] = side
            else:
                j = f"J{e['page']}_{end['crosspoint']}"
                if joints.setdefault(j, p) != p:
                    raise ValueError("Inconsistent junction " + j)
                cfg[key] = j
        arrows.append(Arrow(**cfg))
        ids.append(e["id"])
    spec = Diagram(
        title=raw[0]["model"],
        notation=raw[0]["notation"],
        uncertainties=notes,
        blocks=list(blocks.values()),
        arrows=arrows,
        junctions=joints,
    )
    return spec, ids, layout(spec)[2]
