"""Pure-Python PDF scorecard report generator for Stryk!.

Zero external dependencies: generates valid PDF 1.4 documents with built-in
Type1 Helvetica fonts (WinAnsiEncoding), crisp vector layout, automatic
pagination, and full cricket match details.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from engine import compute_match_awards

# A4 portrait in PDF points (72 pt = 1 inch)
PAGE_W = 595.28
PAGE_H = 841.89
MARGIN_X = 36.0
MARGIN_TOP = 36.0
MARGIN_BOTTOM = 42.0
CONTENT_W = PAGE_W - 2 * MARGIN_X

# Stryk! brand palette (RGB tuples 0..1)
C_EMERALD_DARK = (0.051, 0.361, 0.243)   # #0D5C3E
C_EMERALD = (0.063, 0.451, 0.302)        # #10734D
C_EMERALD_TINT = (0.918, 0.969, 0.945)   # #EAF7F1
C_EMERALD_BORDER = (0.710, 0.875, 0.796) # #B5DFCB
C_BALL_RED = (0.863, 0.149, 0.149)       # #DC2626
C_TEXT = (0.067, 0.094, 0.153)           # #111827
C_MUTED = (0.392, 0.455, 0.545)          # #64748B
C_SUBTLE = (0.580, 0.639, 0.722)         # #94A3B8
C_SURFACE = (0.973, 0.980, 0.988)        # #F8FAFC
C_STRIPE = (0.957, 0.969, 0.965)         # #F4F7F6
C_BORDER = (0.886, 0.910, 0.941)         # #E2E8F0
C_HEADER_ROW = (0.922, 0.945, 0.937)     # #EBF1EF
C_AMBER_BG = (0.996, 0.953, 0.780)       # #FEF3C7
C_AMBER_TEXT = (0.573, 0.251, 0.055)     # #92400E
C_WHITE = (1.0, 1.0, 1.0)

# Approximate Helvetica character widths (units per 1000 em) for accurate
# right-alignment, centering, truncation, and word wrapping.
_HELV_WIDTHS: dict[str, int] = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191,
    "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278,
    "0": 556, "1": 556, "2": 556, "3": 556, "4": 556, "5": 556, "6": 556, "7": 556,
    "8": 556, "9": 556, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556,
    "@": 1015,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722,
    "I": 278, "J": 500, "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667,
    "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667, "W": 944, "X": 667,
    "Y": 667, "Z": 611,
    "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556,
    "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556,
    "q": 556, "r": 333, "s": 500, "t": 278, "u": 556, "v": 500, "w": 722, "x": 500,
    "y": 500, "z": 500,
    "{": 334, "|": 260, "}": 334, "~": 584,
}

# Explicit Unicode -> WinAnsi/ASCII friendly replacements
_CHAR_REPLACEMENTS = {
    "\u2014": "-",   # em dash
    "\u2013": "-",   # en dash
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2022": "-",   # bullet
    "\u00b7": "-",   # middle dot
    "\u2026": "...",
    "\u00d7": "x",   # multiplication sign
    "\u00a0": " ",   # non-breaking space
    "\u2192": "->",
    "\u20b9": "Rs.",
}


def _to_pdf_latin1(text: Any) -> str:
    s = "" if text is None else str(text)
    if not s:
        return ""
    for src, dst in _CHAR_REPLACEMENTS.items():
        if src in s:
            s = s.replace(src, dst)
    out: list[str] = []
    for ch in s:
        code = ord(ch)
        if 32 <= code <= 126:
            out.append(ch)
        elif ch in "\t\n\r":
            out.append(" ")
        else:
            try:
                ch.encode("cp1252")
                out.append(ch)
            except UnicodeEncodeError:
                decomposed = unicodedata.normalize("NFKD", ch)
                ascii_fallback = "".join(c for c in decomposed if 32 <= ord(c) <= 126)
                out.append(ascii_fallback or "?")
    return re.sub(r" +", " ", "".join(out)).strip()


def _pdf_escape(text: str) -> bytes:
    raw = text.encode("cp1252", errors="replace")
    buf = bytearray()
    for b in raw:
        if b in (0x5C, 0x28, 0x29):  # \ ( )
            buf.append(0x5C)
            buf.append(b)
        else:
            buf.append(b)
    return bytes(buf)


def _text_width(text: str, size: float, bold: bool = False) -> float:
    total = 0
    for ch in text:
        total += _HELV_WIDTHS.get(ch, 560)
    scale = 1.05 if bold else 1.0
    return (total * scale * size) / 1000.0


def _truncate(text: str, max_width: float, size: float, bold: bool = False) -> str:
    s = _to_pdf_latin1(text)
    if _text_width(s, size, bold) <= max_width:
        return s
    ellipsis = "..."
    avail = max_width - _text_width(ellipsis, size, bold)
    if avail <= 0:
        return ellipsis
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_width(s[:mid], size, bold) <= avail:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + ellipsis


def _wrap_text(text: str, max_width: float, size: float, bold: bool = False) -> list[str]:
    s = _to_pdf_latin1(text)
    if not s:
        return []
    words = s.split(" ")
    lines: list[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}".strip() if cur else word
        if _text_width(cand, size, bold) <= max_width:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                cur = ""
            if _text_width(word, size, bold) <= max_width:
                cur = word
            else:
                # Hard-break oversized token
                chunk = ""
                for ch in word:
                    if _text_width(chunk + ch, size, bold) <= max_width:
                        chunk += ch
                    else:
                        if chunk:
                            lines.append(chunk)
                        chunk = ch
                cur = chunk
    if cur:
        lines.append(cur)
    return lines


def _format_date(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%d %b %Y, %H:%M UTC")
        return dt.strftime("%d %b %Y, %H:%M")
    except Exception:
        return _to_pdf_latin1(iso_str)


def _format_end_reason(reason: str | None) -> str:
    mapping = {
        "target_chased": "Target chased",
        "all_out": "All out",
        "overs_completed": "Overs completed",
        "declared": "Innings ended",
    }
    return mapping.get(reason or "", (reason or "").replace("_", " ").capitalize())


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (text or "").strip()).strip("-").lower()
    return cleaned[:48] or "match"


def build_scorecard_filename(state: dict[str, Any]) -> str:
    title_part = _safe_filename(f"{state.get('team_a', '')}-vs-{state.get('team_b', '')}")
    code_part = _safe_filename(state.get("match_code", ""))
    if code_part and code_part != "match":
        return f"stryk-{title_part}-{code_part}.pdf"
    return f"stryk-{title_part}-scorecard.pdf"


class _PDFCanvas:
    """Simple multi-page PDF 1.4 layout builder using standard Type1 fonts."""

    def __init__(self, match_title: str, match_code: str) -> None:
        self.match_title = _to_pdf_latin1(match_title)
        self.match_code = _to_pdf_latin1(match_code)
        self.pages: list[bytearray] = []
        self.y: float = PAGE_H - MARGIN_TOP  # Cursor measured from bottom of page
        self._new_page(draw_running_header=False)

    @property
    def cur(self) -> bytearray:
        return self.pages[-1]

    def _emit(self, cmd: bytes | str) -> None:
        if isinstance(cmd, str):
            self.cur.extend(cmd.encode("latin-1"))
        else:
            self.cur.extend(cmd)
        self.cur.extend(b"\n")

    def _new_page(self, draw_running_header: bool = True) -> None:
        self.pages.append(bytearray())
        self.y = PAGE_H - MARGIN_TOP
        if draw_running_header:
            self._draw_running_header()

    def _draw_running_header(self) -> None:
        bar_y = PAGE_H - 28.0
        self.fill_rect(MARGIN_X, bar_y - 4.0, CONTENT_W, 0.75, C_EMERALD_BORDER)
        self.text(MARGIN_X, bar_y, f"Stryk! Scorecard  |  {self.match_title}", 7.5, color=C_EMERALD_DARK, bold=True)
        self.text(PAGE_W - MARGIN_X, bar_y, self.match_code, 7.5, color=C_MUTED, bold=True, align="right")
        self.y = PAGE_H - 46.0

    def ensure_space(self, needed: float) -> bool:
        if self.y - needed < MARGIN_BOTTOM:
            self._new_page(draw_running_header=True)
            return True
        return False

    def _rgb_fill(self, c: tuple[float, float, float]) -> None:
        self._emit(f"{c[0]:.3f} {c[1]:.3f} {c[2]:.3f} rg")

    def _rgb_stroke(self, c: tuple[float, float, float]) -> None:
        self._emit(f"{c[0]:.3f} {c[1]:.3f} {c[2]:.3f} RG")

    def fill_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        color: tuple[float, float, float],
        stroke: tuple[float, float, float] | None = None,
        line_w: float = 0.6,
    ) -> None:
        self._rgb_fill(color)
        if stroke is not None:
            self._rgb_stroke(stroke)
            self._emit(f"{line_w:.2f} w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re B")
        else:
            self._emit(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def stroke_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        color: tuple[float, float, float],
        line_w: float = 0.6,
    ) -> None:
        self._rgb_stroke(color)
        self._emit(f"{line_w:.2f} w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")

    def rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r: float,
        fill: tuple[float, float, float] | None = None,
        stroke: tuple[float, float, float] | None = None,
        line_w: float = 0.6,
    ) -> None:
        r = max(0.0, min(r, w / 2.0, h / 2.0))
        k = 0.5522847498 * r
        cmds = [
            f"{x + r:.2f} {y:.2f} m",
            f"{x + w - r:.2f} {y:.2f} l",
            f"{x + w - r + k:.2f} {y:.2f} {x + w:.2f} {y + r - k:.2f} {x + w:.2f} {y + r:.2f} c",
            f"{x + w:.2f} {y + h - r:.2f} l",
            f"{x + w:.2f} {y + h - r + k:.2f} {x + w - r + k:.2f} {y + h:.2f} {x + w - r:.2f} {y + h:.2f} c",
            f"{x + r:.2f} {y + h:.2f} l",
            f"{x + r - k:.2f} {y + h:.2f} {x:.2f} {y + h - r + k:.2f} {x:.2f} {y + h - r:.2f} c",
            f"{x:.2f} {y + r:.2f} l",
            f"{x:.2f} {y + r - k:.2f} {x + r - k:.2f} {y:.2f} {x + r:.2f} {y:.2f} c",
            "h",
        ]
        path_str = " ".join(cmds)
        if fill is not None and stroke is not None:
            self._rgb_fill(fill)
            self._rgb_stroke(stroke)
            self._emit(f"{line_w:.2f} w {path_str} B")
        elif fill is not None:
            self._rgb_fill(fill)
            self._emit(f"{path_str} f")
        elif stroke is not None:
            self._rgb_stroke(stroke)
            self._emit(f"{line_w:.2f} w {path_str} S")

    def circle(self, cx: float, cy: float, r: float, fill: tuple[float, float, float]) -> None:
        k = 0.5522847498 * r
        self._rgb_fill(fill)
        self._emit(
            f"{cx + r:.2f} {cy:.2f} m "
            f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
            f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c f"
        )

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: tuple[float, float, float] = C_BORDER,
        line_w: float = 0.5,
    ) -> None:
        self._rgb_stroke(color)
        self._emit(f"{line_w:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def text(
        self,
        x: float,
        y: float,
        value: Any,
        size: float = 9.0,
        color: tuple[float, float, float] = C_TEXT,
        bold: bool = False,
        italic: bool = False,
        align: str = "left",
        max_width: float | None = None,
    ) -> None:
        s = _to_pdf_latin1(value)
        if max_width is not None:
            s = _truncate(s, max_width, size, bold=bold)
        if not s:
            return
        font_key = "F2" if bold else ("F3" if italic else "F1")
        w = _text_width(s, size, bold=bold)
        if align == "right":
            tx = x - w
        elif align == "center":
            tx = x - w / 2.0
        else:
            tx = x
        self._rgb_fill(color)
        esc = _pdf_escape(s)
        self._emit(b"BT /" + font_key.encode("ascii") + f" {size:.2f} Tf 1 0 0 1 {tx:.2f} {y:.2f} Tm (".encode("ascii") + esc + b") Tj ET")

    def _add_footers(self) -> None:
        total = len(self.pages)
        generated_at = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
        for idx, buf in enumerate(self.pages, start=1):
            footer = bytearray()
            y_line = 28.0
            y_txt = 16.5
            footer.extend(f"{C_BORDER[0]:.3f} {C_BORDER[1]:.3f} {C_BORDER[2]:.3f} RG 0.50 w {MARGIN_X:.2f} {y_line:.2f} m {PAGE_W - MARGIN_X:.2f} {y_line:.2f} l S\n".encode("latin-1"))
            left = _to_pdf_latin1(f"Generated by Stryk!  -  {generated_at}")
            right = f"Page {idx} of {total}"
            rw = _text_width(right, 7.5)
            footer.extend(
                b"0.392 0.455 0.545 rg BT /F1 7.50 Tf 1 0 0 1 "
                + f"{MARGIN_X:.2f} {y_txt:.2f} Tm (".encode("ascii")
                + _pdf_escape(left)
                + b") Tj ET\n"
            )
            footer.extend(
                b"0.392 0.455 0.545 rg BT /F2 7.50 Tf 1 0 0 1 "
                + f"{PAGE_W - MARGIN_X - rw:.2f} {y_txt:.2f} Tm (".encode("ascii")
                + _pdf_escape(right)
                + b") Tj ET\n"
            )
            buf.extend(footer)

    def to_bytes(self) -> bytes:
        self._add_footers()

        objects: list[bytes] = []

        def add_obj(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        font_reg = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        font_bold = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        font_ital = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique /Encoding /WinAnsiEncoding >>")

        pages_id_placeholder = add_obj(b"")
        page_ids: list[int] = []

        for stream_data in self.pages:
            raw = bytes(stream_data)
            content_id = add_obj(
                f"<< /Length {len(raw)} >>\nstream\n".encode("ascii") + raw + b"endstream"
            )
            page_id = add_obj(
                (
                    f"<< /Type /Page /Parent {pages_id_placeholder} 0 R "
                    f"/MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
                    f"/Resources << /Font << /F1 {font_reg} 0 R /F2 {font_bold} 0 R /F3 {font_ital} 0 R >> >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode("ascii")
            )
            page_ids.append(page_id)

        kids = " ".join(f"{pid} 0 R" for pid in page_ids)
        objects[pages_id_placeholder - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

        info_title = _pdf_escape(_to_pdf_latin1(f"{self.match_title} - Stryk! Scorecard"))
        info_id = add_obj(
            b"<< /Title (" + info_title + b") /Producer (Stryk! Pure-Python PDF Engine) /Creator (Stryk!) >>"
        )
        catalog_id = add_obj(f"<< /Type /Catalog /Pages {pages_id_placeholder} 0 R >>".encode("ascii"))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for idx, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("ascii"))
            out.extend(body)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R /Info {info_id} 0 R >>\n"
                f"startxref\n{xref_pos}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(out)


def _compute_match_highlights(state: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Compute top performers & summary stats across all innings."""
    all_batters: list[tuple[str, str, dict[str, Any]]] = []
    all_bowlers: list[tuple[str, str, dict[str, Any]]] = []
    total_fours = 0
    total_sixes = 0
    total_extras = 0

    for inn in state.get("innings") or []:
        total_extras += int((inn.get("extras") or {}).get("total") or 0)
        for b in inn.get("batters_list") or []:
            all_batters.append((inn["batting_team"], b["name"], b))
            total_fours += int(b.get("fours") or 0)
            total_sixes += int(b.get("sixes") or 0)
        for bw in inn.get("bowlers_list") or []:
            all_bowlers.append((inn["bowling_team"], bw["name"], bw))

    highlights: list[tuple[str, str, str]] = []

    if all_batters:
        top_team, top_name, top_b = max(
            all_batters,
            key=lambda x: (x[2].get("runs", 0), -(x[2].get("balls", 0))),
        )
        star = "" if top_b.get("is_out") else "*"
        highlights.append((
            "TOP BATTER",
            f"{top_name}{star}",
            f"{top_b['runs']} ({top_b['balls']}) - {top_team}",
        ))
    else:
        highlights.append(("TOP BATTER", "-", "No batting data"))

    if all_bowlers:
        bw_team, bw_name, top_bw = max(
            all_bowlers,
            key=lambda x: (x[2].get("wickets", 0), -(x[2].get("runs", 0)), x[2].get("legal_balls", 0)),
        )
        highlights.append((
            "BEST BOWLER",
            bw_name,
            f"{top_bw['wickets']}/{top_bw['runs']} ({top_bw['overs_display']} ov) - {bw_team}",
        ))
    else:
        highlights.append(("BEST BOWLER", "-", "No bowling data"))

    highlights.append((
        "BOUNDARIES",
        f"{total_fours} fours, {total_sixes} sixes",
        f"{total_fours * 4 + total_sixes * 6} boundary runs",
    ))

    highlights.append((
        "MATCH EXTRAS",
        f"{total_extras} total",
        f"{state.get('overs', 0)}-over format",
    ))

    return highlights


def _squad_for_team(state: dict[str, Any], team_name: str) -> list[str]:
    if team_name == state.get("team_a"):
        return list(state.get("squad_a") or [])
    if team_name == state.get("team_b"):
        return list(state.get("squad_b") or [])
    return []


def _draw_header(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    h = 84.0
    y0 = pdf.y - h
    pdf.rounded_rect(MARGIN_X, y0, CONTENT_W, h, 8.0, fill=C_EMERALD_DARK)

    # Subtle decorative accent strip at bottom of header
    pdf.fill_rect(MARGIN_X + 8.0, y0, CONTENT_W - 16.0, 2.5, (0.063, 0.725, 0.506))

    # Mini cricket ball logo
    logo_cx = MARGIN_X + 25.0
    logo_cy = y0 + h - 20.5
    pdf.circle(logo_cx, logo_cy, 10.0, C_BALL_RED)
    pdf._rgb_stroke((0.996, 0.949, 0.949))
    pdf._emit(
        f"1.1 w [2 2] 0 d {logo_cx - 5.2:.2f} {logo_cy - 5.7:.2f} m "
        f"{logo_cx:.2f} {logo_cy:.2f} {logo_cx + 2.4:.2f} {logo_cy + 2.8:.2f} {logo_cx + 5.2:.2f} {logo_cy + 6.2:.2f} c S [] 0 d"
    )

    pdf.text(MARGIN_X + 41.0, y0 + h - 24.5, "STRYK!", 12.2, color=C_WHITE, bold=True)
    pdf.text(MARGIN_X + 94.0, y0 + h - 23.2, "OFFICIAL MATCH SUMMARY & SCORECARD", 7.6, color=(0.75, 0.91, 0.84), bold=True)

    # Status pill (top-right)
    status = state.get("status", "live")
    status_label = {
        "completed": "COMPLETED",
        "innings_break": "INNINGS BREAK",
        "live": "LIVE",
    }.get(status, status.upper())
    pill_bg = (0.063, 0.725, 0.506) if status == "completed" else ((0.961, 0.620, 0.043) if status == "innings_break" else C_BALL_RED)
    pill_fg = (0.020, 0.180, 0.118) if status == "completed" else C_WHITE
    pill_w = max(68.0, _text_width(status_label, 7.2, bold=True) + 18.0)
    pdf.rounded_rect(PAGE_W - MARGIN_X - 16.0 - pill_w, y0 + h - 28.5, pill_w, 16.0, 8.0, fill=pill_bg)
    pdf.text(PAGE_W - MARGIN_X - 16.0 - pill_w / 2.0, y0 + h - 23.1, status_label, 7.2, color=pill_fg, bold=True, align="center")

    # Match code chip (bottom-right of header)
    code = state.get("match_code") or ""
    cw = 0.0
    if code:
        cw = max(72.0, _text_width(code, 8.2, bold=True) + 16.0)
        pdf.rounded_rect(PAGE_W - MARGIN_X - 16.0 - cw, y0 + 28.0, cw, 18.0, 4.0, fill=(0.035, 0.255, 0.172), stroke=(0.24, 0.58, 0.44), line_w=0.6)
        pdf.text(PAGE_W - MARGIN_X - 16.0 - cw / 2.0, y0 + 34.2, code, 8.2, color=C_WHITE, bold=True, align="center")

    # Match title — auto-fit font size down to 11.5pt before truncating
    title = state.get("title") or f"{state.get('team_a', '')} vs {state.get('team_b', '')}"
    title_max_w = CONTENT_W - 32.0 - (cw + 12.0 if cw else 0.0)
    title_size = 15.5
    title_clean = _to_pdf_latin1(title)
    while title_size > 11.5 and _text_width(title_clean, title_size, bold=True) > title_max_w:
        title_size -= 0.5
    pdf.text(MARGIN_X + 16.0, y0 + 33.5, title_clean, title_size, color=C_WHITE, bold=True, max_width=title_max_w)

    # Metadata line
    meta_parts: list[str] = []
    if state.get("venue"):
        meta_parts.append(f"Venue: {state['venue']}")
    date_txt = _format_date(state.get("created_at"))
    if date_txt:
        meta_parts.append(date_txt)
    meta_parts.append(f"{state.get('overs', 0)} overs per side ({state.get('players_per_side', 11)} a side)")
    if state.get("toss_winner"):
        meta_parts.append(f"Toss: {state['toss_winner']} ({state.get('toss_decision', 'bat')})")

    pdf.text(MARGIN_X + 16.0, y0 + 13.0, "  |  ".join(meta_parts), 7.6, color=(0.81, 0.92, 0.87), max_width=CONTENT_W - 32.0)

    pdf.y = y0 - 12.0


def _draw_result_banner(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    result = state.get("result")
    innings = state.get("innings") or []

    if result and result.get("summary"):
        banner_text = result["summary"]
        bg, border, accent, fg = C_EMERALD_TINT, C_EMERALD_BORDER, C_EMERALD_DARK, C_EMERALD_DARK
        label = "RESULT"
    elif state.get("status") == "innings_break" and innings:
        inn1 = innings[0]
        banner_text = f"Innings Break - {inn1['bowling_team']} need {inn1['runs'] + 1} runs to win in {inn1['max_overs']} overs"
        bg, border, accent, fg = C_AMBER_BG, (0.949, 0.808, 0.435), (0.851, 0.467, 0.024), C_AMBER_TEXT
        label = "STATUS"
    elif len(innings) == 2 and innings[1].get("target") is not None:
        inn2 = innings[1]
        banner_text = f"{inn2['batting_team']} need {inn2['runs_needed']} runs off {inn2['balls_remaining']} balls (Target {inn2['target']})"
        bg, border, accent, fg = C_SURFACE, C_BORDER, C_EMERALD, C_TEXT
        label = "CHASE"
    else:
        banner_text = "Match in progress"
        bg, border, accent, fg = C_SURFACE, C_BORDER, C_EMERALD, C_TEXT
        label = "STATUS"

    bh = 30.0
    y0 = pdf.y - bh
    pdf.rounded_rect(MARGIN_X, y0, CONTENT_W, bh, 5.0, fill=bg, stroke=border, line_w=0.7)
    pdf.fill_rect(MARGIN_X, y0, 4.5, bh, accent)
    pdf.text(MARGIN_X + 14.0, y0 + 11.2, f"{label}:", 7.8, color=accent, bold=True)
    offset = 14.0 + _text_width(f"{label}: ", 7.8, bold=True) + 2.0
    pdf.text(MARGIN_X + offset, y0 + 10.7, banner_text, 10.2, color=fg, bold=True, max_width=CONTENT_W - offset - 14.0)
    pdf.y = y0 - 12.0


def _draw_innings_cards(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    innings = state.get("innings") or []
    gap = 10.0
    card_w = (CONTENT_W - gap) / 2.0
    card_h = 56.0
    y0 = pdf.y - card_h

    for idx in range(2):
        cx = MARGIN_X + idx * (card_w + gap)
        if idx < len(innings):
            inn = innings[idx]
            pdf.rounded_rect(cx, y0, card_w, card_h, 5.0, fill=C_SURFACE, stroke=C_BORDER, line_w=0.7)
            pdf.text(cx + 12.0, y0 + card_h - 15.0, f"INNINGS {inn['number']}  -  {inn['batting_team'].upper()}", 7.2, color=C_MUTED, bold=True, max_width=card_w - 24.0)
            score_str = f"{inn['runs']}/{inn['wickets']}"
            pdf.text(cx + 12.0, y0 + 21.0, score_str, 18.0, color=C_EMERALD_DARK, bold=True)
            sw = _text_width(score_str, 18.0, bold=True)
            pdf.text(cx + 18.0 + sw, y0 + 23.0, f"({inn['overs_display']} / {inn['max_overs']} ov)", 9.0, color=C_MUTED, bold=False)

            sub_parts = [f"RR: {inn['run_rate']:.2f}", f"Extras: {inn['extras']['total']}"]
            if inn.get("end_reason"):
                sub_parts.append(_format_end_reason(inn["end_reason"]))
            pdf.text(cx + 12.0, y0 + 8.5, "  |  ".join(sub_parts), 7.5, color=C_MUTED, max_width=card_w - 24.0)
        else:
            team_name = innings[0]["bowling_team"] if innings else state.get("team_b", "")
            pdf.rounded_rect(cx, y0, card_w, card_h, 5.0, fill=C_SURFACE, stroke=C_BORDER, line_w=0.7)
            pdf.text(cx + 12.0, y0 + card_h - 15.0, f"INNINGS 2  -  {team_name.upper()}", 7.2, color=C_MUTED, bold=True, max_width=card_w - 24.0)
            pdf.text(cx + 12.0, y0 + 22.0, "Yet to bat", 11.5, color=C_SUBTLE, bold=True)

    pdf.y = y0 - 10.0


def _draw_highlights(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    items = _compute_match_highlights(state)
    gap = 8.0
    col_w = (CONTENT_W - gap * (len(items) - 1)) / len(items)
    box_h = 40.0
    y0 = pdf.y - box_h

    for idx, (label, primary, secondary) in enumerate(items):
        bx = MARGIN_X + idx * (col_w + gap)
        pdf.rounded_rect(bx, y0, col_w, box_h, 4.0, fill=C_WHITE, stroke=C_BORDER, line_w=0.6)
        pdf.text(bx + 8.0, y0 + box_h - 11.5, label, 6.5, color=C_EMERALD, bold=True, max_width=col_w - 16.0)
        pdf.text(bx + 8.0, y0 + 16.5, primary, 8.8, color=C_TEXT, bold=True, max_width=col_w - 16.0)
        pdf.text(bx + 8.0, y0 + 6.5, secondary, 7.0, color=C_MUTED, max_width=col_w - 16.0)

    pdf.y = y0 - 16.0


def _draw_innings_header(pdf: _PDFCanvas, inn: dict[str, Any]) -> None:
    h = 26.0
    y0 = pdf.y - h
    is_so = bool(inn.get("is_super_over"))
    bar_color = (0.573, 0.251, 0.055) if is_so else C_EMERALD_DARK
    pdf.rounded_rect(MARGIN_X, y0, CONTENT_W, h, 4.0, fill=bar_color)
    inn_label = inn.get("label") or f"Innings {inn['number']}"
    left_title = f"{inn_label}: {inn['batting_team']}"
    if inn.get("target") is not None:
        left_title += f"  (Target {inn['target']})"
    pdf.text(MARGIN_X + 10.0, y0 + 9.0, left_title, 10.2, color=C_WHITE, bold=True, max_width=CONTENT_W - 180.0)
    right_score = f"{inn['runs']}/{inn['wickets']} ({inn['overs_display']}/{inn['max_overs']} ov, RR {inn['run_rate']:.2f})"
    pdf.text(PAGE_W - MARGIN_X - 10.0, y0 + 9.5, right_score, 9.2, color=C_WHITE, bold=True, align="right")
    pdf.y = y0 - 6.0


def _draw_batting_table(pdf: _PDFCanvas, state: dict[str, Any], inn: dict[str, Any]) -> None:
    # Columns: Batter | Dismissal | R | B | 4s | 6s | SR
    cols = [
        ("Batter", 136.0, "left"),
        ("Dismissal", 197.28, "left"),
        ("R", 36.0, "right"),
        ("B", 34.0, "right"),
        ("4s", 34.0, "right"),
        ("6s", 34.0, "right"),
        ("SR", 52.0, "right"),
    ]
    row_h = 17.0
    head_h = 18.0

    def draw_head() -> None:
        y0 = pdf.y - head_h
        pdf.fill_rect(MARGIN_X, y0, CONTENT_W, head_h, C_HEADER_ROW)
        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_EMERALD_BORDER, 0.7)
        cx = MARGIN_X
        for title, width, align in cols:
            tx = cx + 6.0 if align == "left" else cx + width - 6.0
            pdf.text(tx, y0 + 5.8, title, 7.6, color=C_EMERALD_DARK, bold=True, align=align)
            cx += width
        pdf.y = y0

    pdf.ensure_space(head_h + row_h * 2 + 12.0)
    draw_head()

    batters = inn.get("batters_list") or []
    if not batters:
        y0 = pdf.y - row_h
        pdf.text(MARGIN_X + 6.0, y0 + 5.5, "No batting records yet.", 8.0, color=C_MUTED, italic=True)
        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.5)
        pdf.y = y0
    else:
        for idx, b in enumerate(batters):
            if pdf.ensure_space(row_h + 4.0):
                draw_head()
            y0 = pdf.y - row_h
            if idx % 2 == 1:
                pdf.fill_rect(MARGIN_X, y0, CONTENT_W, row_h, C_STRIPE)
            name = b["name"] + ("*" if not b.get("is_out") else "")
            if b.get("is_impact_in"):
                name += " [IMP IN]"
            elif b.get("is_impact_out"):
                name += " [IMP OUT]"
            dismissal = b.get("dismissal") or "not out"
            vals = [
                (name, True, C_TEXT),
                (dismissal, False, C_MUTED),
                (str(b.get("runs", 0)), True, C_TEXT),
                (str(b.get("balls", 0)), False, C_TEXT),
                (str(b.get("fours", 0)), False, C_MUTED),
                (str(b.get("sixes", 0)), False, C_MUTED),
                (f"{float(b.get('strike_rate', 0.0)):.1f}", False, C_MUTED),
            ]
            cx = MARGIN_X
            for (val, is_bold, color), (_, width, align) in zip(vals, cols):
                tx = cx + 6.0 if align == "left" else cx + width - 6.0
                pdf.text(tx, y0 + 5.5, val, 8.0, color=color, bold=is_bold, align=align, max_width=width - 10.0)
                cx += width
            pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.45)
            pdf.y = y0

    # Extras row
    extras = inn.get("extras") or {}
    ex_parts = [
        f"wd {extras.get('wides', 0)}",
        f"nb {extras.get('no_balls', 0)}",
        f"b {extras.get('byes', 0)}",
        f"lb {extras.get('leg_byes', 0)}",
    ]
    if extras.get("penalty"):
        ex_parts.append(f"p {extras['penalty']}")

    if pdf.ensure_space(row_h * 2 + 4.0):
        draw_head()

    y0 = pdf.y - row_h
    pdf.fill_rect(MARGIN_X, y0, CONTENT_W, row_h, C_SURFACE)
    pdf.text(MARGIN_X + 6.0, y0 + 5.5, "Extras", 8.0, color=C_TEXT, bold=True)
    pdf.text(MARGIN_X + cols[0][1] + 6.0, y0 + 5.5, f"({', '.join(ex_parts)})", 7.8, color=C_MUTED)
    pdf.text(MARGIN_X + cols[0][1] + cols[1][1] + cols[2][1] - 6.0, y0 + 5.5, str(extras.get("total", 0)), 8.2, color=C_TEXT, bold=True, align="right")
    pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.5)
    pdf.y = y0

    # Total row
    tot_h = 19.0
    y0 = pdf.y - tot_h
    pdf.fill_rect(MARGIN_X, y0, CONTENT_W, tot_h, C_EMERALD_TINT)
    pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_EMERALD_BORDER, 0.8)
    pdf.text(MARGIN_X + 6.0, y0 + 6.0, "TOTAL", 8.4, color=C_EMERALD_DARK, bold=True)
    total_detail = f"({inn['wickets']} wkt{'s' if inn['wickets'] != 1 else ''}, {inn['overs_display']} ov, RR {inn['run_rate']:.2f})"
    pdf.text(MARGIN_X + cols[0][1] + 6.0, y0 + 6.2, total_detail, 7.9, color=C_EMERALD_DARK)
    pdf.text(MARGIN_X + cols[0][1] + cols[1][1] + cols[2][1] - 6.0, y0 + 6.0, f"{inn['runs']}/{inn['wickets']}", 8.6, color=C_EMERALD_DARK, bold=True, align="right")
    pdf.y = y0 - 4.0

    # Did not bat
    batted_lower = {b["name"].lower() for b in batters}
    dnb = [p for p in _squad_for_team(state, inn["batting_team"]) if p.lower() not in batted_lower]
    if dnb:
        label = "Did not bat: "
        full_line = label + ", ".join(dnb)
        lines = _wrap_text(full_line, CONTENT_W - 12.0, 7.6)
        block_h = len(lines) * 10.5 + 4.0
        pdf.ensure_space(block_h)
        for i, line in enumerate(lines):
            ly = pdf.y - 9.5 - i * 10.5
            pdf.text(MARGIN_X + 6.0, ly, line, 7.6, color=C_MUTED, italic=(i == 0 and False))
        pdf.y -= block_h

    # Fall of Wickets
    fow = inn.get("fall_of_wickets") or []
    if fow:
        fow_str = "Fall of Wickets: " + ", ".join(
            f"{f['runs']}-{f['wicket']} ({f['batter']}, {f['over']} ov)" for f in fow
        )
        lines = _wrap_text(fow_str, CONTENT_W - 12.0, 7.6)
        block_h = len(lines) * 10.5 + 6.0
        pdf.ensure_space(block_h)
        for i, line in enumerate(lines):
            ly = pdf.y - 9.5 - i * 10.5
            pdf.text(MARGIN_X + 6.0, ly, line, 7.6, color=C_TEXT if i == 0 else C_MUTED, bold=(i == 0 and len(lines) == 1))
        pdf.y -= block_h

    pdf.y -= 6.0


def _draw_bowling_table(pdf: _PDFCanvas, inn: dict[str, Any]) -> None:
    cols = [
        ("Bowler", 213.28, "left"),
        ("O", 42.0, "right"),
        ("M", 34.0, "right"),
        ("R", 40.0, "right"),
        ("W", 36.0, "right"),
        ("Wd", 36.0, "right"),
        ("Nb", 36.0, "right"),
        ("Dots", 38.0, "right"),
        ("Econ", 48.0, "right"),
    ]
    row_h = 16.5
    head_h = 17.5
    sub_h = 13.0

    def draw_head() -> None:
        y0 = pdf.y - head_h
        pdf.fill_rect(MARGIN_X, y0, CONTENT_W, head_h, C_HEADER_ROW)
        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_EMERALD_BORDER, 0.7)
        cx = MARGIN_X
        for title, width, align in cols:
            tx = cx + 6.0 if align == "left" else cx + width - 6.0
            pdf.text(tx, y0 + 5.6, title, 7.6, color=C_EMERALD_DARK, bold=True, align=align)
            cx += width
        pdf.y = y0

    pdf.ensure_space(sub_h + head_h + row_h * 2 + 8.0)
    pdf.text(MARGIN_X + 2.0, pdf.y - 9.0, f"BOWLING  -  {inn['bowling_team'].upper()}", 7.8, color=C_EMERALD_DARK, bold=True)
    pdf.y -= sub_h
    draw_head()

    bowlers = inn.get("bowlers_list") or []
    if not bowlers:
        y0 = pdf.y - row_h
        pdf.text(MARGIN_X + 6.0, y0 + 5.2, "No bowling records yet.", 8.0, color=C_MUTED, italic=True)
        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.5)
        pdf.y = y0
    else:
        for idx, bw in enumerate(bowlers):
            if pdf.ensure_space(row_h + 4.0):
                draw_head()
            y0 = pdf.y - row_h
            if idx % 2 == 1:
                pdf.fill_rect(MARGIN_X, y0, CONTENT_W, row_h, C_STRIPE)
            bw_name = bw["name"]
            if bw.get("is_impact_in"):
                bw_name += " [IMP IN]"
            elif bw.get("is_impact_out"):
                bw_name += " [IMP OUT]"
            vals = [
                (bw_name, True, C_TEXT),
                (bw.get("overs_display", "0.0"), False, C_TEXT),
                (str(bw.get("maidens", 0)), False, C_MUTED),
                (str(bw.get("runs", 0)), False, C_TEXT),
                (str(bw.get("wickets", 0)), True, C_EMERALD_DARK if bw.get("wickets", 0) > 0 else C_TEXT),
                (str(bw.get("wides", 0)), False, C_MUTED),
                (str(bw.get("no_balls", 0)), False, C_MUTED),
                (str(bw.get("dots", 0)), False, C_MUTED),
                (f"{float(bw.get('economy', 0.0)):.2f}", False, C_MUTED),
            ]
            cx = MARGIN_X
            for (val, is_bold, color), (_, width, align) in zip(vals, cols):
                tx = cx + 6.0 if align == "left" else cx + width - 6.0
                pdf.text(tx, y0 + 5.2, val, 8.0, color=color, bold=is_bold, align=align, max_width=width - 10.0)
                cx += width
            pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.45)
            pdf.y = y0

    pdf.y -= 10.0


def _draw_overs_summary(pdf: _PDFCanvas, inn: dict[str, Any]) -> None:
    overs_log = inn.get("overs_log") or []
    if not overs_log:
        return

    cols = [
        ("Over", 46.0, "left"),
        ("Bowler", 128.0, "left"),
        ("Balls", 279.28, "left"),
        ("Runs / Wkts", 70.0, "right"),
    ]
    head_h = 16.5
    sub_h = 13.0

    def draw_head() -> None:
        y0 = pdf.y - head_h
        pdf.fill_rect(MARGIN_X, y0, CONTENT_W, head_h, C_HEADER_ROW)
        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_EMERALD_BORDER, 0.7)
        cx = MARGIN_X
        for title, width, align in cols:
            tx = cx + 6.0 if align == "left" else cx + width - 6.0
            pdf.text(tx, y0 + 5.2, title, 7.4, color=C_EMERALD_DARK, bold=True, align=align)
            cx += width
        pdf.y = y0

    pdf.ensure_space(sub_h + head_h + 24.0)
    pdf.text(MARGIN_X + 2.0, pdf.y - 9.0, "OVER-BY-OVER SUMMARY", 7.8, color=C_EMERALD_DARK, bold=True)
    pdf.y -= sub_h
    draw_head()

    for idx, ov in enumerate(overs_log):
        balls_text = "  ".join(str(b.get("label", "")) for b in (ov.get("balls") or [])) or "-"
        wrapped_balls = _wrap_text(balls_text, cols[2][1] - 12.0, 7.6) or ["-"]
        row_h = max(15.5, len(wrapped_balls) * 10.0 + 5.5)

        if pdf.ensure_space(row_h + 4.0):
            draw_head()

        y0 = pdf.y - row_h
        if idx % 2 == 1:
            pdf.fill_rect(MARGIN_X, y0, CONTENT_W, row_h, C_STRIPE)

        x_over = MARGIN_X
        x_bowler = x_over + cols[0][1]
        x_balls = x_bowler + cols[1][1]
        x_runs = x_balls + cols[2][1]

        top_text_y = y0 + row_h - 10.5
        pdf.text(x_over + 6.0, top_text_y, f"Ov {ov.get('over_number', idx + 1)}", 7.8, color=C_TEXT, bold=True)
        pdf.text(x_bowler + 6.0, top_text_y, ov.get("bowler") or "-", 7.7, color=C_MUTED, max_width=cols[1][1] - 10.0)
        for li, line in enumerate(wrapped_balls):
            pdf.text(x_balls + 6.0, top_text_y - li * 10.0, line, 7.6, color=C_TEXT)
        rw_label = f"{ov.get('runs', 0)} run{'s' if ov.get('runs', 0) != 1 else ''}"
        if ov.get("wickets", 0):
            rw_label += f", {ov['wickets']} wkt"
        pdf.text(x_runs + cols[3][1] - 6.0, top_text_y, rw_label, 7.7, color=C_TEXT, bold=bool(ov.get("wickets", 0)), align="right")

        pdf.line(MARGIN_X, y0, PAGE_W - MARGIN_X, y0, C_BORDER, 0.4)
        pdf.y = y0

    pdf.y -= 14.0


def _draw_impact_subs(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    impact_used = state.get("impact_used") or {}
    used_a = impact_used.get("A")
    used_b = impact_used.get("B")
    bench_a = state.get("impact_subs_a") or []
    bench_b = state.get("impact_subs_b") or []
    if not used_a and not used_b and not bench_a and not bench_b:
        return

    rows: list[str] = []
    for key, team_name, used, bench in (
        ("A", state.get("team_a", "Team A"), used_a, bench_a),
        ("B", state.get("team_b", "Team B"), used_b, bench_b),
    ):
        parts: list[str] = []
        if used:
            parts.append(
                f"{used['player_in']} IN for {used['player_out']} (Inn {used['innings_number']}, {used['over']} ov)"
            )
        else:
            parts.append("Not used")
        if bench:
            parts.append(f"Bench: {', '.join(bench)}")
        rows.append(f"{team_name}: {'  |  '.join(parts)}")

    wrapped_lines: list[str] = []
    for r in rows:
        wrapped_lines.extend(_wrap_text(r, CONTENT_W - 22.0, 7.8))

    box_h = 22.0 + len(wrapped_lines) * 11.0
    pdf.ensure_space(box_h + 10.0)
    y0 = pdf.y - box_h
    pdf.rounded_rect(MARGIN_X, y0, CONTENT_W, box_h, 4.0, fill=C_SURFACE, stroke=C_BORDER, line_w=0.6)
    pdf.text(MARGIN_X + 10.0, y0 + box_h - 12.0, "IMPACT SUBS (15-MEMBER SQUAD)", 7.6, color=C_EMERALD_DARK, bold=True)
    for i, line in enumerate(wrapped_lines):
        pdf.text(MARGIN_X + 10.0, y0 + box_h - 24.5 - i * 11.0, line, 7.8, color=C_TEXT)
    pdf.y = y0 - 12.0


def _draw_notes(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    notes = state.get("notes") or []
    if not notes:
        return
    pdf.ensure_space(40.0)
    pdf.text(MARGIN_X + 2.0, pdf.y - 9.0, "MATCH NOTES", 7.8, color=C_EMERALD_DARK, bold=True)
    pdf.y -= 14.0
    for note in notes:
        lines = _wrap_text(f"- {note.get('text', '')}", CONTENT_W - 14.0, 7.8)
        block_h = len(lines) * 10.5 + 3.0
        pdf.ensure_space(block_h)
        for i, line in enumerate(lines):
            pdf.text(MARGIN_X + 6.0, pdf.y - 9.0 - i * 10.5, line, 7.8, color=C_MUTED)
        pdf.y -= block_h


def _draw_awards(pdf: _PDFCanvas, state: dict[str, Any]) -> None:
    awards_data = state.get("awards") or compute_match_awards(state)
    by_key = awards_data.get("by_key") or {a["key"]: a for a in (awards_data.get("list") or [])}
    featured = [by_key[k] for k in ("motm", "game_changer") if k in by_key]
    categories = [by_key[k] for k in ("best_batter", "best_bowler", "most_dots", "most_sixes", "most_fours") if k in by_key]
    if not featured and not categories:
        return

    heading = "MATCH AWARDS" if state.get("status") == "completed" else "CURRENT AWARD LEADERS"
    needed_h = 14.0 + (46.0 if featured else 0.0) + (46.0 if categories else 0.0) + 12.0
    pdf.ensure_space(needed_h)

    pdf.text(MARGIN_X + 2.0, pdf.y - 8.5, heading, 7.6, color=C_EMERALD_DARK, bold=True)
    pdf.y -= 13.0

    # Featured top row: Man of the Match + Game Changer
    if featured:
        gap = 8.0
        col_w = (CONTENT_W - gap * (len(featured) - 1)) / len(featured)
        box_h = 44.0
        y0 = pdf.y - box_h
        for idx, a in enumerate(featured):
            bx = MARGIN_X + idx * (col_w + gap)
            is_motm = a["key"] == "motm"
            bg = C_EMERALD_TINT if is_motm else C_AMBER_BG
            border = C_EMERALD_BORDER if is_motm else (0.949, 0.808, 0.435)
            accent = C_EMERALD_DARK if is_motm else C_AMBER_TEXT
            pdf.rounded_rect(bx, y0, col_w, box_h, 5.0, fill=bg, stroke=border, line_w=0.7)
            pdf.fill_rect(bx, y0, 3.5, box_h, accent)
            pdf.text(bx + 10.0, y0 + box_h - 11.5, a["title"].upper(), 6.8, color=accent, bold=True)
            name = a["name"] if a.get("has_winner") else "-"
            team_suffix = f"  ({a['team']})" if (a.get("has_winner") and a.get("team")) else ""
            pdf.text(bx + 10.0, y0 + 18.5, name + team_suffix, 9.6, color=C_TEXT, bold=True, max_width=col_w - 18.0)
            pdf.text(bx + 10.0, y0 + 7.5, a.get("stat") or "", 7.2, color=accent, max_width=col_w - 18.0)
        pdf.y = y0 - 7.0

    # Category row: Best Batter, Best Bowler, Most Dot Balls, Most Sixes, Most Fours
    if categories:
        gap = 6.0
        col_w = (CONTENT_W - gap * (len(categories) - 1)) / len(categories)
        box_h = 42.0
        y0 = pdf.y - box_h
        for idx, a in enumerate(categories):
            bx = MARGIN_X + idx * (col_w + gap)
            pdf.rounded_rect(bx, y0, col_w, box_h, 4.0, fill=C_WHITE, stroke=C_BORDER, line_w=0.6)
            pdf.text(bx + 7.0, y0 + box_h - 10.5, a["title"].upper(), 5.9, color=C_EMERALD, bold=True, max_width=col_w - 14.0)
            name = a["name"] if a.get("has_winner") else "-"
            pdf.text(bx + 7.0, y0 + 19.0, name, 8.2, color=C_TEXT, bold=True, max_width=col_w - 14.0)
            team_txt = a.get("team") if a.get("has_winner") else ""
            if team_txt:
                pdf.text(bx + 7.0, y0 + 11.2, team_txt, 6.2, color=C_SUBTLE, max_width=col_w - 14.0)
                pdf.text(bx + 7.0, y0 + 4.4, a.get("stat") or "", 6.2, color=C_MUTED, max_width=col_w - 14.0)
            else:
                pdf.text(bx + 7.0, y0 + 7.5, a.get("stat") or "", 6.5, color=C_MUTED, max_width=col_w - 14.0)
        pdf.y = y0 - 12.0


def build_match_pdf(state: dict[str, Any]) -> bytes:
    """Render a full match summary & detailed scorecard as PDF bytes."""
    title = state.get("title") or f"{state.get('team_a', '')} vs {state.get('team_b', '')}"
    pdf = _PDFCanvas(title, state.get("match_code") or "")

    _draw_header(pdf, state)
    _draw_result_banner(pdf, state)
    _draw_innings_cards(pdf, state)
    _draw_awards(pdf, state)

    for inn in state.get("innings") or []:
        # Keep innings banner together with top of batting table
        pdf.ensure_space(105.0)
        _draw_innings_header(pdf, inn)
        _draw_batting_table(pdf, state, inn)
        _draw_bowling_table(pdf, inn)
        _draw_overs_summary(pdf, inn)

    _draw_impact_subs(pdf, state)
    _draw_notes(pdf, state)

    return pdf.to_bytes()
