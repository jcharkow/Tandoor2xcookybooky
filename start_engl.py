"""Export Tandoor recipes to LaTeX files using the xcookybooky package.

Configuration comes from tandoor.env next to this script, or environment variables:
    TANDOOR_URL    base URL of your Tandoor instance, e.g. http://192.168.1.10:8080
    TANDOOR_TOKEN  API token (Tandoor: Settings -> API, starts with tda_)
    TANDOOR_LANG   en (default) or de: language of the template, headings and quotes
    TANDOOR_BW     1 = black-and-white output (default 0; see BLACK_AND_WHITE below)

Usage:
    python3 start_engl.py              # asks for a recipe ID or "a" for all
    python3 start_engl.py --all
    python3 start_engl.py --id 12 --id 15
    python3 start_engl.py --from-json path/to/recipe.json   # offline, no API needed
    python3 start_engl.py --all --bw   # black and white: black text, gray photos
    ./build_pdfs.sh                    # compile the .tex files to PDF
"""
import argparse
import io
import json
import os
import re
import sys
import unicodedata
from fractions import Fraction
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests
from jinja2 import Environment, FileSystemLoader

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LATEX_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
CONFIG_FILE = "tandoor.env"

# Black-and-white output for printing on a black-and-white printer: the colored
# recipe name, step numbers, notes box and links become black, and build_pdfs.sh /
# make_cookbook.py convert the photos to grayscale. Set this to True to make it the
# default, or use --bw / --color on the command line or TANDOOR_BW=1 in tandoor.env.
BLACK_AND_WHITE = False

LANGUAGES = {
    "en": {
        "template": "xcookybooky-english-11pt.txt",
        "and": "and",
        "quotes": (r"``", r"''"),
        "servings": ("serving", "servings"),
        "time_units": r"minutes?|mins?\.?|hours?|hrs?\.?|seconds?|secs?\.?",
        "generic_headings": {"preparation", "instructions", "directions", "method", "steps"},
    },
    "de": {
        "template": "xcookybooky-nswissgerman-11pt.txt",
        "and": "und",
        "quotes": (r"\flqq{}", r"\frqq{}"),
        "servings": ("Portion", "Portionen"),
        "time_units": r"Min\.|min\.|Minuten|Minute|Std\.|Stunden|Stunde|Sek\.|Sekunden",
        "generic_headings": {"zubereitung", "anleitung", "schritte"},
    },
}
LANG = LANGUAGES["en"]


def set_language(code):
    global LANG
    if code not in LANGUAGES:
        sys.exit(f"Unknown language {code!r}; choose one of: {', '.join(LANGUAGES)}")
    LANG = LANGUAGES[code]


def load_config_file(path):
    """Read KEY=value lines from tandoor.env (ignored by git). Missing file -> {}."""
    config = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    config[key.strip()] = value.strip().strip('"').strip("'")
    return config


# ---------------------------------------------------------------------------
# LaTeX helpers
# ---------------------------------------------------------------------------

_LATEX_SPECIALS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
    "\u00a0": "~",
    "\u2009": r"\,",  # thin space
    "\u202f": r"\,",  # narrow no-break space
    "\u200b": "",     # zero-width space
    "½": r"\nicefrac{1}{2}",
    "¼": r"\nicefrac{1}{4}",
    "¾": r"\nicefrac{3}{4}",
    "⅓": r"\nicefrac{1}{3}",
    "⅔": r"\nicefrac{2}{3}",
    "⅛": r"\nicefrac{1}{8}",
}
_LATEX_SPECIALS_RE = re.compile("|".join(re.escape(k) for k in _LATEX_SPECIALS))

# Characters recipe websites use that pdflatex can't typeset, mapped to something it can.
_UNICODE_FIXES = {
    "\u2060": "", "\ufeff": "", "\u200c": "", "\u200d": "", "\u00ad": "",  # invisible
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-", "\u2044": "/",
    "\u02da": "°", "\u2218": "°", "\u2032": "'", "\u2033": "''",
    "\u25a2": "", "\u2610": "", "\u25a1": "", "\u2713": "", "\u2714": "", "\u2022": "\u2022",
    "\u2192": "–", "\u2028": " ", "\u2029": " ",
}
# What pdflatex (utf8 + T1/TS1) handles out of the box besides ASCII:
_PDFLATEX_OK = set(chr(c) for c in range(0xA0, 0x180)) | set("–—‘’‚“”„…•€™†‡‰‹›")
_unsupported_seen = set()


def _sanitize_unicode(value):
    out = []
    for ch in value:
        ch = _UNICODE_FIXES.get(ch, ch)
        if len(ch) != 1 or ord(ch) < 128 or ch in _PDFLATEX_OK:
            out.append(ch)
            continue
        ascii_ = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
        if ascii_:
            out.append(ascii_)
        else:
            _unsupported_seen.add(ch)  # dropped; reported at the end of the export
    return "".join(out)


def latex_escape(value):
    """Escape characters that have a special meaning in LaTeX."""
    if value is None:
        return ""
    value = _sanitize_unicode(str(value))
    value = _LATEX_SPECIALS_RE.sub(lambda m: _LATEX_SPECIALS[m.group()], value)
    # '"' is an active shorthand character with German babel, and straight quotes
    # look wrong in print: typeset quoted text with proper quotes for the language.
    left, right = LANG["quotes"]
    value = re.sub(r'"([^"]*)"', lambda m: left + m.group(1) + right, value)
    value = value.replace('"', r"\textquotedbl{}")
    return value


def latex_url(url):
    """Escape a URL for \\href: %, # and & (a bare & breaks xcookybooky's source field)."""
    return (url.replace("\\", "/").replace("%", r"\%").replace("#", r"\#").replace("&", r"\&")
            .replace("{", "%7B").replace("}", "%7D"))


def typeset(value):
    """Typographic touches for running text (already LaTeX-escaped)."""
    # temperatures: 180°C / 375 °F / 350º F
    value = re.sub(r"(\d)\s*º", r"\1°", value)
    value = re.sub(r"(\d)\s*°\s*([CF])\b", r"\1\\,\\textdegree{}\2", value)
    value = re.sub(r"(\d)\s*°", r"\1\\textdegree{}", value)
    # keep a number together with its time unit: "40~minutes"
    value = re.sub(r"(\d)\s+(" + LANG["time_units"] + r")(?![A-Za-z])", r"\1~\2", value)
    # number ranges: 2 - 3 hours / 15-20 minutes -> en dash
    value = re.sub(r"(\d)\s*-\s*(\d)", r"\1--\2", value)
    return value


def decimal_to_nicefrac(value):
    """1.5 -> 1\\nicefrac{1}{2}, 0.25 -> \\nicefrac{1}{4}, 2.0 -> 2."""
    if value is None or value == "":
        return ""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return latex_escape(value)
    if value.is_integer():
        return str(int(value))
    frac = Fraction(value).limit_denominator(8)
    if abs(float(frac) - value) > 0.02:  # not a kitchen fraction: keep the decimal
        return f"{value:g}"
    if frac.denominator == 1:
        return str(frac.numerator)
    whole, rest = divmod(frac.numerator, frac.denominator)
    nice = f"\\nicefrac{{{rest}}}{{{frac.denominator}}}"
    return f"{whole}{nice}" if whole else nice


def format_minutes(value):
    """75 -> '1~h 15~min', 30 -> '30~min'."""
    minutes = int(value or 0)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours}~h {minutes}~min"
    if hours:
        return f"{hours}~h"
    return f"{minutes}~min"


# ---------------------------------------------------------------------------
# Step HTML -> LaTeX
# ---------------------------------------------------------------------------
# Tandoor renders each step's markdown to HTML (instructions_markdown), with
# ingredient templates already resolved. Imported recipes usually have a single
# step holding a numbered list, so the list items are split into separate
# xcookybooky steps, and text after the list (tips, storage, variations) goes
# into the hint box as notes.

_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr"}
_SKIP_TAGS = {"script", "style", "table", "img", "hr", "iframe"}
_INLINE = {
    "strong": (r"\textbf{", "}"), "b": (r"\textbf{", "}"),
    "em": (r"\textit{", "}"), "i": (r"\textit{", "}"),
    "code": (r"\texttt{", "}"), "tt": (r"\texttt{", "}"),
    "sup": (r"\textsuperscript{", "}"), "sub": (r"\textsubscript{", "}"),
}
_NL = r"\newline "


class _Node:
    def __init__(self, tag, attrs=None):
        self.tag, self.attrs, self.children = tag, dict(attrs or []), []


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_Node(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _parse_html(html):
    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()
    return builder.root


def _clean(text):
    """Collapse whitespace and stray line breaks in a converted LaTeX fragment."""
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(\\newline\s*)+", lambda m: _NL, text)  # lambda: "\\n" in a replacement string is a newline
    text = re.sub(r"^\s*(\\newline\s*)+|(\s*\\newline)+\s*$", "", text)
    return text.strip()


def _inline(node, depth=0):
    """LaTeX for a node and its children, kept inside one paragraph."""
    if isinstance(node, str):
        return latex_escape(node)
    tag = node.tag
    if tag in _SKIP_TAGS:
        return ""
    if tag == "br":
        return _NL
    if tag in ("ul", "ol"):
        return _list_inline(node, depth)
    inner = "".join(_inline(c, depth) for c in node.children)
    if tag in _INLINE:
        return _INLINE[tag][0] + inner + _INLINE[tag][1] if inner.strip() else inner
    if tag == "a":
        href = node.attrs.get("href") or ""
        return r"\href{" + latex_url(href) + "}{" + inner + "}" if href.startswith(("http://", "https://")) else inner
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return _NL + r"\textbf{" + _clean(inner) + "}" + _NL
    if tag in ("p", "div", "blockquote", "li"):
        return _NL + inner + _NL
    return inner


def _list_inline(node, depth):
    """A list rendered as indented lines inside the current paragraph."""
    out, n = [], 0
    indent = r"\hspace*{%.1fem}" % (0.6 + 0.8 * depth)
    for li in node.children:
        if isinstance(li, str) or li.tag != "li":
            continue
        n += 1
        marker = f"{n}.~" if node.tag == "ol" else r"\textbullet~"
        out.append(_NL + indent + marker + _clean("".join(_inline(c, depth + 1) for c in li.children)))
    return "".join(out) + _NL


def _plain(latex):
    """Rough plain-text version of a LaTeX fragment (for length/heading checks)."""
    return re.sub(r"\\[a-zA-Z]+\*?(\{[^}]*\})?|[{}~]", " ", latex).strip()


def _as_label(text):
    """If a paragraph is a short lead-in like 'Make the sauce:', return its label text."""
    parts = [p.strip() for p in text.split(r"\newline") if p.strip()]
    if not parts:
        return None
    if all(_plain(p).rstrip(":").strip().lower() in LANG["generic_headings"] for p in parts):
        return ""  # just "Instructions" / "Preparation": drop it
    if len(parts) > 1:
        if all(_plain(p).rstrip(":").strip().lower() in LANG["generic_headings"] for p in parts[:-1]):
            parts = parts[-1:]
        else:
            return None
    label = parts[0]
    plain = _plain(label)
    if plain.endswith(":") and len(plain) <= 60:
        return re.sub(r"^\\textbf\{(.*)\}$", r"\1", label)
    return None


def split_instructions(html):
    """Split one Tandoor step's HTML into (steps, notes), each a list of LaTeX strings."""
    items = []  # (kind, latex): kind is "li", "p", "ul" or "hr"
    for child in _parse_html(html).children:
        if isinstance(child, str):
            text = _clean(latex_escape(child))
            if text:
                items.append(("p", text))
        elif child.tag == "ol":
            n = 0
            for li in child.children:
                if not isinstance(li, str) and li.tag == "li":
                    n += 1
                    text = _clean("".join(_inline(c, 1) for c in li.children))
                    # "3. foo\n4.bar" (no space after "4.") isn't a list item in markdown:
                    # split a line that starts with the next step number into its own step
                    while True:
                        m = re.search(r"\\newline\s*%d\.\s*" % (n + 1), text)
                        if not m:
                            break
                        items.append(("li", _clean(text[:m.start()])))
                        text, n = _clean(text[m.end():]), n + 1
                    items.append(("li", text))
        elif child.tag == "ul":
            items.append(("ul", _clean(_list_inline(child, 0))))
        elif child.tag == "hr":
            items.append(("hr", ""))
        elif child.tag not in _SKIP_TAGS:
            items.append(("p", _clean(_inline(child))))

    # Notes: everything after a horizontal rule, or after the (last) numbered list.
    split_at = len(items)
    hr = [i for i, (k, _) in enumerate(items) if k == "hr"]
    li = [i for i, (k, _) in enumerate(items) if k == "li"]
    if hr and (not li or hr[0] > li[0]):
        split_at = hr[0]
    elif li:
        split_at = li[-1] + 1
    step_items = [x for x in items[:split_at] if x[0] != "hr"]
    note_items = [x for x in items[split_at:] if x[0] != "hr"]
    return _merge_items(step_items), _merge_items(note_items)


def _merge_items(items):
    """Attach lead-in labels and bullet lists to the paragraph they belong to."""
    blocks, label = [], None
    for kind, text in items:
        if not text:
            continue
        if kind == "ul" and blocks and label is None:
            blocks[-1] += _NL + text
            continue
        if kind == "p":
            as_label = _as_label(text)
            if as_label == "":
                continue
            if as_label is not None:
                if label:  # two labels in a row: keep the first as its own line
                    blocks.append(r"\textbf{" + label + "}")
                label = as_label
                continue
        if label:
            text = r"\textbf{" + label + "} " + text
            label = None
        blocks.append(text)
    if label:
        blocks.append(r"\textbf{" + label + "}")
    return [typeset(b) for b in blocks]


def plain_instructions(text):
    """Fallback for steps without rendered HTML: numbered lines or paragraphs become steps."""
    text = (text or "").strip()
    if not text:
        return []
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) > 1 and all(re.match(r"^\d+[.)]\s", l) for l in lines):
        parts = [re.sub(r"^\d+[.)]\s*", "", l) for l in lines]
    else:
        parts = [re.sub(r"\s*\n\s*", " ", p) for p in re.split(r"\n\s*\n", text)]
    return [typeset(latex_escape(p)) for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# Recipe preparation
# ---------------------------------------------------------------------------

def _plural(amount, obj, always_plural):
    if not obj:
        return ""
    use_plural = always_plural or (amount is not None and float(amount) > 1)
    if use_plural and obj.get("plural_name"):
        return obj["plural_name"]
    return obj.get("name") or ""


def prepare_ingredient(ing):
    """Turn one API ingredient into a dict of ready-to-print LaTeX strings."""
    if ing.get("is_header"):
        label = ing.get("note") or (ing.get("food") or {}).get("name") or ""
        return {"header": latex_escape(label)}
    amount = ing.get("amount")
    show_amount = not ing.get("no_amount") and amount not in (None, 0, 0.0, "0")
    unit = ing.get("unit")
    unit_name = ""
    if unit and unit.get("name") and unit["name"] != "-":
        unit_name = _plural(amount, unit, ing.get("always_use_plural_unit"))
    food_name = _plural(amount, ing.get("food"), ing.get("always_use_plural_food"))
    return {
        "header": None,
        "amount": decimal_to_nicefrac(amount) if show_amount else "",
        "unit": latex_escape(unit_name) if show_amount else "",
        "food": latex_escape(food_name),
        "note": typeset(latex_escape(ing.get("note") or "")),
    }


def _collect_steps(recipe):
    """Steps of the recipe, with steps of embedded sub-recipes inlined."""
    steps = []
    for step in sorted(recipe.get("steps") or [], key=lambda s: s.get("order", 0)):
        sub = step.get("step_recipe_data")
        if sub and sub.get("steps"):
            for sub_step in sub["steps"]:
                steps.append(sub_step)
        steps.append(step)
    return steps


def extract_domain(url):
    parsed = urlparse(url)
    return re.sub(r"^www\.", "", parsed.netloc) or None


_GENERIC_SERVINGS = re.compile(r"(?i)^(to\s+)?(servings?|serving\(s\)|people|persons?|portions?|personen|portionen)$")


def servings_label(servings, text):
    """Tidy Tandoor's free-text servings unit ('bagels', "['6']", 'None', 'serving(s)', ...)."""
    singular, plural = LANG["servings"]
    generic = singular if servings == 1 else plural
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text or text.lower() == "none" or re.fullmatch(r"[\[\]'\"\d\s.,/-]*", text) or _GENERIC_SERVINGS.match(text):
        return generic
    # a real unit is a short word or two ("bagels", "Slices", "squares");
    # anything else (e.g. "x-inch cake", "(9-inch) spinach quiche") is an import artifact
    if re.fullmatch(r"[A-Za-zÄÖÜäöüß]+( [A-Za-zÄÖÜäöüß]+)?", text) and len(text) <= 20:
        if servings > 1 and not text.lower().endswith("s") and LANG is LANGUAGES["en"]:
            return generic  # "12 pizza" reads wrong; fall back to servings
        return text.lower() if LANG is LANGUAGES["en"] else text
    return generic


def title_size(name):
    """Pick a font size so the (unbreakable) title fits on one line."""
    n = len(name)
    for limit, size in ((24, r"\Huge"), (29, r"\huge"), (35, r"\LARGE"), (42, r"\Large"), (50, r"\large")):
        if n <= limit:
            return size
    return r"\normalsize"


_NOTE_LABEL = re.compile(r"^(\\textbf\{)?(Notes?|Tips?|Hinweise?|Tipps?)(:\}|\}:|:)\s*", re.I)


def prepare_recipe(recipe, image_file):
    """Build the template context from a Tandoor recipe dict."""
    steps = _collect_steps(recipe)
    ingredients = [prepare_ingredient(i) for s in steps
                   for i in sorted(s.get("ingredients") or [], key=lambda i: i.get("order", 0))]
    ingredients = [i for i in ingredients if i.get("header") or i.get("food") or i.get("amount")]

    prepared_steps, notes = [], []
    for s in steps:
        if s.get("instructions_markdown"):
            blocks, step_notes = split_instructions(s["instructions_markdown"])
        else:
            blocks, step_notes = plain_instructions(s.get("instruction")), []
        if s.get("name") and not s.get("step_recipe_data"):
            name = r"\textbf{" + latex_escape(s["name"]) + "}"
            if blocks:
                blocks[0] = name[:-1] + ":} " + blocks[0]
            else:
                blocks = [name]
        prepared_steps.extend(blocks)
        # the box is already headed "Notes": drop a leading "Notes:" / "Note:" / "Tip:" label
        notes.extend(_NOTE_LABEL.sub("", n) for n in step_notes)

    source_url = (recipe.get("source_url") or "").strip()
    source = ""
    if source_url.lower().startswith(("http://", "https://")):
        domain = extract_domain(source_url) or source_url
        source = r"\href{" + latex_url(source_url) + "}{" + latex_escape(domain) + "}"
    elif source_url:
        source = latex_escape(source_url)

    servings = recipe.get("servings") or 0
    label = servings_label(servings, recipe.get("servings_text"))
    show_servings = servings > 0 and not (servings == 1 and not (recipe.get("servings_text") or "").strip())
    name = recipe.get("name", "")
    working = recipe.get("working_time") or 0
    waiting = recipe.get("waiting_time") or 0
    return {
        "name": latex_escape(name),
        "title_size": title_size(name),
        "description": typeset(latex_escape((recipe.get("description") or "").strip())),
        "working_time": format_minutes(working) if working > 0 else "",
        "waiting_time": format_minutes(waiting) if waiting > 0 else "",
        "servings": decimal_to_nicefrac(servings) if show_servings else "",
        "servings_label": latex_escape(label),
        "source": source,
        "image": image_file,
        "ingredients": ingredients,
        "steps": prepared_steps,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def safe_filename(name):
    """Recipe name -> filename that works on every OS and with pdflatex (keeps accents)."""
    name = (name or "recipe").replace("&", LANG["and"])
    name = re.sub(r"[%#$~^{}]+", "", name)  # pdflatex can't open files with these
    name = re.sub(r'[\\/:*?"<>|]+', "-", name)
    name = re.sub(r"\s{2,}", " ", name).strip(" .-")
    return name or "recipe"


def ascii_slug(name):
    """Recipe name -> plain ASCII slug, safe inside LaTeX \\includegraphics paths."""
    name = name.replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    name = name.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "recipe"


def _image_type(content):
    """Real image type from the file's first bytes (websites often serve WebP as .jpg)."""
    if content[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if content[:4] == b"%PDF":
        return ".pdf"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    if content[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if content[4:12] in (b"ftypavif", b"ftypheic"):
        return ".avif"
    return None


def save_image(content, url, slug, pictures_dir):
    """Save image bytes in a format pdflatex can use. Returns the relative path or None."""
    ext = _image_type(content) or os.path.splitext(urlparse(url).path)[1].lower()
    if ext == ".jpeg":
        ext = ".jpg"
    if ext not in LATEX_IMAGE_EXTENSIONS:
        try:
            from PIL import Image
        except ImportError:
            print(f"  ! Picture is {ext or 'an unknown format'}, which pdflatex can't read, and Pillow isn't "
                  f"installed to convert it (sudo apt install python3-pil, or pip install Pillow). "
                  f"Recipe will have no picture.")
            return None
        img = Image.open(io.BytesIO(content))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        content, ext = buf.getvalue(), ".jpg"
    filename = f"{slug}{ext}"
    with open(os.path.join(pictures_dir, filename), "wb") as f:
        f.write(content)
    return f"Pictures/{filename}"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

class TandoorClient:
    def __init__(self, base_url, token):
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/api"):
            self.base_url = self.base_url[:-4]
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def list_recipe_ids(self):
        """All recipe IDs, following pagination."""
        ids = []
        url = f"{self.base_url}/api/recipe/?page_size=100"
        while url:
            r = self.session.get(url, timeout=30)
            if r.status_code == 400:
                sys.exit(f"Tandoor answered 400 Bad Request for {url}. Usually the host in TANDOOR_URL "
                         f"is not in Tandoor's ALLOWED_HOSTS: use the address you open Tandoor with.")
            if r.status_code in (401, 403):
                sys.exit("Tandoor rejected the API token (HTTP %d). Create one under Settings -> API; "
                         "it starts with tda_." % r.status_code)
            r.raise_for_status()
            data = r.json()
            ids.extend(item["id"] for item in data["results"])
            url = data.get("next")
        return ids

    def get_recipe(self, recipe_id):
        r = self.session.get(f"{self.base_url}/api/recipe/{recipe_id}/", timeout=30)
        if r.status_code != 200:
            print(f"Recipe {recipe_id} could not be loaded (HTTP {r.status_code}).")
            return None
        return r.json()

    def get_image(self, url):
        if url.startswith("/"):
            url = self.base_url + url
        r = self.session.get(url, timeout=60)
        return r.content if r.status_code == 200 else None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def make_env():
    return Environment(
        loader=FileSystemLoader(os.path.join(SCRIPT_DIR, "templates")),
        block_start_string="<<%",
        block_end_string="%>>",
        variable_start_string="<<",
        variable_end_string=">>",
        comment_start_string="<<#",
        comment_end_string="#>>",
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def export_recipe(recipe, template, output_dir, pictures_dir, client=None, local_image=None):
    name = recipe.get("name") or f"recipe-{recipe.get('id')}"
    slug = ascii_slug(name)
    image_file = None
    if not any(s.get("ingredients") or s.get("instruction") or s.get("step_recipe_data") for s in recipe.get("steps") or []):
        print(f"  ! {name} has no ingredients and no instructions in Tandoor; skipped.")
        return None
    if local_image and os.path.exists(local_image):
        with open(local_image, "rb") as f:
            image_file = save_image(f.read(), local_image, slug, pictures_dir)
    elif client and recipe.get("image"):
        content = client.get_image(recipe["image"])
        if content:
            image_file = save_image(content, recipe["image"], slug, pictures_dir)
        else:
            print(f"  ! Picture could not be downloaded: {recipe['image']}")
    context = prepare_recipe(recipe, image_file)
    tex_name = f"{safe_filename(name)}.tex"
    if not context["ingredients"] and not context["steps"]:
        print(f"  ! {name} has no ingredients and no instructions in Tandoor; skipped.")
        return None
    with open(os.path.join(output_dir, tex_name), "w", encoding="utf-8") as f:
        f.write(template.render(recipe=context, bw=BLACK_AND_WHITE))
    print(f"{tex_name} exported{'' if image_file else ' (no picture)'}.")
    return tex_name


def main():
    parser = argparse.ArgumentParser(description="Export Tandoor recipes to xcookybooky LaTeX files.")
    parser.add_argument("--all", action="store_true", help="export every recipe")
    parser.add_argument("--id", type=int, action="append", help="export this recipe ID (repeatable)")
    parser.add_argument("--from-json", help="render a recipe.json file (Tandoor export) instead of using the API")
    parser.add_argument("--out", default="exported_recipes", help="output folder (default: exported_recipes)")
    parser.add_argument("--lang", choices=sorted(LANGUAGES), help="template language (default: TANDOOR_LANG or en)")
    color = parser.add_mutually_exclusive_group()
    color.add_argument("--bw", dest="bw", action="store_true", default=None,
                       help="black and white: black text, grayscale photos (default: TANDOOR_BW or BLACK_AND_WHITE)")
    color.add_argument("--color", dest="bw", action="store_false", help="normal colored output")
    args = parser.parse_args()

    config = load_config_file(os.path.join(SCRIPT_DIR, CONFIG_FILE))
    set_language(args.lang or os.environ.get("TANDOOR_LANG") or config.get("TANDOOR_LANG") or "en")
    global BLACK_AND_WHITE
    if args.bw is not None:
        BLACK_AND_WHITE = args.bw
    else:
        setting = os.environ.get("TANDOOR_BW") or config.get("TANDOOR_BW")
        if setting is not None and setting.strip():
            BLACK_AND_WHITE = setting.strip().lower() in ("1", "true", "yes", "on")
    if BLACK_AND_WHITE:
        print("Black-and-white output (build_pdfs.sh will turn the photos gray).")

    output_dir = args.out
    pictures_dir = os.path.join(output_dir, "Pictures")
    os.makedirs(pictures_dir, exist_ok=True)
    template = make_env().get_template(LANG["template"])

    if args.from_json:
        with open(args.from_json, encoding="utf-8") as f:
            recipe = json.load(f)
        image = os.path.join(os.path.dirname(args.from_json), "image.jpg")
        export_recipe(recipe, template, output_dir, pictures_dir, local_image=image)
        return

    base_url = os.environ.get("TANDOOR_URL") or config.get("TANDOOR_URL")
    token = os.environ.get("TANDOOR_TOKEN") or config.get("TANDOOR_TOKEN")
    if not base_url or not token:
        sys.exit(f"Set TANDOOR_URL and TANDOOR_TOKEN in {CONFIG_FILE} next to this script, "
                 f"or as environment variables (see the README).")
    client = TandoorClient(base_url, token)

    if args.all:
        ids = client.list_recipe_ids()
    elif args.id:
        ids = args.id
    else:
        ids = client.list_recipe_ids()
        print(f"{len(ids)} recipes found.")
        choice = input("Export a single recipe (enter ID) or all (a)? ").strip()
        ids = ids if choice.lower() == "a" else [int(choice)]

    print(f"Exporting {len(ids)} recipe(s) to {output_dir}/")
    exported = 0
    for recipe_id in ids:
        recipe = client.get_recipe(recipe_id)
        if recipe and export_recipe(recipe, template, output_dir, pictures_dir, client=client):
            exported += 1
    print(f"Done: {exported}/{len(ids)} recipes exported.")
    if _unsupported_seen:
        print("Left out characters pdflatex can't print: " + " ".join(sorted(_unsupported_seen)))


if __name__ == "__main__":
    main()
