"""Excel workbook builder for the Vessel/Purchase Manager -> Vendor Payment detail table.

Generates an interactive multi-sheet Excel workbook mirroring VendorPaymentPage's Detailed Ledger:
  - Ledger summary sheet(s) (`AMNS Vessels`, `Other Vessels`) matching the exact 2-tier colored UI table
  - Drill-down invoice detail sheets grouped into dedicated Vendor cards (`All Invoices`, `Paid`, `Unpaid`)
  - Clickable hyperlinks on vendor names, invoice counts, paid/unpaid counts & amounts, and grand totals
  - 'Back to Ledger' navigation button on every detail sheet
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import math
from typing import Literal

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from app.schemas.pending_items import (
    VendorPaymentCurrencyTotal,
    VendorPaymentFleetTotals,
    VendorPaymentSummaryResponse,
    VendorPaymentVendorRow,
)

FleetKey = Literal["amns", "other"]


@dataclass(slots=True)
class VendorPaymentInvoiceItem:
    """Normalized invoice row used for both fleet aggregation and Excel invoice drill-down."""

    vendor_name: str
    invoice_no: str | None
    vendor_invoice_no: str | None
    vessel_name: str | None
    po_nos: str | None
    invoice_date: date | None
    currency: str
    amount: Decimal
    approval_status: str | None
    is_paid: bool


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

_LEDGER_COLUMN_WIDTHS: dict[int, float] = {
    1: 40,  # Vendor
    2: 16,  # Vendor Details
    3: 12,  # Invoices
    4: 12,  # Currency
    5: 13,  # Paid -> Inv. Count
    6: 19,  # Paid -> Amount (base currency)
    7: 18,  # Paid -> Amount (USD, all currencies)
    8: 13,  # Unpaid -> Inv. Count
    9: 19,  # Unpaid -> Amount (base currency)
    10: 18,  # Unpaid -> Amount (USD)
    11: 20,  # Overall -> Total Amount (base currency)
    12: 19,  # Overall -> Total Amount (USD)
    13: 14,  # Overall -> % Paid
}


def _vendor_details_cell_style(missing_count: int) -> tuple[PatternFill, Font]:
    if missing_count == 0:
        return PatternFill("solid", fgColor="ECFDF5"), Font(name="Calibri", size=10, bold=True, color="FF047857")
    return PatternFill("solid", fgColor="FFF7ED"), Font(name="Calibri", size=10, bold=True, color="FFC2410C")

_DETAIL_COLUMNS: tuple[tuple[str, float, str], ...] = (
    ("Sl No.", 9, "center"),
    ("Vessel", 22, "left"),
    ("Invoice No.", 19, "center"),
    ("Vendor Inv. No.", 22, "center"),
    ("PO No(s)", 22, "center"),
    ("Invoice Date", 15, "center"),
    ("Currency", 12, "center"),
    ("Amount", 18, "right"),
    ("Payment Status", 16, "center"),
)


def _currency_colors(currency: str) -> tuple[str, str]:
    code = (currency or "USD").strip().upper()
    if code in _CURRENCY_STYLE_MAP:
        return _CURRENCY_STYLE_MAP[code]
    h = 0
    for ch in code:
        h = (h * 31 + ord(ch)) % len(_CURRENCY_FALLBACK_PALETTE)
    return _CURRENCY_FALLBACK_PALETTE[h]


def _set_link(cell, sheet_name: str, target_coord: str = "A1", font: Font | None = None) -> None:
    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{sheet_name}'!{target_coord}")
    if font is not None:
        cell.font = font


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
        elif sort_by in ("paidUsd", "unpaidUsd", "totalUsd"):
            usd_attr = {"paidUsd": "paid_usd", "unpaidUsd": "unpaid_usd", "totalUsd": "total_usd"}[sort_by]
            filtered.sort(key=lambda v: getattr(v, usd_attr) or Decimal("0"), reverse=reverse)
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

    has_usd = any(v.total_usd is not None for v in filtered)
    totals = VendorPaymentFleetTotals(
        vendor_count=len(filtered),
        invoice_count=inv_cnt,
        paid_invoice_count=paid_cnt,
        unpaid_invoice_count=unpaid_cnt,
        currency_totals=curr_totals,
        paid_usd=sum((v.paid_usd or Decimal("0") for v in filtered), Decimal("0")) if has_usd else None,
        unpaid_usd=sum((v.unpaid_usd or Decimal("0") for v in filtered), Decimal("0")) if has_usd else None,
        total_usd=sum((v.total_usd or Decimal("0") for v in filtered), Decimal("0")) if has_usd else None,
        usd_missing_currencies=sorted({c for v in filtered for c in v.usd_missing_currencies}),
    )
    return filtered, totals, True


def _build_invoice_detail_sheet(
    ws,
    *,
    ledger_sheet_name: str,
    fleet_label: str,
    banner_title: str,
    banner_hex: str,
    vendors_order: list[VendorPaymentVendorRow],
    invoices_by_vendor: dict[str, list[VendorPaymentInvoiceItem]],
    currency_filter: str | None,
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """Builds a Vendor-grouped invoice detail sheet matching Pending Items' Vendor - All Details style."""
    num_cols = len(_DETAIL_COLUMNS)
    ws.views.sheetView[0].showGridLines = True

    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center")
    align_map = {"left": align_left, "center": align_center, "right": align_right}

    for col_idx, (_col_name, width, _al) in enumerate(_DETAIL_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    side_thin = Side(style="thin", color="E2E8F0")
    border_cell = Border(left=side_thin, right=side_thin, top=side_thin, bottom=side_thin)
    border_sub = Border(
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="medium", color="94A3B8"),
        left=side_thin,
        right=side_thin,
    )

    # Row 1: 'Back to Ledger' Button + Colored Title Banner
    ws.row_dimensions[1].height = 34
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
    btn_back = ws.cell(row=1, column=1, value=f"⟵ Back to {fleet_label}")
    font_back = Font(name="Calibri", size=10.5, bold=True, color="FFFFFFFF")
    _style_box(
        ws, 1, 1, 2, 1,
        fill=PatternFill("solid", fgColor="1E293B"),
        font=font_back,
        alignment=align_center,
        right=Side(style="medium", color="FFFFFF"),
    )
    _set_link(btn_back, ledger_sheet_name, "A1", font=font_back)

    ws.merge_cells(start_row=1, start_column=3, end_row=1, end_column=num_cols)
    ws.cell(row=1, column=3, value=banner_title)
    _style_box(
        ws, 3, 1, num_cols, 1,
        fill=PatternFill("solid", fgColor=banner_hex),
        font=Font(name="Calibri", size=13, bold=True, color="FFFFFFFF"),
        alignment=align_center,
    )

    # Count rendered invoices in this detail sheet
    rendered_vendors = [v for v in vendors_order if invoices_by_vendor.get(v.vendor_name)]
    total_inv_count = sum(len(invoices_by_vendor[v.vendor_name]) for v in rendered_vendors)

    # Row 2: Subtitle
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=num_cols)
    ws.row_dimensions[2].height = 20
    subtitle_txt = (
        f"{total_inv_count} invoice(s) across {len(rendered_vendors)} vendor(s)   |   "
        f"Organized into Vendor Invoice Blocks   |   Click '⟵ Back to {fleet_label}' in A1 anytime"
    )
    ws.cell(row=2, column=1, value=subtitle_txt)
    _style_box(
        ws, 1, 2, num_cols, 2,
        fill=PatternFill("solid", fgColor="F1F5F9"),
        font=Font(name="Calibri", size=9.5, italic=True, color="FF475569"),
        alignment=align_center,
        bottom=Side(style="thin", color="CBD5E1"),
    )

    ws.row_dimensions[3].height = 7

    vendor_block_map: dict[str, int] = {}
    vendor_curr_map: dict[tuple[str, str], int] = {}
    curr_r = 4

    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_zebra = PatternFill("solid", fgColor="F8FAFC")
    fill_sub = PatternFill("solid", fgColor="F1F5F9")
    fill_vendor_hdr = PatternFill("solid", fgColor="1E293B")
    fill_subhdr = PatternFill("solid", fgColor="334155")
    fill_paid_pill = PatternFill("solid", fgColor="ECFDF5")
    fill_unpaid_pill = PatternFill("solid", fgColor="FEF2F2")

    font_block_hdr = Font(name="Calibri", size=10.5, bold=True, color="FFFFFFFF")
    font_subhdr = Font(name="Calibri", size=9.5, bold=True, color="FFFFFFFF")
    font_data = Font(name="Calibri", size=10, color="FF334155")
    font_data_bold = Font(name="Calibri", size=10, bold=True, color="FF0F172A")
    font_paid = Font(name="Calibri", size=10, bold=True, color="FF047857")
    font_unpaid = Font(name="Calibri", size=10, bold=True, color="FFDC2626")
    font_sub = Font(name="Calibri", size=10, bold=True, color="FF0F172A")

    if not rendered_vendors:
        ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_cols)
        ws.row_dimensions[curr_r].height = 26
        ws.cell(row=curr_r, column=1, value="— No invoices match this view under the current filters —")
        _style_box(
            ws, 1, curr_r, num_cols, curr_r,
            fill=fill_white,
            font=Font(name="Calibri", size=10, italic=True, color="FF64748B"),
            alignment=align_center,
            top=side_thin,
            bottom=side_thin,
        )
        ws.freeze_panes = "A4"
        ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        return vendor_block_map, vendor_curr_map

    for vendor in rendered_vendors:
        v_name = vendor.vendor_name
        raw_items = list(invoices_by_vendor.get(v_name, []))
        # Order invoices cleanly by vendor's currency order (largest/primary currency first) then newest date
        curr_rank = {
            ct.currency: idx
            for idx, ct in enumerate(
                ct for ct in vendor.currency_totals if (not currency_filter or ct.currency == currency_filter)
            )
        }
        raw_items.sort(
            key=lambda itm: (
                curr_rank.get(itm.currency, 999),
                -(itm.invoice_date.toordinal() if itm.invoice_date else 0),
                itm.invoice_no or itm.vendor_invoice_no or "",
            )
        )

        vessels = sorted({itm.vessel_name.strip() for itm in raw_items if itm.vessel_name and itm.vessel_name.strip()})
        vessels_txt = ", ".join(vessels[:5]) + (f" (+{len(vessels) - 5} more)" if len(vessels) > 5 else "")
        vessels_txt = vessels_txt or "—"

        # 1. Prominent Vendor Card Banner (jump target for hyperlinks)
        ws.row_dimensions[curr_r].height = 26
        ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_cols)
        ws.cell(
            row=curr_r,
            column=1,
            value=f"  ■  {v_name}   |   {len(raw_items)} Invoice(s)   |   Vessels: {vessels_txt}",
        )
        _style_box(
            ws, 1, curr_r, num_cols, curr_r,
            fill=fill_vendor_hdr,
            font=font_block_hdr,
            alignment=align_left,
        )
        vendor_block_map[v_name] = curr_r
        curr_r += 1

        # 2. Mini Column Header Bar
        ws.row_dimensions[curr_r].height = 21
        for col_idx, (col_title, _w, _al) in enumerate(_DETAIL_COLUMNS, start=1):
            c = ws.cell(row=curr_r, column=col_idx, value=col_title)
            c.fill = fill_subhdr
            c.font = font_subhdr
            c.alignment = align_center
            c.border = border_cell
        curr_r += 1

        # 3. Invoice Data Rows
        curr_sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        for idx, itm in enumerate(raw_items, start=1):
            if (v_name, itm.currency) not in vendor_curr_map:
                # Jump slightly above (to the block header if first currency, else exact currency start)
                vendor_curr_map[(v_name, itm.currency)] = vendor_block_map[v_name] if idx == 1 else curr_r

            ws.row_dimensions[curr_r].height = 20
            row_bg = fill_white if idx % 2 != 0 else fill_zebra
            curr_bg_hex, curr_fg_hex = _currency_colors(itm.currency)
            curr_sums[itm.currency] += itm.amount or Decimal("0")

            inv_date_val = itm.invoice_date
            if isinstance(inv_date_val, datetime):
                inv_date_val = inv_date_val.date()

            cells_spec = [
                (1, idx, align_center, font_data_bold, row_bg, "#,##0"),
                (2, itm.vessel_name or "—", align_left, font_data_bold, row_bg, None),
                (3, itm.invoice_no or "—", align_center, font_data_bold, row_bg, None),
                (4, itm.vendor_invoice_no or "—", align_center, font_data, row_bg, None),
                (5, itm.po_nos or "—", align_center, font_data, row_bg, None),
                (
                    6,
                    inv_date_val if isinstance(inv_date_val, date) else "—",
                    align_center,
                    font_data,
                    row_bg,
                    "DD-MMM-YYYY" if isinstance(inv_date_val, date) else None,
                ),
                (
                    7,
                    itm.currency,
                    align_center,
                    Font(name="Calibri", size=9.5, bold=True, color=f"FF{curr_fg_hex}"),
                    PatternFill("solid", fgColor=curr_bg_hex),
                    None,
                ),
                (
                    8,
                    float(itm.amount or 0),
                    align_right,
                    font_paid if itm.is_paid else font_unpaid,
                    row_bg,
                    "#,##0.00",
                ),
                (
                    9,
                    "PAID" if itm.is_paid else "UNPAID",
                    align_center,
                    font_paid if itm.is_paid else font_unpaid,
                    fill_paid_pill if itm.is_paid else fill_unpaid_pill,
                    None,
                ),
            ]
            for col_idx, val, al, fnt, bg, num_fmt in cells_spec:
                c = ws.cell(row=curr_r, column=col_idx, value=val)
                c.alignment = al
                c.font = fnt
                c.fill = bg
                c.border = border_cell
                if num_fmt:
                    c.number_format = num_fmt
            curr_r += 1

        # 4. Vendor Subtotal Footer
        curr_breakdown = "  ·  ".join(
            f"{c}: {float(amt):,.2f}" for c, amt in sorted(curr_sums.items())
        )
        ws.row_dimensions[curr_r].height = 21
        ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=7)
        ws.cell(row=curr_r, column=1, value=f"   Subtotal {v_name}   |   {curr_breakdown}")
        _style_box(
            ws, 1, curr_r, 7, curr_r,
            fill=fill_sub,
            font=font_sub,
            alignment=align_left,
            top=border_sub.top,
            bottom=border_sub.bottom,
            left=border_sub.left,
            right=border_sub.right,
        )
        ws.merge_cells(start_row=curr_r, start_column=8, end_row=curr_r, end_column=9)
        ws.cell(row=curr_r, column=8, value=f"{len(raw_items)} invoice(s)")
        _style_box(
            ws, 8, curr_r, 9, curr_r,
            fill=fill_sub,
            font=font_sub,
            alignment=align_center,
            top=border_sub.top,
            bottom=border_sub.bottom,
            left=border_sub.left,
            right=border_sub.right,
        )
        curr_r += 1

        # Breathing room between vendor cards
        ws.row_dimensions[curr_r].height = 10
        curr_r += 1

    ws.freeze_panes = "A4"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    return vendor_block_map, vendor_curr_map


def _populate_vendor_payment_sheet(
    ws,
    summary: VendorPaymentSummaryResponse,
    *,
    search: str | None = None,
    status_filter: str = "all",
    currency_filter: str | None = None,
    sort_by: str = "invoiceCount",
    sort_dir: str = "desc",
    all_sheet_name: str | None = None,
    paid_sheet_name: str | None = None,
    unpaid_sheet_name: str | None = None,
    all_vmap: dict[str, int] | None = None,
    all_cmap: dict[tuple[str, str], int] | None = None,
    paid_vmap: dict[str, int] | None = None,
    paid_cmap: dict[tuple[str, str], int] | None = None,
    unpaid_vmap: dict[str, int] | None = None,
    unpaid_cmap: dict[tuple[str, str], int] | None = None,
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
    total_cols = 13

    ws.views.sheetView[0].showGridLines = True
    for col_idx, width in _LEDGER_COLUMN_WIDTHS.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    side_thin = Side(style="thin", color="E2E8F0")
    side_sub_rule = Side(style="thin", color="E9EEF5")
    side_group_sep = Side(style="thin", color="CBD5E1")
    side_vendor_bottom = Side(style="thin", color="94A3B8")
    side_hdr_paid = Side(style="medium", color="10B981")
    side_hdr_unpaid = Side(style="medium", color="EF4444")
    side_hdr_overall = Side(style="medium", color="0284C7")
    side_hdr_slate = Side(style="medium", color="334155")
    side_hdr_usd = Side(style="medium", color="7C3AED")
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
    fx_note = (
        f"   |   USD at live rates as of {summary.fx_rates_as_of}"
        if summary.fx_rates_as_of
        else "   |   USD columns unavailable (exchange rates could not be fetched)"
    )
    drill_hint = "   |   Click any vendor, count, or amount to view invoice details" if all_sheet_name else ""
    subtitle = (
        f"Generated {generated_at}   |   Vendors: {len(vendors)}   |   "
        f"Total Inv: {totals.invoice_count}   |   Paid Inv: {totals.paid_invoice_count}   |   "
        f"Unpaid Inv: {totals.unpaid_invoice_count}{filter_summary}{fx_note}{drill_hint}"
    )
    ws.cell(row=2, column=1, value=subtitle)
    _style_box(
        ws, 1, 2, total_cols, 2,
        fill=PatternFill("solid", fgColor="F1F5F9"),
        font=Font(name="Calibri", size=9.5, italic=True, color="FF475569"),
        alignment=align_center,
        bottom=side_group_sep,
    )

    ws.row_dimensions[3].height = 7

    # ── Rows 4–5: Modern Colored Two-Tier Table Header ──
    ws.row_dimensions[4].height = 24
    ws.row_dimensions[5].height = 22

    fill_slate_hdr = PatternFill("solid", fgColor="1E293B")
    font_hdr_white = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
    single_headers = [
        (1, "VENDOR", align_left),
        (2, "VENDOR DETAILS", align_center),
        (3, "INVOICES", align_center),
        (4, "CURRENCY", align_center),
    ]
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
            right=side_group_sep if col_idx == 4 else Side(style="thin", color="334155"),
        )

    group_specs = [
        (5, 7, "●  PAID", "047857", side_hdr_paid, side_group_sep),
        (8, 10, "●  UNPAID", "B91C1C", side_hdr_unpaid, side_group_sep),
        (11, 13, "●  OVERALL", "0F4C81", side_hdr_overall, None),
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

    sub_specs = [
        (5, "INV. COUNT", "ECFDF5", "065F46", align_center, side_hdr_paid, side_sub_rule),
        (6, "AMOUNT (BASE CCY)", "ECFDF5", "065F46", align_right, side_hdr_paid, side_sub_rule),
        (7, "AMOUNT (USD)", "ECFDF5", "065F46", align_right, side_hdr_paid, side_group_sep),
        (8, "INV. COUNT", "FEF2F2", "991B1B", align_center, side_hdr_unpaid, side_sub_rule),
        (9, "AMOUNT (BASE CCY)", "FEF2F2", "991B1B", align_right, side_hdr_unpaid, side_sub_rule),
        (10, "AMOUNT (USD)", "FEF2F2", "991B1B", align_right, side_hdr_unpaid, side_group_sep),
        (11, "TOTAL (BASE CCY)", "EFF6FF", "0F4C81", align_right, side_hdr_overall, side_sub_rule),
        (12, "TOTAL (USD)", "EFF6FF", "0F4C81", align_right, side_hdr_overall, side_sub_rule),
        (13, "% PAID", "EFF6FF", "0F4C81", align_center, side_hdr_overall, None),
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

    def _target_coord(
        v_name: str,
        currency_code: str | None,
        cmap: dict[tuple[str, str], int] | None,
        vmap: dict[str, int] | None,
    ) -> str | None:
        if currency_code and cmap and (v_name, currency_code) in cmap:
            return f"A{cmap[(v_name, currency_code)]}"
        if vmap and v_name in vmap:
            return f"A{vmap[v_name]}"
        return None

    def _write_amount_cell(
        row_idx: int,
        col_idx: int,
        amount: Decimal,
        font: Font,
        bg: PatternFill,
        right_side: Side | None,
        bot_side: Side,
        link_sheet: str | None = None,
        link_coord: str | None = None,
    ) -> None:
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
            if link_sheet and link_coord:
                _set_link(cell, link_sheet, link_coord, font=font)
        cell.border = Border(bottom=bot_side, right=right_side or Side(style=None))

    def _write_usd_cell(
        r_start: int,
        r_end: int,
        col_idx: int,
        amt: Decimal | None,
        fnt: Font,
        missing: list[str],
        bg: PatternFill,
        bot_side: Side,
        top_side: Side | None,
        right_side: Side | None,
    ) -> None:
        """Writes one merged vendor-level (all currencies) USD cell."""
        cell = ws.cell(row=r_start, column=col_idx)
        if amt is None:
            cell.value = "n/a"
            cell.font = font_zero_muted
        elif float(amt) == 0:
            cell.value = "—"
            cell.font = font_zero_muted
        else:
            cell.value = float(amt)
            cell.font = fnt
            cell.number_format = "#,##0.00"
        if missing and amt is not None:
            cell.comment = Comment(f"No exchange rate for: {', '.join(missing)} (excluded)", "PI Tracker")
        _style_box(
            ws, col_idx, r_start, col_idx, r_end,
            fill=bg,
            alignment=align_right,
            top=top_side,
            bottom=bot_side,
            right=right_side,
        )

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
            v_name = vendor.vendor_name
            currencies = [
                ct for ct in vendor.currency_totals if (not curr or ct.currency == curr)
            ]
            span = max(1, len(currencies))
            start_r = curr_row
            end_r = curr_row + span - 1
            group_bg = fill_alt if v_idx % 2 == 1 else fill_white

            est_lines = max(1, math.ceil(len(v_name) / 34))
            per_row_height = max(22.0, (est_lines * 15.0 + 6.0) / span)
            for r in range(start_r, end_r + 1):
                ws.row_dimensions[r].height = per_row_height

            if span > 1:
                ws.merge_cells(start_row=start_r, start_column=1, end_row=end_r, end_column=1)
                ws.merge_cells(start_row=start_r, start_column=2, end_row=end_r, end_column=2)
                ws.merge_cells(start_row=start_r, start_column=3, end_row=end_r, end_column=3)
                ws.merge_cells(start_row=start_r, start_column=5, end_row=end_r, end_column=5)
                ws.merge_cells(start_row=start_r, start_column=8, end_row=end_r, end_column=8)
                for usd_col in (7, 10, 12):
                    ws.merge_cells(start_row=start_r, start_column=usd_col, end_row=end_r, end_column=usd_col)

            all_coord = _target_coord(v_name, None, all_cmap, all_vmap)
            paid_coord = _target_coord(v_name, None, paid_cmap, paid_vmap)
            unpaid_coord = _target_coord(v_name, None, unpaid_cmap, unpaid_vmap)

            c_vendor = ws.cell(row=start_r, column=1, value=v_name)
            _style_box(
                ws, 1, start_r, 1, end_r,
                fill=group_bg,
                font=font_vendor,
                alignment=align_left,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )
            if all_sheet_name and all_coord:
                _set_link(c_vendor, all_sheet_name, all_coord, font=font_vendor)

            vd_missing = vendor.vendor_details_missing_fields or []
            vd_total = len(vendor.vendor_details_all_fields) or 8
            vd_present = vd_total - len(vd_missing)
            vd_fill, vd_font = _vendor_details_cell_style(len(vd_missing))
            c_vd = ws.cell(row=start_r, column=2, value=f"{vd_present}/{vd_total}")
            if vd_missing:
                c_vd.comment = Comment(f"Missing: {', '.join(vd_missing)}", "PI Tracker")
            _style_box(
                ws, 2, start_r, 2, end_r,
                fill=vd_fill,
                font=vd_font,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )

            c_inv = ws.cell(row=start_r, column=3, value=vendor.invoice_count)
            c_inv.number_format = "#,##0"
            _style_box(
                ws, 3, start_r, 3, end_r,
                fill=group_bg,
                font=font_inv_total,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )
            if vendor.invoice_count > 0 and all_sheet_name and all_coord:
                _set_link(c_inv, all_sheet_name, all_coord, font=font_inv_total)

            c_paid_cnt = ws.cell(row=start_r, column=5, value=vendor.paid_invoice_count)
            c_paid_cnt.number_format = "#,##0"
            _style_box(
                ws, 5, start_r, 5, end_r,
                fill=fill_paid_badge if vendor.paid_invoice_count > 0 else group_bg,
                font=font_paid_badge if vendor.paid_invoice_count > 0 else font_zero_muted,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )
            if vendor.paid_invoice_count > 0 and paid_sheet_name and paid_coord:
                _set_link(c_paid_cnt, paid_sheet_name, paid_coord, font=font_paid_badge)

            c_unpaid_cnt = ws.cell(row=start_r, column=8, value=vendor.unpaid_invoice_count)
            c_unpaid_cnt.number_format = "#,##0"
            _style_box(
                ws, 8, start_r, 8, end_r,
                fill=fill_unpaid_badge if vendor.unpaid_invoice_count > 0 else group_bg,
                font=font_unpaid_badge if vendor.unpaid_invoice_count > 0 else font_zero_muted,
                alignment=align_center,
                bottom=side_vendor_bottom,
                right=side_sub_rule,
            )
            if vendor.unpaid_invoice_count > 0 and unpaid_sheet_name and unpaid_coord:
                _set_link(c_unpaid_cnt, unpaid_sheet_name, unpaid_coord, font=font_unpaid_badge)

            if not currencies:
                r = start_r
                bot = side_vendor_bottom
                c_curr = ws.cell(row=r, column=4, value="—")
                c_curr.fill = group_bg
                c_curr.font = font_zero_muted
                c_curr.alignment = align_center
                c_curr.border = Border(bottom=bot, right=side_group_sep)
                _write_amount_cell(r, 6, Decimal("0"), font_paid_amt, group_bg, side_sub_rule, bot)
                _write_amount_cell(r, 9, Decimal("0"), font_unpaid_amt, group_bg, side_sub_rule, bot)
                _write_amount_cell(r, 11, Decimal("0"), font_total_amt, group_bg, side_sub_rule, bot)
                c_pct = ws.cell(row=r, column=13, value=0)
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
                    c_curr = ws.cell(row=r, column=4, value=ct.currency)
                    c_curr.fill = PatternFill("solid", fgColor=curr_bg_hex)
                    c_curr.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{curr_fg_hex}")
                    c_curr.alignment = align_center
                    c_curr.border = Border(bottom=bot, right=side_group_sep)

                    p_coord = _target_coord(v_name, ct.currency, paid_cmap, paid_vmap)
                    u_coord = _target_coord(v_name, ct.currency, unpaid_cmap, unpaid_vmap)
                    a_coord = _target_coord(v_name, ct.currency, all_cmap, all_vmap)

                    _write_amount_cell(
                        r, 6, ct.paid_amount, font_paid_amt, group_bg, side_sub_rule, bot,
                        link_sheet=paid_sheet_name, link_coord=p_coord,
                    )
                    _write_amount_cell(
                        r, 9, ct.unpaid_amount, font_unpaid_amt, group_bg, side_sub_rule, bot,
                        link_sheet=unpaid_sheet_name, link_coord=u_coord,
                    )
                    _write_amount_cell(
                        r, 11, ct.total_amount, font_total_amt, group_bg, side_sub_rule, bot,
                        link_sheet=all_sheet_name, link_coord=a_coord,
                    )

                    pct_int = round(float(ct.paid_amount / ct.total_amount * 100)) if ct.total_amount else 0
                    pct_fill, pct_font = _pct_style(pct_int)
                    c_pct = ws.cell(row=r, column=13, value=pct_int / 100.0)
                    c_pct.number_format = "0%"
                    c_pct.fill = pct_fill
                    c_pct.font = pct_font
                    c_pct.alignment = align_center
                    c_pct.border = Border(bottom=bot)

            for usd_col, usd_amt, usd_font, usd_right in (
                (7, vendor.paid_usd, font_paid_amt, side_group_sep),
                (10, vendor.unpaid_usd, font_unpaid_amt, side_group_sep),
                (12, vendor.total_usd, font_total_amt, side_sub_rule),
            ):
                _write_usd_cell(
                    start_r, end_r, usd_col, usd_amt, usd_font, vendor.usd_missing_currencies,
                    group_bg, side_vendor_bottom, None, usd_right,
                )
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

        ws.merge_cells(start_row=f_start, start_column=1, end_row=f_end, end_column=2)
        if footer_span > 1:
            ws.merge_cells(start_row=f_start, start_column=3, end_row=f_end, end_column=3)
            ws.merge_cells(start_row=f_start, start_column=5, end_row=f_end, end_column=5)
            ws.merge_cells(start_row=f_start, start_column=8, end_row=f_end, end_column=8)
            for usd_col in (7, 10, 12):
                ws.merge_cells(start_row=f_start, start_column=usd_col, end_row=f_end, end_column=usd_col)

        ws.cell(row=f_start, column=1, value="FILTERED TOTAL" if is_filtered else "GRAND TOTAL")
        _style_box(
            ws, 1, f_start, 2, f_end,
            fill=fill_footer,
            font=font_footer_title,
            alignment=align_left,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )

        f_inv = ws.cell(row=f_start, column=3, value=totals.invoice_count)
        f_inv.number_format = "#,##0"
        _style_box(
            ws, 3, f_start, 3, f_end,
            fill=fill_footer,
            font=font_footer_title,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )
        if totals.invoice_count > 0 and all_sheet_name:
            _set_link(f_inv, all_sheet_name, "A1", font=font_footer_title)

        f_paid_cnt = ws.cell(row=f_start, column=5, value=totals.paid_invoice_count)
        f_paid_cnt.number_format = "#,##0"
        _style_box(
            ws, 5, f_start, 5, f_end,
            fill=fill_paid_badge,
            font=font_paid_badge,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )
        if totals.paid_invoice_count > 0 and paid_sheet_name:
            _set_link(f_paid_cnt, paid_sheet_name, "A1", font=font_paid_badge)

        f_unpaid_cnt = ws.cell(row=f_start, column=8, value=totals.unpaid_invoice_count)
        f_unpaid_cnt.number_format = "#,##0"
        _style_box(
            ws, 8, f_start, 8, f_end,
            fill=fill_unpaid_badge,
            font=font_unpaid_badge,
            alignment=align_center,
            top=side_footer_top,
            bottom=side_footer_bottom,
            right=side_sub_rule,
        )
        if totals.unpaid_invoice_count > 0 and unpaid_sheet_name:
            _set_link(f_unpaid_cnt, unpaid_sheet_name, "A1", font=font_unpaid_badge)

        for idx, ct in enumerate(totals.currency_totals):
            r = f_start + idx
            top_b = side_footer_top if idx == 0 else side_dashed_inner
            bot_b = side_footer_bottom if idx == footer_span - 1 else side_dashed_inner

            curr_bg_hex, curr_fg_hex = _currency_colors(ct.currency)
            c_curr = ws.cell(row=r, column=4, value=ct.currency)
            c_curr.fill = PatternFill("solid", fgColor=curr_bg_hex)
            c_curr.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{curr_fg_hex}")
            c_curr.alignment = align_center
            c_curr.border = Border(top=top_b, bottom=bot_b, right=side_group_sep)

            for col_idx, amt, amt_font, r_side, l_sheet in (
                (6, ct.paid_amount, font_paid_amt, side_sub_rule, paid_sheet_name),
                (9, ct.unpaid_amount, font_unpaid_amt, side_sub_rule, unpaid_sheet_name),
                (11, ct.total_amount, font_total_amt, side_sub_rule, all_sheet_name),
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
                    if l_sheet:
                        _set_link(c, l_sheet, "A1", font=amt_font)
                c.border = Border(top=top_b, bottom=bot_b, right=r_side)

            pct_int = round(float(ct.paid_amount / ct.total_amount * 100)) if ct.total_amount else 0
            pct_fill, pct_font = _pct_style(pct_int)
            c_pct = ws.cell(row=r, column=13, value=pct_int / 100.0)
            c_pct.number_format = "0%"
            c_pct.fill = pct_fill
            c_pct.font = pct_font
            c_pct.alignment = align_center
            c_pct.border = Border(top=top_b, bottom=bot_b)

        for usd_col, usd_amt, usd_right in (
            (7, totals.paid_usd, side_group_sep),
            (10, totals.unpaid_usd, side_group_sep),
            (12, totals.total_usd, side_sub_rule),
        ):
            _write_usd_cell(
                f_start, f_end, usd_col, usd_amt,
                Font(name="Calibri", size=10.5, bold=True, color="FF0F172A"),
                totals.usd_missing_currencies, fill_footer, side_footer_bottom, side_footer_top, usd_right,
            )

    ws.freeze_panes = "A6"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def build_vendor_payment_workbook(
    summaries: list[VendorPaymentSummaryResponse],
    invoices_by_fleet: dict[str, list[VendorPaymentInvoiceItem]] | None = None,
    *,
    search: str | None = None,
    status_filter: str = "all",
    currency_filter: str | None = None,
    sort_by: str = "invoiceCount",
    sort_dir: str = "desc",
) -> Workbook:
    """Builds a styled interactive .xlsx workbook for one or both fleets.

    When `invoices_by_fleet` includes invoice items for a fleet, generates drill-down sheets
    (`All Invoices`, `Paid`, `Unpaid`) grouped into Vendor cards and links every vendor name,
    count, and amount cell on the Ledger sheet straight to the corresponding invoice block.
    """
    workbook = Workbook()
    multi_fleet = len(summaries) > 1
    curr = currency_filter.strip().upper() if currency_filter and currency_filter.strip() else None

    summary_sheets = []

    # 1. Create Summary Ledger sheets first so they stay at the front of the workbook tabs
    for idx, summary in enumerate(summaries):
        ledger_title = "AMNS Vessels" if summary.fleet == "amns" else "Other Vessels"
        ws_ledger = workbook.active if idx == 0 else workbook.create_sheet(title=ledger_title)
        ws_ledger.title = ledger_title
        summary_sheets.append((summary, ws_ledger, ledger_title))

    # 2. If invoice items are supplied, create drill-down detail sheets and collect vendor row maps
    if invoices_by_fleet is not None:
        for summary, ws_ledger, ledger_title in summary_sheets:
            fleet = summary.fleet
            fleet_short = "AMNS" if fleet == "amns" else "Other"
            fleet_label = "AMNS Vessels" if fleet == "amns" else "Other Vessels"
            banner_base_hex = "0F4C81" if fleet == "amns" else "1E3A8A"

            vendors_filtered, _totals, _is_filt = filter_and_sort_vendor_payment(
                summary,
                search=search,
                status_filter=status_filter,
                currency_filter=currency_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
            )
            allowed_vendors = {v.vendor_name for v in vendors_filtered}
            fleet_invoices = [
                itm
                for itm in invoices_by_fleet.get(fleet, [])
                if itm.vendor_name in allowed_vendors and (not curr or itm.currency == curr)
            ]

            all_by_vendor: dict[str, list[VendorPaymentInvoiceItem]] = defaultdict(list)
            paid_by_vendor: dict[str, list[VendorPaymentInvoiceItem]] = defaultdict(list)
            unpaid_by_vendor: dict[str, list[VendorPaymentInvoiceItem]] = defaultdict(list)
            for itm in fleet_invoices:
                all_by_vendor[itm.vendor_name].append(itm)
                if itm.is_paid:
                    paid_by_vendor[itm.vendor_name].append(itm)
                else:
                    unpaid_by_vendor[itm.vendor_name].append(itm)

            all_sheet = f"{fleet_short} - All Invoices" if multi_fleet else "Vendor - All Invoices"
            paid_sheet = f"{fleet_short} - Paid" if multi_fleet else "Vendor - Paid"
            unpaid_sheet = f"{fleet_short} - Unpaid" if multi_fleet else "Vendor - Unpaid"

            all_vmap, all_cmap = _build_invoice_detail_sheet(
                workbook.create_sheet(title=all_sheet),
                ledger_sheet_name=ledger_title,
                fleet_label=fleet_label,
                banner_title=f"ALL APPROVED INVOICES — {fleet_label.upper()}" + (f" ({curr})" if curr else ""),
                banner_hex=banner_base_hex,
                vendors_order=vendors_filtered,
                invoices_by_vendor=all_by_vendor,
                currency_filter=curr,
            )
            paid_vmap, paid_cmap = _build_invoice_detail_sheet(
                workbook.create_sheet(title=paid_sheet),
                ledger_sheet_name=ledger_title,
                fleet_label=fleet_label,
                banner_title=f"PAID INVOICES — {fleet_label.upper()}" + (f" ({curr})" if curr else ""),
                banner_hex="047857",
                vendors_order=vendors_filtered,
                invoices_by_vendor=paid_by_vendor,
                currency_filter=curr,
            )
            unpaid_vmap, unpaid_cmap = _build_invoice_detail_sheet(
                workbook.create_sheet(title=unpaid_sheet),
                ledger_sheet_name=ledger_title,
                fleet_label=fleet_label,
                banner_title=f"UNPAID INVOICES — {fleet_label.upper()}" + (f" ({curr})" if curr else ""),
                banner_hex="B91C1C",
                vendors_order=vendors_filtered,
                invoices_by_vendor=unpaid_by_vendor,
                currency_filter=curr,
            )

            _populate_vendor_payment_sheet(
                ws_ledger,
                summary,
                search=search,
                status_filter=status_filter,
                currency_filter=currency_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
                all_sheet_name=all_sheet,
                paid_sheet_name=paid_sheet,
                unpaid_sheet_name=unpaid_sheet,
                all_vmap=all_vmap,
                all_cmap=all_cmap,
                paid_vmap=paid_vmap,
                paid_cmap=paid_cmap,
                unpaid_vmap=unpaid_vmap,
                unpaid_cmap=unpaid_cmap,
            )
    else:
        for summary, ws_ledger, _ledger_title in summary_sheets:
            _populate_vendor_payment_sheet(
                ws_ledger,
                summary,
                search=search,
                status_filter=status_filter,
                currency_filter=currency_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
            )

    if summary_sheets:
        workbook.active = summary_sheets[0][1]
    return workbook
