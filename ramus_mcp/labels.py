"""Shared label placement for native files and the portable renderer."""

import textwrap
from collections import defaultdict
from math import dist


def overlap(a, b):
    x, y, w, h = a
    u, v, r, s = b
    return x < u + r + 2 and u < x + w + 2 and y < v + s + 2 and v < y + h + 2


def place(pages, paths, warnings):
    obstacles = defaultdict(list)
    for page, e, line in paths:
        for (x, y), (u, v) in zip(line, line[1:]):
            obstacles[page].append((min(x, u), min(y, v), abs(u - x), abs(v - y)))
    reserved = {key: [b.box for b in group] for key, group in pages.items()}
    for page, e, line in paths:
        if not e.show:
            continue
        sizes = []
        for limit in [22, 14, 9]:
            words = textwrap.wrap(
                e.name, limit, break_long_words=False, break_on_hyphens=False
            )
            w = min(220, 6 + max(map(len, words)) * 5)
            h = min(400, len(words) * 11)
            if (w, h) not in sizes:
                sizes.append((w, h))
        segments = sorted(zip(line, line[1:]), key=lambda ab: -dist(*ab))

        def candidates():
            for w, h in sizes:
                if e.label:
                    yield (*e.label, w, h)
                for a, b in segments:
                    for f in [0.5, 0.2, 0.8, 0, 1]:
                        x, y = [i + (j - i) * f for i, j in zip(a, b)]
                        for gap in [4, 16, 30]:
                            if a[0] == b[0]:
                                yield x + gap, y - h / 2, w, h
                                yield x - w - gap, y - h / 2, w, h
                            else:
                                yield x - w / 2, y - h - gap, w, h
                                yield x - w / 2, y + gap, w, h

        best = None
        for x, y, w, h in candidates():
            rect = (max(7, min(x, 793 - w)), max(7, min(y, 437 - h)), w, h)
            if any(overlap(rect, r) for r in reserved[page]):
                continue
            hits = sum(overlap(rect, r) for r in obstacles[page])
            if best is None or hits < best[0]:
                best = hits, rect
            if hits == 0:
                break
        if not best or best[0]:
            warnings.append(f"Проверьте подпись {page or 'A-0'}: {e.name}")
        if best:
            x, y, w, h = best[1]
            reserved[page].append(best[1])
            e.label = (x, y)
            e._size = (w, h)
