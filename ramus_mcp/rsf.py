"""Write a new model using only the schema and style defaults of a local 2.0.2 file."""

import io
import itertools
import json
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml.ElementTree import fromstring

from .diagram import SIDES, V


def xml(tree):
    return ET.tostring(tree, encoding="utf-8", xml_declaration=True)


def schema_archive():
    config = json.loads(
        Path(__file__).with_name("schema.json").read_text(encoding="utf-8")
    )
    buffer = io.BytesIO()
    now = datetime.now()
    stamp = now.strftime("%a %b %d %H:%M:%S %Y")
    with ZipFile(buffer, "w") as archive:
        for path, (name, fields, rows) in config["tables"].items():
            t = ET.Element(
                "table",
                {
                    "generate-from-table": name,
                    "generate-time": stamp,
                    "prefix": "ramus_",
                },
            )
            fs = ET.SubElement(t, "fields")
            for idx, (field, kind) in enumerate(fields):
                ET.SubElement(fs, "field", id=str(idx), name=field, type=kind)
            data = ET.SubElement(t, "data")
            for record in rows:
                row = ET.SubElement(data, "row")
                for idx, v in enumerate(record):
                    if v is not None:
                        ET.SubElement(row, "f", id=str(idx)).text = v
            archive.writestr(path, xml(t))
        meta = ET.Element("properties")
        for key, value in dict(
            config["meta"],
            CurrentTimeMillis=str(int(now.timestamp() * 1000)),
            CurrentDateTime=stamp,
        ).items():
            ET.SubElement(meta, "entry", key=key).text = value
        archive.writestr("data/application_metadata.xml", xml(meta))
        archive.writestr("data/sequences.xml", b"<properties/>")
    buffer.seek(0)
    return buffer, config["style"]


def write(template, target, spec, paths):
    trees = {}
    entries = {}
    default_style = None
    if template is None:
        template, default_style = schema_archive()
    with ZipFile(template) as z:
        if sum(f.file_size for f in z.infolist()) > 64 * 1024**2:
            raise ValueError("Template too large")
        for path in z.namelist():
            if not path.startswith("data/") or not path.endswith(".xml"):
                continue
            root = fromstring(z.read(path))
            if root.tag == "table":
                key = path.split("/")[-1][:-4].removeprefix("attribute_")
                trees[key] = root
                entries[path] = root
            elif path in ("data/application_metadata.xml", "data/sequences.xml"):
                entries[path] = root

    def records(key):
        table = trees[key]
        fields = {f.get("id"): f.get("name") for f in table.find("fields")}
        return [
            {fields[f.get("id")]: f.text for f in row} for row in table.find("data")
        ]

    def add(key, *values):
        table = trees[key]
        fields = table.find("fields")
        if len(values) != len(fields):
            raise ValueError("Unexpected columns: " + key)
        row = ET.SubElement(table.find("data"), "row")
        for f, v in zip(fields, values):
            if v is not None:
                ET.SubElement(row, "f", id=f.get("id")).text = str(v)

    qs = records("qualifiers")
    attrs = records("attributes")
    if (
        len(qs) != 14
        or qs[-1]["ATTRIBUTE_FOR_NAME"] != "55"
        or len(attrs) != 55
        or attrs[-1]["ATTRIBUTE_ID"] != "55"
        or records("branches")
        or [q["QUALIFIER_NAME"] for q in qs[5:9]]
        != ["F_SECTORS", "F_STREAMS", "F_BASE_FUNCTIONS", "F_MODEL_TREE"]
    ):
        raise ValueError("Use a standard single-model Ramus 2.0.2 template")
    visual = next(
        (
            r["VISUAL_ATTRIBUTES"]
            for r in records("sectors")
            if r.get("VISUAL_ATTRIBUTES")
        ),
        default_style,
    )
    keep = {
        "attributes",
        "qualifiers",
        "persistents",
        "persistent_fields",
        "qualifiers_attributes",
        "other_element_properties",
        "element_list_properties",
    }
    for k, t in trees.items():
        if k not in keep:
            t.find("data").clear()
    trees["qualifiers"].find("data")[-1].find("f[@id='1']").text = spec.title
    trees["attributes"].find("data")[-1].find("f[@id='1']").text = "Название"
    ids = itertools.count(1)

    def element(q):
        i = next(ids)
        add("elements", i, "", q, 0, 2147483647)
        return i

    for q in [8, 3, 8, 9]:
        element(q)
    for i, par in [(1, 0), (2, -1), (3, 0), (4, -1)]:
        add("hierarchicals", 1, i, -1, par, par, 0)
    for i, j, v in [(8, 2, "Название"), (9, 2, "Core.Text"), (8, 4, spec.title)]:
        add("texts", i, j, v, 0)
    for i, j, v in [(44, 1, 8), (7, 2, 55), (44, 3, 14), (6, 4, 14)]:
        add("longs", i, j, v, 0)
    now = datetime.now()
    date = f"{now.month}/{now.day}/{now.year % 100:02}, {now.hour % 12 or 12}:{now.minute:02}\u202f{'AM' if now.hour < 12 else 'PM'}"
    add(
        "model_preferences",
        45,
        date,
        date,
        "",
        "A4",
        3,
        None,
        "",
        spec.title,
        None,
        "",
        0,
    )
    dfd = spec.notation == "DFD"
    if dfd:
        add("decomposition_types", 29, 3, 1, 0)
    add("visual_datas", 20, "8280808080808080", 3, 0)
    index = {"": 3, **{b.id: element(14) for b in spec.blocks}}
    prev = defaultdict(lambda: -1)
    parents = {b.parent for b in spec.blocks}
    for b in spec.blocks:
        i = index[b.id]
        add("hierarchicals", 1, i, -1, index[b.parent], prev[b.parent], 0)
        prev[b.parent] = i
        add("texts", 55, i, b.name, 0)
        x, y, w, h = b.box
        add("rectangles", 24, i, h, w, x, y, 0)
        add(
            "function_types",
            27,
            i,
            {"process": 1, "entity": 1001, "store": 1002}[b.kind],
            0,
        )
        add("decomposition_types", 29, i, 1 if dfd else -1, 0)
        add("visual_datas", 20, "8280808080808080" if b.id in parents else "", i, 0)
        add("fonts", 25, i, "Dialog", b.font, 0, 0)
        add("statuses", 26, i, "", 0, 0)
        add("colors", 22, -1, i, 0)
        add("colors", 23, -16777216, i, 0)
        add("dates", 31, i, date, 0)
    streams = {}
    last = -1
    for e in spec.arrows:
        if e.name not in streams:
            i = element(7)
            streams[e.name] = i
            add("texts", 39, i, e.name, 0)
            add("hierarchicals", 1, i, -1, -1, last, 0)
            last = i
    cp = itertools.count(1)
    ordinate = itertools.count(1)
    joins = {k: next(cp) for k in spec.junctions}
    ports = defaultdict(deque)
    # Only connected ordinates may move together when a user drags a branch.
    groups = {}

    def root(k):
        while k in groups:
            k = groups[k]
        return k

    for _, edge, line in paths:
        if edge.source in joins and edge.target in joins:
            for axis in (0, 1):
                if len({pt[axis] for pt in line}) == 1:
                    a = root((edge.source, axis))
                    b = root((edge.target, axis))
                    if a != b:
                        groups[b] = a
    junction_coords = {}

    def sector(page, e, line, ends, show):
        i = element(6)
        add("other_elements", 35, i, index[page], 0)
        add("other_elements", 36, i, streams[e.name], 0)
        add("sectors", None, 40, 0, -1, i, int(show), 0, visual, 0)
        for j, end in enumerate(ends):
            if end:
                border, cross, func, side = end
                add("sector_borders", 41 + j, border, cross, i, func, side, 0, 0)
        coords = [{}, {}]
        if all(ends):
            for name, pt in [(e.source, line[0]), (e.target, line[-1])]:
                if name in joins:
                    for axis in (0, 1):
                        key = root((name, axis))
                        if key not in junction_coords:
                            junction_coords[key] = next(ordinate)
                        coords[axis][pt[axis]] = junction_coords[key]
        for j, (x, y) in enumerate(line):
            point_type = -1
            if j in (0, len(line) - 1):
                end = ends[0 if j == 0 else 1]
                if end and end[2] < 0 and all(ends):
                    point_type = int(x == line[1 if j == 0 else -2][0])
            for k, v in enumerate((x, y)):
                if v not in coords[k]:
                    coords[k][v] = next(ordinate)
            add(
                "sector_points",
                37,
                i,
                point_type,
                j,
                coords[0][x],
                x,
                coords[1][y],
                y,
                0,
            )
        a, b = max(
            zip(line, line[1:]), key=lambda ab: sum(abs(u - v) for u, v in zip(*ab))
        )
        width = min(115, 6 + len(e.name) * 5)
        height = 10 * (1 + len(e.name) // 22)
        x = (a[0] + b[0]) / 2
        y = (a[1] + b[1]) / 2
        if a[0] == b[0]:
            x += width / 2 + 4
        else:
            y -= height + 3
        if e.label and show:
            x, y = e.label
            width, height = e._size or (width, height)
        add(
            "sector_properties",
            38,
            i,
            int(show),
            0,
            height,
            width,
            max(7, min(793 - width, x)),
            max(7, min(437 - height, y)),
            0,
            1,
            0,
        )

    depth = {"": 0}

    def level(k):
        if k not in depth:
            depth[k] = 1 + level(next(b.parent for b in spec.blocks if b.id == k))
        return depth[k]

    for page, e, line in sorted(paths, key=lambda r: level(r[0])):
        ends = []
        for j, k in enumerate([e.source, e.target]):
            if k in index:
                s = SIDES.index(e.end if j else e.start)
                c = next(cp)
                ports[k, s, e.name].append((c, line[-1 if j else 0]))
                ends.append((-1, c, index[k], s))
            elif k in joins:
                ends.append((-1, joins[k], -1, -1))
            else:
                s = SIDES.index(k)
                queue = ports[page, s, e.name]
                c = queue.popleft()[0] if queue else next(cp)
                ends.append((s, c, -1, -1))
        sector(page, e, line, ends, e.show)
    # Ramus stores a short segment inside each undecomposed process.
    for (key, s, name), queue in ports.items():
        if not queue or next(b.kind for b in spec.blocks if b.id == key) != "process":
            continue
        for c, p in queue:
            edge = (793, 437, 7, 7)[s]
            a = (edge, p[1]) if s % 2 == 0 else (p[0], edge)
            b = tuple(a[i] - 30 * V[s][i] for i in (0, 1))
            end = (s, c, -1, -1)
            e = next(e for e in spec.arrows if e.name == name)
            sector(
                key,
                e,
                [b, a] if s == 0 else [a, b],
                [None, end] if s == 0 else [end, None],
                True,
            )
    seq = entries["data/sequences.xml"]
    for k, v in [
        ("crosspoint_sequence", next(cp)),
        ("ordinates__sequence", next(ordinate)),
    ]:
        node = seq.find(f"entry[@key='{k}']")
        if node is None:
            node = ET.SubElement(seq, "entry", key=k)
        node.text = str(v)
    with ZipFile(target, "x", compression=ZIP_DEFLATED) as out:
        for path, tree in entries.items():
            data = xml(tree)
            if tree.tag == "properties":
                data = data.replace(
                    b"<properties>",
                    b'<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n<properties>',
                )
            out.writestr(path, data)
    return index
