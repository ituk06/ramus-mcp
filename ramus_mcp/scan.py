"""Local screenshot analysis. Pixel coordinates are normalized to the Ramus page."""

import json
import re
import subprocess
import tempfile
from collections import defaultdict
from math import hypot
from pathlib import Path

from PIL import Image, ImageOps


def load(path, crop=None):
    if path.stat().st_size > 30_000_000:
        raise ValueError("Image too large")
    with Image.open(path, formats=["PNG", "JPEG", "WEBP", "TIFF"]) as raw:
        if raw.width * raw.height > 32_000_000:
            raise ValueError("Image too large")
        im = ImageOps.exif_transpose(raw)
        if crop:
            x, y, w, h = crop
            if min(x, y) < 0 or min(w, h) < 32 or x + w > im.width or y + h > im.height:
                raise ValueError("Invalid crop")
            im = im.crop((x, y, x + w, y + h))
        bg = Image.new("RGB", im.size, "white")
        rgba = im.convert("RGBA")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg.resize((1600, 888), Image.Resampling.LANCZOS)


def ocr(im, warnings):
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "page.png"
            im.save(p)
            proc = subprocess.run(
                [
                    "/usr/bin/swift",
                    str(Path(__file__).with_name("recognize.swift")),
                    str(p),
                ],
                capture_output=True,
                timeout=100,
                check=True,
            )
            data = json.loads(proc.stdout)
            for item in data:
                item["box"] = [round(i, 1) for i in item["box"]]
                item["confidence"] = round(item["confidence"], 2)
            return data
    except (OSError, ValueError, subprocess.SubprocessError):
        warnings.append("Apple Vision недоступен. Перепишите текст по изображению.")
        return []


def strokes(mask, minimum=25):
    """Group neighboring pixel runs into axis-aligned strokes on a 2x canvas."""
    pattern = re.compile(rb"\xff{%d,}" % minimum)
    found = []
    for vertical, view in enumerate((mask, mask.transpose(Image.Transpose.TRANSPOSE))):
        raw = view.tobytes()
        width = view.width
        runs = []
        for i in range(view.height):
            for m in pattern.finditer(raw[i * width : (i + 1) * width]):
                a, b = m.span()
                near = next(
                    (
                        r
                        for r in reversed(runs[-32:])
                        if i - r[1] <= 1 and abs(a - r[2]) <= 6 and abs(b - r[3]) <= 6
                    ),
                    None,
                )
                if near:
                    near[1] = i
                    near[2] = min(a, near[2])
                    near[3] = max(b, near[3])
                else:
                    runs.append([i, i, a, b])
        for low, high, a, b in runs:
            if high - low > 10:
                continue
            k = round((low + high) / 4)
            if not 2 < k < (798 if vertical else 442):
                continue
            a, b = round(a / 2), round((b - 1) / 2)
            found.append([(k, a), (k, b)] if vertical else [(a, k), (b, k)])
    return found[:500]


def geometry(im, notation):
    from PIL import ImageDraw, ImageStat

    gray = im.convert("L")
    if ImageStat.Stat(gray).median[0] < 110:
        gray = ImageOps.invert(gray)
    mask = gray.point(lambda p: 255 if p <= 192 else 0)
    lines = strokes(mask)
    hs = [(a[0], b[0], a[1]) for a, b in lines if a[1] == b[1]]
    vs = [(a[1], b[1], a[0]) for a, b in lines if a[0] == b[0]]
    boxes = []
    kinds = {}
    for x, r, y in hs:
        for u, q, v in hs:
            if not (
                18 <= v - y < 350
                and 32 <= r - x < 700
                and abs(x - u) <= 10
                and abs(r - q) <= 10
            ):
                continue
            bars = [z for t, b, z in vs if abs(t - y) <= 10 and abs(b - v) <= 10]
            left = [z for z in bars if abs(z - x) <= 10]
            right = [z for z in bars if abs(z - r) <= 10]
            if not left:
                continue
            x0 = min(left)
            kind = "process"
            if right:
                x1 = max(right)
                if notation == "DFD" and len(set(left)) >= 2:
                    kind = "entity"
            elif notation == "DFD" and len(set(left)) >= 2:
                x1 = r
                kind = "store"
            else:
                continue
            rect = (x0, y, x1 - x0, v - y)
            if any(max(abs(i - j) for i, j in zip(rect, old)) <= 5 for old in boxes):
                continue
            boxes.append(rect)
            kinds[rect] = kind
    painter = ImageDraw.Draw(mask)
    for x, y, w, h in boxes:
        painter.rectangle(
            (x * 2 - 3, y * 2 - 3, (x + w) * 2 + 3, (y + h) * 2 + 3), fill=0
        )
    boxes.sort(key=lambda b: b[0] + b[1])
    # Short stubs beside a block can be shorter than a printed character.
    # Require both a block and a perpendicular line before keeping them.
    long = strokes(mask)
    lines = long.copy()
    for a, b in strokes(mask, 12):
        if [a, b] in long or a[1] != b[1]:
            continue
        if not any(
            y <= a[1] <= y + h and (abs(a[0] - x - w) <= 3 or abs(b[0] - x) <= 3)
            for x, y, w, h in boxes
        ):
            continue
        if any(
            u[0] == v[0]
            and min(abs(u[0] - a[0]), abs(u[0] - b[0])) <= 6
            and min(abs(u[1] - a[1]), abs(v[1] - a[1])) <= 5
            for u, v in long
        ):
            lines.append([a, b])
    return boxes[:160], lines[:300], kinds


def distance(p, a, b):
    return hypot(*(max(0, min(i, j) - v, v - max(i, j)) for v, i, j in zip(p, a, b)))


def trace(segments, blocks, labels, notes):
    # Join rounded corners. A crossing without an endpoint stays unconnected.
    cuts = [set(line) for line in segments]
    for i, (a, b) in enumerate(segments):
        for j, (c, d) in enumerate(segments):
            if a[1] != b[1] or c[0] != d[0]:
                continue
            p = c[0], a[1]
            if distance(p, a, b) > 5 or distance(p, c, d) > 5:
                continue
            if min(distance(p, v, v) for v in (a, b, c, d)) > 5:
                continue
            # A rounded bend ends just before the perpendicular stroke.
            # Do not join the preceding crossing to that same endpoint.
            if any(
                lo < pos < hi
                and min(pos - lo, hi - pos) <= 5
                and any(
                    other[axis] == other_end[axis]
                    and 0 < (other[axis] - tip) * direction <= 5
                    and distance(
                        tuple(other[axis] if idx == axis else p[idx] for idx in (0, 1)),
                        other,
                        other_end,
                    )
                    <= 5
                    for other, other_end in segments
                )
                for axis, (lo, hi, pos) in enumerate(
                    ((a[0], b[0], p[0]), (c[1], d[1], p[1]))
                )
                for tip, direction in [(lo, -1), (hi, 1)]
                if 0 < (tip - pos) * direction <= 5
            ):
                continue
            for k in (i, j):
                cuts[k] = {v for v in cuts[k] if distance(p, v, v) > 5} | {p}
    graph = defaultdict(set)
    for line in cuts:
        points = sorted(line)
        for a, b in zip(points, points[1:]):
            graph[a].add(b)
            graph[b].add(a)
    if len(graph) > 1500:
        notes.append("Слишком много фрагментов, обрежьте поля.")
        return [], {}
    joints = {p: f"J{i}" for i, p in enumerate(sorted(graph)) if len(graph[p]) > 2}

    def endpoint(p):
        if p in joints:
            return joints[p], None, None
        x, y = p
        candidates = []
        for b in blocks:
            u, v, w, h = b["box"]
            for side, a, c, f in [
                ("left", (u, v), (u, v + h), (y - v) / h),
                ("right", (u + w, v), (u + w, v + h), (y - v) / h),
                ("top", (u, v), (u + w, v), (x - u) / w),
                ("bottom", (u, v + h), (u + w, v + h), (x - u) / w),
            ]:
                if 0 <= f <= 1:
                    candidates.append((distance(p, a, c), b["id"], side, f))
        if candidates and min(candidates)[0] <= 9:
            return min(candidates)[1:]
        gap, k = min(zip([x, 800 - x, y, 444 - y], ["left", "right", "top", "bottom"]))
        if gap < 22:
            return k, None, None
        return None, None, None

    paths = []
    seen = set()
    for start in sorted(graph):
        if len(graph[start]) == 2:
            continue
        for to in sorted(graph[start]):
            if (start, to) in seen:
                continue
            path = [start, to]
            while len(graph[path[-1]]) == 2:
                path.append(next(iter(graph[path[-1]] - {path[-2]})))
            for a, b in zip(path, path[1:]):
                seen.update([(a, b), (b, a)])
            src, dst = endpoint(start), endpoint(path[-1])
            if not src[0] or not dst[0] or src[0] == dst[0]:
                notes.append(f"Проверить участок {start} — {path[-1]}")
                continue

            def output(e):
                if e[1]:
                    return e[1] == "right"
                if e[0] in joints.values():
                    return None
                return e[0] != "right"

            if output(src) is False or output(dst) is True:
                src, dst = dst, src
                path.reverse()
            arrow = {"source": src[0], "target": dst[0], "via": path[1:-1]}
            for prefix, e in [("start", src), ("end", dst)]:
                if e[1]:
                    arrow[prefix] = e[1]
                    arrow[prefix + "_fraction"] = e[2]
            # Restore a short final elbow lost in the arrowhead.
            for idx, adj, border in [(0, 1, src), (-1, -2, dst)]:
                if not border[1]:
                    continue
                horizontal = border[1] in ("left", "right")
                if horizontal != (path[idx][1] == path[adj][1]):
                    box = next(b["box"] for b in blocks if b["id"] == border[0])
                    axis = 0 if horizontal else 1
                    edge = box[axis] + (
                        box[axis + 2] if border[1] in ("right", "bottom") else 0
                    )
                    if abs(path[idx][axis] - edge) > 2:
                        if idx == 0:
                            arrow["via"].insert(0, path[idx])
                        else:
                            arrow["via"].append(path[idx])
            paths.append((path, arrow))
    # Orient junction chains from known inputs and block outputs.
    reached = set()
    for _, edge in paths:
        if edge["source"] not in joints.values():
            reached.add(edge["target"])
    pending = [
        (line, e)
        for line, e in paths
        if e["source"] in joints.values() and e["target"] in joints.values()
    ]
    while pending:
        before = len(pending)
        for line, e in pending.copy():
            if e["source"] not in reached and e["target"] not in reached:
                continue
            if e["target"] in reached and e["source"] not in reached:
                e["source"], e["target"] = e["target"], e["source"]
                line.reverse()
                e["via"] = line[1:-1]
            reached.add(e["target"])
            pending.remove((line, e))
        if before == len(pending):
            notes.append("Проверьте направления между развилками")
            break
    # OCR sometimes treats the arrowhead touching a port as a single digit.
    for item in list(labels):
        x, y, w, h = item["box"]
        if (
            item["confidence"] < 0.5
            and len(item["text"]) == 1
            and max(w, h) <= 16
            and any(
                hypot(x + w / 2 - line[-1][0], y + h / 2 - line[-1][1]) <= 9
                for line, _ in paths
            )
        ):
            labels.remove(item)
    for label in labels:
        x, y, w, h = label["box"]
        center = (x + w / 2, y + h / 2)
        best = min(
            (
                (min(distance(center, a, b) for a, b in zip(line, line[1:])), i)
                for i, (line, _) in enumerate(paths)
            ),
            default=(999, 0),
        )
        if best[0] > 65:
            notes.append("Не привязана подпись " + label["text"])
            continue
        arrow = paths[best[1]][1]
        arrow["name"] = (arrow.get("name", "") + " " + label["text"]).strip()
        arrow["label"] = [max(7, round(x + 1, 1)), max(7, round(y, 1))]
    for _ in range(len(joints) + 1):
        for _, e in paths:
            if "name" in e:
                continue
            names = {
                f["name"]
                for _, f in paths
                if "name" in f
                and set(joints.values())
                & {e["source"], e["target"]}
                & {f["source"], f["target"]}
            }
            if len(names) == 1:
                e.update(name=names.pop(), show=False)
    for i, (_, e) in enumerate(paths):
        if "name" not in e:
            e["name"] = f"?{i + 1}"
            notes.append(f"Проверить подпись {e['name']}")
    return [e for _, e in paths], {v: k for k, v in joints.items()}


def analyze(im, title, notation, local_ocr=False):
    notes = []
    boxes, segments, kinds = geometry(im, notation)
    text = ocr(im, notes) if local_ocr else []
    remaining = text.copy()
    blocks = []
    for i, (x, y, w, h) in enumerate(boxes, 1):
        parts = []
        heights = []
        for item in list(remaining):
            a, b, c, d = item["box"]
            if x < a + c / 2 < x + w and y < b + d / 2 < y + h:
                remaining.remove(item)
                if (
                    re.fullmatch(r"[AА]?[0-9ОO]+(?:\.\d+)*", item["text"].strip("/|"))
                    and b > y + 0.65 * h
                ):
                    continue
                heights.append(d)
                if item["confidence"] < 0.65:
                    notes.append("Сверить текст " + item["text"])
                parts.append(item["text"].lstrip("• "))
        if not parts:
            notes.append(f"Не распознано имя B{i}")
        blocks.append(
            dict(
                id=f"B{i}",
                name=" ".join(parts) or f"?B{i}",
                box=(x, y, w, h),
                font=max(7, min(22, round(sum(heights) / len(heights) * 0.9)))
                if heights
                else 11,
                kind=kinds.get((x, y, w, h), "process"),
            )
        )
    arrows, junctions = trace(segments, blocks, remaining, notes)
    if not blocks:
        notes.append("Контуры не найдены, разметьте рисунок вручную по изображению.")
    if notation == "DFD":
        notes.append("Уточните типы объектов DFD и направления потоков.")
    for t in remaining:
        if t["confidence"] < 0.65:
            notes.append("Сверить текст " + t["text"])
    draft = dict(
        title=title,
        notation=notation,
        blocks=blocks,
        arrows=arrows,
        junctions=junctions,
        uncertainties=notes,
    )
    return dict(draft=draft, ocr=text, segments=segments)
