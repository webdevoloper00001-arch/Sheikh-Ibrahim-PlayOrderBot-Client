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


def escape_pdf_text(text: Any) -> str:
    """Sanitizes and escapes text for PDF Type 1 literal strings."""
    if text is None:
        return ""
    s = str(text)
    # Remove non-ASCII characters or translate common symbols
    s = s.replace("৳", " BDT").replace("•", "-").replace("—", "-").replace("–", "-")
    # Clean control chars
    s = re.sub(r"[\r\n\t]", " ", s)
    # PDF string escaping
    s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    # Keep printable ASCII only
    s = "".join(c if 32 <= ord(c) < 127 else "?" for c in s)
    return s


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
    'x': 500, 'y': 500, 'z': 500, '{': 334, '|': 260, '}': 334, '~': 584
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

    def __init__(self, page_width: float = 595.28, page_height: float = 841.89) -> None:
        self.page_width = page_width  # A4 standard
        self.page_height = page_height
        self.margin_left = 40.0
        self.margin_right = 40.0
        self.margin_top = 40.0
        self.margin_bottom = 40.0
        self.usable_width = page_width - self.margin_left - self.margin_right
        self.pages_ops: List[List[str]] = []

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

        # Fonts
        objects[font_normal_id] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        objects[font_bold_id] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"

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
            # Append footer to each page
            footer_text = escape_pdf_text(f"Page {idx + 1} of {total_pages} | Saim556 Official System")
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
    def filter_submitted_orders(cls, orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Filters submitted orders for the All Submitted Orders PDF:
        - Completely excludes pure REJECTED orders
        - Keeps ORDER_EXPIRED orders visible in the detail table
        """
        def _is_expired(o: Dict[str, Any]) -> bool:
            vs = (o.get("verification_status") or "").strip().upper()
            ss = (o.get("submission_status") or "").strip().upper()
            return vs == "ORDER_EXPIRED" or ss == "EXPIRED" or bool(o.get("is_expired"))

        def _is_rejected(o: Dict[str, Any]) -> bool:
            if _is_expired(o):
                return False
            vs = (o.get("verification_status") or "").strip().upper()
            ss = (o.get("submission_status") or "").strip().upper()
            return ss == "REJECTED" or vs == "REJECTED" or bool(o.get("is_rejected"))

        return [o for o in orders if not _is_rejected(o)]

    @classmethod
    def generate_all_orders_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        orders: List[Dict[str, Any]],
        lifetime_stats: Optional[Dict[str, int]] = None,
    ) -> bytes:
        """
        Generates All Submitted Orders PDF Report:
        - User name & Telegram ID
        - Report generation date/time (Bangladesh Time)
        - Columns: #, Order ID, Submitted Date (BD), Amount, Category, Reward (BDT), Status
        - Financial safety:
          - REJECTED orders: completely excluded from PDF and summaries
          - ORDER_EXPIRED orders: displayed in table, status 'EXPIRED', stored category shown only if verified, reward strictly 0.00 BDT, excluded from reward totals and eligible category counts
          - Zero/missing amount approved orders: marked '(Unverified)', strictly 0.00 BDT reward, excluded from reward totals
        - Permanent bottom section: "LIFETIME ORDER STATISTICS"
          - Total Lifetime GPC Orders
          - Total Lifetime Coupon Orders
          - Total Lifetime Eligible Orders (GPC + Coupon)
        """
        title = "ALL SUBMITTED ORDERS REPORT"
        now_bd = get_bd_time_str()

        def _is_expired(o: Dict[str, Any]) -> bool:
            vs = (o.get("verification_status") or "").strip().upper()
            ss = (o.get("submission_status") or "").strip().upper()
            return vs == "ORDER_EXPIRED" or ss == "EXPIRED" or bool(o.get("is_expired"))

        def _is_category_verified(o: Dict[str, Any]) -> bool:
            if "category_verified" in o:
                return bool(o["category_verified"])
            if "is_category_verified" in o:
                return bool(o["is_category_verified"])
            vs = (o.get("verification_status") or "").strip().upper()
            if vs in ("GOOGLE_API_CONFIRMED", "VERIFIED"):
                return True
            list_p = o.get("list_price")
            tot_p = o.get("total_price")
            cat_rate = o.get("category_rate")
            if list_p is not None and tot_p is not None and cat_rate is not None:
                try:
                    if Decimal(str(list_p)) > Decimal("0") and Decimal(str(tot_p)) >= Decimal("0"):
                        return True
                except Exception:
                    pass
            return False

        # Exclude REJECTED orders only; keep ORDER_EXPIRED orders in detail table
        displayed_orders = cls.filter_submitted_orders(orders)

        total_displayed = len(displayed_orders)
        total_eligible_gpc = 0
        total_eligible_coupon = 0
        total_expired = 0
        total_gpc_reward = Decimal("0.00")
        total_coupon_reward = Decimal("0.00")

        rows = []
        headers = ["#", "Order ID", "Submitted Date (BD)", "Amount", "Category", "Reward (BDT)", "Status"]
        col_widths = [18.0, 130.0, 115.0, 42.0, 48.0, 64.0, 98.0]

        for idx, o in enumerate(displayed_orders, 1):
            oid = o.get("order_id_normalized") or o.get("order_code") or "N/A"
            sub_date = get_bd_time_str(o.get("created_at") or o.get("purchase_date"))

            # Extract amount (USD)
            amt_val = o.get("rounded_amount") if o.get("rounded_amount") is not None else o.get("list_price")
            try:
                amt = Decimal(str(amt_val)) if amt_val is not None else Decimal("0")
            except Exception:
                amt = Decimal("0")
            amt_str = f"{amt:.2f}"

            # Category classification
            cat_raw = (o.get("item_type") or o.get("category") or "GPC").strip()
            cat_clean = "Coupon" if cat_raw.lower() == "coupon" else "GPC"

            if _is_expired(o):
                total_expired += 1
                # Expired orders strictly yield 0.00 BDT reward and do NOT inflate eligible counts or reward totals
                order_reward = Decimal("0.00")
                status_display = "EXPIRED"
                # Display stored category only if verified
                cat_display = cat_clean if _is_category_verified(o) else "N/A"
            else:
                # Active / approved orders
                status_raw = (o.get("submission_status") or "APPROVED").strip()
                is_financially_unverified = (
                    amt <= Decimal("0")
                    or o.get("financial_status") == "NOT_ELIGIBLE"
                )

                if is_financially_unverified:
                    order_reward = Decimal("0.00")
                    status_display = f"{status_raw} (Unverified)" if status_raw else "UNVERIFIED"
                else:
                    if o.get("reward_amount_minor") is not None and int(o.get("reward_amount_minor", 0)) > 0:
                        order_reward = Decimal(str(o["reward_amount_minor"])) / Decimal("100")
                    else:
                        rate = Decimal("60") if cat_clean == "Coupon" else Decimal("75")
                        order_reward = amt * rate

                    if cat_clean == "GPC":
                        total_gpc_reward += order_reward
                    else:
                        total_coupon_reward += order_reward
                    status_display = status_raw

                # Only non-expired eligible orders count towards eligible GPC/Coupon totals
                if cat_clean == "GPC":
                    total_eligible_gpc += 1
                else:
                    total_eligible_coupon += 1

                cat_display = cat_clean

            reward_str = f"{order_reward:.2f}"
            rows.append([str(idx), str(oid), str(sub_date), amt_str, cat_display, reward_str, status_display])

        combined_reward = total_gpc_reward + total_coupon_reward
        total_eligible = total_eligible_gpc + total_eligible_coupon

        meta = [
            f"User Name: {user_name}  |  Telegram ID: {telegram_id}",
            f"Report Generated: {now_bd}",
        ]

        # Lifetime Order Statistics
        if lifetime_stats is not None:
            lt_gpc = int(lifetime_stats.get("gpc", 0))
            lt_coupon = int(lifetime_stats.get("coupon", 0))
            lt_eligible = int(lifetime_stats.get("eligible", lt_gpc + lt_coupon))
        else:
            seen_ids = set()
            lt_gpc = 0
            lt_coupon = 0
            for o in orders:
                oid_k = (o.get("order_id_normalized") or o.get("order_code") or "").strip()
                if not oid_k or oid_k in seen_ids:
                    continue
                seen_ids.add(oid_k)
                st = (o.get("submission_status") or "").strip().upper()
                vs = (o.get("verification_status") or "").strip().upper()
                fs = (o.get("financial_status") or "").strip().upper()
                if (
                    st in ("REJECTED", "REFUNDED")
                    or vs in ("REJECTED", "ORDER_EXPIRED")
                    or fs in ("REVERSED", "NOT_ELIGIBLE")
                    or o.get("is_rejected")
                    or o.get("is_expired")
                ):
                    continue
                ct = (o.get("item_type") or o.get("category") or "").strip().upper()
                if ct == "GPC":
                    lt_gpc += 1
                elif ct == "COUPON":
                    lt_coupon += 1
            lt_eligible = lt_gpc + lt_coupon

        footer_section = {
            "title": "LIFETIME ORDER STATISTICS",
            "lines": [
                f"Total Lifetime GPC Orders: {lt_gpc}",
                f"Total Lifetime Coupon Orders: {lt_coupon}",
                f"Total Lifetime Eligible Orders (GPC + Coupon): {lt_eligible}",
            ],
        }

        return cls._create_report(title, meta, headers, col_widths, rows, footer_section=footer_section)

    @classmethod
    def generate_refunded_orders_pdf(
        cls,
        user_name: str,
        telegram_id: int,
        orders: List[Dict[str, Any]],
    ) -> bytes:
        """
        Generates Refunded Orders PDF Report:
        - Refunded Order IDs, Original category, Original reward amount, Refund date, Refund status
        """
        title = "REFUNDED ORDERS REPORT"
        now_bd = get_bd_time_str()
        meta = [
            f"User Name: {user_name}  |  Telegram ID: {telegram_id}",
            f"Report Generated: {now_bd}",
            f"Total Refunded Orders: {len(orders)}",
        ]
        headers = ["#", "Refunded Order ID", "Category", "Original Reward", "Refund Date (BD)", "Status"]
        col_widths = [25.0, 175.0, 65.0, 85.0, 100.0, 65.0]

        rows = []
        for idx, o in enumerate(orders, 1):
            oid = o.get("order_id_normalized") or o.get("order_code") or "N/A"
            cat = o.get("item_type") or "GPC"
            rew_minor = o.get("reward_amount_minor", 0)
            rew_str = f"{rew_minor / 100:.2f} BDT"
            ref_date = get_bd_time_str(o.get("updated_at") or o.get("reviewed_at"))
            status = "REFUNDED"
            rows.append([str(idx), str(oid), str(cat), rew_str, str(ref_date), status])

        return cls._create_report(title, meta, headers, col_widths, rows)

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
            is_binance = str(meth).strip().lower() == "binance"
            if is_binance:
                curr = p.get("payout_currency") or "USDT"
                usdt_val = p.get("payout_amount_usdt")
                if usdt_val is None:
                    usdt_val = float(round((p.get("amount_minor", 0) / 100.0) / 129.0, 2))
                amt = f"{usdt_val:.2f}"
            else:
                curr = p.get("currency") or "BDT"
            trx = p.get("payment_reference") or "N/A"
            status = p.get("status") or "PAID"
            rows.append([str(idx), str(pdate), amt, curr, str(meth), str(trx), str(status)])

        return cls._create_report(title, meta, headers, col_widths, rows)

