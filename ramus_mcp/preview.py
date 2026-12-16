"""Portable approximate preview, independent of the Java runtime."""

import io
import math
import textwrap

from PIL import Image, ImageDraw, ImageFont


def font(size):
    for path in [
        "arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def draw(spec, paths, page):
    image = Image.new("RGB", (1600, 888), "white")
    canvas = ImageDraw.Draw(image)
    ink = "#18232c"
    for parent, e, points in paths:
        if parent != page:
            continue
        line = [(round(2 * x), round(2 * y)) for x, y in points]
        canvas.line(line, fill=ink, width=2)
        (a, b), (x, y) = line[-2:]
        if e.target not in spec.junctions:
            angle = math.atan2(y - b, x - a)
            canvas.polygon(
                [(x, y)]
                + [
                    (x - 14 * math.cos(angle + delta), y - 14 * math.sin(angle + delta))
                    for delta in [-0.38, 0.38]
                ],
                fill=ink,
            )
        else:
            canvas.ellipse((x - 3, y - 3, x + 3, y + 3), fill=ink)
        if e.show:
            (a, b), (x, y) = max(
                zip(line, line[1:]), key=lambda segment: math.dist(*segment)
            )
            pos = (
                tuple(k * 2 for k in e.label)
                if e.label
                else ((a + x) / 2 + (10 if a == x else 0), (b + y) / 2 - 13)
            )
            canvas.multiline_text(
                pos,
                textwrap.fill(
                    e.name,
                    max(1, int((e._size[0] - 6) / 5)),
                    break_long_words=False,
                    break_on_hyphens=False,
                )
                if e._size
                else e.name,
                anchor="la" if e.label else ("lm" if a == x else "mm"),
                fill=ink,
                font=font(16),
                stroke_width=2,
                stroke_fill="white",
            )
    for block in spec.blocks:
        if block.parent != page:
            continue
        x, y, w, h = [v * 2 for v in block.box]
        rect = (x, y, x + w, y + h)
        if block.kind == "store":
            canvas.line(
                [(x + w, y), (x, y), (x, y + h), (x + w, y + h)], fill=ink, width=2
            )
            canvas.line((x + 18, y, x + 18, y + h), fill=ink, width=2)
        else:
            canvas.rounded_rectangle(
                rect,
                radius=18 if spec.notation == "DFD" and block.kind == "process" else 0,
                outline=ink,
                width=2,
            )
            if block.kind == "entity":
                canvas.line(
                    [(x + 5, y + h), (x + 5, y + 5), (x + w, y + 5)], fill=ink, width=2
                )
        wrapped = textwrap.fill(
            block.name, width=max(3, int((w - 18) / (block.font * 1.14)))
        )
        canvas.multiline_text(
            (x + w / 2, y + h / 2),
            wrapped,
            font=font(block.font * 2),
            align="center",
            anchor="mm",
            fill=ink,
        )
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
