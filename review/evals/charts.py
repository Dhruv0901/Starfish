"""Three small charts as SVG text. The numbers are also in a table under each one. Everything drawn is a number or a fixed name."""

from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

WIDTH, HEIGHT, LEFT, BOTTOM, TOP = 640, 200, 40, 26, 14


def _svg(label, inner, height=HEIGHT):
    return format_html('<svg class="chart" viewBox="0 0 {} {}" role="img" aria-label="{}">{}</svg>', WIDTH, height, label, inner)


def _linked(href, tip, inner):
    inner = format_html("<title>{}</title>{}", tip, inner)
    return format_html('<a href="{}" aria-label="{}">{}</a>', href, tip, inner) if href else format_html("<g>{}</g>", inner)


def _grid(marks):
    return format_html_join("", '<line class="grid" x1="{}" x2="{}" y1="{}" y2="{}"/><text class="tick" x="{}" y="{}" text-anchor="end">{}</text>',
                            ((LEFT, WIDTH, y, y, LEFT - 6, y + 4, text) for y, text in marks))


def _days(days, step):
    every = max(1, -(-len(days) // 8))
    return format_html_join("", '<text class="tick" x="{}" y="{}" text-anchor="middle">{}</text>',
                            ((round(LEFT + step * (i + 0.5), 1), HEIGHT - 8, f"{d:%d %b}") for i, d in enumerate(days) if i % every == 0))


def columns(rows, link):
    """Searches a day, with the failed part marked at the base."""
    if not rows:
        return ""
    most, step, room = max(r["n"] for r in rows), (WIDTH - LEFT) / len(rows), HEIGHT - TOP - BOTTOM
    wide = min(24, step - 2)
    marks = []
    for i, r in enumerate(rows):
        x, floor = round(LEFT + step * (i + 0.5) - wide / 2, 1), HEIGHT - BOTTOM
        tall, bad = max(2, r["n"] / most * room), r["failed"] / most * room
        bar = format_html('<rect class="s1" x="{}" y="{}" width="{}" height="{}" rx="3"/>', x, round(floor - tall, 1), round(wide, 1), round(tall, 1))
        if bad:
            bar += format_html('<rect class="bad" x="{}" y="{}" width="{}" height="{}"/>', x, round(floor - max(bad, 2), 1), round(wide, 1), round(max(bad, 2), 1))
        marks.append(_linked(link(day=r["day"].isoformat()), f"{r['day']:%d %b} UTC: {r['n']} searches, {r['failed']} failed", bar))
    grid = _grid([(TOP, f"{most:,}"), (HEIGHT - BOTTOM, "0")])
    return _svg("Recorded searches by UTC day", grid + mark_safe("".join(marks)) + _days([r["day"] for r in rows], step))


def intervals(days, link):
    """The pass rate of each day and capture policy as a dot, with its 95% interval as a line. No line joins them."""
    if not any(d["pass"]["bottom"] for d in days):
        return ""
    step, room = (WIDTH - LEFT) / len(days), HEIGHT - TOP - BOTTOM

    def y(share):
        return round(TOP + (1 - share) * room, 1)

    marks = []
    for i, d in enumerate(days):
        if d["interval"]:
            x, (low, high), p = round(LEFT + step * (i + 0.5), 1), d["interval"], d["pass"]
            dot = format_html('<line class="whisker" x1="{}" x2="{}" y1="{}" y2="{}"/><circle class="{}" cx="{}" cy="{}" r="5"/>',
                              x, x, y(low), y(high), "s1 open" if d["provisional"] else "s1", x, y(p["rate"]))
            marks.append(_linked(link(day=d["day"].isoformat(), policy=d["policy"]), f"{d['day']:%d %b} UTC, {d['policy']}: {p['top']} of {p['bottom']} passed, "
                                 f"interval {low:.0%} to {high:.0%}{', provisional' if d['provisional'] else ''}", dot))
    return _svg("Pass rate of the random sample by UTC day", _grid([(y(1), "100%"), (y(0.5), "50%"), (y(0), "0%")])
                + mark_safe("".join(marks)) + _days([d["day"] for d in days], step))


def bars(rows):
    """Confirmed defects in targeted cases: how often each was seen, not how common it is."""
    if not rows:
        return ""
    most, left, row = max(n for _, n in rows), 180, 26
    inner = format_html_join("", '<g><title>{}: {}</title><text class="name" x="{}" y="{}" text-anchor="end">{}</text>'
                             '<rect class="s1" x="{}" y="{}" width="{}" height="14" rx="3"/><text class="value" x="{}" y="{}">{}</text></g>',
                             ((name, n, left - 8, i * row + 17, name, left, i * row + 6, round(n / most * 400, 1),
                               left + round(n / most * 400, 1) + 8, i * row + 17, n) for i, (name, n) in enumerate(rows)))
    return _svg("Confirmed defects in targeted cases", inner, len(rows) * row + 6)
