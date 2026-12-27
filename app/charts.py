"""What the app's charts share (Estadísticas, vital signs): their colors, axes and tooltip."""

# Checked with the dataviz palette validator: >= 3:1 on each surface, and the
# two series told apart with color blindness too.
LIGHT = {"series": "#4f46e5", "series2": "#0d9488", "surface": "#ffffff", "text": "#1d2130", "muted": "#6b7084",
         "grid": "#e6e8ef"}
DARK = {"series": "#818cf8", "series2": "#0d9488", "surface": "#1b1e2a", "text": "#e7e9f0", "muted": "#9a9fb2",
        "grid": "#2e3242"}


def axis(colors, **extra):
    return {
        "axisLine": {"lineStyle": {"color": colors["grid"]}},
        "axisTick": {"show": False},
        "axisLabel": {"color": colors["muted"], "fontSize": 11},
        "splitLine": {"lineStyle": {"color": colors["grid"], "width": 1}},
        **extra,
    }


def tooltip(colors, trigger):
    """Shows each point's `tip` (HTML: never put there what a person typed)."""
    return {
        "trigger": trigger,
        "confine": True,
        "backgroundColor": colors["surface"],
        "borderColor": colors["grid"],
        "textStyle": {"color": colors["text"], "fontSize": 13},
        ":formatter": "p => (Array.isArray(p) ? p[0] : p).data.tip",
        **({"axisPointer": {"type": "line", "lineStyle": {"color": colors["muted"], "width": 1}}}
           if trigger == "axis" else {}),
    }
