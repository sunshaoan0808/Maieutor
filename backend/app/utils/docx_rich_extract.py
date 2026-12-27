"""Rich Word (.docx) extraction: OMML & MathType OLE2 (MTEF v3/v5) -> LaTeX,
embedded drawing image extraction, and LibreOffice headless PDF preview caching.

Design goals:
- Zero extra third-party Python dependencies (pure stdlib + lxml + Pillow + python-docx).
- Faithful inline order: text runs, OMML equations, MathType OLE equations, and
  embedded drawings stay in exact document position (including inside tables).
- Original-layout display via cached LibreOffice preview PDF (``preview.pdf``) with
  graceful fallback when LibreOffice is absent.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import warnings
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

# XML namespaces used in WordprocessingML / Office Math / DrawingML / VML
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_V_NS = "urn:schemas-microsoft-com:vml"
_O_NS = "urn:schemas-microsoft-com:office:office"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

_RASTER_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

# ---------------------------------------------------------------------------
# Symbol / MathType character -> LaTeX mapping
# ---------------------------------------------------------------------------

_UNICODE_TO_LATEX: dict[str, str] = {
    "\u00b1": r"\pm ",
    "\u2213": r"\mp ",
    "\u00d7": r"\times ",
    "\u00f7": r"\div ",
    "\u00b7": r"\cdot ",
    "\u22c5": r"\cdot ",
    "\u2264": r"\le ",
    "\u2265": r"\ge ",
    "\u2260": r"\ne ",
    "\u2248": r"\approx ",
    "\u2261": r"\equiv ",
    "\u221e": r"\infty ",
    "\u2200": r"\forall ",
    "\u2203": r"\exists ",
    "\u2208": r"\in ",
    "\u2209": r"\notin ",
    "\u2282": r"\subset ",
    "\u2286": r"\subseteq ",
    "\u222a": r"\cup ",
    "\u2229": r"\cap ",
    "\u2205": r"\emptyset ",
    "\u21d2": r"\Rightarrow ",
    "\u21d0": r"\Leftarrow ",
    "\u21d4": r"\Leftrightarrow ",
    "\u2192": r"\to ",
    "\u2190": r"\leftarrow ",
    "\u2194": r"\leftrightarrow ",
    "\u221a": r"\sqrt",
    "\u2211": r"\sum ",
    "\u220f": r"\prod ",
    "\u222b": r"\int ",
    "\u2202": r"\partial ",
    "\u2207": r"\nabla ",
    "\u2220": r"\angle ",
    "\u22a5": r"\perp ",
    "\u2225": r"\parallel ",
    "\u25b3": r"\triangle ",
    "\u2234": r"\therefore ",
    "\u2235": r"\because ",
    "\u2212": "-",
    "\u2032": "'",
    "\u2033": "''",
    "\u00b0": r"^{\circ}",
    "\u2026": r"\dots ",
    "\u22ef": r"\cdots ",
    "\u211d": r"\mathbb{R}",
    "\u2115": r"\mathbb{N}",
    "\u2124": r"\mathbb{Z}",
    "\u211a": r"\mathbb{Q}",
    "\u2102": r"\mathbb{C}",
    "\u03b1": r"\alpha ",
    "\u03b2": r"\beta ",
    "\u03b3": r"\gamma ",
    "\u03b4": r"\delta ",
    "\u03b5": r"\varepsilon ",
    "\u03b6": r"\zeta ",
    "\u03b7": r"\eta ",
    "\u03b8": r"\theta ",
    "\u03bb": r"\lambda ",
    "\u03bc": r"\mu ",
    "\u03c0": r"\pi ",
    "\u03c1": r"\rho ",
    "\u03c3": r"\sigma ",
    "\u03c4": r"\tau ",
    "\u03c6": r"\varphi ",
    "\u03c9": r"\omega ",
    "\u0393": r"\Gamma ",
    "\u0394": r"\Delta ",
    "\u0398": r"\Theta ",
    "\u039b": r"\Lambda ",
    "\u03a0": r"\Pi ",
    "\u03a3": r"\Sigma ",
    "\u03a6": r"\Phi ",
    "\u03a9": r"\Omega ",
    # MathType private / Adobe Symbol mapped chars occasionally seen in MTEF
    "\uf0b1": r"\pm ",
    "\uf0b4": r"\times ",
    "\uf0b8": r"\div ",
    "\uf0a3": r"\le ",
    "\uf0b3": r"\ge ",
    "\uf0b9": r"\ne ",
    "\uf0bb": r"\approx ",
    "\uf0ba": r"\equiv ",
    "\uf0a5": r"\infty ",
    "\uf022": r"\forall ",
    "\uf024": r"\exists ",
    "\uf0ce": r"\in ",
    "\uf0cf": r"\notin ",
    "\uf0de": r"\Rightarrow ",
    "\uf0dc": r"\Leftarrow ",
    "\uf0db": r"\Leftrightarrow ",
    "\uf0ae": r"\to ",
    "\uf0d7": r"\cdot ",
    "\uf02d": "-",
    "\uf02b": "+",
    "\uf03d": "=",
    "\uf03c": "<",
    "\uf03e": ">",
    "\uf0b0": r"^{\circ}",
    "\uf061": r"\alpha ",
    "\uf062": r"\beta ",
    "\uf067": r"\gamma ",
    "\uf064": r"\delta ",
    "\uf070": r"\pi ",
    "\uf071": r"\theta ",
    "\uf06c": r"\lambda ",
    "\uf06d": r"\mu ",
    "\uf073": r"\sigma ",
    "\uf077": r"\omega ",
    "\uf044": r"\Delta ",
    "\uf053": r"\Sigma ",
    "\uf057": r"\Omega ",
    # MT Extra / Blackboard bold in MTCode PUA (0xEE00-0xEFFF)
    "\uee00": r"\mathbb{A}",
    "\uee02": r"\mathbb{C}",
    "\uee0d": r"\mathbb{N}",
    "\uee10": r"\mathbb{Q}",
    "\uee11": r"\mathbb{R}",
    "\uee19": r"\mathbb{Z}",
    "\uef01": r"\mathbb{R}",
    "\uef02": r"\mathbb{N}",
    "\uef03": r"\mathbb{Z}",
    "\uef04": r"\mathbb{Q}",
    "\uef05": r"\mathbb{C}",
    "\uf000": "",
    "\u200b": "",
    "\ufeff": "",
}

# Symbol font single-byte codepoints (when MTEF uses typeface=Symbol/MT Symbol)
_SYMBOL_BYTE_TO_LATEX: dict[int, str] = {
    0x22: r"\forall ",
    0x24: r"\exists ",
    0x27: r"\ni ",
    0x2A: r"\ast ",
    0x2B: "+",
    0x2D: "-",
    0x3D: "=",
    0x3C: "<",
    0x3E: ">",
    0x40: r"\cong ",
    0x44: r"\Delta ",
    0x46: r"\Phi ",
    0x47: r"\Gamma ",
    0x4C: r"\Lambda ",
    0x50: r"\Pi ",
    0x51: r"\Theta ",
    0x53: r"\Sigma ",
    0x57: r"\Omega ",
    0x5E: r"\perp ",
    0x61: r"\alpha ",
    0x62: r"\beta ",
    0x64: r"\delta ",
    0x65: r"\varepsilon ",
    0x66: r"\phi ",
    0x67: r"\gamma ",
    0x68: r"\eta ",
    0x6A: r"\varphi ",
    0x6C: r"\lambda ",
    0x6D: r"\mu ",
    0x70: r"\pi ",
    0x71: r"\theta ",
    0x72: r"\rho ",
    0x73: r"\sigma ",
    0x74: r"\tau ",
    0x77: r"\omega ",
    0x7E: r"\sim ",
    0xA2: "'",
    0xA3: r"\le ",
    0xA4: "/",
    0xA5: r"\infty ",
    0xAB: r"\leftrightarrow ",
    0xAC: r"\leftarrow ",
    0xAE: r"\to ",
    0xB0: r"^{\circ}",
    0xB1: r"\pm ",
    0xB2: "''",
    0xB3: r"\ge ",
    0xB4: r"\times ",
    0xB5: r"\propto ",
    0xB6: r"\partial ",
    0xB7: r"\cdot ",
    0xB8: r"\div ",
    0xB9: r"\ne ",
    0xBA: r"\equiv ",
    0xBB: r"\approx ",
    0xBC: r"\dots ",
    0xC5: r"\oplus ",
    0xC6: r"\emptyset ",
    0xC7: r"\cap ",
    0xC8: r"\cup ",
    0xC9: r"\supset ",
    0xCA: r"\supseteq ",
    0xCB: r"\not\subset ",
    0xCC: r"\subset ",
    0xCD: r"\subseteq ",
    0xCE: r"\in ",
    0xCF: r"\notin ",
    0xD0: r"\angle ",
    0xD1: r"\nabla ",
    0xD6: r"\sqrt",
    0xD7: r"\cdot ",
    0xD9: r"\wedge ",
    0xDA: r"\vee ",
    0xDB: r"\Leftrightarrow ",
    0xDC: r"\Leftarrow ",
    0xDE: r"\Rightarrow ",
    0xE5: r"\sum ",
    0xF2: r"\int ",
}


def _map_math_char(ch: str) -> str:
    if not ch:
        return ""
    if ch in _UNICODE_TO_LATEX:
        return _UNICODE_TO_LATEX[ch]
    code = ord(ch)
    if code < 0x20 or (0xE000 <= code <= 0xF8FF):
        return ""
    return ch


def _clean_latex(expr: str) -> str:
    s = re.sub(r"[ \t]+", " ", (expr or "")).strip()
    # Tighten space before punctuation / closing braces
    s = re.sub(r"\s+([,.;:)\]\}])", r"\1", s)
    s = re.sub(r"([(\[\{])\s+", r"\1", s)
    return s


# ---------------------------------------------------------------------------
# 1. Pure-Python OLE2 Compound File Binary reader + MathType MTEF v5 -> LaTeX
# ---------------------------------------------------------------------------


def _read_ole2_stream(data: bytes, target_name: str = "Equation Native") -> bytes | None:
    """Extract a named stream from an OLE2 Compound File Binary blob."""
    if len(data) < 512 or data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return None
    try:
        sec_shift = struct.unpack_from("<H", data, 30)[0]
        mini_shift = struct.unpack_from("<H", data, 32)[0]
        if sec_shift < 7 or sec_shift > 16 or mini_shift < 4 or mini_shift > sec_shift:
            return None
        sec_size = 1 << sec_shift
        mini_size = 1 << mini_shift
        first_dir_sec = struct.unpack_from("<I", data, 48)[0]
        mini_cutoff = struct.unpack_from("<I", data, 56)[0]
        first_minifat_sec = struct.unpack_from("<I", data, 60)[0]
        first_difat_sec = struct.unpack_from("<I", data, 68)[0]

        fat_secs = [s for s in struct.unpack_from("<109I", data, 76) if s < 0xFFFFFFFC]
        # Follow extended DIFAT sectors if present
        difat_cur = first_difat_sec
        seen_difat: set[int] = set()
        while difat_cur < 0xFFFFFFFC and difat_cur not in seen_difat and len(seen_difat) < 32:
            seen_difat.add(difat_cur)
            off = (difat_cur + 1) * sec_size
            if off + sec_size > len(data):
                break
            entries = struct.unpack_from(f"<{sec_size // 4}I", data, off)
            fat_secs.extend(s for s in entries[:-1] if s < 0xFFFFFFFC)
            difat_cur = entries[-1]

        fat: list[int] = []
        for s in fat_secs:
            off = (s + 1) * sec_size
            if off + sec_size <= len(data):
                fat.extend(struct.unpack_from(f"<{sec_size // 4}I", data, off))

        def read_chain(start: int, max_secs: int = 2048) -> bytes:
            out = bytearray()
            cur = start
            seen: set[int] = set()
            while cur < 0xFFFFFFFC and cur not in seen and len(seen) < max_secs:
                seen.add(cur)
                off = (cur + 1) * sec_size
                if off + sec_size > len(data):
                    out.extend(data[off:])
                    break
                out.extend(data[off : off + sec_size])
                cur = fat[cur] if cur < len(fat) else 0xFFFFFFFE
            return bytes(out)

        dir_bytes = read_chain(first_dir_sec)
        root_start: int | None = None
        root_size = 0
        target_entry: tuple[int, int] | None = None
        for i in range(0, len(dir_bytes), 128):
            entry = dir_bytes[i : i + 128]
            if len(entry) < 128:
                break
            nlen = struct.unpack_from("<H", entry, 64)[0]
            if nlen < 2 or nlen > 64:
                continue
            name = entry[: nlen - 2].decode("utf-16-le", errors="ignore")
            etype = entry[66]
            s_sec = struct.unpack_from("<I", entry, 116)[0]
            s_size = struct.unpack_from("<I", entry, 120)[0]
            if etype == 5:
                root_start, root_size = s_sec, s_size
            elif name == target_name:
                target_entry = (s_sec, s_size)
        if target_entry is None:
            return None
        s_sec, s_size = target_entry
        if s_size == 0 or s_size > 2_000_000:
            return None
        if s_size >= mini_cutoff:
            return read_chain(s_sec)[:s_size]
        if root_start is None:
            return None
        mini_stream = read_chain(root_start)[:root_size]
        minifat_bytes = read_chain(first_minifat_sec)
        minifat = struct.unpack_from(f"<{len(minifat_bytes) // 4}I", minifat_bytes, 0)
        out = bytearray()
        cur = s_sec
        seen_m: set[int] = set()
        while cur < 0xFFFFFFFC and cur not in seen_m and len(seen_m) < 4096:
            seen_m.add(cur)
            off = cur * mini_size
            out.extend(mini_stream[off : off + mini_size])
            cur = minifat[cur] if cur < len(minifat) else 0xFFFFFFFE
        return bytes(out[:s_size])
    except Exception:
        return None


# MTEF v5 record type IDs (Design Science MTEF 5 spec)
_REC_END = 0
_REC_LINE = 1
_REC_CHAR = 2
_REC_TMPL = 3
_REC_PILE = 4
_REC_MATRIX = 5
_REC_EMBELL = 6
_REC_RULER = 7
_REC_FONT_STYLE_DEF = 8
_REC_SIZE = 9
_REC_FULL = 10
_REC_SUB = 11
_REC_SUB2 = 12
_REC_SYM = 13
_REC_SUBSYM = 14
_REC_COLOR = 15
_REC_COLOR_DEF = 16
_REC_FONT_DEF = 17
_REC_EQN_PREFS = 18
_REC_ENCODING_DEF = 19
_REC_FUTURE = 100

# Option bit flags
_OPT_NUDGE = 0x08
_OPT_CHAR_EMBELL = 0x01
_OPT_CHAR_FUNC_START = 0x02
_OPT_CHAR_ENC_CHAR_8 = 0x04
_OPT_CHAR_ENC_CHAR_16 = 0x10
_OPT_CHAR_ENC_NO_MTCODE = 0x20
_OPT_LINE_NULL = 0x01
_OPT_LINE_LSPACE = 0x04
_OPT_LP_RULER = 0x02
_OPT_COLOR_CMYK = 0x01
_OPT_COLOR_SPOT = 0x02
_OPT_COLOR_NAME = 0x04


class _Mtef5Parser:
    """Bounded, resilient MathType MTEF v5 binary stream -> LaTeX converter."""

    def __init__(self, buf: bytes) -> None:
        self.buf = buf
        self.pos = 0
        self.n = len(buf)
        self.fonts: dict[int, str] = {}
        self.depth = 0

    def _u8(self) -> int:
        if self.pos >= self.n:
            raise EOFError
        val = self.buf[self.pos]
        self.pos += 1
        return val

    def _u16(self) -> int:
        if self.pos + 2 > self.n:
            raise EOFError
        val = struct.unpack_from("<H", self.buf, self.pos)[0]
        self.pos += 2
        return val

    def _s16(self) -> int:
        if self.pos + 2 > self.n:
            raise EOFError
        val = struct.unpack_from("<h", self.buf, self.pos)[0]
        self.pos += 2
        return val

    def _cstr(self) -> str:
        start = self.pos
        while self.pos < self.n and self.buf[self.pos] != 0:
            self.pos += 1
        raw = self.buf[start : self.pos]
        if self.pos < self.n:
            self.pos += 1
        return raw.decode("latin1", errors="ignore")

    def _skip_nudge(self) -> None:
        dx = self._u8()
        dy = self._u8()
        if dx == 128 and dy == 128:
            self._s16()
            self._s16()

    def _signed_int(self) -> int:
        b = self._u8()
        if b == 255:
            return self._s16()
        return b - 128

    def _unsigned_int(self) -> int:
        b = self._u8()
        if b == 255:
            return self._u16()
        return b

    def _skip_dim_array(self) -> None:
        count = self._u8()
        # Each dimension is stored as nibbles terminated by 0x0F (2 nibbles/byte)
        for _ in range(count):
            while self.pos < self.n:
                byte = self._u8()
                hi = (byte >> 4) & 0x0F
                lo = byte & 0x0F
                if hi == 0x0F or lo == 0x0F:
                    break

    def _skip_ruler(self) -> None:
        n_stops = self._u8()
        for _ in range(n_stops):
            self._u8()  # type
            self._u16()  # offset

    def _skip_embell_list(self) -> list[int]:
        embells: list[int] = []
        while self.pos < self.n:
            tag = self._u8()
            if tag == _REC_END:
                break
            rec_type = tag & 0x7F
            if rec_type == _REC_EMBELL:
                opts = self._u8()
                if opts & _OPT_NUDGE:
                    self._skip_nudge()
                embells.append(self._u8())
            else:
                break
        return embells

    def _apply_embells(self, base: str, embells: list[int]) -> str:
        res = base
        for e in embells:
            if e == 2:  # emb1DOT
                res = rf"\dot{{{res}}}"
            elif e == 3:  # emb2DOT
                res = rf"\ddot{{{res}}}"
            elif e == 5:  # emb1PRIME
                res = f"{res}'"
            elif e == 6:  # emb2PRIME
                res = f"{res}''"
            elif e == 8:  # embTILDE
                res = rf"\tilde{{{res}}}"
            elif e == 9:  # embHAT
                res = rf"\hat{{{res}}}"
            elif e == 11:  # embRARROW / vector
                res = rf"\vec{{{res}}}"
            elif e == 17:  # embOBAR
                res = rf"\overline{{{res}}}"
            elif e == 18:  # embUBAR
                res = rf"\underline{{{res}}}"
        return res

    def _read_char(self, opts: int) -> str:
        if opts & _OPT_NUDGE:
            self._skip_nudge()
        typeface = self._signed_int()
        mtcode: int | None = None
        if not (opts & _OPT_CHAR_ENC_NO_MTCODE):
            mtcode = self._u16()
        font_pos_8: int | None = None
        if opts & _OPT_CHAR_ENC_CHAR_8:
            font_pos_8 = self._u8()
        if opts & _OPT_CHAR_ENC_CHAR_16:
            _ = self._u16()
        embells: list[int] = []
        if opts & _OPT_CHAR_EMBELL:
            embells = self._skip_embell_list()

        ch = ""
        font_name = self.fonts.get(typeface, "").lower()
        if mtcode is not None and mtcode != 0:
            ch = _map_math_char(chr(mtcode))
        if not ch and font_pos_8 is not None:
            if "symbol" in font_name or typeface == 6:
                ch = _SYMBOL_BYTE_TO_LATEX.get(font_pos_8, "")
            elif 0x20 <= font_pos_8 <= 0x7E:
                ch = chr(font_pos_8)
        if ch and embells:
            ch = self._apply_embells(ch, embells)
        return ch

    def _read_template(self, opts: int) -> str:
        if opts & _OPT_NUDGE:
            self._skip_nudge()
        selector = self._u8()
        variation = self._u8()
        if variation & 0x80:
            variation = (variation & 0x7F) | (self._u8() << 8)
        _tmpl_opts = self._u8()

        # Read sub-objects until END
        slots = self._read_object_list()
        # Filter helper slots carefully by template selector (MTEF 5 selectors)
        # 0: angle, 1: paren, 2: brace, 3: brack, 4: bar, 5: dbar, 6: floor, 7: ceil, 8/9: l/r brace-brack
        if selector == 0:  # tmANGLE
            inner = slots[0] if slots else ""
            return rf"\langle {inner} \rangle"
        if selector == 1:  # tmPAREN
            inner = slots[0] if slots else ""
            return f"({inner})"
        if selector == 2:  # tmBRACE
            inner = slots[0] if slots else ""
            left_only = (variation & 0x01) and not (variation & 0x02)
            right_only = (variation & 0x02) and not (variation & 0x01)
            if left_only:
                return rf"\left\{{{inner}\right."
            if right_only:
                return rf"\left.{inner}\right\}}"
            return rf"\{{{inner}\}}"
        if selector == 3:  # tmBRACK
            inner = slots[0] if slots else ""
            return f"[{inner}]"
        if selector == 4:  # tmBAR (abs)
            inner = slots[0] if slots else ""
            return f"|{inner}|"
        if selector == 5:  # tmDBAR (norm)
            inner = slots[0] if slots else ""
            return rf"\|{inner}\|"
        if selector == 6:  # tmFLOOR
            inner = slots[0] if slots else ""
            return rf"\lfloor {inner} \rfloor"
        if selector == 7:  # tmCEILING
            inner = slots[0] if slots else ""
            return rf"\lceil {inner} \rceil"
        if selector == 10:  # tmROOT (0=radicand, 1=index)
            rad = slots[0] if len(slots) > 0 else ""
            idx = slots[1].strip() if len(slots) > 1 else ""
            if idx:
                return rf"\sqrt[{idx}]{{{rad}}}"
            return rf"\sqrt{{{rad}}}"
        if selector == 11:  # tmFRACT (0=num, 1=den)
            num = slots[0] if len(slots) > 0 else ""
            den = slots[1] if len(slots) > 1 else ""
            return rf"\frac{{{num}}}{{{den}}}"
        if selector == 12:  # tmUBAR
            return rf"\underline{{{slots[0]}}}" if slots else ""
        if selector == 13:  # tmOBAR
            return rf"\overline{{{slots[0]}}}" if slots else ""
        if selector == 14:  # tmARROW
            top = slots[0] if len(slots) > 0 else ""
            bot = slots[1] if len(slots) > 1 else ""
            if top:
                return rf"\xrightarrow{{{top}}}"
            return rf"\xrightarrow[{bot}]{{}}" if bot else r"\to "
        if selector in (15, 16, 17, 18, 19, 20):  # tmINTEG, tmSUM, tmPROD, tmCOPROD, tmUNION, tmINTER
            op_map = {15: r"\int", 16: r"\sum", 17: r"\prod", 18: r"\coprod", 19: r"\bigcup", 20: r"\bigcap"}
            op = op_map[selector]
            body = slots[0] if len(slots) > 0 else ""
            lower = slots[1].strip() if len(slots) > 1 else ""
            upper = slots[2].strip() if len(slots) > 2 else ""
            part = op
            if lower:
                part += f"_{{{lower}}}"
            if upper:
                part += f"^{{{upper}}}"
            return f"{part} {body}".strip()
        if selector == 27:  # tmSUB (slot 0=sub)
            sub = slots[0].strip() if slots else ""
            return f"_{{{sub}}}" if sub else ""
        if selector == 28:  # tmSUP (slot 0=null sub, slot 1=sup in MTEF v5)
            sup = (slots[1].strip() if len(slots) > 1 and slots[1].strip() else (slots[0].strip() if slots else ""))
            return f"^{{{sup}}}" if sup else ""
        if selector == 29:  # tmSUBSUP (slot 0=sub, slot 1=sup)
            sub = slots[0].strip() if len(slots) > 0 else ""
            sup = slots[1].strip() if len(slots) > 1 else ""
            out = ""
            if sub:
                out += f"_{{{sub}}}"
            if sup:
                out += f"^{{{sup}}}"
            return out
        if selector == 32:  # tmLIM
            body = slots[0] if len(slots) > 0 else r"\lim"
            sub = slots[1].strip() if len(slots) > 1 else ""
            return f"{body}_{{{sub}}}" if sub else body
        if selector in (33, 34):  # tmHBRACE / tmHBRACK
            body = slots[0] if len(slots) > 0 else ""
            label = slots[1] if len(slots) > 1 else ""
            return rf"\underbrace{{{body}}}_{{{label}}}" if label else body
        if selector == 39:  # tmVEC
            return rf"\vec{{{slots[0]}}}" if slots else ""
        if selector == 40:  # tmHAT
            return rf"\hat{{{slots[0]}}}" if slots else ""
        if selector == 41:  # tmARC
            return rf"\widehat{{{slots[0]}}}" if slots else ""
        # Generic fallback: concatenate meaningful non-empty slots
        non_empty = [s for s in slots if s.strip()]
        return " ".join(non_empty)

    def _read_pile(self, opts: int) -> str:
        if opts & _OPT_NUDGE:
            self._skip_nudge()
        _halign = self._u8()
        _valign = self._u8()
        if opts & _OPT_LP_RULER:
            # Ruler record precedes lines
            tag = self._u8()
            if (tag & 0x7F) == _REC_RULER:
                self._skip_ruler()
        lines = [ln.strip() for ln in self._read_object_list() if ln.strip()]
        if not lines:
            return ""
        if len(lines) == 1:
            return lines[0]
        return r"\begin{aligned}" + r" \\ ".join(lines) + r"\end{aligned}"

    def _read_matrix(self, opts: int) -> str:
        if opts & _OPT_NUDGE:
            self._skip_nudge()
        _valign = self._u8()
        _h_just = self._u8()
        _v_just = self._u8()
        rows = self._u8()
        cols = self._u8()
        # Partition line arrays: (rows+1) and (cols+1) values, 2 bits per value -> ceil(n/4) bytes
        row_part_bytes = ((rows + 1) + 3) // 4
        col_part_bytes = ((cols + 1) + 3) // 4
        self.pos += row_part_bytes + col_part_bytes
        cells = self._read_object_list()
        if not cells or cols <= 0:
            return " ".join(c for c in cells if c.strip())
        grid_rows: list[str] = []
        for r in range(rows):
            row_slice = cells[r * cols : (r + 1) * cols]
            grid_rows.append(" & ".join(c.strip() for c in row_slice))
        return r"\begin{matrix}" + r" \\ ".join(grid_rows) + r"\end{matrix}"

    def _read_line(self, opts: int) -> str:
        if opts & _OPT_NUDGE:
            self._skip_nudge()
        if opts & _OPT_LINE_LSPACE:
            self._u16()
        if opts & _OPT_LP_RULER:
            tag = self._u8()
            if (tag & 0x7F) == _REC_RULER:
                self._skip_ruler()
        if opts & _OPT_LINE_NULL:
            return ""
        return "".join(self._read_object_list())

    def _read_object_list(self) -> list[str]:
        if self.depth > 40:
            return []
        self.depth += 1
        items: list[str] = []
        try:
            while self.pos < self.n:
                tag = self._u8()
                if tag == _REC_END:
                    break
                rec_type = tag & 0x7F
                if rec_type == _REC_LINE:
                    opts = self._u8()
                    items.append(self._read_line(opts))
                elif rec_type == _REC_CHAR:
                    opts = self._u8()
                    items.append(self._read_char(opts))
                elif rec_type == _REC_TMPL:
                    opts = self._u8()
                    items.append(self._read_template(opts))
                elif rec_type == _REC_PILE:
                    opts = self._u8()
                    items.append(self._read_pile(opts))
                elif rec_type == _REC_MATRIX:
                    opts = self._u8()
                    items.append(self._read_matrix(opts))
                elif rec_type == _REC_RULER:
                    self._skip_ruler()
                elif rec_type == _REC_FONT_STYLE_DEF:
                    self._u8()  # font_def_index
                    self._u8()  # char_style
                elif rec_type == _REC_SIZE:
                    lsize = self._u8()
                    if lsize == 100:
                        self._u8()
                        self._s16()
                    elif lsize == 101:
                        self._s16()
                    else:
                        self._u8()
                elif rec_type in (_REC_FULL, _REC_SUB, _REC_SUB2, _REC_SYM, _REC_SUBSYM):
                    pass  # 0-byte records
                elif rec_type == _REC_COLOR:
                    self._unsigned_int()
                elif rec_type == _REC_COLOR_DEF:
                    copts = self._u8()
                    n_vals = 4 if (copts & _OPT_COLOR_CMYK) else 3
                    self.pos += 2 * n_vals
                    if copts & _OPT_COLOR_NAME:
                        self._cstr()
                elif rec_type == _REC_FONT_DEF:
                    _enc_idx = self._unsigned_int()
                    fname = self._cstr()
                    next_id = len(self.fonts) + 1
                    self.fonts[next_id] = fname
                elif rec_type == _REC_EQN_PREFS:
                    _ep_opts = self._u8()
                    self._skip_dim_array()  # sizes
                    self._skip_dim_array()  # spaces
                    n_styles = self._u8()
                    for _ in range(n_styles):
                        c = self._u8()
                        if c != 0:
                            self._u8()
                elif rec_type == _REC_ENCODING_DEF:
                    self._cstr()
                elif rec_type >= _REC_FUTURE:
                    # MTEF v5 future/extension record: unsigned_int byte length followed by payload
                    skip_len = self._unsigned_int()
                    self.pos = min(self.n, self.pos + skip_len)
                else:
                    break
        except EOFError:
            pass
        finally:
            self.depth -= 1
        return items

    def parse(self) -> str:
        if self.n < 6:
            return ""
        mtef_ver = self._u8()
        if mtef_ver != 5:
            return ""
        _platform = self._u8()
        _product = self._u8()
        _prod_ver = self._u8()
        _prod_subver = self._u8()
        _app_key = self._cstr()
        _eqn_opts = self._u8()
        parts = self._read_object_list()
        return _clean_latex("".join(parts))


def decode_mathtype_ole_to_latex(ole_bytes: bytes) -> str | None:
    """Decode a MathType OLE2 binary (``oleObject*.bin``) into clean LaTeX."""
    eq_native = _read_ole2_stream(ole_bytes, "Equation Native")
    if not eq_native or len(eq_native) < 34:
        return None
    hdr_len = struct.unpack_from("<H", eq_native, 0)[0]
    if hdr_len < 28 or hdr_len >= len(eq_native):
        return None
    mtef = eq_native[hdr_len:]
    if not mtef or mtef[0] != 5:
        return None
    latex = _Mtef5Parser(mtef).parse()
    return latex or None


# ---------------------------------------------------------------------------
# 2. Pure-Python OMML (<m:oMath> / <m:oMathPara>) -> LaTeX converter
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def omml_to_latex(elem: ET.Element) -> str:
    """Recursively convert an Office MathML element into LaTeX."""
    tag = _local(elem.tag)
    if tag in ("oMath", "oMathPara", "e", "num", "den", "sub", "sup", "deg", "lim", "fName", "mr"):
        if tag == "mr":
            cells = [omml_to_latex(c) for c in elem if _local(c.tag) == "e"]
            return " & ".join(c.strip() for c in cells)
        return "".join(omml_to_latex(c) for c in elem)
    if tag == "r":
        pieces: list[str] = []
        for child in elem:
            if _local(child.tag) == "t" and child.text:
                pieces.append("".join(_map_math_char(ch) for ch in child.text))
        return "".join(pieces)
    if tag == "f":
        num = ""
        den = ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "num":
                num = omml_to_latex(child).strip()
            elif lt == "den":
                den = omml_to_latex(child).strip()
        return rf"\frac{{{num}}}{{{den}}}"
    if tag == "sSup":
        base, sup = "", ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "e":
                base = omml_to_latex(child).strip()
            elif lt == "sup":
                sup = omml_to_latex(child).strip()
        return f"{base}^{{{sup}}}" if sup else base
    if tag == "sSub":
        base, sub = "", ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "e":
                base = omml_to_latex(child).strip()
            elif lt == "sub":
                sub = omml_to_latex(child).strip()
        return f"{base}_{{{sub}}}" if sub else base
    if tag == "sSubSup":
        base, sub, sup = "", "", ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "e":
                base = omml_to_latex(child).strip()
            elif lt == "sub":
                sub = omml_to_latex(child).strip()
            elif lt == "sup":
                sup = omml_to_latex(child).strip()
        out = base
        if sub:
            out += f"_{{{sub}}}"
        if sup:
            out += f"^{{{sup}}}"
        return out
    if tag == "rad":
        deg, base = "", ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "deg":
                deg = omml_to_latex(child).strip()
            elif lt == "e":
                base = omml_to_latex(child).strip()
        return rf"\sqrt[{deg}]{{{base}}}" if deg else rf"\sqrt{{{base}}}"
    if tag == "d":
        beg, end, sep = "(", ")", ","
        d_pr = elem.find(f"{{{_M_NS}}}dPr")
        if d_pr is not None:
            bc = d_pr.find(f"{{{_M_NS}}}begChr")
            ec = d_pr.find(f"{{{_M_NS}}}endChr")
            sc = d_pr.find(f"{{{_M_NS}}}sepChr")
            if bc is not None:
                beg = bc.attrib.get(f"{{{_M_NS}}}val", "(")
            if ec is not None:
                end = ec.attrib.get(f"{{{_M_NS}}}val", ")")
            if sc is not None:
                sep = sc.attrib.get(f"{{{_M_NS}}}val", ",")
        parts = [omml_to_latex(c).strip() for c in elem if _local(c.tag) == "e"]
        beg_tex = r"\{" if beg == "{" else beg
        end_tex = r"\}" if end == "}" else end
        return f"{beg_tex}{sep.join(parts)}{end_tex}"
    if tag == "nary":
        op = r"\int"
        n_pr = elem.find(f"{{{_M_NS}}}naryPr")
        if n_pr is not None:
            ch = n_pr.find(f"{{{_M_NS}}}chr")
            if ch is not None:
                raw_op = ch.attrib.get(f"{{{_M_NS}}}val", "")
                op = _map_math_char(raw_op).strip() or op
        sub, sup, body = "", "", ""
        for child in elem:
            lt = _local(child.tag)
            if lt == "sub":
                sub = omml_to_latex(child).strip()
            elif lt == "sup":
                sup = omml_to_latex(child).strip()
            elif lt == "e":
                body = omml_to_latex(child).strip()
        out = op
        if sub:
            out += f"_{{{sub}}}"
        if sup:
            out += f"^{{{sup}}}"
        return f"{out} {body}".strip()
    if tag in ("m", "eqArr"):
        rows = [omml_to_latex(c).strip() for c in elem if _local(c.tag) in ("mr", "e")]
        if not rows:
            return ""
        env = "matrix" if tag == "m" else "aligned"
        return rf"\begin{{{env}}}" + r" \\ ".join(rows) + rf"\end{{{env}}}"
    if tag == "bar":
        base = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "e").strip()
        return rf"\overline{{{base}}}"
    if tag == "acc":
        base = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "e").strip()
        return rf"\hat{{{base}}}"
    if tag == "func":
        fname = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "fName").strip()
        arg = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "e").strip()
        return f"{fname} {arg}".strip()
    if tag in ("limLow", "limUpp"):
        base = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "e").strip()
        lim = "".join(omml_to_latex(c) for c in elem if _local(c.tag) == "lim").strip()
        return f"{base}_{{{lim}}}" if tag == "limLow" else f"{base}^{{{lim}}}"
    if tag.endswith("Pr"):
        return ""
    return "".join(omml_to_latex(c) for c in elem)


# ---------------------------------------------------------------------------
# 3. Rich .docx Markdown + Inline Formula + Embedded Image Extractor
# ---------------------------------------------------------------------------


def _normalize_zip_target(target: str) -> str:
    clean = (target or "").replace("\\", "/").lstrip("/")
    if not clean.startswith("word/"):
        clean = "word/" + clean
    return clean


def _save_docx_raster_image(
    raw_bytes: bytes,
    orig_name: str,
    assets_dir: Path,
    seen_hashes: dict[str, str],
    counter: list[int],
    *,
    max_images: int = 60,
    min_dim: int = 36,
) -> str | None:
    """Validate and persist a raster drawing from word/media/ into assets_dir/docx_images/."""
    ext = Path(orig_name).suffix.lower()
    if ext not in _RASTER_EXTS:
        return None
    digest = hashlib.sha256(raw_bytes).hexdigest()
    if digest in seen_hashes:
        return seen_hashes[digest]
    if counter[0] >= max_images:
        return None
    directory = assets_dir / "docx_images"
    if assets_dir.is_symlink() or assets_dir.parent.is_symlink() or directory.is_symlink():
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw_bytes)) as img:
                w, h = img.size
                if w < min_dim or h < min_dim:
                    return None
                if w * h > 36_000_000:
                    return None
                img.load()
                out_ext = "jpg" if img.format == "JPEG" and img.mode in ("RGB", "L") else "png"
                counter[0] += 1
                rel_path = f"docx_images/img_{counter[0]:03d}.{out_ext}"
                directory.mkdir(parents=True, exist_ok=True)
                target = assets_dir / rel_path
                if target.is_symlink():
                    return None
                if out_ext == "png" and img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    img = img.convert("RGB")
                img.save(target, format="JPEG" if out_ext == "jpg" else "PNG")
                seen_hashes[digest] = rel_path
                return rel_path
    except Exception:
        return None


def extract_docx_rich(
    file_path: Path,
    *,
    max_chars: int = 500_000,
    assets_dir: Path | None = None,
    material_id: int | None = None,
) -> tuple[str | None, list[dict[str, Any]]]:
    """Extract Markdown with inline OMML/MathType LaTeX formulas & embedded images from a .docx."""
    extracted_images: list[dict[str, Any]] = []
    seen_img_hashes: dict[str, str] = {}
    img_counter = [0]

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return None, []

            # Build relationship map (rId -> target path inside zip)
            rels: dict[str, str] = {}
            if "word/_rels/document.xml.rels" in zf.namelist():
                rels_root = ET.fromstring(zf.read("word/_rels/document.xml.rels"))
                for rel in rels_root:
                    rid = rel.attrib.get("Id")
                    target = rel.attrib.get("Target")
                    if rid and target and rel.attrib.get("TargetMode") != "External":
                        rels[rid] = _normalize_zip_target(target)

            # Build style map for headings (styleId -> heading level)
            heading_styles: dict[str, int] = {}
            if "word/styles.xml" in zf.namelist():
                try:
                    styles_root = ET.fromstring(zf.read("word/styles.xml"))
                    for st in styles_root.findall(f"{{{_W_NS}}}style"):
                        sid = st.attrib.get(f"{{{_W_NS}}}styleId", "")
                        name_el = st.find(f"{{{_W_NS}}}name")
                        sname = (name_el.attrib.get(f"{{{_W_NS}}}val", "") if name_el is not None else sid).strip().lower()
                        m = re.match(r"^(?:heading|标题)\s*([1-4])$", sname)
                        if m and sid:
                            heading_styles[sid] = int(m.group(1))
                except Exception:
                    pass

            zip_names = set(zf.namelist())
            ole_cache: dict[str, str | None] = {}

            def format_img_ref(rel_path: str, alt: str = "文档配图") -> str:
                if material_id is not None:
                    return f"![{alt}](/api/materials/{int(material_id)}/assets/{rel_path})"
                return f"![{alt}]({rel_path})"

            def extract_inline_nodes(container: ET.Element, *, in_table: bool = False) -> str:
                parts: list[str] = []
                for child in container:
                    lt = _local(child.tag)
                    if lt == "r":
                        parts.append(extract_inline_nodes(child, in_table=in_table))
                    elif lt == "t":
                        if child.text:
                            parts.append(child.text)
                    elif lt == "tab":
                        parts.append(" ")
                    elif lt == "br":
                        parts.append(" " if in_table else "\n")
                    elif lt in ("oMath", "oMathPara"):
                        latex = _clean_latex(omml_to_latex(child))
                        if latex:
                            if lt == "oMathPara" and not in_table:
                                parts.append(f"\n\n$$\n{latex}\n$$\n\n")
                            else:
                                parts.append(f"${latex}$")
                    elif lt == "object":
                        ole_el = child.find(f".//{{{_O_NS}}}OLEObject")
                        rid = ole_el.attrib.get(f"{{{_R_NS}}}id") if ole_el is not None else None
                        target = rels.get(rid or "")
                        if target and target in zip_names:
                            if target not in ole_cache:
                                ole_cache[target] = decode_mathtype_ole_to_latex(zf.read(target))
                            latex = ole_cache[target]
                            if latex:
                                parts.append(f"${latex}$")
                    elif lt == "drawing":
                        if assets_dir is not None:
                            for blip in child.findall(f".//{{{_A_NS}}}blip"):
                                rid = blip.attrib.get(f"{{{_R_NS}}}embed")
                                target = rels.get(rid or "")
                                if not target or target not in zip_names:
                                    continue
                                rel_path = _save_docx_raster_image(
                                    zf.read(target), target, assets_dir, seen_img_hashes, img_counter,
                                )
                                if rel_path:
                                    extracted_images.append({"rel_path": rel_path, "alt": "文档配图"})
                                    ref = format_img_ref(rel_path)
                                    parts.append(f" {ref} " if in_table else f"\n\n{ref}\n\n")
                    elif lt in ("hyperlink", "ins", "smartTag", "sdt", "sdtContent"):
                        parts.append(extract_inline_nodes(child, in_table=in_table))
                return "".join(parts)

            def extract_paragraph(p_el: ET.Element, *, in_table: bool = False) -> str:
                raw = extract_inline_nodes(p_el, in_table=in_table)
                text = raw.strip()
                if not text:
                    return ""
                if in_table:
                    return re.sub(r"\s+", " ", text).replace("|", r"\|")
                p_pr = p_el.find(f"{{{_W_NS}}}pPr")
                heading_level = 0
                if p_pr is not None:
                    ps = p_pr.find(f"{{{_W_NS}}}pStyle")
                    if ps is not None:
                        sid = ps.attrib.get(f"{{{_W_NS}}}val", "")
                        heading_level = heading_styles.get(sid, 0)
                        if not heading_level:
                            m = re.match(r"^(?:heading|标题)\s*([1-4])$", sid.lower())
                            if m:
                                heading_level = int(m.group(1))
                if heading_level and not text.startswith("![") and "\n" not in text:
                    return f"{'#' * heading_level} {text}"
                return text

            def extract_table(tbl_el: ET.Element) -> str:
                rows: list[list[str]] = []
                for tr in tbl_el.findall(f"{{{_W_NS}}}tr"):
                    cells: list[str] = []
                    for tc in tr.findall(f"{{{_W_NS}}}tc"):
                        cell_parts = [
                            extract_paragraph(p, in_table=True)
                            for p in tc.findall(f"{{{_W_NS}}}p")
                        ]
                        cell_text = " ".join(part for part in cell_parts if part).strip()
                        cells.append(cell_text)
                    if any(cells):
                        rows.append(cells)
                if not rows:
                    return ""
                col_count = max(len(r) for r in rows)
                norm = [r + [""] * (col_count - len(r)) for r in rows]
                md_lines = [
                    "| " + " | ".join(norm[0]) + " |",
                    "| " + " | ".join(["---"] * col_count) + " |",
                    *("| " + " | ".join(r) + " |" for r in norm[1:]),
                ]
                return "\n".join(md_lines)

            doc_root = ET.fromstring(zf.read("word/document.xml"))
            body = doc_root.find(f"{{{_W_NS}}}body")
            if body is None:
                return None, []

            blocks: list[str] = []
            total = 0

            def walk_body(container: ET.Element) -> None:
                nonlocal total
                for child in container:
                    if total >= max_chars:
                        return
                    lt = _local(child.tag)
                    piece = ""
                    if lt == "p":
                        piece = extract_paragraph(child, in_table=False)
                    elif lt == "tbl":
                        piece = extract_table(child)
                    elif lt in ("sdt", "sdtContent"):
                        walk_body(child)
                        continue
                    if piece:
                        blocks.append(piece)
                        total += len(piece) + 2

            walk_body(body)
            text = "\n\n".join(blocks).strip()
            text = re.sub(r"\n{3,}", "\n\n", text)
            if len(text) > max_chars:
                text = text[:max_chars] + "\n\n[...内容已截断]"
            return (text or None), extracted_images
    except Exception as exc:
        logger.warning("Rich docx extraction failed for %s: %s", file_path.name, exc)
        return None, extracted_images


# ---------------------------------------------------------------------------
# 4. LibreOffice Headless -> Original-Fidelity Preview PDF Cache
# ---------------------------------------------------------------------------


def find_libreoffice_binary() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def ensure_office_preview_pdf(
    file_path: Path,
    assets_dir: Path,
    *,
    timeout_seconds: float = 90.0,
) -> Path | None:
    """Convert .docx/.pptx to a cached original-layout ``preview.pdf`` via LibreOffice headless."""
    if not file_path.is_file():
        return None
    if assets_dir.is_symlink() or assets_dir.parent.is_symlink():
        return None
    preview_pdf = assets_dir / "preview.pdf"
    stamp_file = assets_dir / ".preview.stamp"
    stat = file_path.stat()
    expected_stamp = f"{stat.st_size}:{int(stat.st_mtime_ns)}"
    try:
        if (
            preview_pdf.is_file()
            and not preview_pdf.is_symlink()
            and stamp_file.is_file()
            and stamp_file.read_text(encoding="utf-8").strip() == expected_stamp
            and preview_pdf.stat().st_size > 200
        ):
            return preview_pdf
    except OSError:
        pass

    soffice = find_libreoffice_binary()
    if not soffice:
        return None

    assets_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mnemox_lo_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        profile_dir = tmp_path / "profile"
        out_dir = tmp_path / "out"
        profile_dir.mkdir()
        out_dir.mkdir()
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--nolockcheck",
            f"-env:UserInstallation=file://{profile_dir.as_posix()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(file_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
                env={**os.environ, "HOME": str(tmp_path)},
            )
            if proc.returncode != 0:
                logger.warning(
                    "LibreOffice preview conversion exited %s for %s: %s",
                    proc.returncode,
                    file_path.name,
                    (proc.stderr or proc.stdout or b"")[:300],
                )
                return None
            produced = out_dir / f"{file_path.stem}.pdf"
            if not produced.is_file() or produced.stat().st_size < 200:
                pdfs = list(out_dir.glob("*.pdf"))
                produced = pdfs[0] if pdfs else produced
            if not produced.is_file() or produced.stat().st_size < 200:
                return None
            tmp_target = assets_dir / f".preview.{os.getpid()}.tmp.pdf"
            shutil.copy2(produced, tmp_target)
            os.replace(tmp_target, preview_pdf)
            stamp_file.write_text(expected_stamp, encoding="utf-8")
            return preview_pdf
        except subprocess.TimeoutExpired:
            logger.warning("LibreOffice preview conversion timed out for %s", file_path.name)
            return None
        except Exception as exc:
            logger.warning("LibreOffice preview conversion error for %s: %s", file_path.name, exc)
            return None
