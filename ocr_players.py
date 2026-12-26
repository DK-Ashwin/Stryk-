"""OCR helper & cricket player-list parser for Stryk!.

Reads printed or handwritten team sheets from camera photos or uploaded images.
Uses the local `tesseract` binary when available (zero external Python
dependencies required; optional Pillow preprocessing improves accuracy on
phone photos).
"""

from __future__ import annotations

import base64
import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

# Header / metadata lines that frequently appear on cricket team sheets
_HEADER_NOISE_RE = re.compile(
    r"^(?:"
    r"(?:team\s*(?:a|b|1|2)\s+)?"
    r"(?:"
    r"playing\s*(?:xi|11|squad|team)|"
    r"team\s*(?:a|b|1|2|list|name|sheet|players)?|"
    r"(?:full\s*)?squad(?:\s*list)?|"
    r"players?(?:\s*list|\s*names?)?|"
    r"impact\s*(?:subs?|players?)(?:\s*list)?|"
    r"substitutes?|bench|reserves?|extras?|"
    r"12th\s*man"
    r")|"
    r"match(?:\s*title|\s*no|\s*date)?|date|venue|ground|pitch|overs?|toss|"
    r"captain|vice\s*captain|wicket\s*keeper|umpire|scorer|signature|sign|"
    r"sl\.?\s*no|sr\.?\s*no|s\.?\s*no|no\.?|name"
    r")$",
    re.IGNORECASE,
)

# Leading list markers like "1.", "02)", "3 -", "4:", "•", "I.", etc.
_LEADING_NUM_RE = re.compile(r"^\s*(?:\(?\d{1,2}\)?[.)\-:]+|\(?[•·▪◦*+|]+\)?\s*|[#\-–—]\s+)+")
# Inline leading number followed by space when no dot: "1 Aarav" (only 1-2 digits)
_LEADING_BARE_NUM_RE = re.compile(r"^\s*\d{1,2}\s+(?=[A-Za-z])")
# Trailing cricket role tags like "(C)", "(VC)", "(WK)", "[wk]", "- captain", "- bow", etc.
_TRAILING_ROLE_RE = re.compile(
    r"\s*(?:"
    r"[\(\[]\s*(?:c|vc|wk|w/k|cap|capt|captain|keeper|bat|batter|batsman|bowl|bowler|ar|all[\s-]*rounder|sub|imp|impact)\s*[\)\]]"
    r"|\s+[-–—]\s*(?:c|vc|wk|captain|vice[\s-]*captain|wicket[\s-]*keeper|batter|batsman|bowler|all[\s-]*rounder|sub|impact)\b.*"
    r")+\s*$",
    re.IGNORECASE,
)
_LABEL_PREFIX_RE = re.compile(r"^(?:12th\s*man|captain|cap|c|wk|vc)\s*[:\-]\s*", re.IGNORECASE)


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _clean_candidate(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    s = s.replace("\t", " ")
    s = _LEADING_NUM_RE.sub("", s)
    s = _LEADING_BARE_NUM_RE.sub("", s)
    s = _LABEL_PREFIX_RE.sub("", s)
    s = _TRAILING_ROLE_RE.sub("", s)
    # Strip stray OCR borders / symbols at edges
    s = re.sub(r"^[^A-Za-z]+", "", s)
    s = re.sub(r"[^A-Za-z.'\s-]+$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    # Clean trailing single stray punctuation
    s = s.rstrip("-:;,")
    s = s.strip()
    if not s:
        return ""
    # Skip header words
    normalized_check = re.sub(r"[:\-]+$", "", s).strip()
    if _HEADER_NOISE_RE.match(normalized_check):
        return ""
    # Must contain at least 2 alphabetic characters
    letters = re.findall(r"[A-Za-z]", s)
    if len(letters) < 2:
        return ""
    # Reject lines that look like pure dates / scores / long numbers
    digits = re.findall(r"\d", s)
    if len(digits) > len(letters):
        return ""
    # Skip obvious field headers with colon values like "Venue: Central Oval" or "Date: 26 Dec"
    if ":" in s and re.match(
        r"^(?:venue|ground|date|time|match|toss|overs|team|umpire|scorer|captain|title|format)\s*:",
        s,
        re.IGNORECASE,
    ):
        return ""
    return s[:48]


def parse_player_names(raw_text: str) -> list[str]:
    """Extract clean, deduplicated player names from OCR text of a team sheet."""
    if not raw_text:
        return []

    seen: set[str] = set()
    names: list[str] = []

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Skip metadata lines like "Team A: Royal Strikers" or "Date: ..."
        if re.match(
            r"^(?:venue|ground|date|time|match|toss|overs|umpire|scorer|title|format|signature)\s*[:\-]",
            line,
            re.IGNORECASE,
        ):
            continue
        # Split comma- or semicolon-separated lists on the same line
        # (also handle tab-separated two-column team sheets)
        if "," in line or ";" in line:
            parts = re.split(r"[,;]+", line)
        elif "\t" in line:
            parts = re.split(r"\t+", line)
        elif re.search(r"\s{3,}\d{1,2}[.)\s]+", line):
            # Two-column list like "1. Aarav    7. Vikram"
            parts = re.split(r"\s{3,}(?=\d{1,2}[.)\s]+)", line)
        else:
            parts = [line]

        for part in parts:
            cleaned = _clean_candidate(part)
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                names.append(cleaned)

    return names


def decode_data_url(image_data: str) -> tuple[bytes, str]:
    """Decode a base64 data URL (or bare base64 string) into (bytes, extension)."""
    s = (image_data or "").strip()
    if not s:
        raise ValueError("Image data is required.")
    ext = ".jpg"
    if s.startswith("data:"):
        header, sep, b64 = s.partition(",")
        if not sep:
            raise ValueError("Invalid image data URL.")
        hl = header.lower()
        if "png" in hl:
            ext = ".png"
        elif "webp" in hl:
            ext = ".webp"
        elif "bmp" in hl:
            ext = ".bmp"
        elif "tiff" in hl:
            ext = ".tif"
        else:
            ext = ".jpg"
    else:
        b64 = s
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception as exc:
        raise ValueError("Invalid base64 image encoding.") from exc
    if not raw or len(raw) < 32:
        raise ValueError("Image file appears to be empty.")
    if len(raw) > 10 * 1024 * 1024:
        raise ValueError("Image is too large (max 10 MB).")
    return raw, ext


def _preprocess_image(raw_bytes: bytes, fallback_ext: str) -> tuple[bytes, str]:
    """Optional Pillow preprocessing: EXIF rotate, resize, grayscale, contrast."""
    try:
        from PIL import Image, ImageEnhance, ImageOps
    except ImportError:
        return raw_bytes, fallback_ext

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("L")  # Grayscale
            max_side = max(img.size)
            if max_side > 2000:
                scale = 2000.0 / max_side
                img = img.resize(
                    (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            elif max_side < 800 and max_side > 0:
                # Upscale small/cropped screenshots for sharper OCR
                scale = min(2.0, 1200.0 / max_side)
                img = img.resize(
                    (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            img = ImageOps.autocontrast(img, cutoff=1)
            img = ImageEnhance.Contrast(img).enhance(1.35)
            img = ImageEnhance.Sharpness(img).enhance(1.3)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue(), ".png"
    except Exception:
        return raw_bytes, fallback_ext


def extract_players_from_image(image_data: str) -> dict[str, Any]:
    """Run local Tesseract OCR on an uploaded/captured image and return players."""
    if not tesseract_available():
        return {
            "available": False,
            "engine": "none",
            "reason": "server_ocr_unavailable",
            "raw_text": "",
            "players": [],
        }

    raw_bytes, ext = decode_data_url(image_data)
    proc_bytes, proc_ext = _preprocess_image(raw_bytes, ext)

    with tempfile.NamedTemporaryFile(suffix=proc_ext, delete=True) as tmp:
        tmp.write(proc_bytes)
        tmp.flush()
        # PSM 6 assumes a uniform block of text (ideal for numbered/listed team sheets)
        proc = subprocess.run(
            ["tesseract", tmp.name, "stdout", "--oem", "3", "--psm", "6", "-l", "eng"],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        raw_text = (proc.stdout or "").strip()
        players = parse_player_names(raw_text)

        # Fallback: try sparse-text / auto layout if PSM 6 returned very few names
        if len(players) < 2:
            proc2 = subprocess.run(
                ["tesseract", tmp.name, "stdout", "--oem", "3", "--psm", "4", "-l", "eng"],
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
            text2 = (proc2.stdout or "").strip()
            players2 = parse_player_names(text2)
            if len(players2) > len(players):
                raw_text = text2
                players = players2

    return {
        "available": True,
        "engine": "tesseract",
        "raw_text": raw_text,
        "players": players,
    }
