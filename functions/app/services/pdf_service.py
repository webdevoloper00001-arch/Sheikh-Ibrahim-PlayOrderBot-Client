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

        # FIFO Paid allocation tracking
        total_paid_paisa = int(kwargs.get("lifetime_paid_paisa") or 0)
        if not total_paid_paisa and kwargs.get("lifetime_stats"):
            total_paid_paisa = int(
                kwargs["lifetime_stats"].get("lifetime_paid_paisa")
                or kwargs["lifetime_stats"].get("paid_paisa")
                or 0
            )

        paid_order_keys = set()
        if total_paid_paisa > 0:
            sorted_by_date = sorted(
                displayed_orders,
                key=lambda x: str(x.get("created_at") or x.get("purchase_date") or x.get("id") or ""),
            )
            rem_paid = total_paid_paisa
            for ord_item in sorted_by_date:
                if rem_paid <= 0:
                    break
                fs_val = str(ord_item.get("financial_status") or "").upper()
                if fs_val == "REVERSED" or str(ord_item.get("status")).upper() == "REFUNDED":
                    continue
                rew = int(ord_item.get("reward_amount_minor") or ord_item.get("reward_amount_paisa") or 0)
                if rew <= 0 and (ord_item.get("rounded_amount") is not None or ord_item.get("amount") is not None):
                    try:
                        u_cnt = float(ord_item.get("rounded_amount") or ord_item.get("amount") or 1)
                        rew = int(u_cnt * 100)
                    except Exception:
                        rew = 100
                k = (ord_item.get("order_id_normalized") or ord_item.get("order_code") or ord_item.get("id") or "").strip()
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

            # Actual status display for verified orders: Available vs Paid
            oid_key = (o.get("order_id_normalized") or o.get("order_code") or o.get("id") or "").strip()
            st = str(o.get("submission_status") or "").strip()
            vs = str(o.get("verification_status") or "").strip()
            fs = str(o.get("financial_status") or "").strip()
            raw_s = str(o.get("status") or "").strip()
            payout_s = str(o.get("payout_status") or "").strip()

            is_order_paid = (
                bool(o.get("is_paid"))
                or bool(o.get("paid_at"))
                or fs.upper() == "PAID"
                or raw_s.upper() == "PAID"
                or payout_s.upper() == "PAID"
                or st.upper() in ("PAID", "COMPLETED")
                or oid_key in paid_order_keys
            )

            if is_order_paid:
                status_display = "Paid"
            elif raw_s.capitalize() == "Available":
                status_display = "Available"
            elif fs.upper() == "REVERSED" or raw_s.upper() == "REFUNDED":
                status_display = "Refunded"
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
        Generates All Payments Completed PDF Report:
        - Payment date/time (BD), Amount, Currency, Payment method, Transaction reference, Status
        """
        title = "PAYMENT HISTORY REPORT"
        now_bd = get_bd_time_str()
        meta = [
            f"User Name: {user_name}  |  Telegram ID: {telegram_id}",
            f"Report Generated: {now_bd}",
            f"Total Completed Payments: {len(payouts)}",
        ]
        headers = ["#", "Date (BD)", "Amount", "Currency", "Method", "Trx Reference", "Status"]
        col_widths = [25.0, 115.0, 65.0, 50.0, 75.0, 125.0, 60.0]

        rows = []
        for idx, p in enumerate(payouts, 1):
            pdate = get_bd_time_str(p.get("reviewed_at") or p.get("updated_at") or p.get("created_at"))
            amt = f"{p.get('amount_minor', 0) / 100:.2f}"
            meth = p.get("payment_method") or "bKash"
            pm_l = str(meth).strip().lower()
            is_binance = pm_l in ("binance", "binance_usdt", "binance_pay", "usdt") or "binance" in pm_l
            if is_binance:
                curr = p.get("payout_currency") or "USDT"
                usdt_val = p.get("payout_amount_usdt")
                if usdt_val is None:
                    raw_rate = p.get("conversion_rate")
                    if raw_rate is not None and float(raw_rate) > 0:
                        eff_rate = float(raw_rate)
                    else:
                        from config import get_binance_usdt_bdt_rate
                        eff_rate = float(get_binance_usdt_bdt_rate())
                    usdt_val = float(round((p.get("amount_minor", 0) / 100.0) / eff_rate, 2))
                amt = f"{usdt_val:.2f}"
            else:
                curr = p.get("currency") or "BDT"
            trx = p.get("payment_reference") or "N/A"
            status = p.get("status") or "PAID"
            rows.append([str(idx), str(pdate), amt, curr, str(meth), str(trx), str(status)])

        return cls._create_report(title, meta, headers, col_widths, rows)

