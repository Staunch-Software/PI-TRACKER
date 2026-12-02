"""Excel workbook builder for the Vessel/Purchase Manager -> Vendor Payment detail table."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import math
from typing import Literal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.schemas.pending_items import (
    VendorPaymentCurrencyTotal,
    VendorPaymentFleetTotals,
    VendorPaymentSummaryResponse,
    VendorPaymentVendorRow,
)

FleetKey = Literal["amns", "other"]

# Maps currency codes to the exact UI pill background & foreground hex colors from PendingItems.css
_CURRENCY_STYLE_MAP: dict[str, tuple[str, str]] = {
    "USD": ("DBEAFE", "1D4ED8"),
    "EUR": ("EDE9FE", "6D28D9"),
    "INR": ("FEF3C7", "B45309"),
    "AED": ("CCFBF1", "0F766E"),
    "SGD": ("FCE7F3", "BE185D"),
    "GBP": ("E0E7FF", "4338CA"),
    "JPY": ("CFFAFE", "0E7490"),
    "PHP": ("FFEDD5", "C2410C"),
    "AUD": ("ECFCCB", "3F6212"),
    "CAD": ("FEE2E2", "B91C1C"),
    "CHF": ("F1F5F9", "334155"),
    "NOK": ("E0F2FE", "0369A1"),
    "SEK": ("E0F2FE", "0369A1"),
    "DKK": ("E0F2FE", "0369A1"),
    "CNY": ("FAE8FF", "A21CAF"),
    "HKD": ("FAE8FF", "A21CAF"),
    "KRW": ("FAE8FF", "A21CAF"),
}

_CURRENCY_FALLBACK_PALETTE: tuple[tuple[str, str], ...] = (
    ("D1FAE5", "047857"),
    ("FEF9C3", "854D0E"),
    ("F3E8FF", "7E22CE"),
    ("FFE4E6", "BE123C"),
    ("F0F9FF", "0369A1"),
)

_COLUMN_WIDTHS: dict[int, float] = {
    1: 40,  # Vendor
    2: 12,  # Invoices
    3: 12,  # Currency
    4: 13,  # Paid -> Inv. Count
    5: 19,  # Paid -> Amount
    6: 13,  # Unpaid -> Inv. Count
    7: 19,  # Unpaid -> Amount
    8: 20,  # Overall -> Total Amount
    9: 14,  # Overall -> % Paid
}


def _currency_colors(currency: str) -> tuple[str, str]:
    code = (currency or "USD").strip().upper()
    if code in _CURRENCY_STYLE_MAP:
        return _CURRENCY_STYLE_MAP[code]
    h = 0
    for ch in code:
        h = (h * 31 + ord(ch)) % len(_CURRENCY_FALLBACK_PALETTE)
    return _CURRENCY_FALLBACK_PALETTE[h]


def _style_box(
    ws,
    min_col: int,
    min_row: int,
    max_col: int,
    max_row: int,
    *,
    fill: PatternFill | None = None,
    font: Font | None = None,
    alignment: Alignment | None = None,
    top: Side | None = None,
    bottom: Side | None = None,
    left: Side | None = None,
    right: Side | None = None,
    inner_h: Side | None = None,
    inner_v: Side | None = None,
) -> None:
    """Applies fill/font/alignment cleanly across a rectangular (possibly merged) cell range."""
    for r in range(min_row, max_row + 1):
        for c in range(min_col, max_col + 1):
            cell = ws.cell(row=r, column=c)
            if fill is not None:
                cell.fill = fill
            if font is not None:
                cell.font = font
            if alignment is not None:
                cell.alignment = alignment
            b_top = top if r == min_row else inner_h
            b_bot = bottom if r == max_row else inner_h
            b_left = left if c == min_col else inner_v
            b_right = right if c == max_col else inner_v
            if any((b_top, b_bot, b_left, b_right)):
                cell.border = Border(
                    top=b_top or Side(style=None),
                    bottom=b_bot or Side(style=None),
                    left=b_left or Side(style=None),
                    right=b_right or Side(style=None),
                )


def _primary_currency_total(
    vendor: VendorPaymentVendorRow,
    currency_filter: str | None,
) -> VendorPaymentCurrencyTotal | None:
    if currency_filter:
        for ct in vendor.currency_totals:
            if ct.currency == currency_filter:
                return ct
    if vendor.primary_currency:
        for ct in vendor.currency_totals:
            if ct.currency == vendor.primary_currency:
                return ct
    return vendor.currency_totals[0] if vendor.currency_totals else None


def filter_and_sort_vendor_payment(
    summary: VendorPaymentSummaryResponse,
    *,
    search: str | None = None,
    status_filter: str = "all",
    currency_filter: str | None = None,
    sort_by: str = "invoiceCount",
    sort_dir: str = "desc",
) -> tuple[list[VendorPaymentVendorRow], VendorPaymentFleetTotals, bool]:
    """Mirrors VendorPaymentPage's client-side filter, sort, and totals calculation."""
    q = (search or "").strip().casefold()
    curr = currency_filter.strip().upper() if currency_filter and currency_filter.strip() else None

    base_matched = [
        v
        for v in summary.vendors
        if (not q or q in v.vendor_name.casefold())
        and (not curr or any(ct.currency == curr for ct in v.currency_totals))
    ]

    if status_filter == "unpaid":
        filtered = [v for v in base_matched if v.unpaid_invoice_count > 0]
    elif status_filter == "paid":
        filtered = [v for v in base_matched if v.unpaid_invoice_count == 0 and v.paid_invoice_count > 0]
    else:
        filtered = list(base_matched)

    reverse = sort_dir == "desc"
    if sort_by == "vendorName":
        filtered.sort(key=lambda v: v.vendor_name.casefold(), reverse=reverse)
    else:
        # Match VendorPaymentPage tie-break: primary sort column in sort_dir, ties broken A-Z.
        filtered.sort(key=lambda v: v.vendor_name.casefold())
        if sort_by in ("invoiceCount", "paidInvoiceCount", "unpaidInvoiceCount"):
            attr_map = {
                "invoiceCount": "invoice_count",
                "paidInvoiceCount": "paid_invoice_count",
                "unpaidInvoiceCount": "unpaid_invoice_count",
            }
            attr = attr_map[sort_by]
            filtered.sort(key=lambda v: getattr(v, attr), reverse=reverse)
        elif sort_by == "paidPercent":
            filtered.sort(key=lambda v: float(v.paid_percent or 0.0), reverse=reverse)
        else:
            amt_attr = {
                "paidAmount": "paid_amount",
                "unpaidAmount": "unpaid_amount",
                "totalAmount": "total_amount",
            }[sort_by]

            def _amt_key(v: VendorPaymentVendorRow) -> Decimal:
                ct = _primary_currency_total(v, curr)
                return getattr(ct, amt_attr) if ct else Decimal("0")

            filtered.sort(key=_amt_key, reverse=reverse)

    is_filtered = bool(q) or status_filter != "all" or curr is not None
    if not is_filtered:
        return filtered, summary.totals, False

    inv_cnt = sum(v.invoice_count for v in filtered)
    paid_cnt = sum(v.paid_invoice_count for v in filtered)
    unpaid_cnt = sum(v.unpaid_invoice_count for v in filtered)
    by_curr: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for v in filtered:
        for ct in v.currency_totals:
            if curr and ct.currency != curr:
                continue
            by_curr[ct.currency][0] += ct.paid_amount
            by_curr[ct.currency][1] += ct.unpaid_amount

    curr_totals = [
        VendorPaymentCurrencyTotal(
            currency=c,
            paid_amount=paid_amt,
            unpaid_amount=unpaid_amt,
            total_amount=paid_amt + unpaid_amt,
        )
        for c, (paid_amt, unpaid_amt) in sorted(by_curr.items())
    ]

    totals = VendorPaymentFleetTotals(
        vendor_count=len(filtered),
        invoice_count=inv_cnt,
        paid_invoice_count=paid_cnt,
        unpaid_invoice_count=unpaid_cnt,
        currency_totals=curr_totals,
    )
    return filtered, totals, True


def _populate_vendor_payment_sheet(
    ws,
    summary: VendorPaymentSummaryResponse,
    *,
    search: str | None = None,
    status_filter: str = "all",
    currency_filter: str | None = None,
    sort_by: str = "invoiceCount",
    sort_dir: str = "desc",
) -> None:
    vendors, totals, is_filtered = filter_and_sort_vendor_payment(
        summary,
        search=search,
        status_filter=status_filter,
        currency_filter=currency_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    curr = currency_filter.strip().upper() if currency_filter and currency_filter.strip() else None
    fleet_label = "AMNS Vessels" if summary.fleet == "amns" else "Other Vessels"
    total_cols = 9

    ws.views.sheetView[0].showGridLines = True
    for col_idx, width in _COLUMN_WIDTHS.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # Borders & Alignments
    side_thin = Side(style="thin", color="E2E8F0")
    side_sub_rule = Side(style="thin", color="E9EEF5")
    side_group_sep = Side(style="thin", color="CBD5E1")
    side_vendor_bottom = Side(style="thin", color="94A3B8")
    side_hdr_paid = Side(style="medium", color="10B981")
    side_hdr_unpaid = Side(style="medium", color="EF4444")
    side_hdr_overall = Side(style="medium", color="0284C7")
    side_hdr_slate = Side(style="medium", color="334155")
    side_footer_top = Side(style="medium", color="64748B")

    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center")

    # ── Row 1: Executive Title Banner ──
    banner_hex = "0F4C81" if summary.fleet == "amns" else "1E3A8A"
    banner_title = f"{fleet_label.upper()} — VENDOR PAYMENT LEDGER"
    if curr:
        banner_title += f"  ({curr})"
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws.row_dimensions[1].height = 34
    ws.cell(row=1, column=1, value=banner_title)
    _style_box(
        ws, 1, 1, total_cols, 1,
        fill=PatternFill("solid", fgColor=banner_hex),
        font=Font(name="Calibri", size=13.5, bold=True, color="FFFFFFFF"),
        alignment=align_center,
    )

    # ── Row 2: Subtitle & Filter Telemetry Strip ──
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    ws.row_dimensions[2].height = 20
    generated_at = datetime.now().strftime("%d %b %Y %H:%M")
    filter_bits = []
    if status_filter == "unpaid":
        filter_bits.append("Status: Unpaid Due")
    elif status_filter == "paid":
        filter_bits.append("Status: Fully Paid")
    if curr:
        filter_bits.append(f"Currency: {curr}")
    if search and search.strip():
        filter_bits.append(f"Search: '{search.strip()}'")
    filter_summary = f"   |   {' · '.join(filter_bits)}" if filter_bits else ""
    subtitle = (
        f"Generated {generated_at}   |   Vendors: {len(vendors)}   |   "
        f"Total Inv: {totals.invoice_count}   |   Paid Inv: {totals.paid_invoice_count}   |   "
        f"Unpaid Inv: {totals.unpaid_invoice_count}{filter_summary}"
    )
    ws.cell(row=2, column=1, value=subtitle)
    _style_box(
        ws, 1, 2, total_cols, 2,
        fill=PatternFill("solid", fgColor="F1F5F9"),
        font=Font(name="Calibri", size=9.5, italic=True, color="FF475569"),
        alignment=align_center,
        bottom=side_group_sep,
    )

    # ── Row 3: Subtle Breathing Spacer ──
    ws.row_dimensions[3].height = 7

    # ── Rows 4–5: Modern Colored Two-Tier Table Header (Mirrors .vendor-payment-table thead) ──
    ws.row_dimensions[4].height = 24
    ws.row_dimensions[5].height = 22

    # Identity merged columns: Vendor (A4:A5), Invoices (B4:B5), Currency (C4:C5)
    fill_slate_hdr = PatternFill("solid", fgColor="1E293B")
    font_hdr_white = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
    single_headers = [(1, "VENDOR", align_left), (2, "INVOICES", align_center), (3, "CURRENCY", align_center)]
    for col_idx, title, al in single_headers:
        ws.merge_cells(start_row=4, start_column=col_idx, end_row=5, end_column=col_idx)
        ws.cell(row=4, column=col_idx, value=title)
        _style_box(
            ws, col_idx, 4, col_idx, 5,
            fill=fill_slate_hdr,
            font=font_hdr_white,
            alignment=al,
            top=side_hdr_slate,
            bottom=side_hdr_slate,
            left=Side(style="thin", color="334155") if col_idx > 1 else None,
            right=side_group_sep if col_idx == 3 else Side(style="thin", color="334155"),
        )

    # Group Headers Row 4: PAID (D4:E4), UNPAID (F4:G4), OVERALL (H4:I4)
    group_specs = [
        (4, 5, "●  PAID", "047857", side_hdr_paid, side_group_sep),
        (6, 7, "●  UNPAID", "B91C1C", side_hdr_unpaid, side_group_sep),
        (8, 9, "●  OVERALL", "0F4C81", side_hdr_overall, None),
    ]
    for c_start, c_end, label, bg_hex, accent_side, r_border in group_specs:
        ws.merge_cells(start_row=4, start_column=c_start, end_row=4, end_column=c_end)
        ws.cell(row=4, column=c_start, value=label)
        _style_box(
            ws, c_start, 4, c_end, 4,
            fill=PatternFill("solid", fgColor=bg_hex),
            font=Font(name="Calibri", size=10.5, bold=True, color="FFFFFFFF"),
            alignment=align_center,
            top=accent_side,
            bottom=accent_side,
            right=r_border,
        )

    # Sub-Headers Row 5 (Soft Colored Tints + Accent Bottom Borders)
    sub_specs = [
        (4, "INV. COUNT", "ECFDF5", "065F46", align_center, side_hdr_paid, side_sub_rule),
        (5, "AMOUNT", "ECFDF5", "065F46", align_right, side_hdr_paid, side_group_sep),
        (6, "INV. COUNT", "FEF2F2", "991B1B", align_center, side_hdr_unpaid, side_sub_rule),
        (7, "AMOUNT", "FEF2F2", "991B1B", align_right, side_hdr_unpaid, side_group_sep),
        (8, "TOTAL AMOUNT", "EFF6FF", "0F4C81", align_right, side_hdr_overall, side_sub_rule),
        (9, "% PAID", "EFF6FF", "0F4C81", align_center, side_hdr_overall, None),
    ]
    for col_idx, label, bg_hex, fg_hex, al, bot_side, right_side in sub_specs:
        c = ws.cell(row=5, column=col_idx, value=label)
        c.fill = PatternFill("solid", fgColor=bg_hex)
        c.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{fg_hex}")
        c.alignment = al
        c.border = Border(bottom=bot_side, right=right_side or Side(style=None))

    # ── Data Rows (Row 6+) ──
    curr_row = 6
    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_alt = PatternFill("solid", fgColor="F4F7FB")
    fill_paid_badge = PatternFill("solid", fgColor="ECFDF5")
    fill_unpaid_badge = PatternFill("solid", fgColor="FEF2F2")
    fill_pct_full = PatternFill("solid", fgColor="DCFCE7")
    fill_pct_partial = PatternFill("solid", fgColor="E0F2FE")
    fill_pct_none = PatternFill("solid", fgColor="F1F5F9")

    font_vendor = Font(name="Calibri", size=10.5, bold=True, color="FF0F172A")
    font_inv_total = Font(name="Calibri", size=10.5, bold=True, color="FF0F172A")
    font_paid_badge = Font(name="Calibri", size=10, bold=True, color="FF047857")
    font_unpaid_badge = Font(name="Calibri", size=10, bold=True, color="FFDC2626")
    font_zero_muted = Font(name="Calibri", size=10, bold=False, color="FF94A3B8")
    font_paid_amt = Font(name="Calibri", size=10, bold=True, color="FF047857")
    font_unpaid_amt = Font(name="Calibri", size=10, bold=True, color="FFDC2626")
    font_total_amt = Font(name="Calibri", size=10, bold=True, color="FF0F172A")
    font_pct_full = Font(name="Calibri", size=10, bold=True, color="FF047857")
    font_pct_partial = Font(name="Calibri", size=10, bold=True, color="FF0369A1")
    font_pct_none = Font(name="Calibri", size=10, bold=True, color="FF64748B")

    def _pct_style(pct_int: int) -> tuple[PatternFill, Font]:
        if pct_int >= 100:
            return fill_pct_full, font_pct_full
        if pct_int > 0:
            return fill_pct_partial, font_pct_partial
        return fill_pct_none, font_pct_none

    def _write_amount_cell(row_idx: int, col_idx: int, amount: Decimal, font: Font, bg: PatternFill, right_side: Side | None, bot_side: Side) -> None:
        val = float(amount or 0)
        cell = ws.cell(row=row_idx, column=col_idx)
        cell.fill = bg
        if val == 0:
            cell.value = "—"
            cell.font = font_zero_muted
            cell.alignment = align_right
        else:
            cell.value = val
            cell.font = font
            cell.alignment = align_right
            cell.number_format = "#,##0.00"
        cell.border = Border(bottom=bot_side, right=right_side or Side(style=None))

    if not vendors:
        ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=total_cols)
        ws.row_dimensions[curr_row].height = 28
        ws.cell(row=curr_row, column=1, value="No vendors match the selected filters.")
        _style_box(
            ws, 1, curr_row, total_cols, curr_row,
            fill=fill_white,
            font=Font(name="Calibri", size=10.5, italic=True, color="FF64748B"),
            alignment=align_center,
            top=side_thin,
            bottom=side_vendor_bottom,
        )
        curr_row += 1
    else:
        for v_idx, vendor in enumerate(vendors):
            currencies = [
                ct for ct in vendor.currency_totals if (not curr or ct.currency == curr)
            ]
            span = max(1, len(currencies))
            start_r = curr_row
            end_r = curr_row + span - 1
            group_bg = fill_alt if v_idx % 2 == 1 else fill_white

            est_lines = max(1, math.ceil(len(vendor.vendor_name) / 34))
            per_row_height = max(22.0, (est_lines * 15.0 + 6.0) / span)
            for r in range(start_r, end_r + 1):
                ws.row_dimensions[r].height = per_row_height

            # Merged / Spanned Vendor Columns (Vendor, Invoices, Paid Inv. Count, Unpaid Inv. Count)
            if span > 1:
                ws.merge_cells(start_row=start_r, start_column=1, end_row=end_r, end_column=1)
                ws.merge_cells(start_row=start_r, start_column=2, end_row=end_r, end_column=2)
                ws.merge_cells(start_row=start_r, start_column=4, end_row=end_r, end_column=4)
                ws.merge_cells(start_row=start_r, start_column=6, end_row=end_r, end_column=6)

            ws.cell(row=start_r, column=1, value=vendor.vendor_name)
            _style_box(
                ws, 1, start_r, 1, end_r,
                fill=group_bg,
                font=font_vendor,
                alignment=align_left,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )

            c_inv = ws.cell(row=start_r, column=2, value=vendor.invoice_count)
            c_inv.number_format = "#,##0"
            _style_box(
                ws, 2, start_r, 2, end_r,
                fill=group_bg,
                font=font_inv_total,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )

            c_paid_cnt = ws.cell(row=start_r, column=4, value=vendor.paid_invoice_count)
            c_paid_cnt.number_format = "#,##0"
            _style_box(
                ws, 4, start_r, 4, end_r,
                fill=fill_paid_badge if vendor.paid_invoice_count > 0 else group_bg,
                font=font_paid_badge if vendor.paid_invoice_count > 0 else font_zero_muted,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )

            c_unpaid_cnt = ws.cell(row=start_r, column=6, value=vendor.unpaid_invoice_count)
            c_unpaid_cnt.number_format = "#,##0"
            _style_box(
                ws, 6, start_r, 6, end_r,
                fill=fill_unpaid_badge if vendor.unpaid_invoice_count > 0 else group_bg,
                font=font_unpaid_badge if vendor.unpaid_invoice_count > 0 else font_zero_muted,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )

            # Per-Currency Sub-Rows (Currency, Paid Amount, Unpaid Amount, Total Amount, % Paid)
            if not currencies:
                r = start_r
                bot = side_vendor_bottom
                c_curr = ws.cell(row=r, column=3, value="—")
                c_curr.fill = group_bg
                c_curr.font = font_zero_muted
                c_curr.alignment = align_center
                c_curr.border = Border(bottom=bot, right=side_group_sep)
                _write_amount_cell(r, 5, Decimal("0"), font_paid_amt, group_bg, side_group_sep, bot)
                _write_amount_cell(r, 7, Decimal("0"), font_unpaid_amt, group_bg, side_group_sep, bot)
                _write_amount_cell(r, 8, Decimal("0"), font_total_amt, group_bg, side_sub_rule, bot)
                c_pct = ws.cell(row=r, column=9, value=0)
                c_pct.number_format = "0%"
                c_pct.fill = fill_pct_none
                c_pct.font = font_pct_none
                c_pct.alignment = align_center
                c_pct.border = Border(bottom=bot)
            else:
                for ct_idx, ct in enumerate(currencies):
                    r = start_r + ct_idx
                    bot = side_vendor_bottom if ct_idx == span - 1 else side_sub_rule

                    curr_bg_hex, curr_fg_hex = _currency_colors(ct.currency)
                    c_curr = ws.cell(row=r, column=3, value=ct.currency)
                    c_curr.fill = PatternFill("solid", fgColor=curr_bg_hex)
                    c_curr.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{curr_fg_hex}")
                    c_curr.alignment = align_center
                    c_curr.border = Border(bottom=bot, right=side_group_sep)

                    _write_amount_cell(r, 5, ct.paid_amount, font_paid_amt, group_bg, side_group_sep, bot)
                    _write_amount_cell(r, 7, ct.unpaid_amount, font_unpaid_amt, group_bg, side_group_sep, bot)
                    _write_amount_cell(r, 8, ct.total_amount, font_total_amt, group_bg, side_sub_rule, bot)

                    pct_int = round(float(ct.paid_amount / ct.total_amount * 100)) if ct.total_amount else 0
                    pct_fill, pct_font = _pct_style(pct_int)
                    c_pct = ws.cell(row=r, column=9, value=pct_int / 100.0)
                    c_pct.number_format = "0%"
                    c_pct.fill = pct_fill
                    c_pct.font = pct_font
                    c_pct.alignment = align_center
                    c_pct.border = Border(bottom=bot)

            curr_row = end_r + 1

    # ── Footer Totals Block (Grand Total / Filtered Total) ──
    footer_span = len(totals.currency_totals)
    if footer_span > 0:
        f_start = curr_row
        f_end = curr_row + footer_span - 1
        fill_footer = PatternFill("solid", fgColor="E2E8F0")
        font_footer_title = Font(name="Calibri", size=10.5, bold=True, color="FF0F172A")
        side_dashed_inner = Side(style="dashed", color="CBD5E1")
        side_footer_bottom = Side(style="medium", color="0F4C81")

        for r in range(f_start, f_end + 1):
            ws.row_dimensions[r].height = 24

        if footer_span > 1:
            ws.merge_cells(start_row=f_start, start_column=1, end_row=f_end, end_column=1)
            ws.merge_cells(start_row=f_start, start_column=2, end_row=f_end, end_column=2)
            ws.merge_cells(start_row=f_start, start_column=4, end_row=f_end, end_column=4)
            ws.merge_cells(start_row=f_start, start_column=6, end_row=f_end, end_column=6)

        ws.cell(row=f_start, column=1, value="FILTERED TOTAL" if is_filtered else "GRAND TOTAL")
        _style_box(
            ws, 1, f_start, 1, f_end,
            fill=fill_footer,
            font=font_footer_title,
            alignment=align_left,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )

        f_inv = ws.cell(row=f_start, column=2, value=totals.invoice_count)
        f_inv.number_format = "#,##0"
        _style_box(
            ws, 2, f_start, 2, f_end,
            fill=fill_footer,
            font=font_footer_title,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )

        f_paid_cnt = ws.cell(row=f_start, column=4, value=totals.paid_invoice_count)
        f_paid_cnt.number_format = "#,##0"
        _style_box(
            ws, 4, f_start, 4, f_end,
            fill=fill_paid_badge,
            font=font_paid_badge,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )

        f_unpaid_cnt = ws.cell(row=f_start, column=6, value=totals.unpaid_invoice_count)
        f_unpaid_cnt.number_format = "#,##0"
        _style_box(
            ws, 6, f_start, 6, f_end,
            fill=fill_unpaid_badge,
            font=font_unpaid_badge,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )

        for idx, ct in enumerate(totals.currency_totals):
            r = f_start + idx
            top_b = side_footer_top if idx == 0 else side_dashed_inner
            bot_b = side_footer_bottom if idx == footer_span - 1 else side_dashed_inner

            curr_bg_hex, curr_fg_hex = _currency_colors(ct.currency)
            c_curr = ws.cell(row=r, column=3, value=ct.currency)
            c_curr.fill = PatternFill("solid", fgColor=curr_bg_hex)
            c_curr.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{curr_fg_hex}")
            c_curr.alignment = align_center
            c_curr.border = Border(top=top_b, bottom=bot_b, right=side_group_sep)

            for col_idx, amt, amt_font, r_side in (
                (5, ct.paid_amount, font_paid_amt, side_group_sep),
                (7, ct.unpaid_amount, font_unpaid_amt, side_group_sep),
                (8, ct.total_amount, font_total_amt, side_sub_rule),
            ):
                val = float(amt or 0)
                c = ws.cell(row=r, column=col_idx)
                c.fill = fill_footer
                c.alignment = align_right
                if val == 0:
                    c.value = "—"
                    c.font = font_zero_muted
                else:
                    c.value = val
                    c.font = amt_font
                    c.number_format = "#,##0.00"
                c.border = Border(top=top_b, bottom=bot_b, right=r_side)

            pct_int = round(float(ct.paid_amount / ct.total_amount * 100)) if ct.total_amount else 0
            pct_fill, pct_font = _pct_style(pct_int)
            c_pct = ws.cell(row=r, column=9, value=pct_int / 100.0)
            c_pct.number_format = "0%"
            c_pct.fill = pct_fill
            c_pct.font = pct_font
            c_pct.alignment = align_center
            c_pct.border = Border(top=top_b, bottom=bot_b)

    ws.freeze_panes = "A6"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def build_vendor_payment_workbook(
    summaries: list[VendorPaymentSummaryResponse],
    *,
    search: str | None = None,
    status_filter: str = "all",
    currency_filter: str | None = None,
    sort_by: str = "invoiceCount",
    sort_dir: str = "desc",
) -> Workbook:
    """Builds a styled .xlsx workbook containing one formatted sheet per requested fleet summary."""
    workbook = Workbook()
    for idx, summary in enumerate(summaries):
        sheet_title = "AMNS Vessels" if summary.fleet == "amns" else "Other Vessels"
        ws = workbook.active if idx == 0 else workbook.create_sheet(title=sheet_title)
        ws.title = sheet_title
        _populate_vendor_payment_sheet(
            ws,
            summary,
            search=search,
            status_filter=status_filter,
            currency_filter=currency_filter,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
    return workbook
