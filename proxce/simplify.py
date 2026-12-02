"""Turn a web page into the small HTML that browse renders.

1. premailer applies the page's style sheets (inline <style> and linked
   files) to the elements they match, as style="" attributes.
2. The tree is then rewritten keeping only what browse draws:
   - tags browse ignores (script, img, svg, form controls, ...) go, with
     their content; unknown and style-less inline tags are unwrapped;
     grouping blocks become <div>
   - display:none and hidden elements go
   - each element keeps at most color, background-color, margin and
     padding (the last two on blocks only), as hex colours and pixels;
     CSS variables are resolved; a colour equal to the inherited one is
     dropped
   - links become absolute (and http://, so following them comes back
     through the proxy); fragment and javascript: links lose their href
"""

import html as htmllib
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import lxml.html
from lxml import etree

from . import browse_tags as T
from .cssvalues import box, color, declarations, first_color, resolve_vars

log = logging.getLogger(__name__)

_SIDES = ("top", "right", "bottom", "left")


@dataclass
class Options:
    allow_network: bool = True      # fetch linked style sheets
    sheet_max: int = 512 * 1024     # bytes read from each linked sheet
    rewrite_https: bool = True      # https:// links -> http:// (via the proxy)
    image_alt: bool = True          # an <img alt="x"> becomes "[x]"


@dataclass
class _Ctx:
    fg: str = None                  # inherited text colour
    variables: dict = field(default_factory=dict)
    pre: bool = False


_LINK = re.compile(r"<link\b[^>]*>", re.I)
_ATTR = r"""\b%s\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))"""


def _attr(tag, name):
    m = re.search(_ATTR % name, tag, re.I)
    return (m.group(1) or m.group(2) or m.group(3) or "") if m else None


def _fetch_sheets(html, base_url, opts):
    """Replace each linked style sheet with its text in a <style> block, so
    all the page's CSS is in one place (premailer then needs no network,
    and the custom properties can be read from it)."""
    if not opts.allow_network:
        return html
    import requests

    def sub(m):
        tag = m.group(0)
        rel = (_attr(tag, "rel") or "").lower()
        media = (_attr(tag, "media") or "").lower()
        href = _attr(tag, "href")
        if "stylesheet" not in rel or "alternate" in rel or not href or \
                (media and "screen" not in media and "all" not in media):
            return tag
        try:
            r = requests.get(urljoin(base_url, href), timeout=10, stream=True)
            css = r.raw.read(opts.sheet_max, decode_content=True).decode(
                r.encoding or "utf-8", "replace")
        except Exception as e:
            log.info("style sheet %s: %s", href, e)
            return ""
        return "<style>%s</style>" % css.replace("</style", "<\\/style")

    return _LINK.sub(sub, html)


def _strip_blocks(css, pattern):
    """Remove @-rule blocks whose prelude matches pattern (brace-matched)."""
    out, i = [], 0
    for m in re.finditer(r"@[^{;]*\{", css):
        if m.start() < i or not re.search(pattern, m.group(0), re.I):
            continue
        depth, j = 1, m.end()
        while j < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        out.append(css[i:m.start()])
        i = j
    out.append(css[i:])
    return "".join(out)


def root_variables(html):
    """CSS custom properties set on :root or html, from every <style> block
    (dark-mode and print variants skipped). premailer passes var() through
    but doesn't apply custom properties, so the proxy resolves them."""
    css = " ".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.I | re.S))
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = _strip_blocks(css, r"dark|print")
    found = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        sels = [x.strip().lower() for x in sel.split(",")]
        if ":root" in sels or "html" in sels:
            for name, val in re.findall(r"(--[\w-]+)\s*:\s*([^;]+)", body):
                found[name] = val.strip()
    return found


def _inline_css(html, base_url, opts):
    """Apply the page's CSS to its elements (premailer). On any failure the
    page is used as is, without styles."""
    try:
        from premailer import Premailer

        return Premailer(
            html,
            base_url=base_url,
            allow_network=False,
            preserve_internal_links=True,
            keep_style_tags=False,
            disable_leftover_css=True,
            strip_important=True,
            exclude_pseudoclasses=True,
            disable_validation=True,
            include_star_selectors=True,
            remove_unset_properties=True,
            cssutils_logging_level=logging.CRITICAL,
        ).transform()
    except Exception as e:  # premailer raises a variety of things on bad CSS
        log.warning("CSS inlining failed for %s: %s", base_url, e)
        return html


def _short_hex(c):
    """#aabbcc -> #abc when it can be."""
    if c and len(c) == 7 and c[1] == c[2] and c[3] == c[4] and c[5] == c[6]:
        return "#" + c[1] + c[3] + c[5]
    return c


def _box_short(sides):
    """[t, r, b, l] px as the shortest margin/padding shorthand."""
    v = ["%dpx" % x if x else "0" for x in sides]
    if v[1] == v[3]:
        v = v[:3]
        if v[0] == v[2]:
            v = v[:2]
            if v[0] == v[1]:
                v = v[:1]
    return " ".join(v)


def _http_url(url):
    parts = urlsplit(url)
    if parts.scheme == "https":
        parts = parts._replace(scheme="http")
    return urlunsplit(parts)


class _Node:
    """An element of the simplified page."""

    __slots__ = ("tag", "href", "style", "inherited_fg", "children")

    def __init__(self, tag, href=None, style=None, inherited_fg=None):
        self.tag = tag
        self.href = href
        self.style = style or {}        # property -> value, browse's subset
        self.inherited_fg = inherited_fg
        self.children = []              # _Node or str (escaped text)

    @property
    def block(self):
        return self.tag in T.BLOCK


class _Writer:
    """Builds the simplified tree from the styled document."""

    def __init__(self, base_url, opts):
        self.base_url = base_url
        self.opts = opts
        self.title = ""

    # -- styles -------------------------------------------------------------

    def styles(self, el, ctx):
        """(custom properties in scope, decls dict, hidden?) for an element."""
        decls = declarations(el.get("style", ""))
        variables = dict(ctx.variables)
        for name, val in decls:
            if name.startswith("--"):
                variables[name] = val
        got = {}
        for name, val in decls:
            if name.startswith("--"):
                continue
            val = resolve_vars(val, variables)
            if val is not None:
                got[name] = val     # later declarations win
        hidden = got.get("display", "").strip().lower() == "none"
        return variables, got, hidden

    def browse_style(self, tag, d, ctx):
        """The declarations browse gets (dict), and the text colour children
        inherit."""
        out = {}
        fg = color(d["color"]) if "color" in d else None
        if fg and fg != ctx.fg:
            out["color"] = _short_hex(fg)
        bg = None
        if "background-color" in d:
            bg = color(d["background-color"])
        elif "background" in d:
            bg = first_color(d["background"])
        if bg:
            out["background-color"] = _short_hex(bg)
        if tag in T.BLOCK:
            for prop in ("margin", "padding"):
                sides = [0, 0, 0, 0]
                if prop in d:
                    sides = box(d[prop]) or sides
                for i, side in enumerate(_SIDES):
                    key = "%s-%s" % (prop, side)
                    if key in d:
                        v = box(d[key])
                        if v:
                            sides[i] = v[0]
                if any(sides):
                    out[prop] = _box_short(sides)
        return out, (fg or ctx.fg)

    # -- tree ---------------------------------------------------------------

    def text(self, s, ctx, into):
        if not s:
            return
        if not ctx.pre:
            s = re.sub(r"\s+", " ", s)
        into.append(htmllib.escape(s, quote=False))

    def children(self, el, ctx, into):
        self.text(el.text, ctx, into)
        for child in el:
            self.element(child, ctx, into)
            self.text(child.tail, ctx, into)

    def element(self, el, ctx, into):
        if not isinstance(el.tag, str):
            return                              # comments, processing instructions
        tag = el.tag.lower()
        if tag in T.IGNORE:
            alt = (el.get("alt") or "").strip()
            if tag == "img" and alt and self.opts.image_alt:
                self.text("[%s]" % alt, ctx, into)
            return
        if tag in ("title", "head") or el.get("hidden") is not None:
            return
        variables, d, hidden = self.styles(el, ctx)
        if hidden:
            return
        style, fg = self.browse_style(tag, d, ctx)
        inner = _Ctx(fg=fg, variables=variables, pre=ctx.pre or tag == "pre")

        out_tag = tag
        href = None
        if tag in T.AS_DIV:
            out_tag = "div"
        elif tag not in T.RENDER and tag not in T.ENTER:
            out_tag = "span"                    # unknown: inline to browse
        if tag == "a":
            href = (el.get("href") or "").strip()
            if href and not href.startswith("#") and \
                    not href.lower().startswith(("javascript:", "mailto:", "tel:", "data:")):
                href = urljoin(self.base_url, href)
                if self.opts.rewrite_https:
                    href = _http_url(href)
            else:
                href = None
                out_tag = "span"                # not a followable link

        # Plain inline wrappers add nothing for browse: keep just the text.
        if (out_tag == "span" or tag in T.PLAIN_INLINE) and not style and not href:
            self.children(el, inner, into)
            return
        node = _Node(out_tag, href, style, ctx.fg)
        if out_tag not in T.VOID:
            self.children(el, inner, node.children)
        into.append(node)


# -- passes over the tree ---------------------------------------------------

def _visible(node):
    """Does the subtree show anything (text, a rule, a line break)?"""
    if node.tag in T.VOID:
        return True
    for c in node.children:
        if isinstance(c, str):
            if c.strip():
                return True
        elif _visible(c):
            return True
    return False


def _prune(children):
    """Drop elements that show nothing, keeping empty blocks whose padding
    paints a bar."""
    out = []
    for c in children:
        if isinstance(c, _Node):
            c.children = _prune(c.children)
            if not _visible(c) and not (c.block and "padding" in c.style and
                                        "background-color" in c.style):
                continue
        out.append(c)
    return out


def _walk(children):
    for c in children:
        if isinstance(c, _Node):
            yield c
            yield from _walk(c.children)


# A declaration is moved into a tag rule when at least this many elements
# of the tag carry it, and the rest can be told apart cheaply.
FACTOR_MIN = 6


def _factor(children):
    """Move declarations most elements of a tag share into a tag rule
    (tag{prop:value}), dropping them from those elements. Elements of that
    tag without the declaration are given what keeps them as they were:
    their own value already, the inherited colour, or 0 for spacing. A
    background can't be undone that way, so it is only factored when every
    element of the tag has one."""
    by_tag = {}
    for n in _walk(children):
        by_tag.setdefault(n.tag, []).append(n)
    rules = {}
    for tag, nodes in sorted(by_tag.items()):
        for prop in ("color", "background-color", "margin", "padding"):
            counts = {}
            for n in nodes:
                if prop in n.style:
                    counts[n.style[prop]] = counts.get(n.style[prop], 0) + 1
            if not counts:
                continue
            value, count = max(counts.items(), key=lambda kv: kv[1])
            lacking = [n for n in nodes if prop not in n.style]
            if count < FACTOR_MIN:
                continue
            if prop == "background-color" and lacking:
                continue
            if prop == "color" and any(n.inherited_fg is None for n in lacking):
                continue    # "the default colour" can't be written back
            if len(lacking) * 4 > count:
                continue    # more patching than saving
            for n in nodes:
                if n.style.get(prop) == value:
                    del n.style[prop]
            for n in lacking:
                n.style[prop] = _short_hex(n.inherited_fg) if prop == "color" else "0"
            rules.setdefault(tag, {})[prop] = value
    return rules


def _style_text(style):
    return ";".join("%s:%s" % kv for kv in style.items())


def _serialize(children, out, in_block=True):
    """Write children, skipping whitespace next to block elements (browse
    starts a new line there anyway)."""
    n = len(children)
    for i, c in enumerate(children):
        if isinstance(c, str):
            if not c.strip():
                prev = children[i - 1] if i else None
                nxt = children[i + 1] if i + 1 < n else None
                if (prev is None or (isinstance(prev, _Node) and prev.block)) and in_block:
                    continue
                if prev is None or nxt is None or \
                        (isinstance(prev, _Node) and prev.block) or \
                        (isinstance(nxt, _Node) and nxt.block):
                    continue
            out.append(c)
            continue
        attrs = ""
        if c.href:
            attrs += ' href="%s"' % htmllib.escape(c.href)
        if c.style:
            attrs += ' style="%s"' % _style_text(c.style)
        out.append("<%s%s>" % (c.tag, attrs))
        if c.tag in T.VOID:
            continue
        _serialize(c.children, out, c.block)
        out.append("</%s>" % c.tag)


def _head_body_split(doc):
    """lxml leaves a page without <body> (allowed in HTML) partly inside
    <head>; everything there that isn't head material belongs to the body."""
    head = doc.find("head")
    extra = []
    if head is not None:
        for child in list(head):
            if isinstance(child.tag, str) and child.tag.lower() not in (
                    "title", "meta", "link", "style", "script", "base", "noscript"):
                extra.append(child)
    return head, extra


def simplify_html(html, base_url, opts=None):
    """The page as the small HTML browse renders (bytes, UTF-8)."""
    opts = opts or Options()
    had_css = bool(re.search(r"<style|rel\s*=\s*[\"']?stylesheet", html, re.I))
    html = _fetch_sheets(html, base_url, opts)
    page_vars = root_variables(html)
    inlined = _inline_css(html, base_url, opts)
    try:
        doc = lxml.html.document_fromstring(
            inlined.encode("utf-8"), parser=lxml.html.HTMLParser(encoding="utf-8"))
    except (etree.ParserError, ValueError):
        return b"<!doctype html><html><body></body></html>"

    w = _Writer(base_url, opts)
    head, head_extra = _head_body_split(doc)
    if head is not None:
        title = head.find("title")
        if title is not None:
            w.title = re.sub(r"\s+", " ", title.text_content()).strip()

    # The page background: body's, else html's. A page with style sheets
    # that sets none gets white, as in a desktop browser.
    root_vars, html_d, _ = w.styles(doc, _Ctx(variables=page_vars))
    body = doc.find("body")
    body = body if body is not None else doc
    variables, body_d, _ = w.styles(body, _Ctx(variables=root_vars))
    merged = dict(html_d)
    merged.update(body_d)
    if "background-color" not in merged and "background" not in merged and had_css:
        merged["background-color"] = "#fff"
    body_style, fg = w.browse_style("body", merged, _Ctx())

    tree = []
    ctx = _Ctx(fg=fg, variables=variables)
    for el in head_extra:
        w.element(el, ctx, tree)
    w.children(body, ctx, tree)
    tree = _prune(tree)
    rules = _factor(tree)

    out = ["<!doctype html><html><head>"]
    if w.title:
        out.append("<title>%s</title>" % htmllib.escape(w.title))
    if rules:
        out.append("<style>%s</style>" % "".join(
            "%s{%s}" % (tag, _style_text(st)) for tag, st in rules.items()))
    out.append("</head><body%s>" % (' style="%s"' % _style_text(body_style)
                                    if body_style else ""))
    _serialize(tree, out)
    out.append("</body></html>")
    return "".join(out).encode("utf-8")
