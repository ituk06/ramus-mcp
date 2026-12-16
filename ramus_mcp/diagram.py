"""Geometry in Ramus A4 client coordinates. No Ramus runtime required."""

from collections import Counter, defaultdict
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SIDES = ("right", "bottom", "left", "top")
V = [(1, 0), (0, 1), (-1, 0), (0, -1)]
Point = tuple[float, float]
Rect = tuple[float, float, float, float]
Side = Literal["right", "bottom", "left", "top"]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )


class Block(Record):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    name: str = Field(min_length=1, max_length=512)
    parent: str = ""
    kind: Literal["process", "entity", "store"] = "process"
    box: Rect | None = None
    font: int = Field(default=11, ge=6, le=28)


class Arrow(Record):
    name: str = Field(min_length=1, max_length=512)
    source: str
    target: str
    start: Side = "right"
    end: Side = "left"
    start_fraction: float | None = Field(default=None, ge=0, le=1)
    end_fraction: float | None = Field(default=None, ge=0, le=1)
    via: list[Point] = Field(default_factory=list, max_length=48)
    label: Point | None = None
    show: bool = True
    _size: tuple[float, float] | None = None


class Diagram(Record):
    title: str = Field(min_length=1, max_length=200)
    notation: Literal["IDEF0", "DFD"] = "IDEF0"
    blocks: list[Block] = Field(min_length=1, max_length=160)
    arrows: list[Arrow] = Field(default_factory=list, max_length=500)
    junctions: dict[str, Point] = Field(default_factory=dict)
    uncertainties: list[str] = Field(default_factory=list)


def inside(p):
    return 7 <= p[0] <= 793 and 7 <= p[1] <= 437


def port(box, side, fraction):
    x, y, w, h = box
    return [
        (x + w, y + h * fraction),
        (x + w * fraction, y + h),
        (x, y + h * fraction),
        (x + w * fraction, y),
    ][side]


def crosses(a, b, r):
    x, y, w, h = r
    return (
        max(a[0], b[0]) > x
        and min(a[0], b[0]) < x + w
        and max(a[1], b[1]) > y
        and min(a[1], b[1]) < y + h
    )


def simplify(points):
    out = []
    for p in points:
        if out and p == out[-1]:
            continue
        if len(out) > 1 and any(out[-2][k] == out[-1][k] == p[k] for k in (0, 1)):
            out.pop()
        out.append(p)
    if len(out) < 2 or any(a[0] != b[0] and a[1] != b[1] for a, b in zip(out, out[1:])):
        raise ValueError(f"Expected an orthogonal path, got {out}")
    return out


def route(p, q, s, t, via, boxes, used):
    if via:
        return simplify([p, *via, q])
    x, y = p
    u, v = q
    candidates = [[(x, v)], [(u, y)]]
    for mid in [(x + u) / 2, x + 18, x - 18, u + 18, u - 18, 24, 776]:
        candidates.append([(mid, y), (mid, v)])
    for mid in [(y + v) / 2, y + 18, y - 18, v + 18, v - 18, 24, 420]:
        candidates.append([(x, mid), (u, mid)])
    if s is not None and t is not None:
        a, b = x + V[s][0] * 16, y + V[s][1] * 16
        c, d = u + V[t][0] * 16, v + V[t][1] * 16
        candidates.extend([[(a, b), (a, d), (c, d)], [(a, b), (c, b), (c, d)]])
        for h in [20, 424, (b + d) / 2]:
            candidates.append([(a, b), (a, h), (c, h), (c, d)])
        for w in [20, 780, (a + c) / 2]:
            candidates.append([(a, b), (w, b), (w, d), (c, d)])

    # Add lanes beside obstacles when a centerline would cut across a block.
    for left, top, w, h in boxes:
        for lane in (left - 10, left + w + 10):
            candidates.append([(lane, y), (lane, v)])
        for lane in (top - 10, top + h + 10):
            candidates.append([(x, lane), (u, lane)])

    def score(line):
        cost = 18 * len(line)
        for a, b, k in [(line[0], line[1], s), (line[-1], line[-2], t)]:
            if k is not None and sum((b[i] - a[i]) * V[k][i] for i in (0, 1)) <= 0:
                cost += 100000
        for a, b in zip(line, line[1:]):
            cost += sum(abs(a[i] - b[i]) for i in (0, 1))
            cost += 10000 * sum(crosses(a, b, r) for r in boxes)
            for c, d in used:
                if all(
                    max(min(a[i], b[i]), min(c[i], d[i]))
                    <= min(max(a[i], b[i]), max(c[i], d[i]))
                    for i in (0, 1)
                ):
                    cost += 140 if (a[0] == b[0]) == (c[0] == d[0]) else 40
        return cost

    if p == q:
        raise ValueError("Coincident ports")
    return list(
        min(
            dict.fromkeys(
                tuple(simplify([p, *path, q]))
                for path in candidates
                if all(map(inside, path))
            ),
            key=score,
        )
    )


def layout(spec):
    spec = spec.model_copy(deep=True)
    nodes = {b.id: b for b in spec.blocks}
    joints = spec.junctions
    if (
        len(nodes) != len(spec.blocks)
        or (set(nodes) | set(joints)) & set(SIDES)
        or set(nodes) & set(joints)
    ):
        raise ValueError("Use unique IDs, excluding side names")
    if any(not k or not inside(p) for k, p in joints.items()):
        raise ValueError("Invalid junction")
    pages = defaultdict(list)
    warnings = list(spec.uncertainties)
    for b in spec.blocks:
        seen = {b.id}
        key = b.parent
        while key:
            if key not in nodes or key in seen or nodes[key].kind != "process":
                raise ValueError("Invalid parent or cycle for " + b.id)
            seen.add(key)
            key = nodes[key].parent
        if spec.notation == "IDEF0" and b.kind != "process":
            raise ValueError("DFD block in IDEF0")
        pages[b.parent].append(b)
    if spec.notation == "IDEF0" and len(pages[""]) != 1:
        warnings.append("A-0 должен содержать один блок")
    for page, group in pages.items():
        n = len(group)
        if page and spec.notation == "IDEF0" and not 3 <= n <= 6:
            warnings.append(f"{page}: обычно требуется 3–6 блоков")
        for i, b in enumerate(group):
            if not b.box:
                cols = min(5, n) if n > 6 else n
                w = min(
                    260 if n == 1 else 170,
                    650 / cols - 12,
                    max(112, len(b.name) * 4 + 34),
                )
                h = min(110, max(64, 36 + 14 * int(len(b.name) * 6 / w)))
                if n > 6:
                    rows = (n + cols - 1) // cols
                    x, y = 70 + (i % cols) * 660 / cols, 35 + (i // cols) * 380 / rows
                else:
                    f = i / (n - 1) if n > 1 else 0.5
                    x, y = 80 + (640 - w) * f, 54 + (336 - h) * f
                occupied = [other.box for other in group if other.box]

                def free(cx, cy):
                    return (
                        inside((cx, cy))
                        and inside((cx + w, cy + h))
                        and not any(
                            crosses((cx - 6, cy - 6), (cx + w + 6, cy + h + 6), rect)
                            for rect in occupied
                        )
                    )

                if not free(x, y):
                    options = [
                        (a, b)
                        for a in range(32, 780, 16)
                        for b in range(28, 424, 16)
                        if free(a, b)
                    ]
                    if not options:
                        raise ValueError("No room on page for " + b.id)
                    x, y = min(
                        options,
                        key=lambda pair: (pair[0] - x) ** 2 + (pair[1] - y) ** 2,
                    )
                b.box = tuple(round(k, 2) for k in (x, y, w, h))
            x, y, w, h = b.box
            if min(w, h) < 10 or not inside((x, y)) or not inside((x + w, y + h)):
                raise ValueError("Box outside canvas: " + b.id)
            if len(b.name) * b.font * 0.58 > (w - 10) * max(
                1, (h - 18) // (1.25 * b.font)
            ):
                warnings.append("Проверьте размер подписи " + b.id)
        for a, b in combinations(group, 2):
            x, y, w, h = a.box
            if crosses((x, y), (x + w, y + h), b.box):
                warnings.append(f"Пересечение {a.id}, {b.id}")
    connections = defaultdict(list)
    ends = []
    for i, e in enumerate(spec.arrows):
        pair = []
        for j, key in enumerate((e.source, e.target)):
            if key in nodes:
                side = SIDES.index(e.end if j else e.start)
                connections[key, side].append((i, j))
                if spec.notation == "IDEF0" and (side == 0) == bool(j):
                    warnings.append("Направление IDEF0: " + e.name)
            elif key in SIDES:
                side = SIDES.index(key)
                if spec.notation == "IDEF0" and (side == 0) != bool(j):
                    warnings.append("Граница IDEF0: " + e.name)
            elif key in joints:
                side = None
            else:
                raise ValueError("Unknown endpoint: " + key)
            pair.append((key, side))
        ends.append(pair)
    # Propagate page ownership through junction chains.
    owner = {k: b.parent for k, b in nodes.items()}
    for _ in range(len(joints) + 1):
        changed = False
        for e in spec.arrows:
            for a, b in [(e.source, e.target), (e.target, e.source)]:
                if a in owner and b in joints and b not in owner:
                    owner[b] = owner[a]
                    changed = True
        if not changed:
            break
    used = defaultdict(list)
    paths = []
    for i, (e, pair) in enumerate(zip(spec.arrows, ends)):
        pg = {owner[k] for k, _ in pair if k in owner}
        if len(pg) != 1:
            raise ValueError("Cross-page or disconnected arrow: " + e.name)
        page = pg.pop()
        pts = [None, None]
        dirs = []
        for j, (k, s) in enumerate(pair):
            if k in nodes:
                slots = connections[k, s]
                f = e.end_fraction if j else e.start_fraction
                if f is None:
                    f = (slots.index((i, j)) + 1) / (len(slots) + 1)
                pts[j] = port(nodes[k].box, s, f)
            elif k in joints:
                pts[j] = joints[k]
            else:
                s = (s + 2) % 4
            dirs.append(s)
        for j, (k, s) in enumerate(pair):
            if k in SIDES:
                ref = e.via[-1 if j else 0] if e.via else pts[1 - j]
                pts[j] = [(793, ref[1]), (ref[0], 437), (7, ref[1]), (ref[0], 7)][s]
        boxes = [b.box for b in pages[page]]
        line = route(*pts, *dirs, e.via, boxes, used[page])
        if not all(map(inside, line)) or (e.label and not inside(e.label)):
            raise ValueError("Outside canvas: " + e.name)
        for a, b in zip(line, line[1:]):
            if any(crosses(a, b, r) for r in boxes):
                warnings.append("Стрелка пересекает блок: " + e.name)
            used[page].append((a, b))
        paths.append((page, e, line))
    for k in joints:
        degree = [
            sum(getattr(e, f) == k for e in spec.arrows) for f in ("source", "target")
        ]
        if not min(degree) or sum(degree) < 3:
            raise ValueError("Expected split or merge: " + k)
    for b in spec.blocks:
        if spec.notation == "IDEF0":
            for s in (0, 3):
                if not connections[b.id, s]:
                    warnings.append(
                        f"{b.id}: нет " + ("выхода" if s == 0 else "управления")
                    )
        if b.id in pages:
            upper = Counter(
                (s, spec.arrows[i].name)
                for (key, s), slots in connections.items()
                if key == b.id
                for i, j in slots
            )
            lower = Counter(
                (SIDES.index(k), e.name)
                for p, e, _ in paths
                if p == b.id
                for k in (e.source, e.target)
                if k in SIDES
            )
            if upper != lower:
                warnings.append(
                    f"{b.id}: проверьте баланс границ {list((upper - lower) + (lower - upper))}"
                )
    from .labels import place

    place(pages, paths, warnings)
    return spec, paths, list(dict.fromkeys(warnings))


def attach(base, parent, page):
    """Combine independently scanned pages without ID collisions."""
    if base.notation != page.notation or not any(b.id == parent for b in base.blocks):
        raise ValueError("Check parent and notation")
    if any(b.parent == parent for b in base.blocks):
        raise ValueError("Parent already has a child page")
    result = base.model_copy(deep=True)
    names = {
        k: parent + "_" + k for k in [b.id for b in page.blocks] + list(page.junctions)
    }
    for b in page.blocks:
        result.blocks.append(
            b.model_copy(
                update=dict(
                    id=names[b.id], parent=names[b.parent] if b.parent else parent
                )
            )
        )
    for e in page.arrows:
        result.arrows.append(
            e.model_copy(
                update=dict(
                    source=names.get(e.source, e.source),
                    target=names.get(e.target, e.target),
                )
            )
        )
    result.junctions.update({names[k]: v for k, v in page.junctions.items()})
    result.uncertainties.extend(page.uncertainties)
    combined = Diagram.model_validate(result.model_dump())
    layout(combined)
    return combined


def decompose(base, parent, steps, flows):
    if (
        base.notation != "IDEF0"
        or not 2 <= len(steps) <= 6
        or len(flows) != len(steps) - 1
    ):
        raise ValueError("Expected 2–6 IDEF0 steps and one flow between adjacent steps")
    blocks = [Block(id=f"S{i + 1}", name=name) for i, name in enumerate(steps)]
    arrows = [
        Arrow(source=a.id, target=b.id, name=f)
        for a, b, f in zip(blocks, blocks[1:], flows)
    ]
    child = Diagram(title=base.title, blocks=blocks, arrows=arrows)
    child = layout(child)[0]
    controls = []
    for e in base.arrows:
        if e.source == parent:
            child.arrows.append(
                Arrow(source=blocks[-1].id, target="right", name=e.name)
            )
        if e.target != parent:
            continue
        if e.end == "top":
            controls.append(e.name)
        elif e.end in ("left", "bottom"):
            child.arrows.append(
                Arrow(source=e.end, target=blocks[0].id, end=e.end, name=e.name)
            )
    for j, name in enumerate(controls):
        fraction = (j + 1) / (len(controls) + 1)
        y = 15 + 30 * fraction
        src = "top"
        for i, b in enumerate(child.blocks):
            x = port(b.box, 3, fraction)[0]
            if i < len(blocks) - 1:
                k = f"J{j}_{i}"
                child.junctions[k] = (x, y)
                child.arrows.append(Arrow(source=src, target=k, name=name, show=i == 1))
                src = k
            child.arrows.append(
                Arrow(
                    source=src,
                    target=b.id,
                    end="top",
                    end_fraction=fraction,
                    via=[(x, y)] if i == len(blocks) - 1 else [],
                    name=name,
                    show=len(blocks) == 2 and i == 1,
                )
            )
    return attach(base, parent, child)
