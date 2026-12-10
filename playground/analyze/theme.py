"""Chart design lives in code, not in the agent.

The analyst decides the FORM (mark, encodings, sort, title); `apply_theme` strips whatever styling it
wrote and applies one validated design (the dataviz skill's reference palette and mark specs);
`lint_chart` returns form mistakes the analyst must fix (fed back through ValidateReturn).
"""

from __future__ import annotations

import copy

# Reference palette (dataviz skill, references/palette.md), light mode; fixed order, never cycled.
CATEGORICAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
DIVERGING = ["#1757ac", "#519ced", "#b6d5f8", "#efefef", "#f9b8b8", "#ec4647", "#b02223"]
INK, INK2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"

CONFIG = {
    "font": FONT,
    "background": SURFACE,
    "padding": 8,
    "view": {"stroke": None},
    "scale": {"bandPaddingInner": 0.35},
    "title": {"color": INK, "fontSize": 14, "fontWeight": 600, "anchor": "start", "offset": 10},
    "axis": {"domainColor": AXIS, "tickColor": AXIS, "gridColor": GRID, "gridDash": [], "labelColor": INK2,
             "titleColor": INK2, "labelFontSize": 11, "titleFontSize": 11, "titleFontWeight": "normal",
             "labelLimit": 160},
    "axisBand": {"grid": False},
    "legend": {"labelColor": INK2, "titleColor": INK2, "orient": "top", "symbolType": "circle"},
    "range": {"category": CATEGORICAL, "ramp": SEQUENTIAL, "heatmap": SEQUENTIAL, "diverging": DIVERGING},
    "mark": {"color": CATEGORICAL[0], "tooltip": {"content": "data"}},
    "bar": {"color": CATEGORICAL[0], "cornerRadiusEnd": 4, "discreteBandSize": {"band": 0.8}},
    "line": {"color": CATEGORICAL[0], "strokeWidth": 2, "point": False},
    "point": {"color": CATEGORICAL[0], "size": 64, "filled": True, "stroke": SURFACE, "strokeWidth": 2},
    "circle": {"color": CATEGORICAL[0], "size": 64, "stroke": SURFACE, "strokeWidth": 2},
    "square": {"color": CATEGORICAL[0], "size": 64, "stroke": SURFACE, "strokeWidth": 2},
    "area": {"color": CATEGORICAL[0], "opacity": 0.25, "line": {"strokeWidth": 2}},
    "rect": {"stroke": SURFACE, "strokeWidth": 2},
    "arc": {"stroke": SURFACE, "strokeWidth": 2},
}

_STYLE_KEYS = {"color", "fill", "stroke", "opacity", "fillOpacity", "strokeWidth", "size", "cornerRadius",
               "cornerRadiusEnd", "font", "fontSize", "strokeDash"}


def _marks(spec: dict):
    """Yield every unit spec (layers, concats, facets) inside a Vega-Lite spec."""
    if "mark" in spec:
        yield spec
    for key in ("layer", "hconcat", "vconcat", "concat"):
        for sub in spec.get(key) or []:
            if isinstance(sub, dict):
                yield from _marks(sub)
    if isinstance(spec.get("spec"), dict):
        yield from _marks(spec["spec"])


def _mark_type(unit: dict) -> str:
    m = unit.get("mark")
    return (m.get("type") if isinstance(m, dict) else m) or ""


def apply_theme(spec: dict) -> dict:
    """Return a themed copy: agent styling removed, design config applied, width fits the container."""
    s = copy.deepcopy(spec)
    s.pop("config", None)
    s.pop("background", None)
    for unit in _marks(s):
        m = unit.get("mark")
        if isinstance(m, dict):
            for k in list(m):
                if k in _STYLE_KEYS:
                    m.pop(k)
        encs = unit.get("encoding") or {}
        for ch in [c for c, e in encs.items() if c in ("color", "fill", "stroke") and isinstance(e, dict)
                   and "value" in e and "field" not in e and "condition" not in e]:
            encs.pop(ch)  # a constant color: the theme decides
        for ch, enc in encs.items():
            if not isinstance(enc, dict):
                continue
            sc = enc.get("scale")
            if isinstance(sc, dict):
                for k in ("range", "scheme"):
                    sc.pop(k, None)
                if not sc:
                    enc.pop("scale")
        if "encoding" in unit:
            unit["encoding"] = {k: v for k, v in unit["encoding"].items() if v is not None}
    if not any(k in s for k in ("hconcat", "vconcat", "concat", "facet", "repeat")):
        s["width"] = "container"
        s.setdefault("height", 260)
        s["autosize"] = {"type": "fit-x", "contains": "padding"}
    s["config"] = copy.deepcopy(CONFIG)
    return s


def _rows(spec: dict, unit: dict) -> list:
    return ((unit.get("data") or {}).get("values") or (spec.get("data") or {}).get("values") or [])


def lint_chart(title: str, spec: dict) -> list[str]:
    """Form mistakes (the dataviz anti-patterns a small model makes); each message says the fix."""
    out = []
    res = ((spec.get("resolve") or {}).get("scale") or {})
    if "layer" in spec and res.get("y") == "independent":
        out.append(f"chart {title!r} has two y-scales (dual axis): it invents correlations. "
                   "Make two charts, or index both series to 100 at the start on one axis")
    for unit in _marks(spec):
        rows = _rows(spec, unit)
        keys = set().union(*(r.keys() for r in rows[:50] if isinstance(r, dict))) if rows else set()
        enc = unit.get("encoding") or {}
        for ch, e in enc.items():
            f = e.get("field") if isinstance(e, dict) else None
            if f and keys and f not in keys and not unit.get("transform") and not spec.get("transform") and "aggregate" not in e:
                out.append(f"chart {title!r}: encoding {ch} uses field {f!r}, which is not in its data.values "
                           f"(fields: {sorted(keys)[:12]})")
        mt = _mark_type(unit)
        if mt == "arc" and len(rows) > 6:
            out.append(f"chart {title!r} is a pie/donut of {len(rows)} slices: use ranked horizontal bars")
        col = enc.get("color") if isinstance(enc.get("color"), dict) else {}
        if col.get("field") and col.get("type", "nominal") == "nominal" and rows:
            n = len({r.get(col["field"]) for r in rows if isinstance(r, dict)})
            if n > 8:
                out.append(f"chart {title!r} colors {n} categories (max 8): keep the top 5-7 and fold the rest into 'Other', "
                           "or use one color and let the axis name them")
        if mt in ("bar", "arc") and 0 < len(rows) < 2:
            out.append(f"chart {title!r} has a single mark: a single number belongs in the summary or a table, not a chart")
    return out
