"""
PDF generation service for PlayOrderBot.
Generates 100% compliant, standard PDF 1.4 documents with zero third-party dependencies.
Supports:
- Multi-page tables with headers, alternating row shading, and cell borders
- Document headers, metadata blocks, and page numbering (Page X of Y)
- Accurate Bangladesh Timezone (BST, UTC+6) formatting
- Safe text encoding for standard Type 1 fonts (Helvetica, Helvetica-Bold)
"""

from datetime import datetime, timezone, timedelta
from decimal import Decimal
import io
import re
from typing import Any, Dict, List, Optional, Tuple
import unicodedata
from zoneinfo import ZoneInfo

try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except Exception:
    BD_TZ = timezone(timedelta(hours=6), name="BST")


def get_bd_time_str(dt: Optional[Any] = None) -> str:
    """Returns formatted Bangladesh Time (e.g. '2026-11-11 03:30:00 PM BST')."""
    if dt is None:
        now_bd = datetime.now(BD_TZ)
        return now_bd.strftime("%Y-%m-%d %I:%M:%S %p BST")

    if isinstance(dt, str):
        # Parse standard SQLite timestamps if possible
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(dt.split(".")[0], fmt)
                # Assume stored timestamps are UTC if naive
                parsed = parsed.replace(tzinfo=ZoneInfo("UTC")).astimezone(BD_TZ)
                return parsed.strftime("%Y-%m-%d %I:%M:%S %p BST")
            except Exception:
                pass
        return dt

    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(BD_TZ).strftime("%Y-%m-%d %I:%M:%S %p BST")

    return str(dt)


def format_bd_time_bdt(dt: Optional[Any] = None) -> str:
    """Returns formatted Bangladesh Time (Asia/Dhaka, UTC+6) labeled 'BDT' (e.g. '06 Dec 2026, 09:09 PM BDT')."""
    if dt is None:
        return datetime.now(BD_TZ).strftime("%d %b %Y, %I:%M %p BDT")
    if isinstance(dt, str):
        raw = dt.strip()
        if not raw:
            return datetime.now(BD_TZ).strftime("%d %b %Y, %I:%M %p BDT")
        try:
            iso_s = raw.replace("Z", "+00:00")
            parsed_iso = datetime.fromisoformat(iso_s)
            if parsed_iso.tzinfo is None:
                parsed_iso = parsed_iso.replace(tzinfo=timezone.utc)
            return parsed_iso.astimezone(BD_TZ).strftime("%d %b %Y, %I:%M %p BDT")
        except Exception:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw.split(".")[0], fmt)
                parsed = parsed.replace(tzinfo=timezone.utc).astimezone(BD_TZ)
                return parsed.strftime("%d %b %Y, %I:%M %p BDT")
            except Exception:
                pass
        return f"{raw} BDT" if "BDT" not in raw.upper() else raw
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(BD_TZ).strftime("%d %b %Y, %I:%M %p BDT")
    return str(dt)


def format_bd_datetime(dt: Optional[Any] = None) -> str:
    """Returns formatted Bangladesh Time in reference format (e.g. '21 Nov 2026, 03:56 PM')."""
    if dt is None:
        now_bd = datetime.now(BD_TZ)
        return now_bd.strftime("%d %b %Y, %I:%M %p")

    if isinstance(dt, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(dt.split(".")[0].split("+")[0].strip(), fmt)
                parsed = parsed.replace(tzinfo=ZoneInfo("UTC")).astimezone(BD_TZ)
                return parsed.strftime("%d %b %Y, %I:%M %p")
            except Exception:
                pass
        return dt

    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(BD_TZ).strftime("%d %b %Y, %I:%M %p")

    return str(dt)


def format_units(val: Decimal) -> str:
    """Formats decimal quantity to compact integer or up to 2 decimal places."""
    if val == val.to_integral():
        return f"{int(val)}"
    s = f"{val:.2f}"
    return s.rstrip("0").rstrip(".") if s.endswith("0") else s


def escape_pdf_text(text: Any) -> str:
    """Sanitizes and escapes text for PDF Type 1 literal strings with WinAnsiEncoding."""
    if text is None:
        return ""
    s = str(text)
    # Remove non-ASCII characters or translate common symbols
    s = s.replace("৳", " BDT").replace("—", "-").replace("–", "-")
    # Clean control chars
    s = re.sub(r"[\r\n\t]", " ", s)
    # PDF string escaping
    s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    out: List[str] = []
    for c in s:
        code = ord(c)
        if c == "·" or code == 183:
            out.append("\xb7")
        elif c == "•" or code == 8226:
            out.append("\x95")
        elif 32 <= code < 127 or 128 <= code <= 255:
            out.append(c)
        else:
            try:
                norm = unicodedata.normalize("NFKD", c)
                ascii_norm = norm.encode("ascii", "ignore").decode("ascii")
                out.append(ascii_norm if ascii_norm else "?")
            except Exception:
                out.append("?")
    return "".join(out)


HELVETICA_GLYPH_WIDTHS: Dict[str, int] = {
    ' ': 278, '!': 278, '"': 355, '#': 556, '$': 556, '%': 889, '&': 667, '\'': 222,
    '(': 333, ')': 333, '*': 389, '+': 584, ',': 278, '-': 333, '.': 278, '/': 278,
    '0': 556, '1': 556, '2': 556, '3': 556, '4': 556, '5': 556, '6': 556, '7': 556,
    '8': 556, '9': 556, ':': 278, ';': 278, '<': 584, '=': 584, '>': 584, '?': 556,
    '@': 1015, 'A': 667, 'B': 667, 'C': 722, 'D': 722, 'E': 667, 'F': 611, 'G': 778,
    'H': 722, 'I': 278, 'J': 500, 'K': 667, 'L': 556, 'M': 833, 'N': 722, 'O': 778,
    'P': 667, 'Q': 778, 'R': 722, 'S': 667, 'T': 611, 'U': 722, 'V': 667, 'W': 944,
    'X': 667, 'Y': 667, 'Z': 611, '[': 278, '\\': 278, ']': 278, '^': 469, '_': 556,
    '`': 222, 'a': 556, 'b': 556, 'c': 500, 'd': 556, 'e': 556, 'f': 278, 'g': 556,
    'h': 556, 'i': 222, 'j': 222, 'k': 500, 'l': 222, 'm': 833, 'n': 556, 'o': 556,
    'p': 556, 'q': 556, 'r': 333, 's': 500, 't': 278, 'u': 556, 'v': 500, 'w': 722,
    'x': 500, 'y': 500, 'z': 500, '{': 334, '|': 260, '}': 334, '~': 584, '\xb7': 278,
    '\x95': 278
}


def get_string_width(text: str, font_size: float = 8.5) -> float:
    """Calculates approximate rendered width of text string in Helvetica font."""
    return sum(HELVETICA_GLYPH_WIDTHS.get(c, 556) for c in text) * (font_size / 1000.0)


def wrap_text_lines(text: str, max_width: float, font_size: float = 8.5) -> List[str]:
    """Wraps text cleanly across multiple lines within max_width at word boundaries."""
    text = text.strip()
    if not text:
        return [""]
    words = text.split(" ")
    lines: List[str] = []
    curr_line: List[str] = []
    curr_width = 0.0
    space_width = get_string_width(" ", font_size)

    for word in words:
        if not word:
            continue
        ww = get_string_width(word, font_size)
        if curr_line:
            needed = curr_width + space_width + ww
            if needed <= max_width:
                curr_line.append(word)
                curr_width += space_width + ww
            else:
                lines.append(" ".join(curr_line))
                curr_line = [word]
                curr_width = ww
        else:
            if ww <= max_width:
                curr_line = [word]
                curr_width = ww
            else:
                # Break long word across lines if it exceeds max_width
                chunk = ""
                for char in word:
                    if get_string_width(chunk + char, font_size) <= max_width:
                        chunk += char
                    else:
                        lines.append(chunk)
                        chunk = char
                if chunk:
                    curr_line = [chunk]
                    curr_width = get_string_width(chunk, font_size)

    if curr_line:
        lines.append(" ".join(curr_line))
    return lines


class SimplePDFBuilder:
    """Pure Python PDF 1.4 document generator."""

    def __init__(
        self,
        page_width: float = 595.28,
        page_height: float = 841.89,
        include_default_footer: bool = True,
        margin_left: float = 40.0,
        margin_right: float = 40.0,
        margin_top: float = 40.0,
        margin_bottom: float = 40.0,
    ) -> None:
        self.page_width = page_width  # A4 standard
        self.page_height = page_height
        self.margin_left = margin_left
        self.margin_right = margin_right
        self.margin_top = margin_top
        self.margin_bottom = margin_bottom
        self.usable_width = page_width - self.margin_left - self.margin_right
        self.pages_ops: List[List[str]] = []
        self.include_default_footer = include_default_footer

    def build(self) -> bytes:
        """Assembles PDF objects, xref table, and trailer into raw PDF bytes."""
        total_pages = max(1, len(self.pages_ops))

        # Objects:
        # 1: Catalog
        # 2: Pages
        # 3.. 3 + total_pages - 1: Page objects
        # Next: Fonts (Helvetica, Helvetica-Bold)
        # Next: Content streams for each page

        font_normal_id = 3 + total_pages
        font_bold_id = font_normal_id + 1
        first_stream_id = font_bold_id + 1

        objects: Dict[int, bytes] = {}

        # 1. Catalog
        objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"

        # 2. Pages
        kids_refs = " ".join(f"{3 + i} 0 R" for i in range(total_pages))
        objects[2] = f"<< /Type /Pages /Kids [{kids_refs}] /Count {total_pages} >>".encode("ascii")

        # Fonts with WinAnsiEncoding for Type 1 Helvetica
        objects[font_normal_id] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        objects[font_bold_id] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"

        # 3. Pages & Streams
        for idx in range(total_pages):
            page_obj_id = 3 + idx
            stream_obj_id = first_stream_id + idx

            objects[page_obj_id] = (
                f"<< /Type /Page /Parent 2 0 R "
                f"/Resources << /Font << /F1 {font_normal_id} 0 R /F2 {font_bold_id} 0 R >> >> "
                f"/MediaBox [0 0 {self.page_width:.2f} {self.page_height:.2f}] "
                f"/Contents {stream_obj_id} 0 R >>"
            ).encode("ascii")

            ops = self.pages_ops[idx] if idx < len(self.pages_ops) else []
            # Append footer to each page if enabled
            if self.include_default_footer:
                try:
                    from config import get_bot_display_name
                    bname = get_bot_display_name()
                except Exception:
                    bname = "PlayOrderBot"
                footer_text = escape_pdf_text(f"Page {idx + 1} of {total_pages} | {bname} Official System")
                ops.append(
                    f"BT /F1 9 Tf 0.5 0.5 0.5 rg {self.page_width / 2 - 80:.2f} {self.margin_bottom - 15:.2f} Td ({footer_text}) Tj ET"
                )

            stream_content = "\n".join(ops).encode("latin-1")
            objects[stream_obj_id] = (
                f"<< /Length {len(stream_content)} >>\nstream\n".encode("ascii")
                + stream_content
                + b"\nendstream"
            )

        # Build xref and output
        output = io.BytesIO()
        output.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

        offsets: Dict[int, int] = {}
        all_ids = sorted(objects.keys())
        for obj_id in all_ids:
            offsets[obj_id] = output.tell()
            output.write(f"{obj_id} 0 obj\n".encode("ascii"))
            output.write(objects[obj_id])
            output.write(b"\nendobj\n")

        xref_pos = output.tell()
        max_id = max(all_ids)
        output.write(f"xref\n0 {max_id + 1}\n".encode("ascii"))
        output.write(b"0000000000 65535 f \n")
        for i in range(1, max_id + 1):
            if i in offsets:
                output.write(f"{offsets[i]:010d} 00000 n \n".encode("ascii"))
            else:
                output.write(b"0000000000 65535 f \n")

        output.write(
            f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )

        return output.getvalue()


class PdfService:
    """High-level PDF generation service for PlayOrderBot user order and payment reports."""

    @staticmethod
    def _create_report(
        title: str,
        meta_lines: List[str],
        headers: List[str],
        col_widths: List[float],
        rows: List[List[str]],
        footer_section: Optional[Dict[str, Any]] = None,
        landscape: bool = False,
        wrap_cells: bool = False,
    ) -> bytes:
        """Generic table-based PDF report generator with automatic pagination."""
        if landscape:
            builder = SimplePDFBuilder(page_width=841.89, page_height=595.28)
        else:
            builder = SimplePDFBuilder(page_width=595.28, page_height=841.89)

        page_ops: List[str] = []
        builder.pages_ops.append(page_ops)

        usable_w = builder.usable_width
        start_x = builder.margin_left
        top_y = builder.page_height - builder.margin_top

        # Draw top banner & header
        def draw_page_header(ops: List[str], is_first: bool = True) -> float:
            y = top_y
            # Header dark blue rectangle
            ops.append(f"0.12 0.20 0.35 rg {start_x:.2f} {y - 30:.2f} {usable_w:.2f} 30 re f")
            # Title text
            t = escape_pdf_text(title)
            ops.append(f"BT /F2 13 Tf 1 1 1 rg {start_x + 10:.2f} {y - 20:.2f} Td ({t}) Tj ET")
            y -= 40

            if is_first:
                # Metadata block
                for line in meta_lines:
                    txt = escape_pdf_text(line)
                    ops.append(f"BT /F1 9 Tf 0.2 0.2 0.2 rg {start_x:.2f} {y:.2f} Td ({txt}) Tj ET")
                    y -= 13
                y -= 8

            # Table Header
            ops.append(f"0.22 0.32 0.48 rg {start_x:.2f} {y - 18:.2f} {usable_w:.2f} 18 re f")
            curr_x = start_x
            for h_text, w in zip(headers, col_widths):
                th = escape_pdf_text(h_text)
                ops.append(f"BT /F2 9 Tf 1 1 1 rg {curr_x + 4:.2f} {y - 13:.2f} Td ({th}) Tj ET")
                curr_x += w
            y -= 18
            return y

        curr_y = draw_page_header(page_ops, is_first=True)
        line_height = 11.0

        for r_idx, row in enumerate(rows):
            if wrap_cells:
                # Wrap text in each cell according to column width
                row_wrapped_cells: List[List[str]] = []
                for cell_val, w in zip(row, col_widths):
                    max_w = max(10.0, w - 8.0)
                    cell_str = str(cell_val) if cell_val is not None else ""
                    lines = wrap_text_lines(cell_str, max_w, font_size=8.5)
                    row_wrapped_cells.append(lines)

                max_lines = max((len(lines) for lines in row_wrapped_cells), default=1)
                if max_lines <= 1:
                    row_height = 18.0
                else:
                    row_height = 8.0 + max_lines * line_height

                # Check if need new page
                if curr_y - row_height < builder.margin_bottom + 20:
                    page_ops = []
                    builder.pages_ops.append(page_ops)
                    curr_y = draw_page_header(page_ops, is_first=False)

                # Alternating background
                if r_idx % 2 == 1:
                    page_ops.append(f"0.96 0.96 0.98 rg {start_x:.2f} {curr_y - row_height:.2f} {usable_w:.2f} {row_height:.2f} re f")

                # Border line under row
                page_ops.append(f"0.85 0.85 0.88 RG 0.5 w {start_x:.2f} {curr_y - row_height:.2f} m {start_x + usable_w:.2f} {curr_y - row_height:.2f} l S")

                # Draw cells
                curr_x = start_x
                for c_idx, (w_lines, w) in enumerate(zip(row_wrapped_cells, col_widths)):
                    for l_idx, line in enumerate(w_lines):
                        cv = escape_pdf_text(line)
                        base_y = curr_y - 13.0 if max_lines <= 1 else curr_y - 12.0 - l_idx * line_height
                        page_ops.append(f"BT /F1 8.5 Tf 0.1 0.1 0.1 rg {curr_x + 4:.2f} {base_y:.2f} Td ({cv}) Tj ET")
                    curr_x += w

                curr_y -= row_height
            else:
                row_height = 18.0
                # Check if need new page
                if curr_y - row_height < builder.margin_bottom + 20:
                    page_ops = []
                    builder.pages_ops.append(page_ops)
                    curr_y = draw_page_header(page_ops, is_first=False)

                # Alternating background
                if r_idx % 2 == 1:
                    page_ops.append(f"0.96 0.96 0.98 rg {start_x:.2f} {curr_y - row_height:.2f} {usable_w:.2f} {row_height:.2f} re f")

                # Border line under row
                page_ops.append(f"0.85 0.85 0.88 RG 0.5 w {start_x:.2f} {curr_y - row_height:.2f} m {start_x + usable_w:.2f} {curr_y - row_height:.2f} l S")

                # Draw cells
                curr_x = start_x
                for cell_val, w in zip(row, col_widths):
                    cv = escape_pdf_text(cell_val)
                    # Cell text
                    page_ops.append(f"BT /F1 8.5 Tf 0.1 0.1 0.1 rg {curr_x + 4:.2f} {curr_y - 13:.2f} Td ({cv}) Tj ET")
                    curr_x += w

                curr_y -= row_height

        if footer_section:
            # Bottom section (e.g. LIFETIME ORDER STATISTICS)
            sec_title = escape_pdf_text(footer_section.get("title", ""))
            lines = footer_section.get("lines", [])
            card_h = 24.0 + len(lines) * 14.0
            sec_height = card_h + 20.0

            if curr_y - sec_height < builder.margin_bottom + 20:
                page_ops = []
                builder.pages_ops.append(page_ops)
                curr_y = draw_page_header(page_ops, is_first=False)

            curr_y -= 16
            page_ops.append(f"0.94 0.95 0.97 rg {start_x:.2f} {curr_y - card_h + 14:.2f} {usable_w:.2f} {card_h:.2f} re f")
            page_ops.append(f"0.78 0.82 0.88 RG 0.75 w {start_x:.2f} {curr_y - card_h + 14:.2f} {usable_w:.2f} {card_h:.2f} re S")

            page_ops.append(f"BT /F2 10 Tf 0.12 0.20 0.35 rg {start_x + 8:.2f} {curr_y:.2f} Td ({sec_title}) Tj ET")
            curr_y -= 15

            for idx, l_text in enumerate(lines):
                escaped_l = escape_pdf_text(l_text)
                font_tag = "/F2" if idx == len(lines) - 1 else "/F1"
                font_size = "9.5" if idx == len(lines) - 1 else "9"
                page_ops.append(f"BT {font_tag} {font_size} Tf 0.15 0.15 0.15 rg {start_x + 8:.2f} {curr_y:.2f} Td ({escaped_l}) Tj ET")
                curr_y -= 13

        return builder.build()

    @classmethod
    def is_order_verified(cls, o: Dict[str, Any]) -> bool:
        """
        Authoritatively evaluates whether an order has been successfully verified.
        Must satisfy all criteria:
        1. Not expired, rejected, refunded, reversed, or failed.
        2. Not pending verification, pending review, or awaiting information.
        3. Completed/Approved submission status with credited/positive financial status.
        4. Valid positive reward/price amount (not unverified zero-amount).
        """
        if not o or not isinstance(o, dict):
            return False

        # 1. Explicit Exclusions: Expired, Rejected, Refunded
        if o.get("is_expired") or o.get("is_rejected") or o.get("is_refunded"):
            return False

        st = str(o.get("submission_status") or o.get("status") or "").strip().upper()
        vs = str(o.get("verification_status") or "").strip().upper()
        fs = str(o.get("financial_status") or "").strip().upper()

        # Rejected, failed, or canceled
        if st in ("REJECTED", "CANCELLED", "CANCELED", "DUPLICATE", "FAILED") or "REJECT" in st or "FAIL" in st:
            return False
        if vs in (
            "GOOGLE_API_FAILED",
            "REJECTED",
            "FAILED",
            "PURCHASE_BEFORE_COMMON_START",
            "PURCHASE_BEFORE_TODAY_2PM_BST",
            "FUTURE_PURCHASE_DATE",
            "INSUFFICIENT_EVIDENCE",
            "UNVERIFIABLE",
            "DATE_UNVERIFIABLE",
        ):
            return False

        # Expired
        if st == "EXPIRED" or vs == "ORDER_EXPIRED":
            return False

        # Refunded or reversed
        if st == "REFUNDED" or vs == "REFUNDED" or fs in ("REFUNDED", "REVERSED"):
            return False

        # Pending / Awaiting verification / Under review
        if st in ("PENDING", "PENDING_REVIEW", "PENDING_VERIFICATION", "UNDER_INVESTIGATION", "NEEDS_INFORMATION", "SUBMITTED", "UNVERIFIED"):
            return False
        if vs in ("NOT_CHECKED", "PENDING_VERIFICATION", "PURCHASE_PENDING", "UNVERIFIED"):
            return False
        if fs in ("NOT_ELIGIBLE", "AWAITING_CREDIT", "NOT_CREDITED"):
            return False

        # 2. Amount and Financial Safety: Must have valid positive amount
        amt_val = o.get("rounded_amount")
        if amt_val is None:
            amt_val = o.get("list_price")
        if amt_val is None:
            amt_val = o.get("amount")

        if amt_val is not None:
            try:
                if Decimal(str(amt_val)) <= Decimal("0"):
                    return False
            except Exception:
                return False
        else:
            reward_minor = o.get("reward_amount_minor") or o.get("reward_amount_paisa") or 0
            if int(reward_minor) <= 0:
                return False

        # 3. Positive Affirmation: Must be approved/completed/verified
        if st in ("APPROVED", "COMPLETED", "PAID", "VERIFIED", "AVAILABLE"):
            return True

        if vs in ("GOOGLE_API_CONFIRMED", "VERIFIED", "MANUAL_REVIEW"):
            return True

        return False

    @classmethod
    def filter_submitted_orders(cls, orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Filters submitted orders for the All Verified Orders PDF:
        - Includes ONLY successfully verified orders.
        - Completely excludes pending, unverified, expired, rejected, failed, refunded, and reversed orders.
        """
        if not orders:
            return []
        return [o for o in orders if cls.is_order_verified(o)]

    @classmethod
    def generate_all_orders_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        orders: List[Dict[str, Any]],
        lifetime_stats: Optional[Dict[str, int]] = None,
        username: Optional[str] = None,
        report_title: Optional[str] = None,
        **kwargs,
    ) -> bytes:
        """
        Generates All Verified Orders PDF Report matching the reference visual design:
        - Title: "Play Earnings - All Verified Orders" (centered bold)
        - Sub-header:
          - Username / Telegram identifier (e.g. "heartless556 (8560553334)")
          - Generated date/time (BD timezone) and total count (e.g. "Generated 21 Nov 2026, 03:56 PM (BD time) · 92 order(s)")
        - 5-Column Table:
          1. #
          2. Order ID
          3. Submitted (BD)
          4. Amount (e.g. "1 GPC", "0.5 Coupon")
          5. Status (actual status: "Verified", "Paid", etc.)
        - Styling:
          - Green header bar (0.14 0.48 0.26 rg) with white bold text
          - Clean white data rows
          - Thin grey complete grid borders (0.80 0.80 0.80 RG, 0.5 w)
          - Dynamic font scaling to guarantee long Order IDs never overlap or clip
        - Multi-page Pagination:
          - Page 1: exactly 37 rows
          - Subsequent pages: up to 41 rows
          - Table header repeated on every page
          - No split rows
        - Total Credited Summary at the end of the final page:
          "Total credited (refunded orders not counted): X Coupon + Y GPC"
          - Excludes refunded, rejected, expired, and uncredited orders
          - Deduplicated order counting
        """
        builder = SimplePDFBuilder(
            page_width=595.28,
            page_height=841.89,
            include_default_footer=False,
            margin_left=30.0,
            margin_right=30.0,
            margin_top=30.0,
            margin_bottom=30.0,
        )

        # Filter: includes ONLY successfully verified orders
        displayed_orders = cls.filter_submitted_orders(orders)

        # Compute credited totals
        total_coupon = Decimal("0.00")
        total_gpc = Decimal("0.00")
        seen_ids = set()

        for o in displayed_orders:
            oid_k = (o.get("order_id_normalized") or o.get("order_code") or "").strip()
            if not oid_k or oid_k in seen_ids:
                continue
            seen_ids.add(oid_k)

            amt_val = o.get("rounded_amount") if o.get("rounded_amount") is not None else o.get("list_price")
            if amt_val is None:
                amt_val = o.get("amount")
            if amt_val is None and (o.get("reward_amount_minor") or 0) > 0:
                amt_val = Decimal("1")
            try:
                amt = Decimal(str(amt_val)) if amt_val is not None else Decimal("0")
            except Exception:
                amt = Decimal("0")

            if amt <= Decimal("0"):
                continue

            cat = (o.get("item_type") or o.get("category") or "GPC").strip().upper()
            if cat == "COUPON":
                total_coupon += amt
            else:
                total_gpc += amt

        total_credited_str = f"Total credited (refunded orders not counted): {format_units(total_coupon)} Coupon + {format_units(total_gpc)} GPC"

        # FIFO Paid allocation tracking (protecting unwithdrawn Available/Reserved orders)
        total_paid_paisa = int(kwargs.get("lifetime_paid_paisa") or 0)
        if not total_paid_paisa and kwargs.get("lifetime_stats"):
            total_paid_paisa = int(
                kwargs["lifetime_stats"].get("lifetime_paid_paisa")
                or kwargs["lifetime_stats"].get("paid_paisa")
                or 0
            )

        avail_paisa_arg = kwargs.get("available_paisa")
        reserved_paisa_arg = int(kwargs.get("reserved_paisa") or 0)
        unwithdrawn_budget = (
            max(0, int(avail_paisa_arg) + max(0, reserved_paisa_arg))
            if avail_paisa_arg is not None
            else None
        )

        def _order_key(ord_item: Dict[str, Any]) -> str:
            return str(ord_item.get("order_id_normalized") or ord_item.get("order_code") or ord_item.get("id") or "").strip()

        def _order_reward_paisa(ord_item: Dict[str, Any]) -> int:
            rew = int(ord_item.get("reward_amount_minor") or ord_item.get("reward_amount_paisa") or 0)
            if rew <= 0 and (ord_item.get("rounded_amount") is not None or ord_item.get("amount") is not None):
                try:
                    u_cnt = float(ord_item.get("rounded_amount") or ord_item.get("amount") or 1)
                    rew = int(u_cnt * 100)
                except Exception:
                    rew = 100
            return rew

        def _is_explicitly_paid(ord_item: Dict[str, Any]) -> bool:
            st_v = str(ord_item.get("submission_status") or "").strip().upper()
            fs_v = str(ord_item.get("financial_status") or "").strip().upper()
            raw_v = str(ord_item.get("status") or "").strip().upper()
            pay_v = str(ord_item.get("payout_status") or "").strip().upper()
            return bool(
                ord_item.get("is_paid")
                or ord_item.get("paid_at")
                or fs_v == "PAID"
                or raw_v == "PAID"
                or pay_v == "PAID"
                or st_v in ("PAID", "COMPLETED")
            )

        def _is_refunded_order(ord_item: Dict[str, Any]) -> bool:
            st_v = str(ord_item.get("submission_status") or "").strip().upper()
            fs_v = str(ord_item.get("financial_status") or "").strip().upper()
            raw_v = str(ord_item.get("status") or "").strip().upper()
            return bool(ord_item.get("is_refunded")) or st_v == "REFUNDED" or fs_v == "REVERSED" or raw_v == "REFUNDED"

        protected_available_keys = set()
        if unwithdrawn_budget is not None and unwithdrawn_budget > 0:
            newest_first = sorted(
                displayed_orders,
                key=lambda x: str(x.get("created_at") or x.get("purchase_date") or x.get("id") or ""),
                reverse=True,
            )
            rem_avail = unwithdrawn_budget
            for ord_item in newest_first:
                if rem_avail <= 0:
                    break
                if _is_refunded_order(ord_item) or _is_explicitly_paid(ord_item):
                    continue
                k = _order_key(ord_item)
                if k:
                    protected_available_keys.add(k)
                rem_avail -= _order_reward_paisa(ord_item)

        paid_order_keys = set()
        if total_paid_paisa > 0:
            sorted_by_date = sorted(
                displayed_orders,
                key=lambda x: str(x.get("created_at") or x.get("purchase_date") or x.get("id") or ""),
            )
            rem_paid = total_paid_paisa
            # First account for orders already explicitly marked PAID
            for ord_item in sorted_by_date:
                if _is_refunded_order(ord_item):
                    continue
                if _is_explicitly_paid(ord_item):
                    k = _order_key(ord_item)
                    if k:
                        paid_order_keys.add(k)
                    rem_paid -= _order_reward_paisa(ord_item)

            for ord_item in sorted_by_date:
                if rem_paid <= 0:
                    break
                if _is_refunded_order(ord_item) or _is_explicitly_paid(ord_item):
                    continue
                k = _order_key(ord_item)
                if k and k in protected_available_keys:
                    continue
                rew = _order_reward_paisa(ord_item)
                if k:
                    paid_order_keys.add(k)
                rem_paid -= rew

        col_widths = [28.0, 165.0, 135.0, 105.0, 102.28]
        headers = ["#", "Order ID", "Submitted (BD)", "Amount", "Status"]

        start_x = builder.margin_left
        usable_w = builder.usable_width
        col_x_offsets = []
        accum = start_x
        for w in col_widths:
            col_x_offsets.append(accum)
            accum += w

        def draw_table_header(ops: List[str], y_top: float) -> float:
            h_height = 18.0
            y_bottom = y_top - h_height
            # Green header background
            ops.append(f"0.14 0.48 0.26 rg {start_x:.2f} {y_bottom:.2f} {usable_w:.2f} {h_height:.2f} re f")
            # Header outer border
            ops.append(f"0.80 0.80 0.80 RG 0.5 w {start_x:.2f} {y_bottom:.2f} {usable_w:.2f} {h_height:.2f} re S")
            # Column vertical dividers
            for cx in col_x_offsets[1:]:
                ops.append(f"{cx:.2f} {y_top:.2f} m {cx:.2f} {y_bottom:.2f} l S")
            # Header text
            for h_text, cx in zip(headers, col_x_offsets):
                th = escape_pdf_text(h_text)
                ops.append(f"BT /F2 8.5 Tf 1 1 1 rg {cx + 4.0:.2f} {y_bottom + 5.5:.2f} Td ({th}) Tj ET")
            return y_bottom

        # Page 1 Setup
        page_ops: List[str] = []
        builder.pages_ops.append(page_ops)

        # Centered title
        title_text = report_title or "Play Earnings - All Verified Orders"
        title_w = get_string_width(title_text, 15.0)
        title_x = (builder.page_width - title_w) / 2.0
        page_ops.append(f"BT /F2 15 Tf 0 0 0 rg {title_x:.2f} 794.00 Td ({escape_pdf_text(title_text)}) Tj ET")

        # Sub-header
        user_identifier = username if username else user_name
        line1 = f"{user_identifier} ({telegram_id})"
        page_ops.append(f"BT /F1 8.5 Tf 0.2 0.2 0.2 rg {start_x:.2f} 769.00 Td ({escape_pdf_text(line1)}) Tj ET")

        now_bd_str = format_bd_datetime()
        line2 = f"Generated {now_bd_str} (BD time) · {len(displayed_orders)} order(s)"
        page_ops.append(f"BT /F1 8.5 Tf 0.2 0.2 0.2 rg {start_x:.2f} 756.00 Td ({escape_pdf_text(line2)}) Tj ET")

        curr_y = draw_table_header(page_ops, 738.0)

        current_page_idx = 0
        current_page_row_count = 0
        row_height = 18.0

        for idx, o in enumerate(displayed_orders, 1):
            limit = 37 if current_page_idx == 0 else 41
            if current_page_row_count >= limit:
                page_ops = []
                builder.pages_ops.append(page_ops)
                current_page_idx += 1
                current_page_row_count = 0
                curr_y = draw_table_header(page_ops, 811.89)

            row_top = curr_y
            row_bottom = row_top - row_height

            oid = o.get("order_id_normalized") or o.get("order_code") or "N/A"
            sub_date = format_bd_datetime(o.get("created_at") or o.get("purchase_date"))

            amt_val = o.get("rounded_amount") if o.get("rounded_amount") is not None else o.get("list_price")
            if amt_val is None:
                amt_val = o.get("amount")
            if amt_val is None and (o.get("reward_amount_minor") or 0) > 0:
                amt_val = Decimal("1")
            try:
                amt = Decimal(str(amt_val)) if amt_val is not None else Decimal("0")
            except Exception:
                amt = Decimal("0")
            amt_clean = format_units(amt)

            cat_raw = (o.get("item_type") or o.get("category") or "GPC").strip()
            cat_clean = "Coupon" if cat_raw.lower() == "coupon" else "GPC"
            amt_str = f"{amt_clean} {cat_clean}"

            # Actual status display for verified orders: Refunded vs Paid vs Available
            oid_key = _order_key(o)
            is_order_paid = _is_explicitly_paid(o) or (oid_key in paid_order_keys and oid_key not in protected_available_keys)

            if _is_refunded_order(o):
                status_display = "Refunded"
            elif is_order_paid:
                status_display = "Paid"
            else:
                status_display = "Available"

            # White background
            page_ops.append(f"1 1 1 rg {start_x:.2f} {row_bottom:.2f} {usable_w:.2f} {row_height:.2f} re f")

            # Grid border
            page_ops.append(f"0.80 0.80 0.80 RG 0.5 w")
            page_ops.append(f"{start_x:.2f} {row_bottom:.2f} m {start_x + usable_w:.2f} {row_bottom:.2f} l S")
            page_ops.append(f"{start_x:.2f} {row_top:.2f} m {start_x:.2f} {row_bottom:.2f} l S")
            page_ops.append(f"{start_x + usable_w:.2f} {row_top:.2f} m {start_x + usable_w:.2f} {row_bottom:.2f} l S")
            for cx in col_x_offsets[1:]:
                page_ops.append(f"{cx:.2f} {row_top:.2f} m {cx:.2f} {row_bottom:.2f} l S")

            # Cell contents
            row_values = [str(idx), str(oid), str(sub_date), str(amt_str), str(status_display)]
            for cell_val, cx, cw in zip(row_values, col_x_offsets, col_widths):
                escaped_val = escape_pdf_text(cell_val)
                val_w = get_string_width(escaped_val, 8.5)
                max_w = cw - 8.0
                font_size = 8.5
                if val_w > max_w and max_w > 10.0:
                    font_size = max(6.0, 8.5 * (max_w / val_w))
                page_ops.append(f"BT /F1 {font_size:.1f} Tf 0.15 0.15 0.15 rg {cx + 4.0:.2f} {row_bottom + 5.5:.2f} Td ({escaped_val}) Tj ET")

            curr_y = row_bottom
            current_page_row_count += 1

        # Summary footer row
        footer_height = 18.0
        if curr_y - footer_height < builder.margin_bottom:
            page_ops = []
            builder.pages_ops.append(page_ops)
            curr_y = draw_table_header(page_ops, 811.89)

        f_top = curr_y
        f_bottom = f_top - footer_height

        page_ops.append(f"1 1 1 rg {start_x:.2f} {f_bottom:.2f} {usable_w:.2f} {footer_height:.2f} re f")
        page_ops.append(f"0.80 0.80 0.80 RG 0.5 w {start_x:.2f} {f_bottom:.2f} {usable_w:.2f} {footer_height:.2f} re S")

        escaped_footer = escape_pdf_text(total_credited_str)
        page_ops.append(f"BT /F2 8.5 Tf 0.1 0.1 0.1 rg {start_x + 6.0:.2f} {f_bottom + 5.5:.2f} Td ({escaped_footer}) Tj ET")

        return builder.build()

    @classmethod
    def generate_refund_history_pdf(
        cls,
        records: List[Dict[str, Any]],
        title: str = "REFUND & DISPUTE HISTORY REPORT",
        subtitle: Optional[str] = None,
    ) -> bytes:
        """
        Generates comprehensive Refund & Dispute History Report in Landscape orientation:
        - Columns: #, Order Code, GPA Order ID, User Details, Reversed (BDT), Status, Source / Reason, Date (BST)
        - Column widths adapted for landscape readability with multi-line text wrapping
        - Includes summary metadata for total refunded records, total reversed paisa/BDT, and unrecovered debt
        """
        now_bd = get_bd_time_str()
        total_records = len(records)
        total_reversed_paisa = 0
        total_unrecovered_paisa = 0

        for r in records:
            if isinstance(r, dict):
                p_val = r.get("reversed_paisa") if r.get("reversed_paisa") is not None else (
                    r.get("amount_paisa") if r.get("amount_paisa") is not None else (
                        r.get("reward_paisa") if r.get("reward_paisa") is not None else r.get("amount_minor", 0)
                    )
                )
                try:
                    total_reversed_paisa += int(p_val)
                except (ValueError, TypeError):
                    pass
                try:
                    total_unrecovered_paisa += int(r.get("unrecovered_paisa") or 0)
                except (ValueError, TypeError):
                    pass

        total_reversed_bdt = total_reversed_paisa / 100.0
        meta = [
            f"Report Generated: {now_bd}",
            f"Total Refund Records: {total_records}  |  Total Reversed: {total_reversed_bdt:.2f} BDT ({total_reversed_paisa} paisa)",
        ]
        if total_unrecovered_paisa > 0:
            meta.append(f"Outstanding Recovery Debt: {total_unrecovered_paisa / 100.0:.2f} BDT ({total_unrecovered_paisa} paisa)")
        if subtitle:
            meta.append(str(subtitle))

        headers = ["#", "Order Code", "GPA Order ID", "User Details", "Reversed (BDT)", "Status", "Source / Reason", "Date (BST)"]
        col_widths = [26.0, 96.0, 155.0, 115.0, 85.0, 68.0, 125.0, 90.0]

        rows = []
        for idx, r in enumerate(records, 1):
            if not isinstance(r, dict):
                continue
            ocode = str(r.get("order_code") or r.get("order_id") or "N/A").strip()
            gpa_id = str(r.get("order_id") or r.get("order_id_normalized") or r.get("developer_reference") or ocode).strip()
            uid = r.get("user_id") or r.get("telegram_id")
            uname = str(r.get("username") or "").strip()
            udisp = f"@{uname} ({uid})" if uname else (f"User {uid}" if uid else "N/A")

            p_val = r.get("reversed_paisa") if r.get("reversed_paisa") is not None else (
                r.get("amount_paisa") if r.get("amount_paisa") is not None else (
                    r.get("reward_paisa") if r.get("reward_paisa") is not None else r.get("amount_minor", 0)
                )
            )
            try:
                amt_minor = int(p_val)
            except (ValueError, TypeError):
                amt_minor = 0
            rev_str = f"{amt_minor / 100.0:.2f} BDT"

            st = str(r.get("status") or "REVERSED").upper()
            src = str(r.get("refund_source") or r.get("category") or "MANUAL_ADMIN").strip()
            reason = str(r.get("reason") or r.get("review_note") or r.get("notes") or "").strip()
            src_reason = f"{src}: {reason}" if reason and reason != src else src

            dt_raw = r.get("refunded_at") or r.get("updated_at") or r.get("reviewed_at") or r.get("created_at")
            date_str = get_bd_time_str(dt_raw)

            rows.append([
                str(idx),
                ocode,
                gpa_id,
                udisp,
                rev_str,
                st,
                src_reason,
                date_str,
            ])

        return cls._create_report(title, meta, headers, col_widths, rows, landscape=True, wrap_cells=True)

    @classmethod
    def generate_refunded_orders_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        orders: List[Dict[str, Any]],
    ) -> bytes:
        """
        Generates Upgraded Refunded Orders PDF Report:
        - Order Code, GPA Order ID, Category, Reversed Amount (BDT), Refund Date (BD), Status, and Source/Reason
        """
        title = "REFUNDED ORDERS REPORT"
        now_bd = get_bd_time_str()
        tot_rev_paisa = 0
        for o in orders:
            p_val = o.get("reversed_paisa") if o.get("reversed_paisa") is not None else o.get("reward_amount_minor", 0)
            try:
                tot_rev_paisa += int(p_val)
            except (ValueError, TypeError):
                pass

        meta = [
            f"User Name: {user_name}  |  Telegram ID: {telegram_id}",
            f"Report Generated: {now_bd}",
            f"Total Refunded Orders: {len(orders)}  |  Total Reversed: {tot_rev_paisa / 100.0:.2f} BDT",
        ]
        headers = ["#", "Order Code", "GPA Order ID", "Category", "Reversed", "Refund Date (BD)", "Status", "Reason"]
        col_widths = [26.0, 95.0, 160.0, 55.0, 75.0, 105.0, 68.0, 176.0]

        rows = []
        for idx, o in enumerate(orders, 1):
            ocode = str(o.get("order_code") or "N/A").strip()
            gpa_id = str(o.get("order_id_normalized") or o.get("order_id") or o.get("developer_reference") or ocode).strip()
            cat = str(o.get("item_type") or "GPC").strip()
            rew_minor = o.get("reversed_paisa") if o.get("reversed_paisa") is not None else o.get("reward_amount_minor", 0)
            try:
                rew_minor = int(rew_minor)
            except (ValueError, TypeError):
                rew_minor = 0
            rew_str = f"{rew_minor / 100:.2f} BDT"
            ref_date = get_bd_time_str(o.get("refunded_at") or o.get("updated_at") or o.get("reviewed_at") or o.get("created_at"))
            status = str(o.get("status") or o.get("submission_status") or "REFUNDED").upper()
            reason = str(o.get("review_note") or o.get("reversal_reason") or o.get("refund_source") or "Order refunded and balance reversed").strip()
            rows.append([str(idx), ocode, gpa_id, cat, rew_str, str(ref_date), status, reason])

        return cls._create_report(title, meta, headers, col_widths, rows, landscape=True, wrap_cells=True)

    @classmethod
    def generate_rejected_orders_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        orders: List[Dict[str, Any]],
    ) -> bytes:
        """
        Generates Rejected Orders PDF Report in Landscape Orientation:
        - Columns: #, Order ID, Rejection Reason, Submission Date (BD), Rejection Date (BD)
        - Column widths adapted for readability and non-overlapping content
        - Long rejection reasons wrap across multiple lines with dynamic row height
        """
        title = "REJECTED ORDERS REPORT"
        now_bd = get_bd_time_str()
        meta = [
            f"User Name: {user_name}  |  Telegram ID: {telegram_id}",
            f"Report Generated: {now_bd}",
            f"Total Rejected Orders: {len(orders)}",
        ]
        headers = ["#", "Order ID", "Rejection Reason", "Submission Date (BD)", "Rejection Date (BD)"]
        col_widths = [28.0, 140.0, 313.0, 140.0, 140.0]

        rows = []
        for idx, o in enumerate(orders, 1):
            oid = o.get("order_id_normalized") or o.get("order_code") or "N/A"
            reason = o.get("review_note") or "Verification failed on Google Play"
            sub_date = get_bd_time_str(o.get("created_at"))
            rej_date = get_bd_time_str(o.get("updated_at") or o.get("reviewed_at"))
            rows.append([str(idx), str(oid), str(reason), str(sub_date), str(rej_date)])

        return cls._create_report(title, meta, headers, col_widths, rows, landscape=True, wrap_cells=True)

    @classmethod
    def generate_all_payments_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        payouts: List[Dict[str, Any]],
    ) -> bytes:
        """
        Generates a clean, institutional A4 Portrait Official Payment Statement PDF
        in strict Asia/Dhaka (UTC+6, labeled BDT) with two-column header, tinted
        account summary card, 3-column KPI cards, color-coded Method/Status badges,
        zebra striping, GRAND TOTAL row, and Page X of Y footer.
        """
        try:
            from config import get_bot_display_name
            bot_name = get_bot_display_name()
        except Exception:
            bot_name = "PlayOrderBot"

        builder = SimplePDFBuilder(
            page_width=595.28,
            page_height=841.89,
            margin_left=36.0,
            margin_right=36.0,
            margin_top=34.0,
            margin_bottom=38.0,
        )
        usable_w = builder.usable_width  # 523.28 pt
        start_x = builder.margin_left
        top_y = builder.page_height - builder.margin_top
        min_y = builder.margin_bottom + 20.0

        now_bd_dt = datetime.now(BD_TZ)
        now_bdt_str = format_bd_time_bdt(now_bd_dt)
        stmt_id = f"STMT-{telegram_id}-{now_bd_dt.strftime('%Y%m%d')}"

        # Compute period, totals, primary method, and normalized rows
        parsed_dates: List[str] = []
        total_paid_paisa = 0
        completed_count = 0
        method_counts: Dict[str, int] = {}
        prepared_rows: List[Dict[str, Any]] = []

        for idx, p in enumerate(payouts or [], 1):
            raw_ts = p.get("reviewed_at") or p.get("updated_at") or p.get("created_at")
            pdate_bdt = format_bd_time_bdt(raw_ts)
            parsed_dates.append(pdate_bdt)

            amt_minor = int(p.get("amount_minor") or p.get("amount_paisa") or 0)
            if amt_minor == 0 and p.get("amount_bdt") is not None:
                try:
                    amt_minor = int(round(float(p["amount_bdt"]) * 100))
                except (TypeError, ValueError):
                    amt_minor = 0

            meth = str(p.get("payment_method") or "bKash").strip() or "bKash"
            method_counts[meth] = method_counts.get(meth, 0) + 1
            pm_l = meth.lower()
            is_binance = pm_l in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in pm_l
            if is_binance:
                curr = str(p.get("payout_currency") or "USDT").upper()
                usdt_val = p.get("payout_amount_usdt")
                if usdt_val is None:
                    raw_rate = p.get("conversion_rate")
                    if raw_rate is not None and float(raw_rate) > 0:
                        eff_rate = float(raw_rate)
                    else:
                        from config import get_binance_usdt_bdt_rate
                        eff_rate = float(get_binance_usdt_bdt_rate())
                    usdt_val = float(round((amt_minor / 100.0) / eff_rate, 2))
                amt_display = f"{usdt_val:,.2f} {curr}"
            else:
                curr = str(p.get("currency") or "BDT").upper()
                amt_display = f"{amt_minor / 100.0:,.2f} {curr}"

            status = str(p.get("status") or "PAID").strip().upper()
            if status in ("PAID", "COMPLETED", "SUCCESS"):
                total_paid_paisa += amt_minor
                completed_count += 1

            trx = str(p.get("payment_reference") or p.get("payout_code") or "N/A").strip() or "N/A"
            prepared_rows.append({
                "idx": str(idx),
                "date": pdate_bdt,
                "method": meth,
                "trx": trx,
                "status": status,
                "amount": amt_display,
            })

        if parsed_dates:
            period_bdt_str = f"{parsed_dates[-1].split(',')[0]} - {parsed_dates[0].split(',')[0]} (BDT)"
        else:
            period_bdt_str = f"{now_bd_dt.strftime('%d %b %Y')} (BDT)"

        primary_method = max(method_counts.items(), key=lambda kv: kv[1])[0] if method_counts else "N/A"
        grand_total_bdt_str = f"{total_paid_paisa / 100.0:,.2f} BDT"

        def _fit(raw_val: Any, max_w: float, font_size: float = 8.0) -> str:
            txt = str(raw_val if raw_val is not None else "").replace("৳", "BDT ").replace("—", "-").replace("–", "-")
            if get_string_width(txt, font_size) <= max_w:
                return txt
            t = txt
            while len(t) > 3 and get_string_width(t + "...", font_size) > max_w:
                t = t[:-1]
            return t + "..."

        # Column specs: total = 523.28 pt
        cols: List[Tuple[str, float, str]] = [
            ("#", 26.0, "left"),
            ("Date (BDT)", 142.0, "left"),
            ("Method", 66.0, "center"),
            ("Trx Reference", 126.0, "left"),
            ("Status", 64.0, "center"),
            ("Amount", 99.28, "right"),
        ]

        def _draw_table_header(cur_ops: List[str], cy: float) -> float:
            rh = 22.0
            cur_ops.append(f"0.11 0.19 0.34 rg {start_x:.2f} {cy - rh:.2f} {usable_w:.2f} {rh:.2f} re f")
            cx = start_x
            for col_t, cw, align in cols:
                safe_t = escape_pdf_text(_fit(col_t, cw - 10.0, 8.2))
                tw = get_string_width(safe_t, 8.2)
                if align == "right":
                    tx = cx + cw - 8.0 - tw
                elif align == "center":
                    tx = cx + (cw - tw) / 2.0
                else:
                    tx = cx + 6.0
                cur_ops.append(f"BT /F2 8.2 Tf 1 1 1 rg {tx:.2f} {cy - 14.5:.2f} Td ({safe_t}) Tj ET")
                cx += cw
            return cy - rh

        def _method_badge_colors(meth_s: str) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
            ml = meth_s.lower()
            if "bkash" in ml:
                return (0.99, 0.90, 0.94), (0.76, 0.08, 0.38)
            if "nagad" in ml:
                return (1.0, 0.93, 0.87), (0.80, 0.32, 0.04)
            if "rocket" in ml:
                return (0.94, 0.90, 0.99), (0.45, 0.16, 0.72)
            if "binance" in ml or "usdt" in ml:
                return (0.99, 0.96, 0.85), (0.68, 0.45, 0.02)
            return (0.90, 0.94, 0.99), (0.14, 0.36, 0.68)

        def _status_badge_colors(st_s: str) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
            su = st_s.upper()
            if su in ("PAID", "COMPLETED", "SUCCESS"):
                return (0.88, 0.97, 0.91), (0.07, 0.48, 0.24)
            if su in ("REJECTED", "FAILED", "CANCELLED"):
                return (0.99, 0.89, 0.89), (0.72, 0.12, 0.12)
            return (0.99, 0.95, 0.85), (0.66, 0.42, 0.03)

        ops: List[str] = []
        builder.pages_ops.append(ops)
        cur_y = top_y

        # 1. Two-Column Header
        hdr_h = 54.0
        ops.append(f"0.09 0.16 0.29 rg {start_x:.2f} {cur_y - hdr_h:.2f} {usable_w:.2f} {hdr_h:.2f} re f")
        ops.append(f"BT /F2 15 Tf 1 1 1 rg {start_x + 14:.2f} {cur_y - 24:.2f} Td ({escape_pdf_text(_fit(bot_name, 240.0, 15.0))}) Tj ET")
        ops.append(f"BT /F1 8.5 Tf 0.76 0.84 0.96 rg {start_x + 14:.2f} {cur_y - 39:.2f} Td (OFFICIAL PAYMENT STATEMENT) Tj ET")

        right_lines = [
            f"Statement ID: {stmt_id}",
            f"Generated: {now_bdt_str}",
            f"Period: {period_bdt_str}",
        ]
        for r_idx, r_txt in enumerate(right_lines):
            fitted_r = _fit(r_txt, 250.0, 8.0)
            rw = get_string_width(fitted_r, 8.0)
            rx = start_x + usable_w - 14.0 - rw
            ry = cur_y - 17.0 - (r_idx * 12.5)
            ops.append(f"BT /F1 8.0 Tf 0.90 0.94 0.99 rg {rx:.2f} {ry:.2f} Td ({escape_pdf_text(fitted_r)}) Tj ET")

        cur_y -= (hdr_h + 12.0)

        # 2. Tinted Account Info Card
        card_h = 46.0
        ops.append(f"0.96 0.975 0.995 rg {start_x:.2f} {cur_y - card_h:.2f} {usable_w:.2f} {card_h:.2f} re f")
        ops.append(f"0.84 0.88 0.94 RG 0.75 w {start_x:.2f} {cur_y - card_h:.2f} {usable_w:.2f} {card_h:.2f} re S")
        ops.append(f"BT /F2 8.0 Tf 0.40 0.47 0.57 rg {start_x + 12:.2f} {cur_y - 16:.2f} Td (ACCOUNT HOLDER) Tj ET")
        ops.append(f"BT /F2 9.5 Tf 0.10 0.14 0.22 rg {start_x + 12:.2f} {cur_y - 31:.2f} Td ({escape_pdf_text(_fit(user_name or 'User', 165.0, 9.5))}) Tj ET")

        ops.append(f"BT /F2 8.0 Tf 0.40 0.47 0.57 rg {start_x + 195:.2f} {cur_y - 16:.2f} Td (TELEGRAM ID) Tj ET")
        ops.append(f"BT /F1 9.5 Tf 0.10 0.14 0.22 rg {start_x + 195:.2f} {cur_y - 31:.2f} Td ({escape_pdf_text(str(telegram_id))}) Tj ET")

        ops.append(f"BT /F2 8.0 Tf 0.40 0.47 0.57 rg {start_x + 335:.2f} {cur_y - 16:.2f} Td (CURRENCY) Tj ET")
        ops.append(f"BT /F2 9.5 Tf 0.10 0.14 0.22 rg {start_x + 335:.2f} {cur_y - 31:.2f} Td (BDT) Tj ET")

        ops.append(f"BT /F2 8.0 Tf 0.40 0.47 0.57 rg {start_x + 425:.2f} {cur_y - 16:.2f} Td (TOTAL PAYOUTS) Tj ET")
        ops.append(f"BT /F2 9.5 Tf 0.10 0.14 0.22 rg {start_x + 425:.2f} {cur_y - 31:.2f} Td ({len(prepared_rows)}) Tj ET")

        cur_y -= (card_h + 12.0)

        # 3. 3-Column KPI Summary Row
        kpi_gap = 10.0
        kpi_w = (usable_w - 2.0 * kpi_gap) / 3.0
        kpi_h = 48.0
        kpis = [
            ("TOTAL PAID AMOUNT", grand_total_bdt_str, (0.06, 0.48, 0.24)),
            ("COMPLETED TRANSACTIONS", str(completed_count), (0.11, 0.25, 0.48)),
            ("PRIMARY METHOD", primary_method, (0.35, 0.18, 0.62)),
        ]
        for k_idx, (k_lbl, k_val, k_col) in enumerate(kpis):
            kx = start_x + k_idx * (kpi_w + kpi_gap)
            ops.append(f"0.99 0.995 1.0 rg {kx:.2f} {cur_y - kpi_h:.2f} {kpi_w:.2f} {kpi_h:.2f} re f")
            ops.append(f"0.84 0.88 0.94 RG 0.75 w {kx:.2f} {cur_y - kpi_h:.2f} {kpi_w:.2f} {kpi_h:.2f} re S")
            ops.append(f"BT /F2 7.5 Tf 0.42 0.48 0.58 rg {kx + 12:.2f} {cur_y - 16:.2f} Td ({escape_pdf_text(k_lbl)}) Tj ET")
            ops.append(f"BT /F2 12.0 Tf {k_col[0]:.2f} {k_col[1]:.2f} {k_col[2]:.2f} rg {kx + 12:.2f} {cur_y - 35:.2f} Td ({escape_pdf_text(_fit(k_val, kpi_w - 24.0, 12.0))}) Tj ET")

        cur_y -= (kpi_h + 14.0)

        # 4. Payment Transactions Table
        cur_y = _draw_table_header(ops, cur_y)
        row_h = 22.0
        for r_idx, row in enumerate(prepared_rows):
            if cur_y - row_h < min_y + 26.0:
                ops = []
                builder.pages_ops.append(ops)
                cur_y = top_y
                ops.append(f"0.09 0.16 0.29 rg {start_x:.2f} {cur_y - 24:.2f} {usable_w:.2f} 24 re f")
                ops.append(f"BT /F2 9.5 Tf 1 1 1 rg {start_x + 12:.2f} {cur_y - 15.5:.2f} Td ({escape_pdf_text(f'{bot_name} - OFFICIAL PAYMENT STATEMENT ({stmt_id})')}) Tj ET")
                cur_y -= 32.0
                cur_y = _draw_table_header(ops, cur_y)

            if r_idx % 2 == 1:
                ops.append(f"0.968 0.978 0.992 rg {start_x:.2f} {cur_y - row_h:.2f} {usable_w:.2f} {row_h:.2f} re f")
            ops.append(f"0.88 0.91 0.95 RG 0.5 w {start_x:.2f} {cur_y - row_h:.2f} {usable_w:.2f} {row_h:.2f} re S")

            vals = [row["idx"], row["date"], row["method"], row["trx"], row["status"], row["amount"]]
            cx = start_x
            for c_idx, ((_, cw, align), val) in enumerate(zip(cols, vals)):
                if c_idx in (2, 4):
                    bg_c, fg_c = _method_badge_colors(val) if c_idx == 2 else _status_badge_colors(val)
                    badge_txt = _fit(val, cw - 14.0, 7.5)
                    bw = min(cw - 10.0, max(36.0, get_string_width(badge_txt, 7.5) + 12.0))
                    bh = 13.5
                    bx = cx + (cw - bw) / 2.0
                    by = cur_y - row_h + (row_h - bh) / 2.0
                    ops.append(f"{bg_c[0]:.2f} {bg_c[1]:.2f} {bg_c[2]:.2f} rg {bx:.2f} {by:.2f} {bw:.2f} {bh:.2f} re f")
                    tw = get_string_width(badge_txt, 7.5)
                    tx = cx + (cw - tw) / 2.0
                    ops.append(f"BT /F2 7.5 Tf {fg_c[0]:.2f} {fg_c[1]:.2f} {fg_c[2]:.2f} rg {tx:.2f} {by + 4.0:.2f} Td ({escape_pdf_text(badge_txt)}) Tj ET")
                else:
                    font_ref = "/F2" if c_idx == 5 else "/F1"
                    fitted_v = _fit(val, cw - 12.0, 8.0)
                    tw = get_string_width(fitted_v, 8.0)
                    tx = (cx + cw - 8.0 - tw) if align == "right" else (cx + 6.0)
                    tx = max(cx + 4.0, tx)
                    ops.append(f"BT {font_ref} 8.0 Tf 0.12 0.16 0.24 rg {tx:.2f} {cur_y - 14.0:.2f} Td ({escape_pdf_text(fitted_v)}) Tj ET")
                cx += cw
            cur_y -= row_h

        # GRAND TOTAL Footer Row
        gt_h = 24.0
        ops.append(f"0.93 0.95 0.98 rg {start_x:.2f} {cur_y - gt_h:.2f} {usable_w:.2f} {gt_h:.2f} re f")
        ops.append(f"0.75 0.80 0.88 RG 0.8 w {start_x:.2f} {cur_y - gt_h:.2f} {usable_w:.2f} {gt_h:.2f} re S")
        ops.append(f"BT /F2 8.8 Tf 0.09 0.16 0.29 rg {start_x + 10:.2f} {cur_y - 15.5:.2f} Td (GRAND TOTAL (PAID IN BDT)) Tj ET")
        gt_w = get_string_width(grand_total_bdt_str, 9.0)
        ops.append(f"BT /F2 9.0 Tf 0.06 0.45 0.22 rg {start_x + usable_w - 8.0 - gt_w:.2f} {cur_y - 15.5:.2f} Td ({escape_pdf_text(grand_total_bdt_str)}) Tj ET")

        # 5. Official Footer on Every Page (Page X of Y)
        total_pages = len(builder.pages_ops)
        footer_left = escape_pdf_text(f"System-generated electronic statement - Verified by {bot_name}")
        for p_idx, p_ops in enumerate(builder.pages_ops, 1):
            fy = builder.margin_bottom - 14.0
            p_ops.append(f"0.85 0.88 0.92 RG 0.5 w {start_x:.2f} {fy + 11:.2f} m {start_x + usable_w:.2f} {fy + 11:.2f} l S")
            p_ops.append(f"BT /F1 7.5 Tf 0.45 0.50 0.58 rg {start_x:.2f} {fy:.2f} Td ({footer_left}) Tj ET")
            pg_txt = f"Page {p_idx} of {total_pages}"
            pg_w = get_string_width(pg_txt, 7.5)
            p_ops.append(f"BT /F2 7.5 Tf 0.35 0.42 0.52 rg {start_x + usable_w - pg_w:.2f} {fy:.2f} Td ({escape_pdf_text(pg_txt)}) Tj ET")

        return builder.build()

    @classmethod
    def generate_admin_portfolio_pdf(
        cls,
        portfolio: Dict[str, Any],
        series_view: str = "daily",
    ) -> bytes:
        """
        Generates a clean, well-formatted A4 Landscape PDF report for the Admin Portfolio module.
        Includes:
        - Executive banner honoring BOT_DISPLAY_NAME, active period, Asia/Dhaka UTC+6 & 1:00 PM BST cutoff note
        - 6 KPI summary cards (GPC Listed USD, Coupon Listed USD, Combined Net USD, Total Paid BDT,
          Pending Payouts BDT, Net Balance Standing BDT)
        - Payment Method Breakdown table (bKash, Nagad, Rocket, Upay, CellFin, Bank, Binance)
        - Day-by-Day or Month-by-Month breakdown rows with automatic multi-page pagination
        """
        try:
            from config import get_bot_display_name
            bot_name = get_bot_display_name()
        except Exception:
            bot_name = "PlayOrderBot"

        builder = SimplePDFBuilder(
            page_width=841.89,
            page_height=595.28,
            margin_left=36.0,
            margin_right=36.0,
            margin_top=34.0,
            margin_bottom=38.0,
        )
        usable_w = builder.usable_width  # 769.89 pt
        start_x = builder.margin_left
        top_y = builder.page_height - builder.margin_top
        min_y = builder.margin_bottom + 16.0

        summary = portfolio.get("summary") or {}
        period_label = str(portfolio.get("period_label") or portfolio.get("period") or "This Month")
        gen_at = str(portfolio.get("generated_at") or get_bd_time_str())
        is_monthly = str(series_view or "").strip().lower() == "monthly" or str(portfolio.get("period") or "").lower() == "monthly"

        ops: List[str] = []
        builder.pages_ops.append(ops)

        def _new_page(section_Banner: str = "") -> Tuple[List[str], float]:
            new_ops: List[str] = []
            builder.pages_ops.append(new_ops)
            cy = top_y
            new_ops.append(f"0.11 0.19 0.34 rg {start_x:.2f} {cy - 24:.2f} {usable_w:.2f} 24 re f")
            hdr_txt = escape_pdf_text(f"{bot_name} - ADMIN PORTFOLIO REPORT ({period_label})")
            new_ops.append(f"BT /F2 10 Tf 1 1 1 rg {start_x + 10:.2f} {cy - 16:.2f} Td ({hdr_txt}) Tj ET")
            cy -= 34
            if section_Banner:
                stxt = escape_pdf_text(section_Banner)
                new_ops.append(f"BT /F2 10 Tf 0.12 0.20 0.35 rg {start_x:.2f} {cy - 10:.2f} Td ({stxt}) Tj ET")
                cy -= 18
            return new_ops, cy

        def _fit_text(raw_val: Any, max_w: float, font_size: float = 8.5) -> str:
            txt = str(raw_val if raw_val is not None else "")
            txt = txt.replace("৳", "BDT ").replace("—", "-").replace("–", "-")
            if get_string_width(txt, font_size) <= max_w:
                return txt
            trimmed = txt
            while len(trimmed) > 3 and get_string_width(trimmed + "...", font_size) > max_w:
                trimmed = trimmed[:-1]
            return trimmed + "..."

        def _draw_table_header(cur_ops: List[str], cy: float, cols: List[Tuple[str, float, str]]) -> float:
            row_h = 20.0
            cur_ops.append(f"0.16 0.25 0.42 rg {start_x:.2f} {cy - row_h:.2f} {usable_w:.2f} {row_h:.2f} re f")
            cx = start_x
            for col_title, cw, align in cols:
                safe_t = escape_pdf_text(_fit_text(col_title, cw - 10.0, 8.5))
                tw = get_string_width(col_title, 8.5)
                tx = (cx + cw - 6.0 - tw) if align == "right" else (cx + 6.0)
                tx = max(cx + 4.0, tx)
                cur_ops.append(f"BT /F2 8.5 Tf 1 1 1 rg {tx:.2f} {cy - 13.5:.2f} Td ({safe_t}) Tj ET")
                cx += cw
            return cy - row_h

        def _draw_table_row(
            cur_ops: List[str],
            cy: float,
            cols: List[Tuple[str, float, str]],
            values: List[str],
            row_idx: int,
            bold_cols: Tuple[int, ...] = (),
        ) -> float:
            row_h = 18.0
            if row_idx % 2 == 1:
                cur_ops.append(f"0.965 0.975 0.99 rg {start_x:.2f} {cy - row_h:.2f} {usable_w:.2f} {row_h:.2f} re f")
            cur_ops.append(f"0.86 0.89 0.93 RG 0.5 w {start_x:.2f} {cy - row_h:.2f} {usable_w:.2f} {row_h:.2f} re S")
            cx = start_x
            for i, ((_, cw, align), val) in enumerate(zip(cols, values)):
                fitted = _fit_text(val, cw - 10.0, 8.5)
                safe_v = escape_pdf_text(fitted)
                tw = get_string_width(fitted, 8.5)
                tx = (cx + cw - 6.0 - tw) if align == "right" else (cx + 6.0)
                tx = max(cx + 4.0, tx)
                font_ref = "/F2" if i in bold_cols else "/F1"
                cur_ops.append(f"BT {font_ref} 8.5 Tf 0.12 0.16 0.23 rg {tx:.2f} {cy - 12.5:.2f} Td ({safe_v}) Tj ET")
                cx += cw
            return cy - row_h

        # --- Page 1 Top Banner & Metadata ---
        y = top_y
        ops.append(f"0.11 0.19 0.34 rg {start_x:.2f} {y - 32:.2f} {usable_w:.2f} 32 re f")
        banner_title = escape_pdf_text(f"{bot_name} - ADMIN PORTFOLIO REPORT")
        ops.append(f"BT /F2 13 Tf 1 1 1 rg {start_x + 12:.2f} {y - 21:.2f} Td ({banner_title}) Tj ET")
        gen_txt = escape_pdf_text(f"Generated: {gen_at} BST")
        gen_w = get_string_width(f"Generated: {gen_at} BST", 8.5)
        ops.append(f"BT /F1 8.5 Tf 0.85 0.90 0.98 rg {start_x + usable_w - gen_w - 12:.2f} {y - 20:.2f} Td ({gen_txt}) Tj ET")
        y -= 40

        meta_line_1 = escape_pdf_text(
            f"Active Period: {period_label}   |   Timezone: Asia/Dhaka (UTC+06:00)   |   Order Cutoff: Dec 2, 2026 2:00 PM BST (14:00:00)"
        )
        ops.append(f"BT /F1 8.5 Tf 0.25 0.32 0.42 rg {start_x + 2:.2f} {y - 8:.2f} Td ({meta_line_1}) Tj ET")
        y -= 18

        # --- Section 1: 6 KPI Summary Cards (2 rows x 3 columns) ---
        kpi_cards = [
            (
                "GPC Listed Volume (USD)",
                f"${summary.get('gpc_usd', '0.00')}",
                f"{summary.get('gpc_count', 0)} active GPC  |  Reversed: {summary.get('gpc_refunded_count', 0)} (${summary.get('gpc_refunded_usd', '0.00')})",
            ),
            (
                "Coupon Listed Volume (USD)",
                f"${summary.get('coupon_usd', '0.00')}",
                f"{summary.get('coupon_count', 0)} active Coupon  |  Reversed: {summary.get('coupon_refunded_count', 0)} (${summary.get('coupon_refunded_usd', '0.00')})",
            ),
            (
                "Combined Net Volume (USD)",
                f"${summary.get('total_usd', '0.00')}",
                f"{summary.get('total_items_count', 0)} active items  |  Reversed: {summary.get('total_refunded_count', 0)} (${summary.get('total_refunded_usd', '0.00')})",
            ),
            (
                "Total Paid (Disbursed)",
                f"{summary.get('paid_bdt', '0.00')} BDT",
                f"{summary.get('paid_count', 0)} paid in period  |  All-Time: {summary.get('lifetime_paid_bdt', '0.00')} BDT",
            ),
            (
                "Pending Payouts",
                f"{summary.get('pending_payout_bdt', '0.00')} BDT",
                f"{summary.get('pending_payout_count', 0)} queued in FIFO  |  Period: {summary.get('period_pending_payout_bdt', '0.00')} BDT",
            ),
            (
                "Net Balance Standing",
                f"{summary.get('net_standing_bdt', '0.00')} BDT",
                f"User Wallets: {summary.get('available_user_balance_bdt', '0.00')} BDT  |  Recovery: {summary.get('outstanding_recovery_bdt', '0.00')} BDT",
            ),
        ]

        gap_x = 10.0
        gap_y = 8.0
        card_w = (usable_w - 2 * gap_x) / 3.0
        card_h = 46.0

        for idx, (c_label, c_val, c_sub) in enumerate(kpi_cards):
            r_idx = idx // 3
            c_idx = idx % 3
            cx = start_x + c_idx * (card_w + gap_x)
            cy_top = y - r_idx * (card_h + gap_y)
            cy_bot = cy_top - card_h

            ops.append(f"0.975 0.982 0.995 rg {cx:.2f} {cy_bot:.2f} {card_w:.2f} {card_h:.2f} re f")
            ops.append(f"0.82 0.86 0.92 RG 0.7 w {cx:.2f} {cy_bot:.2f} {card_w:.2f} {card_h:.2f} re S")

            lbl_s = escape_pdf_text(_fit_text(c_label, card_w - 16.0, 8.0))
            val_s = escape_pdf_text(_fit_text(c_val, card_w - 16.0, 12.0))
            sub_s = escape_pdf_text(_fit_text(c_sub, card_w - 16.0, 7.5))

            ops.append(f"BT /F2 8 Tf 0.30 0.38 0.50 rg {cx + 8:.2f} {cy_top - 13:.2f} Td ({lbl_s}) Tj ET")
            ops.append(f"BT /F2 12 Tf 0.08 0.13 0.22 rg {cx + 8:.2f} {cy_top - 28:.2f} Td ({val_s}) Tj ET")
            ops.append(f"BT /F1 7.5 Tf 0.38 0.45 0.55 rg {cx + 8:.2f} {cy_top - 40:.2f} Td ({sub_s}) Tj ET")

        y -= (2 * card_h + gap_y + 16.0)

        # --- Section 2: Payment Method Breakdown Table ---
        sec2_title = escape_pdf_text("Payment Method Breakdown (BDT Disbursements & Queue Obligations)")
        ops.append(f"BT /F2 10 Tf 0.11 0.19 0.34 rg {start_x:.2f} {y - 8:.2f} Td ({sec2_title}) Tj ET")
        y -= 14.0

        method_cols: List[Tuple[str, float, str]] = [
            ("Payment Method", 155.0, "left"),
            ("Paid Count", 95.0, "right"),
            ("Paid Disbursed (BDT)", 160.0, "right"),
            ("Pending Count", 105.0, "right"),
            ("Pending (BDT)", 145.0, "right"),
            ("Paid Share", usable_w - 660.0, "right"),
        ]
        y = _draw_table_header(ops, y, method_cols)

        methods = portfolio.get("method_breakdown") or []
        for m_idx, m in enumerate(methods):
            if y - 18.0 < min_y:
                ops, y = _new_page("Payment Method Breakdown (Continued)")
                y = _draw_table_header(ops, y, method_cols)
            pct_val = float(m.get("share_pct") or 0.0)
            m_vals = [
                str(m.get("method") or "Other"),
                str(m.get("paid_count", 0)),
                f"{m.get('paid_bdt', '0.00')} BDT",
                str(m.get("pending_count", 0)),
                f"{m.get('pending_bdt', '0.00')} BDT",
                f"{pct_val:.1f}%",
            ]
            y = _draw_table_row(ops, y, method_cols, m_vals, m_idx, bold_cols=(0, 2))

        y -= 16.0

        # --- Section 3: Period Breakdown Rows (Day-by-Day or Month-by-Month) ---
        series_rows = list(portfolio.get("monthly_rows") if is_monthly else portfolio.get("daily_rows") or [])
        series_rows.reverse()  # Newest first to match AdminPortfolioPage UI
        sec3_heading = (
            "Month-by-Month Portfolio Breakdown (USD Listed Volume & BDT Payouts)"
            if is_monthly
            else "Day-by-Day Portfolio Breakdown (USD Listed Volume & BDT Payouts)"
        )

        if y - 50.0 < min_y:
            ops, y = _new_page()

        ops.append(f"BT /F2 10 Tf 0.11 0.19 0.34 rg {start_x:.2f} {y - 8:.2f} Td ({escape_pdf_text(sec3_heading)}) Tj ET")
        y -= 14.0

        series_cols: List[Tuple[str, float, str]] = [
            ("Month" if is_monthly else "Date", 115.0, "left"),
            ("GPC (USD)", 100.0, "right"),
            ("Coupon (USD)", 100.0, "right"),
            ("Reversed (USD)", 105.0, "right"),
            ("Net Listed (USD)", 105.0, "right"),
            ("Paid Payouts (BDT)", 130.0, "right"),
            ("Pending (BDT)", usable_w - 655.0, "right"),
        ]
        y = _draw_table_header(ops, y, series_cols)

        if not series_rows:
            empty_msg = escape_pdf_text("No portfolio activity recorded in this time window.")
            ops.append(f"0.86 0.89 0.93 RG 0.5 w {start_x:.2f} {y - 22:.2f} {usable_w:.2f} 22 re S")
            ops.append(f"BT /F1 8.5 Tf 0.45 0.50 0.58 rg {start_x + 10:.2f} {y - 14:.2f} Td ({empty_msg}) Tj ET")
            y -= 22.0
        else:
            for r_idx, r in enumerate(series_rows):
                if y - 18.0 < min_y:
                    ops, y = _new_page(f"{sec3_heading} (Continued)")
                    y = _draw_table_header(ops, y, series_cols)

                date_lbl = str(r.get("label") if is_monthly else r.get("date") or "")
                gpc_cell = f"${r.get('gpc_usd', '0.00')} ({r.get('gpc_count', 0)})"
                cpn_cell = f"${r.get('coupon_usd', '0.00')} ({r.get('coupon_count', 0)})"
                rev_cnt = int(r.get("refunded_count") or 0)
                rev_cell = f"-${r.get('refunded_usd', '0.00')} ({rev_cnt})" if rev_cnt > 0 else "-"
                net_cell = f"${r.get('net_usd', '0.00')}"
                paid_cell = f"{r.get('paid_bdt', '0.00')} BDT ({r.get('paid_count', 0)})"
                pend_paisa = int(r.get("pending_paisa") or 0)
                pend_cell = f"{r.get('pending_bdt', '0.00')} BDT ({r.get('pending_count', 0)})" if pend_paisa > 0 else "-"

                y = _draw_table_row(
                    ops,
                    y,
                    series_cols,
                    [date_lbl, gpc_cell, cpn_cell, rev_cell, net_cell, paid_cell, pend_cell],
                    r_idx,
                    bold_cols=(0, 4, 5),
                )

        return builder.build()

