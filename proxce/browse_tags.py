"""What browse (the TI-84 Plus CE text browser) does with each HTML tag.

Mirrors the tag table in browse's src/html.c. Anything not listed here is an
"unknown" tag to browse: drawn as an inline element, so the proxy just keeps
its children.
"""

# Content is skipped entirely by browse: the proxy drops these with
# everything inside them.
IGNORE = frozenset("""
    area audio base button canvas col colgroup datalist dialog embed frame
    frameset iframe img input link map math meta meter object option param
    progress rp rt script select source style svg template textarea track
    video wbr
""".split())

# Tags browse draws text in, with their own spacing or style.
RENDER = frozenset("""
    a abbr b bdi bdo big blockquote br caption cite code data dd del dfn dt
    em figcaption font h1 h2 h3 h4 h5 h6 hr i ins kbd label legend li mark p
    pre q s samp small span strike strong sub summary sup td th time title
    tt u var
""".split())

# Grouping tags browse steps into: they only add spacing.
ENTER = frozenset("""
    address article aside body center details div dl fieldset figure footer
    form head header hgroup html main menu nav noscript ol picture section
    table tbody tfoot thead tr ul
""".split())

# Tags that start on their own line (browse's "line" and "para" display).
# Margin and padding only matter on these.
BLOCK = frozenset("""
    address article aside blockquote body caption center dd details div dl dt
    fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hgroup
    legend li main menu nav noscript ol p pre section summary table tr ul
""".split())

# Grouping blocks that differ only in name to browse (a new line, no extra
# space, no text style): sent as <div>, the shortest.
AS_DIV = frozenset("""
    address article aside center details fieldset footer form header hgroup
    main nav noscript section
""".split())

# Inline tags with no effect on how browse draws text. Without a style of
# their own, the proxy drops the tag and keeps the text.
PLAIN_INLINE = frozenset("""
    abbr bdi bdo big data del font ins label picture q s small span strike
    sub sup time u
""".split())

VOID = frozenset("br hr".split())
