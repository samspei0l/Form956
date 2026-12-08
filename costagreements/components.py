"""Reusable Platypus flowables shared across cost-agreement builders.

Two structural fixes live here relative to winzoylegal_new's pdf-lib
version (see costagreements/layout.py for the full rationale):

1. Tables (``works_fee_table``, ``disbursement_table``, ...) let ReportLab
   measure wrapped ``Paragraph`` content to size each row, instead of a
   hand-picked ``Math.max(110, totalBulletLines * 14 + 20)``-style guess.
2. ``signature_block()`` wraps the entire client-initials/signature/date
   block in ``KeepTogether`` so ReportLab pushes the *whole block* to the
   next page rather than risking a split -- this is the direct fix for the
   spacing bug the user reported.
"""
from __future__ import annotations

import io
import re
from html.parser import HTMLParser
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable, Image, KeepTogether, Paragraph, Spacer, Table, TableStyle

from . import layout as L
from .money import fmt_amt
from .sigmeta import MeasuredBox, SigMetaState

# --------------------------------------------------------------------- text safety
# User-supplied strings (names, addresses, notes) flow into ReportLab's
# Paragraph mini-markup. Escape them before interpolation so stray
# '<', '>', '&' can't be misread as markup -- everything *we* control
# (bullet joiners, <br/> line breaks) is added after escaping the parts.


def bind_headings(story: list) -> list:
    """Stop headings being stranded as the last thing on a page.

    ``layout.py`` sets ``keepWithNext`` on the heading styles, and
    ReportLab's ``handle_keepWithNext()`` walks *consecutive* flowables
    that carry the flag before pulling in one more. Builders write
    ``heading, Spacer, content``, so the chain stops at the Spacer and the
    heading is kept with nothing but blank space -- the content still
    breaks to the next page. Marking that in-between Spacer extends the
    chain to the real content.

    Mutates and returns ``story`` so it can be used inline at the
    ``doc.build()`` call site.
    """
    for i, f in enumerate(story[:-1]):
        if not getattr(f, "getKeepWithNext", None) or not f.getKeepWithNext():
            continue
        j = i + 1
        # bridge any run of spacers between the heading and its content
        while j < len(story) - 1 and isinstance(story[j], Spacer):
            story[j].__dict__["keepWithNext"] = 1
            j += 1
    return story


def esc(text) -> str:
    return _xml_escape(str(text if text is not None else ""))


def bulleted_html(items: list[str], gap: str = "<br/>") -> str:
    """Bullet lines for a Paragraph.

    Most callers pass hardcoded boilerplate, which is plain text and is
    escaped as it always was. But the staff-authored ``service_bullets``
    field arrives here too (via ``works_fee_table`` for the general,
    divorce, BFA and ART agreements, and directly for JRP), and since the
    frontend moved that field to the rich-text editor it is a single blob
    of TipTap HTML with no newlines in it. Escaping that printed the whole
    ``<ul><li><p>...`` into the PDF as visible tags -- the same bug
    ``rich_text_to_paragraph_markup`` was written to fix for the note box.

    An item that already carries its own ``<ul>``/``<ol>`` markers is not
    given another bullet on top.
    """
    parts: list[str] = []
    for item in items:
        text = item or ""
        if not _HTML_TAG_RE.search(text):
            parts.append(f"•  {esc(text)}")
            continue
        markup = rich_text_to_paragraph_markup(text)
        if not markup:
            continue
        parts.append(markup if re.search(r"<(ul|ol)[\s>]", text, re.I) else f"•  {markup}")
    return gap.join(parts)


def multiline_html(text: str) -> str:
    return "<br/>".join(esc(line) for line in (text or "").split("\n"))


_HTML_TAG_RE = re.compile(r"<[a-zA-Z/][^>]*>")
_INLINE_TAG_MAP = {
    "b": "b", "strong": "b",
    "i": "i", "em": "i",
    "u": "u",
    "s": "strike", "strike": "strike", "del": "strike",
}
_BLOCK_BREAK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li"}

# Heading font sizes, matched to RichTextEditor's own h1/h2/h3 scale. The
# body style they sit inside is 9pt, so these are deliberately modest.
_HEADING_SIZES = {"h1": 13, "h2": 11, "h3": 10, "h4": 10, "h5": 10, "h6": 10}

# #rgb / #rrggbb only. Anything else (a named colour, rgb(), a CSS
# variable) is dropped rather than passed to ReportLab, which raises on a
# colour it can't parse and would take the whole PDF down with it.
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_CSS_COLOR_RE = re.compile(r"(?:^|;)\s*color\s*:\s*([^;]+)", re.I)
_CSS_BG_RE = re.compile(r"(?:^|;)\s*background-color\s*:\s*([^;]+)", re.I)
_CSS_SIZE_RE = re.compile(r"(?:^|;)\s*font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*px", re.I)


def _safe_hex(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    return v if _HEX_COLOR_RE.match(v) else None


def _font_attrs_for(tag: str, attrs: dict[str, str]) -> str:
    """The ``<font>`` attribute string for one TipTap inline tag, or ""."""
    style = attrs.get("style") or ""
    parts: list[str] = []

    if tag == "span":
        m = _CSS_COLOR_RE.search(style)
        color = _safe_hex(m.group(1) if m else None)
        if color:
            parts.append(f'color="{color}"')
        m = _CSS_SIZE_RE.search(style)
        if m:
            # px in a browser vs pt here: close enough at these sizes, and
            # clamped so a 32px heading can't blow the frame apart.
            size = max(6, min(24, round(float(m.group(1)))))
            parts.append(f'size="{size}"')
    elif tag == "mark":
        # TipTap's Highlight writes data-color; some pastes carry the CSS.
        m = _CSS_BG_RE.search(style)
        color = _safe_hex(attrs.get("data-color")) or _safe_hex(m.group(1) if m else None)
        # A highlight with no usable colour still reads as highlighted.
        parts.append(f'backColor="{color or "#fef08a"}"')

    return (" " + " ".join(parts)) if parts else ""


class _RichTextToParagraphMarkup(HTMLParser):
    """Converts TipTap/ProseMirror HTML into ReportLab Paragraph markup.

    Bold/italic/underline/strike round-trip into ReportLab's own
    ``<b>``/``<i>``/``<u>``/``<strike>``. Text colour, highlight and font
    size round-trip as ``<font color=... backColor=... size=...>``, which
    is how ReportLab expresses all three (see ``_font_attrs_for``); only
    ``#rgb``/``#rrggbb`` values are accepted, because ReportLab raises on a
    colour it can't parse. Headings become a sized, bold run.

    Bullet and numbered lists become "* " / "1. "-prefixed lines --
    ReportLab Paragraph has no native list flowable that composes inside a
    Table cell the way staff_note_box() needs.

    **Alignment is still dropped**, and deliberately: it is a
    ParagraphStyle property, not inline markup, so honouring it per block
    would mean splitting one field into several Paragraph flowables. The
    editor's alignment buttons therefore have no effect on the PDF.

    All text content goes through esc() before being placed between markup
    tags, so raw '<'/'&' typed by staff (or anything else in the HTML)
    can't be misread as ReportLab markup, and every tag is emitted by this
    class rather than copied from the input.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._list_stack: list[str] = []
        self._list_counters: list[int] = []
        # Which ReportLab tags each still-open HTML element emitted, so its
        # close tag emits exactly those again in reverse. Emitting closers
        # positionally (what this did before) mismatched them as soon as two
        # marks overlapped -- bold inside a colour span produced
        # "<font><b>text</font></b>", which ReportLab rejects outright.
        self._open: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag, attrs):
        attrd = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("ul", "ol"):
            self._list_stack.append(tag)
            self._list_counters.append(0)
            self._open.append((tag, []))
        elif tag == "li":
            depth = max(0, len(self._list_stack) - 1)
            indent = "&nbsp;&nbsp;&nbsp;&nbsp;" * depth
            if self._list_stack and self._list_stack[-1] == "ol":
                self._list_counters[-1] += 1
                self.out.append(f"{indent}{self._list_counters[-1]}. ")
            else:
                self.out.append(f"{indent}• ")
            self._open.append((tag, []))
        elif tag == "br":
            self.out.append("<br/>")  # void: never pushed
        elif tag == "hr":
            self.out.append("<br/>")
        elif tag in _HEADING_SIZES:
            emitted = ["font", "b"]
            self.out.append(f'<font size="{_HEADING_SIZES[tag]}"><b>')
            self._open.append((tag, emitted))
        elif tag in _INLINE_TAG_MAP:
            rl = _INLINE_TAG_MAP[tag]
            self.out.append(f"<{rl}>")
            self._open.append((tag, [rl]))
        elif tag in ("span", "mark"):
            # Colour, highlight and font size have no ReportLab tag of their
            # own -- they are all attributes of <font>.
            font_attrs = _font_attrs_for(tag, attrd)
            if font_attrs:
                self.out.append(f"<font{font_attrs}>")
                self._open.append((tag, ["font"]))
            else:
                self._open.append((tag, []))
        else:
            # Unknown element: keep its text, drop the tag.
            self._open.append((tag, []))

    def handle_endtag(self, tag):
        if tag in ("br", "hr"):
            return
        # Close the innermost matching element, discarding anything left
        # unclosed inside it (malformed input shouldn't leak open tags).
        for i in range(len(self._open) - 1, -1, -1):
            if self._open[i][0] != tag:
                continue
            for _, emitted in reversed(self._open[i:]):
                for rl in reversed(emitted):
                    self.out.append(f"</{rl}>")
            del self._open[i:]
            break
        if tag in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
                self._list_counters.pop()
        if tag in _BLOCK_BREAK_TAGS:
            self.out.append("<br/>")

    def handle_data(self, data):
        if data:
            self.out.append(esc(data))

    def close(self):
        super().close()
        # Anything still open at the end of a truncated fragment.
        for _, emitted in reversed(self._open):
            for rl in reversed(emitted):
                self.out.append(f"</{rl}>")
        self._open.clear()


def rich_text_to_paragraph_markup(text: str) -> str:
    """Render a staff-authored rich-text field (bold/italic/underline/
    strike, bullet & numbered lists, paragraph breaks) as ReportLab
    Paragraph markup.

    The frontend's RichTextEditor always emits HTML (``<ul><li>...`` for a
    bullet list, ``<p>...</p>`` per line) -- it never contains a literal
    ``\\n``, so ``multiline_html()``'s ``split("\\n")`` treated the whole
    blob as one line and ``esc()`` turned every tag into visible text: a
    single flat, tag-garbled paragraph instead of the bullets staff
    actually typed. Falls back to ``multiline_html()`` for values with no
    HTML tags at all -- draft data saved before the rich-text editor
    existed is plain, newline-separated text.
    """
    if not text or not text.strip():
        return ""
    if not _HTML_TAG_RE.search(text):
        return multiline_html(text)
    parser = _RichTextToParagraphMarkup()
    parser.feed(text)
    parser.close()
    markup = "".join(parser.out)
    markup = re.sub(r"(?:<br/>)+", "<br/>", markup)
    markup = re.sub(r"^(<br/>)+", "", markup)
    markup = re.sub(r"(<br/>)+$", "", markup)
    return markup


_MANUAL_BULLET_RE = re.compile(r"^[•\-*]\s+")


class _RichTextToLines(HTMLParser):
    """Flattens TipTap HTML into plain text lines -- one per list item, or
    per paragraph / ``<br>`` outside a list. Inline formatting is dropped.

    Inside a list item, paragraphs and ``<br>`` (Shift+Enter) only add a
    space: the service-description editor is a bullet list, so one ``<li>``
    is one point however staff wrapped its text.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._buf: list[str] = []
        self._li_depth = 0

    def flush(self):
        line = " ".join("".join(self._buf).replace("\xa0", " ").split())
        line = _MANUAL_BULLET_RE.sub("", line)
        if line:
            self.lines.append(line)
        self._buf = []

    def _break(self, tag):
        if tag == "li" or not self._li_depth:
            self.flush()
        else:
            self._buf.append(" ")

    def handle_starttag(self, tag, attrs):
        if tag == "br" or tag in _BLOCK_BREAK_TAGS:
            self._break(tag)
        if tag == "li":
            self._li_depth += 1

    def handle_endtag(self, tag):
        if tag == "li":
            self._li_depth = max(0, self._li_depth - 1)
        if tag in _BLOCK_BREAK_TAGS:
            self._break(tag)

    def handle_data(self, data):
        self._buf.append(data)


def rich_text_to_lines(value) -> list[str]:
    """Split a staff-authored multi-line field into non-blank plain lines.

    Service-description fields are edited in the frontend's RichTextEditor,
    which emits ``<p>line</p><p>line</p>`` (or ``<ul><li>...``) rather than
    newline-separated text. Splitting that on ``\\n`` left the whole blob as
    one "bullet" and ``bulleted_html()``'s escaping printed the tags
    verbatim -- a literal ``<p>`` in the PDF. Plain-text input (the
    generators' defaults, older drafts, translated text) still splits on
    newlines, and a list input has each item flattened the same way. A
    leading "•"/"-"/"*" is dropped from every line -- ``bulleted_html()``
    adds the bullet, and the translation panel's plain text already carries
    one per line.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [line for item in value for line in rich_text_to_lines(item)]
    text = str(value)
    if not _HTML_TAG_RE.search(text):
        lines = (_MANUAL_BULLET_RE.sub("", line.strip()) for line in text.split("\n"))
        return [line for line in lines if line]
    parser = _RichTextToLines()
    parser.feed(text)
    parser.close()
    parser.flush()
    return parser.lines


def P(text: str, style: ParagraphStyle) -> Paragraph:
    """Paragraph over already-escaped/markup-safe text (headings, labels,
    or output of bulleted_html/multiline_html)."""
    return Paragraph(text, style)


def PT(text: str, style: ParagraphStyle) -> Paragraph:
    """Paragraph over raw, untrusted text -- escapes first."""
    return Paragraph(esc(text), style)


# --------------------------------------------------------------------- images
def decode_data_uri(data_uri: str | None) -> bytes | None:
    """Decode a 'data:image/png;base64,...' URI. Returns None on anything
    that isn't a well-formed image data URI (including empty/None input)."""
    if not data_uri:
        return None
    import base64
    import re

    m = re.match(r"^data:image/(png|jpe?g);base64,(.+)$", data_uri.strip(), re.DOTALL)
    if not m:
        return None
    try:
        return base64.b64decode(m.group(2))
    except Exception:
        return None


def _scaled_image(image_bytes: bytes, max_w: float, max_h: float) -> Image:
    reader = ImageReader(io.BytesIO(image_bytes))
    iw, ih = reader.getSize()
    ratio = min(max_w / iw, max_h / ih)
    return Image(io.BytesIO(image_bytes), width=iw * ratio, height=ih * ratio)


# --------------------------------------------------------------------- checkbox
class _Checkbox(Flowable):
    def __init__(self, checked: bool, size: float = 10):
        super().__init__()
        self.checked = checked
        self.size = size
        self.width = size
        self.height = size

    def wrap(self, avail_width, avail_height):
        return self.size, self.size

    def draw(self):
        c = self.canv
        s = self.size
        c.setStrokeColor(L.BLACK)
        c.setLineWidth(0.7)
        c.rect(0, 0, s, s, stroke=1, fill=0)
        if self.checked:
            c.setLineWidth(1)
            c.line(s * 0.15, s * 0.5, s * 0.4, s * 0.2)
            c.line(s * 0.4, s * 0.2, s * 0.9, s * 0.8)


def checkbox_row(checked: bool, text: str, width: float, style: ParagraphStyle | None = None) -> Table:
    """A checkbox + wrapped label, safe to place anywhere ReportLab needs a
    single flowable (used for the capacity checkboxes on page 1 and in the
    signature block's 'Acting Capacity' section)."""
    style = style or L.STYLE_BODY_SMALL
    t = Table([[_Checkbox(checked), PT(text, style)]], colWidths=[16, width - 16])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("TOPPADDING", (0, 0), (0, 0), 2),
        ("LEFTPADDING", (1, 0), (1, 0), 4),
        ("TOPPADDING", (1, 0), (1, 0), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


# --------------------------------------------------------------------- tables
def parties_table(date_text: str, our_ref: str, client_name: str, client_address: str) -> Table:
    col1w = L.CONTENT_W * 0.45
    col2w = L.CONTENT_W * 0.10
    col3w = L.CONTENT_W * 0.45
    data = [
        [PT("Winzoy Legal", L.STYLE_BOLD), PT("AND", L.STYLE_TABLE_HEAD), PT(f"Our Ref: {our_ref or ''}", L.STYLE_BODY)],
        [PT(L.FIRM_ADDRESS_LINE, L.STYLE_BODY), "", PT(f"Client's name: {client_name or ''}", L.STYLE_BODY)],
        [PT("RICHMOND NSW 2753", L.STYLE_BODY), "", PT(f"Address: {client_address or ''}", L.STYLE_BODY)],
    ]
    t = Table(data, colWidths=[col1w, col2w, col3w])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, L.BLACK),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


SERVICE_DESCRIPTION_INTRO = (
    "The services to be performed under this agreement include (but are not limited to):"
)
_STYLE_SERVICE_INTRO = ParagraphStyle(
    "CA_ServiceIntro", fontName=L.FONT_ITALIC, fontSize=9.5, leading=12.5, textColor=L.BLACK,
)


def service_description_lines(value) -> list[str]:
    """The CRM form's Service description as plain bullet lines ([] when
    blank). Accepts the rich-text editor's HTML or plain newline text."""
    return rich_text_to_lines(value)


def service_description_flows(value, body_style: ParagraphStyle | None = None) -> list:
    """Flowables for an agreement's "A. Scope of Work" section: the standard
    intro line, then the staff-written Service description as bullets.
    Returns [] when the description is blank, so the section is unchanged.

    Used by every agreement whose Scope of Work is a numbered sentence
    (Partner, Skilled, Skills Assessment, 186, Visa 482). Agreements with an
    "Our works for you" table put the same lines in the table instead.
    Several builders were ported from TS builders that never drew this
    field, so whatever staff typed was silently missing from the PDF
    (found 2026-12-08); tests/test_service_description_all_types.py now
    checks every registered agreement type prints it.
    """
    lines = service_description_lines(value)
    if not lines:
        return []
    return [
        Spacer(1, 4),
        PT(SERVICE_DESCRIPTION_INTRO, _STYLE_SERVICE_INTRO),
        Spacer(1, 2),
        P(bulleted_html(lines), body_style or L.STYLE_BODY_SMALL),
    ]


def works_fee_table(bullets: list[str], professional_fee_text: str) -> Table:
    w1 = L.CONTENT_W * 0.65
    w2 = L.CONTENT_W * 0.35
    default_bullets = [
        "Process your application",
        "Follow up your case until it is finalized",
        "Inform you of the outcome of your visa application",
    ]
    fee_style = ParagraphStyle("CA_FeeCell", fontName=L.FONT_REGULAR, fontSize=10.5, alignment=1)
    data = [
        [PT("Our works for you", L.STYLE_TABLE_HEAD), PT("Our Professional Cost", L.STYLE_TABLE_HEAD)],
        [P(bulleted_html(bullets or default_bullets), L.STYLE_BODY_SMALL), P(esc(professional_fee_text), fee_style)],
    ]
    t = Table(data, colWidths=[w1, w2])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, L.BLACK),
        ("BACKGROUND", (0, 0), (-1, 0), L.GRAY),
        ("VALIGN", (0, 1), (-1, 1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


def disbursement_table(rows: list[tuple[str, str]]) -> Table:
    w1 = L.CONTENT_W * 0.70
    w2 = L.CONTENT_W * 0.30
    amt_style = ParagraphStyle("CA_DisbAmt", fontName=L.FONT_REGULAR, fontSize=10.5, alignment=1)
    data = [[PT("Disbursement", L.STYLE_TABLE_HEAD), PT("Amount", L.STYLE_TABLE_HEAD)]]
    for label, amount_text in rows:
        data.append([PT(label, L.STYLE_TABLE_CELL), P(esc(amount_text), amt_style)])
    t = Table(data, colWidths=[w1, w2])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, L.BLACK),
        ("BACKGROUND", (0, 0), (-1, 0), L.GRAY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def cost_summary_table(professional_cost: float, disbursements_cost: float, total_suffix: str = "") -> Table:
    total_cost = professional_cost + disbursements_cost
    rows = [
        ("Total Professional Cost", professional_cost, False),
        ("Total Disbursements Cost", disbursements_cost, False),
        ("Total Cost", total_cost, True),
    ]
    data = [[PT("Cost Summary", L.STYLE_TABLE_HEAD_WHITE), ""]]
    final_row_idx = None
    for i, (label, amount, final) in enumerate(rows, start=1):
        label_style = ParagraphStyle(
            f"CA_CS_Label_{i}", fontName=L.FONT_BOLD if final else L.FONT_REGULAR,
            fontSize=12 if final else 10.5, textColor=L.NAVY if final else L.BLACK,
        )
        amt_style = ParagraphStyle(
            f"CA_CS_Amt_{i}", fontName=L.FONT_BOLD if final else L.FONT_REGULAR,
            fontSize=12 if final else 10.5, textColor=L.NAVY if final else L.BLACK, alignment=2,
        )
        suffix = total_suffix if final else ""
        data.append([PT(label, label_style), P(f"${fmt_amt(amount)}{esc(suffix)}", amt_style)])
        if final:
            final_row_idx = i
    t = Table(data, colWidths=[L.CONTENT_W * 0.6, L.CONTENT_W * 0.4])
    style = [
        ("SPAN", (0, 0), (1, 0)),
        ("BACKGROUND", (0, 0), (1, 0), L.NAVY),
        ("GRID", (0, 0), (-1, -1), 0.5, L.BLACK),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    if final_row_idx is not None:
        style.append(("BACKGROUND", (0, final_row_idx), (1, final_row_idx), L.FINAL_BG))
        style.append(("LINEBEFORE", (0, final_row_idx), (0, final_row_idx), 4, L.GOLD))
    t.setStyle(TableStyle(style))
    return t


def bank_details_box() -> Table:
    data = [
        [PT("BANK ACCOUNT DETAILS", L.STYLE_H2), ""],
        [PT(f"Bank: {L.BANK_NAME}", L.STYLE_BODY_SMALL),
         PT(f"Account Name: {L.BANK_ACCOUNT_NAME}", L.STYLE_BODY_SMALL)],
        [PT(f"BSB: {L.BANK_BSB}", L.STYLE_BODY_SMALL),
         PT(f"Account No: {L.BANK_ACCOUNT_NO}", L.STYLE_BODY_SMALL)],
    ]
    t = Table(data, colWidths=[L.CONTENT_W / 2, L.CONTENT_W / 2])
    t.setStyle(TableStyle([
        ("SPAN", (0, 0), (1, 0)),
        ("BOX", (0, 0), (-1, -1), 1, L.NAVY),
        ("BACKGROUND", (0, 0), (-1, -1), L.BANK_BG),
        ("LINEBEFORE", (0, 0), (0, -1), 4, L.GOLD),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def staff_note_box(note_text: str) -> Table | None:
    if not note_text or not note_text.strip():
        return None
    label_style = ParagraphStyle("CA_NoteLabel", fontName=L.FONT_BOLD, fontSize=8, textColor=L.NAVY)
    body_style = ParagraphStyle("CA_NoteBody", fontName=L.FONT_REGULAR, fontSize=9, leading=12, textColor=L.BLACK)
    # repeatRows=1: a long note splits across pages, and without this the
    # "NOTE" label row can land alone at the foot of a page with the body
    # overleaf. Repeating it keeps the label attached to whatever body
    # rows follow it on each page.
    t = Table(
        [[P("NOTE", label_style)], [P(rich_text_to_paragraph_markup(note_text), body_style)]],
        colWidths=[L.CONTENT_W],
        repeatRows=1,
    )
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, L.NOTE_BORDER),
        ("BACKGROUND", (0, 0), (-1, -1), L.NOTE_BG),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (0, 0), 8),
        ("BOTTOMPADDING", (0, 0), (0, 0), 2),
        ("TOPPADDING", (0, 1), (0, 1), 0),
        ("BOTTOMPADDING", (0, 1), (0, 1), 8),
    ]))
    return t


def two_column_terms_box(header_left: str, header_right: str,
                          left_bullets: list[str], right_bullets: list[str],
                          extra_right: list | None = None) -> Table:
    """The 'WHAT WE MUST DO' / 'WHAT YOU MUST DO' two-column page."""
    col_w = (L.CONTENT_W - 10) / 2
    head_style = ParagraphStyle("CA_TwoColHead", fontName=L.FONT_BOLD, fontSize=10,
                                 alignment=1, textColor=L.WHITE, backColor=L.NAVY)
    left_flow = [P(bulleted_html(left_bullets, gap="<br/><br/>"), L.STYLE_BODY_TINY)]
    right_flow = [P(bulleted_html(right_bullets, gap="<br/><br/>"), L.STYLE_BODY_TINY)]
    if extra_right:
        right_flow.append(Spacer(1, 8))
        right_flow.extend(extra_right)
    data = [[PT(header_left, head_style), PT(header_right, head_style)], [left_flow, right_flow]]
    t = Table(data, colWidths=[col_w, col_w])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (0, -1), 0.5, L.BLACK),
        ("BOX", (1, 0), (1, -1), 0.5, L.BLACK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 1), (-1, 1), 6),
        ("RIGHTPADDING", (0, 1), (-1, 1), 6),
        ("TOPPADDING", (0, 1), (-1, 1), 10),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
    ]))
    return t


# --------------------------------------------------------------------- signature block
def _underlined_line(text: str, width: float) -> Table:
    t = Table([[PT(text, L.STYLE_BODY_SMALL)]], colWidths=[width])
    t.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, L.MUTED),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def _signature_box(sig_bytes: bytes | None, box_w: float, box_h: float) -> Table:
    if sig_bytes:
        content = _scaled_image(sig_bytes, box_w - 16, box_h - 12)
    else:
        placeholder_style = ParagraphStyle("CA_SigPlaceholder", fontName=L.FONT_ITALIC,
                                            fontSize=9, textColor=L.GRAY, alignment=1)
        content = P("Signature", placeholder_style)
    t = Table([[content]], colWidths=[box_w], rowHeights=[box_h])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, L.NAVY),
        ("BACKGROUND", (0, 0), (-1, -1), L.SIG_BOX_BG),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return t


def _signature_column(heading_text: str, name: str, sig_bytes: bytes | None, date_text: str,
                       box_w: float, box_h: float,
                       capacity: str | None = None, lpn: str | None = None, marn: str | None = None,
                       box_recorder=None) -> list:
    heading_style = ParagraphStyle("CA_SigColHead", fontName=L.FONT_BOLD, fontSize=9.5, textColor=L.NAVY)
    box = _signature_box(sig_bytes, box_w, box_h)
    if box_recorder is not None:
        box = MeasuredBox(box, box_recorder)
    flows: list = [
        PT(heading_text, heading_style),
        Spacer(1, 10),
        box,
        Spacer(1, 12),
        _underlined_line(f"Name: {name or ''}", box_w),
        Spacer(1, 6),
        _underlined_line(f"Date: {date_text or ''}", box_w),
    ]
    if capacity is not None:
        lpn_display = (lpn or "________") if capacity == "solicitor" else "________"
        marn_display = (marn or "________") if capacity == "rma" else "________"
        cap_head_style = ParagraphStyle("CA_ActCap", fontName=L.FONT_BOLD, fontSize=9, textColor=L.NAVY)
        flows.extend([
            Spacer(1, 14),
            PT("Acting Capacity (check one):", cap_head_style),
            Spacer(1, 6),
            checkbox_row(capacity == "solicitor", f"Legal Practitioner (Solicitor) – LPN: {lpn_display}", box_w),
            checkbox_row(capacity == "rma", f"Registered Migration Agent – MARN: {marn_display}", box_w),
        ])
    return flows


def _sigmeta_extras(sigmeta: SigMetaState | None, client_name, rep_name, capacity, lpn, marn,
                     rep_signature_url: str | None) -> tuple:
    """Seeds the non-positional SIGMETA fields and returns the (client, rep)
    box recorder callbacks -- (None, None) if no sigmeta state was passed."""
    if sigmeta is None:
        return None, None
    sigmeta.fields.update(
        repName=rep_name or "", clientName=client_name or "",
        repUrl=rep_signature_url or "", lpn=lpn or "", marn=marn or "",
        capacity=capacity or "",
    )
    return sigmeta.client_box_recorder(), sigmeta.rep_box_recorder()


def signature_block(client_name: str, rep_name: str, capacity: str | None, lpn: str | None, marn: str | None,
                     client_sig_bytes: bytes | None, rep_sig_bytes: bytes | None,
                     signed_date_text: str, today_text: str,
                     sigmeta: SigMetaState | None = None,
                     rep_signature_url: str | None = None) -> KeepTogether:
    """The full 'client initials / signature / date' + 'admin staff
    signature' block, as a single KeepTogether unit -- see module docstring.

    ``sigmeta``, if given, records the client/rep box positions into the
    PDF's SIGMETA metadata (see costagreements/sigmeta.py) once ReportLab
    actually lays them out.
    """
    box_w = (L.CONTENT_W - 24) / 2
    sig_box_h = 82

    banner_style = ParagraphStyle("CA_SigBanner", fontName=L.FONT_BOLD, fontSize=12, leading=26,
                                   alignment=1, textColor=L.WHITE, backColor=L.NAVY)
    banner = P("SIGNATURES", banner_style)
    intro = PT(
        "By signing below, both parties confirm they have read, understood, and agree to "
        "the terms of this Costs Agreement.",
        L.STYLE_BODY_MUTED_SMALL,
    )

    client_recorder, rep_recorder = _sigmeta_extras(
        sigmeta, client_name, rep_name, capacity, lpn, marn, rep_signature_url,
    )

    client_col = _signature_column("Client Signature", client_name, client_sig_bytes,
                                    signed_date_text, box_w, sig_box_h, box_recorder=client_recorder)
    rep_col = _signature_column("FOR WINZOY LEGAL", rep_name, rep_sig_bytes,
                                 today_text, box_w, sig_box_h,
                                 capacity=capacity, lpn=lpn, marn=marn, box_recorder=rep_recorder)

    cols_table = Table([[client_col, rep_col]], colWidths=[box_w, box_w])
    cols_table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 24),
        ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    return KeepTogether([Spacer(1, L.SIG_BLOCK_GAP), banner, Spacer(1, 14), intro, Spacer(1, 16), cols_table])


def compact_signature_block(client_name: str, rep_name: str, capacity: str | None,
                             lpn: str | None, marn: str | None,
                             client_sig_bytes: bytes | None, rep_sig_bytes: bytes | None,
                             signed_date_text: str, today_text: str,
                             sig_h: float = 44,
                             sigmeta: SigMetaState | None = None,
                             rep_signature_url: str | None = None,
                             client_only: bool = False) -> KeepTogether:
    """The shorter signature block (no 'SIGNATURES' banner/intro sentence)
    used by Visa 482 / Visa 870 / Skills Assessment Only -- same
    client-initials/signature/date + admin-staff-signature content and the
    same KeepTogether guarantee, just more compact vertically. Mirrors
    winzoylegal_new's ``compactSignatureBlockHeight()`` callers.

    ``client_only`` drops the FOR WINZOY LEGAL column, for a document only
    the applicant signs. The Declaration is one: a cost agreement is an
    agreement BETWEEN two parties and both sign it, but a declaration is
    the applicant's own statement -- a firm signature box on it has nobody
    to fill it, and an empty one on a signed document reads as an oversight.
    The column keeps its width, so the client's box is the same size on
    every document they sign."""
    box_w = (L.CONTENT_W - 24) / 2

    client_recorder, rep_recorder = _sigmeta_extras(
        sigmeta, client_name, rep_name, capacity, lpn, marn, rep_signature_url,
    )

    client_col = _signature_column("Client Signature", client_name, client_sig_bytes,
                                    signed_date_text, box_w, sig_h, box_recorder=client_recorder)

    if client_only:
        cols_table = Table([[client_col]], colWidths=[box_w])
        # ReportLab centres a table narrower than the frame. The two-column
        # block fills the width so it never had to say this; one column on
        # its own would drift to the middle of the page, away from where the
        # client's signature sits on every other document.
        cols_table.hAlign = "LEFT"
        cols_table.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return KeepTogether([Spacer(1, L.SIG_BLOCK_GAP), cols_table])

    rep_col = _signature_column("FOR WINZOY LEGAL", rep_name, rep_sig_bytes,
                                 today_text, box_w, sig_h,
                                 capacity=capacity, lpn=lpn, marn=marn, box_recorder=rep_recorder)

    cols_table = Table([[client_col, rep_col]], colWidths=[box_w, box_w])
    cols_table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 24),
        ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    return KeepTogether([Spacer(1, L.SIG_BLOCK_GAP), cols_table])


def initials_row(client_label: str = "Client Initials:", rep_label: str = "Representative Initials:") -> Table:
    """Explicit 'Client Initials: ____  Representative Initials: ____' row
    used by Visa 870's page 1, distinct from the full signature block --
    mirrors buildVisa870CostAgreementPdf.ts's dedicated initials line."""
    half = L.CONTENT_W / 2
    data = [[
        PT(client_label, L.STYLE_BODY_SMALL),
        PT(rep_label, L.STYLE_BODY_SMALL),
    ]]
    t = Table(data, colWidths=[half, half])
    t.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (0, 0), 0.5, L.MUTED),
        ("LINEBELOW", (1, 0), (1, 0), 0.5, L.MUTED),
        ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 20),
        ("LEFTPADDING", (1, 0), (1, 0), 20),
        ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t
