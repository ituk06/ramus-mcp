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


def geometry(im, notation):
    import cv2 as cv
    import numpy as np

    gray = cv.cvtColor(np.array(im), cv.COLOR_RGB2GRAY)
    if np.median(gray) < 110:
        gray = 255 - gray
    mask = cv.threshold(gray, 192, 255, cv.THRESH_BINARY_INV)[1]
    boxes = []
    for cnt in cv.findContours(
        cv.morphologyEx(mask, cv.MORPH_CLOSE, np.ones((3, 3), np.uint8)),
        cv.RETR_LIST,
        2,
    )[0]:
        x, y, w, h = cv.boundingRect(cnt)
        if not (65 < w < 1400 and 34 < h < 690 and 0.48 < w / h < 10):
            continue
        if abs(cv.contourArea(cnt)) / (w * h) < 0.89:
            continue
        box = tuple(round(n / 2) for n in (x, y, w, h))
        if not any(max(abs(i - j) for i, j in zip(box, b)) <= 5 for b in boxes):
            boxes.append(box)
    boxes.sort(key=lambda b: b[0] + b[1])
    for x, y, w, h in boxes:
        cv.rectangle(
            mask, (2 * x - 3, 2 * y - 3), (2 * (x + w) + 3, 2 * (y + h) + 3), 0, -1
        )
    segments = []
    for size in [(25, 1), (1, 25)]:
        lines = cv.morphologyEx(mask, cv.MORPH_OPEN, cv.getStructuringElement(0, size))
        for cnt in cv.findContours(lines, cv.RETR_EXTERNAL, 2)[0]:
            x, y, w, h = cv.boundingRect(cnt)
            if min(w, h) > 10:
                continue
            if w > h:
                y = round((y + h / 2) / 2)
                if 2 < y < 442:
                    segments.append([(round(x / 2), y), (round((x + w - 1) / 2), y)])
            else:
                x = round((x + w / 2) / 2)
                if 2 < x < 798:
                    segments.append([(x, round(y / 2)), (x, round((y + h - 1) / 2))])
    kinds = {}
    if notation == "DFD":
        # An open store has two parallel horizontals and two close verticals.
        hs = [(a, b) for a, b in segments if a[1] == b[1]]
        vs = [(a, b) for a, b in segments if a[0] == b[0]]
        for x, y, w, h in boxes.copy():
            if any(
                abs(a[0] - x) <= 4 and abs(a[1] - y) <= 4 and abs(b[0] - x - w) <= 4
                for a, b in hs
            ) and any(
                abs(a[0] - x) <= 4 and abs(a[1] - y) <= 4 and abs(b[1] - y - h) <= 4
                for a, b in vs
            ):
                boxes.remove((x, y, w, h))
                rect = (x - 2, y - 2, w + 2, h + 2)
                boxes.append(rect)
                kinds[rect] = "entity"
        for (x, y), (r, _) in hs:
            for (u, v), (q, _) in hs:
                if v - y < 18 or abs(u - x) > 2 or abs(q - r) > 2:
                    continue
                bars = [
                    a[0]
                    for a, b in vs
                    if abs(a[1] - y) < 4
                    and abs(b[1] - v) < 4
                    and x - 2 <= a[0] <= x + 18
                ]
                if len(bars) >= 2 and r - x > 36:
                    rect = (x, y, r - x, v - y)
                    boxes.append(rect)
                    kinds[rect] = "store"
        boxes.sort(key=lambda b: b[0] + b[1])
        segments = [
            line
            for line in segments
            if not any(
                all(
                    x - 2 <= a <= x + w + 2 and y - 2 <= b <= y + h + 2 for a, b in line
                )
                for x, y, w, h in kinds
            )
        ]
    return boxes[:160], segments[:300], kinds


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
            if distance(p, a, b) > 7 or distance(p, c, d) > 7:
                continue
            if min(distance(p, v, v) for v in (a, b, c, d)) > 7:
                continue
            for k in (i, j):
                cuts[k] = {v for v in cuts[k] if distance(p, v, v) > 7} | {p}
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
            paths.append((path, arrow))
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
