"""CSS value helpers: colours to #rrggbb, lengths to pixels, var() lookups.

The proxy hands browse only what it can use, in the simplest form: colours
as hex (browse has no hsl() and only a few colour names), spacing as whole
CSS pixels.
"""

import colorsys
import re

# The CSS named colours (CSS Color Module Level 4).
NAMED = {
    "aliceblue": "f0f8ff", "antiquewhite": "faebd7", "aqua": "00ffff",
    "aquamarine": "7fffd4", "azure": "f0ffff", "beige": "f5f5dc",
    "bisque": "ffe4c4", "black": "000000", "blanchedalmond": "ffebcd",
    "blue": "0000ff", "blueviolet": "8a2be2", "brown": "a52a2a",
    "burlywood": "deb887", "cadetblue": "5f9ea0", "chartreuse": "7fff00",
    "chocolate": "d2691e", "coral": "ff7f50", "cornflowerblue": "6495ed",
    "cornsilk": "fff8dc", "crimson": "dc143c", "cyan": "00ffff",
    "darkblue": "00008b", "darkcyan": "008b8b", "darkgoldenrod": "b8860b",
    "darkgray": "a9a9a9", "darkgreen": "006400", "darkgrey": "a9a9a9",
    "darkkhaki": "bdb76b", "darkmagenta": "8b008b", "darkolivegreen": "556b2f",
    "darkorange": "ff8c00", "darkorchid": "9932cc", "darkred": "8b0000",
    "darksalmon": "e9967a", "darkseagreen": "8fbc8f", "darkslateblue": "483d8b",
    "darkslategray": "2f4f4f", "darkslategrey": "2f4f4f",
    "darkturquoise": "00ced1", "darkviolet": "9400d3", "deeppink": "ff1493",
    "deepskyblue": "00bfff", "dimgray": "696969", "dimgrey": "696969",
    "dodgerblue": "1e90ff", "firebrick": "b22222", "floralwhite": "fffaf0",
    "forestgreen": "228b22", "fuchsia": "ff00ff", "gainsboro": "dcdcdc",
    "ghostwhite": "f8f8ff", "gold": "ffd700", "goldenrod": "daa520",
    "gray": "808080", "green": "008000", "greenyellow": "adff2f",
    "grey": "808080", "honeydew": "f0fff0", "hotpink": "ff69b4",
    "indianred": "cd5c5c", "indigo": "4b0082", "ivory": "fffff0",
    "khaki": "f0e68c", "lavender": "e6e6fa", "lavenderblush": "fff0f5",
    "lawngreen": "7cfc00", "lemonchiffon": "fffacd", "lightblue": "add8e6",
    "lightcoral": "f08080", "lightcyan": "e0ffff",
    "lightgoldenrodyellow": "fafad2", "lightgray": "d3d3d3",
    "lightgreen": "90ee90", "lightgrey": "d3d3d3", "lightpink": "ffb6c1",
    "lightsalmon": "ffa07a", "lightseagreen": "20b2aa",
    "lightskyblue": "87cefa", "lightslategray": "778899",
    "lightslategrey": "778899", "lightsteelblue": "b0c4de",
    "lightyellow": "ffffe0", "lime": "00ff00", "limegreen": "32cd32",
    "linen": "faf0e6", "magenta": "ff00ff", "maroon": "800000",
    "mediumaquamarine": "66cdaa", "mediumblue": "0000cd",
    "mediumorchid": "ba55d3", "mediumpurple": "9370db",
    "mediumseagreen": "3cb371", "mediumslateblue": "7b68ee",
    "mediumspringgreen": "00fa9a", "mediumturquoise": "48d1cc",
    "mediumvioletred": "c71585", "midnightblue": "191970",
    "mintcream": "f5fffa", "mistyrose": "ffe4e1", "moccasin": "ffe4b5",
    "navajowhite": "ffdead", "navy": "000080", "oldlace": "fdf5e6",
    "olive": "808000", "olivedrab": "6b8e23", "orange": "ffa500",
    "orangered": "ff4500", "orchid": "da70d6", "palegoldenrod": "eee8aa",
    "palegreen": "98fb98", "paleturquoise": "afeeee",
    "palevioletred": "db7093", "papayawhip": "ffefd5", "peachpuff": "ffdab9",
    "peru": "cd853f", "pink": "ffc0cb", "plum": "dda0dd",
    "powderblue": "b0e0e6", "purple": "800080", "rebeccapurple": "663399",
    "red": "ff0000", "rosybrown": "bc8f8f", "royalblue": "4169e1",
    "saddlebrown": "8b4513", "salmon": "fa8072", "sandybrown": "f4a460",
    "seagreen": "2e8b57", "seashell": "fff5ee", "sienna": "a0522d",
    "silver": "c0c0c0", "skyblue": "87ceeb", "slateblue": "6a5acd",
    "slategray": "708090", "slategrey": "708090", "snow": "fffafa",
    "springgreen": "00ff7f", "steelblue": "4682b4", "tan": "d2b48c",
    "teal": "008080", "thistle": "d8bfd8", "tomato": "ff6347",
    "turquoise": "40e0d0", "violet": "ee82ee", "wheat": "f5deb3",
    "white": "ffffff", "whitesmoke": "f5f5f5", "yellow": "ffff00",
    "yellowgreen": "9acd32",
}

_NUM = r"[+-]?(?:\d+\.?\d*|\.\d+)"
_FUNC = re.compile(r"^(rgba?|hsla?)\((.*)\)$", re.I)
_VAR = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*(?:\([^()]*\)[^()]*)*))?\)")


def _channel(tok, scale=255.0):
    tok = tok.strip()
    if tok.endswith("%"):
        return float(tok[:-1]) * scale / 100.0
    return float(tok)


def _alpha(tok):
    tok = tok.strip()
    return float(tok[:-1]) / 100.0 if tok.endswith("%") else float(tok)


def color(value):
    """A CSS colour as "#rrggbb", or None if it isn't one or is mostly
    transparent (the backdrop isn't known, so it shouldn't be painted)."""
    v = value.strip().lower()
    if v.startswith("light-dark("):
        v = v[len("light-dark("):].split(",")[0]
    if v in NAMED:
        return "#" + NAMED[v]
    if v.startswith("#"):
        h = v[1:]
        if not re.fullmatch(r"[0-9a-f]+", h) or len(h) not in (3, 4, 6, 8):
            return None
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) == 8 and int(h[6:], 16) < 128:
            return None
        return "#" + h[:6]
    m = _FUNC.match(v)
    if not m:
        return None
    parts = re.split(r"[\s,/]+", m.group(2).strip())
    try:
        if m.group(1).startswith("rgb"):
            rgb = [_channel(p) for p in parts[:3]]
        else:
            hue = float(re.sub(r"deg$", "", parts[0])) / 360.0
            sat = _channel(parts[1], 1.0)
            light = _channel(parts[2], 1.0)
            rgb = [c * 255.0 for c in colorsys.hls_to_rgb(hue % 1.0, light, sat)]
        a = _alpha(parts[3]) if len(parts) > 3 else 1.0
    except (ValueError, IndexError):
        return None
    if len(rgb) < 3 or a < 0.5:
        return None
    return "#" + "".join("%02x" % max(0, min(255, round(c))) for c in rgb)


def first_color(value):
    """The first colour among the words of a value (the background
    shorthand: "url(x) #fff no-repeat")."""
    for tok in re.findall(r"\w+\([^)]*\)|#[0-9a-fA-F]+|[\w-]+", value):
        c = color(tok)
        if c:
            return c
    return None


def length_px(tok):
    """A length in whole CSS pixels (auto, %, negative and viewport units
    count as 0), or None if it isn't a length."""
    tok = tok.strip().lower()
    if tok == "auto":
        return 0
    m = re.fullmatch(r"(%s)([a-z%%]*)" % _NUM, tok)
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2)
    if n <= 0:
        return 0
    if unit in ("", "px"):
        pass
    elif unit in ("em", "rem"):
        n *= 16
    elif unit == "pt":
        n *= 4 / 3
    elif unit in ("%", "vw", "vh", "vmin", "vmax"):
        return 0
    else:
        return None
    return int(round(n))


def box(value):
    """margin/padding shorthand: [top, right, bottom, left] in px, or None."""
    toks = value.split()
    if not 1 <= len(toks) <= 4:
        return None
    px = [length_px(t) for t in toks]
    if None in px:
        return None
    if len(px) == 1:
        px *= 4
    elif len(px) == 2:
        px = [px[0], px[1], px[0], px[1]]
    elif len(px) == 3:
        px = [px[0], px[1], px[2], px[1]]
    return px


def resolve_vars(value, variables, depth=0):
    """Substitute var(--name, fallback) from the custom properties in
    scope. None if a variable can't be resolved."""
    if "var(" not in value:
        return value
    if depth > 8:
        return None

    missing = False

    def sub(m):
        nonlocal missing
        got = variables.get(m.group(1))
        if got is None:
            got = m.group(2)
        if got is None:
            missing = True
            return ""
        return got

    out = _VAR.sub(sub, value)
    if missing:
        return None
    return resolve_vars(out, variables, depth + 1)


def declarations(style):
    """Parse a style attribute into (name, value) pairs, in order."""
    out = []
    for part in style.split(";"):
        if ":" not in part:
            continue
        name, val = part.split(":", 1)
        name = name.strip().lower()
        val = re.sub(r"\s*!important\s*$", "", val.strip(), flags=re.I)
        if name and val:
            out.append((name, val))
    return out
