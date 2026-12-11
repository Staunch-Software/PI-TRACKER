import { useEffect, useMemo, useRef, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { VendorPaymentCurrencyTotal, VendorPaymentSummaryResponse, VendorPaymentVendorRow } from '../../shared';
import { SearchIcon } from '../common/SearchIcon';

type Fleet = 'amns' | 'other';
type View = 'dashboard' | 'detailed';
type StatusFilter = 'all' | 'unpaid' | 'paid';
type SortColumn =
  | 'vendorName'
  | 'invoiceCount'
  | 'paidInvoiceCount'
  | 'unpaidInvoiceCount'
  | 'paidAmount'
  | 'unpaidAmount'
  | 'totalAmount'
  | 'paidPercent'
  | 'paidUsd'
  | 'unpaidUsd'
  | 'totalUsd'
  | 'vendorDetailsMissingCount';

// The default sort every column other than Vendor Details toggles between asc/desc on; Vendor
// Details instead cycles asc -> desc -> back to this default on a 3rd click (see
// handleVendorDetailsSort) since "no sort" isn't otherwise representable in this asc/desc state.
const DEFAULT_SORT: { by: SortColumn; dir: 'asc' | 'desc' } = { by: 'invoiceCount', dir: 'desc' };

function ShipIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
      <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
      <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
      <path d="M12 2v3" />
    </svg>
  );
}

function GridViewIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
    </svg>
  );
}

function TableViewIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <line x1="3" y1="10" x2="21" y2="10" />
      <line x1="9" y1="4" x2="9" y2="20" />
    </svg>
  );
}

function RefreshIcon({ spinning }: { spinning: boolean }) {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.3"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={spinning ? 'vp-spin' : undefined}
    >
      <polyline points="23 4 23 10 17 10" />
      <polyline points="1 20 1 14 7 14" />
      <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
    </svg>
  );
}

function ExcelIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <polyline points="14 2 14 8 20 8" />
      <path d="M9.5 13 14.5 18" />
      <path d="M14.5 13 9.5 18" />
    </svg>
  );
}

function MiniRing({ percent, tone }: { percent: number; tone: 'ocean' | 'emerald' }) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const r = 15;
  const circ = 2 * Math.PI * r;
  const offset = circ - (clamped / 100) * circ;
  const strokeColor = tone === 'emerald' ? '#10b981' : '#0284c7';

  return (
    <div className="vp-ring-wrap" aria-label={`${clamped}%`}>
      <svg width="40" height="40" viewBox="0 0 40 40">
        <circle cx="20" cy="20" r={r} fill="none" stroke="#e2e8f0" strokeWidth="3.5" />
        <circle
          cx="20"
          cy="20"
          r={r}
          fill="none"
          stroke={strokeColor}
          strokeWidth="3.5"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={offset}
          transform="rotate(-90 20 20)"
        />
      </svg>
      <span className="vp-ring-text">{clamped}%</span>
    </div>
  );
}

function getVendorInitials(name: string): string {
  const words = name
    .trim()
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return 'V';
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return `${words[0][0]}${words[1][0]}`.toUpperCase();
}

function parseAmount(amount: number | string | null | undefined): number {
  if (amount === null || amount === undefined || amount === '') return 0;
  const num = typeof amount === 'string' ? Number(amount) : amount;
  return Number.isNaN(num) ? 0 : num;
}

const CURRENCY_CLASS_MAP: Record<string, string> = {
  USD: 'currency-usd',
  EUR: 'currency-eur',
  INR: 'currency-inr',
  AED: 'currency-aed',
  SGD: 'currency-sgd',
  GBP: 'currency-gbp',
  JPY: 'currency-jpy',
  PHP: 'currency-php',
  AUD: 'currency-aud',
  CAD: 'currency-cad',
  CHF: 'currency-chf',
  NOK: 'currency-nordic',
  SEK: 'currency-nordic',
  DKK: 'currency-nordic',
  CNY: 'currency-cny',
  HKD: 'currency-cny',
  KRW: 'currency-cny',
};

function getCurrencyClass(currency: string): string {
  const c = currency.trim().toUpperCase();
  if (CURRENCY_CLASS_MAP[c]) return CURRENCY_CLASS_MAP[c];
  let hash = 0;
  for (let i = 0; i < c.length; i += 1) {
    hash = (hash * 31 + c.charCodeAt(i)) % 5;
  }
  return `currency-alt-${hash}`;
}

function formatAmount(amount: number | string | null | undefined, currency: string): string {
  const num = parseAmount(amount);
  const locale = currency.trim().toUpperCase() === 'INR' ? 'en-IN' : 'en-US';
  return num.toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function getPrimaryCurrencyTotal(
  vendor: VendorPaymentVendorRow,
  selectedCurrency: string | null
): VendorPaymentCurrencyTotal | undefined {
  if (selectedCurrency) {
    const selected = vendor.currencyTotals.find((c) => c.currency === selectedCurrency);
    if (selected) return selected;
  }
  if (vendor.primaryCurrency) {
    const match = vendor.currencyTotals.find((c) => c.currency === vendor.primaryCurrency);
    if (match) return match;
  }
  return vendor.currencyTotals[0];
}

function getVendorPaymentState(vendor: VendorPaymentVendorRow): 'settled' | 'partial' | 'unpaid' {
  if (vendor.unpaidInvoiceCount === 0 && vendor.paidInvoiceCount > 0) return 'settled';
  if (vendor.paidInvoiceCount > 0 && vendor.unpaidInvoiceCount > 0) return 'partial';
  return 'unpaid';
}

function PlainAmount({
  currency,
  amount,
  variant,
}: {
  currency: string;
  amount: number | string | null | undefined;
  variant: 'paid' | 'unpaid' | 'total';
}) {
  const num = parseAmount(amount);
  if (num === 0) {
    return <span className="amount-empty">—</span>;
  }
  const valueClass =
    variant === 'paid' ? 'amount-value-invoice' : variant === 'unpaid' ? 'amount-value-negative' : 'amount-value-po';
  return <span className={`vp-ledger-num ${valueClass}`}>{formatAmount(amount, currency)}</span>;
}

// Vendor-level (all currencies) USD figure. null means no exchange-rate source was reachable;
// `missing` lists currencies that had no rate and are therefore left out of the sum.
function UsdAmount({
  amount,
  variant,
  missing,
}: {
  amount: number | string | null | undefined;
  variant: 'paid' | 'unpaid' | 'total';
  missing?: string[];
}) {
  if (amount === null || amount === undefined) {
    return <span className="amount-empty" title="Exchange rates unavailable">n/a</span>;
  }
  const num = parseAmount(amount);
  const hasMissing = !!missing && missing.length > 0;
  if (num === 0 && !hasMissing) return <span className="amount-empty">—</span>;
  const valueClass =
    variant === 'paid' ? 'amount-value-invoice' : variant === 'unpaid' ? 'amount-value-negative' : 'amount-value-po';
  return (
    <span
      className={`vp-ledger-num ${valueClass}`}
      title={hasMissing ? `No exchange rate for ${missing!.join(', ')} — excluded from this USD figure` : undefined}
    >
      {formatAmount(amount, 'USD')}
      {hasMissing && <sup className="vp-usd-partial">*</sup>}
    </span>
  );
}

// The 8-field order ('allFields') comes per-vendor from the backend now, not a fixed constant —
// IBAN isn't its own mandatory field anymore, it's folded into the Account Number label instead
// (see pending_items.py's _vendor_account_number_label), so the label set varies per vendor.
function VendorDetailsPill({ missingFields, allFields }: { missingFields: string[]; allFields: string[] }) {
  const missingSet = new Set(missingFields);
  const total = allFields.length;
  const missingCount = missingSet.size;
  const presentCount = total - missingCount;
  const complete = missingCount === 0;
  const ariaLabel = complete
    ? `All ${total} vendor details on file`
    : `${presentCount} of ${total} vendor details on file, missing ${missingFields.join(', ')}`;

  return (
    <span className="vp-vendor-details-wrap" tabIndex={0} aria-label={ariaLabel}>
      <span className={`vp-vendor-details-pill ${complete ? 'complete' : 'missing'}`}>
        {presentCount}/{total}
      </span>
      <span className="vp-vendor-details-tooltip" role="tooltip">
        <span className={`vp-vdt-heading ${complete ? 'complete' : 'missing'}`}>
          {complete ? `All ${total} details on file` : `${missingCount} of ${total} details missing`}
        </span>
        <span className="vp-vdt-checklist">
          {allFields.map((field) => {
            const present = !missingSet.has(field);
            return (
              <span key={field} className={`vp-vdt-row ${present ? 'is-present' : 'is-missing'}`}>
                <span className="vp-vdt-icon">{present ? '✓' : '✕'}</span>
                <span>{field}</span>
              </span>
            );
          })}
        </span>
      </span>
    </span>
  );
}

function PercentBadge({ percent }: { percent: number }) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const tone = clamped === 100 ? 'pct-full' : clamped > 0 ? 'pct-partial' : 'pct-none';
  return (
    <div className={`vp-pct-wrap ${tone}`}>
      <div className="vp-pct-track" aria-hidden="true">
        <div className="vp-pct-fill" style={{ width: `${clamped}%` }} />
      </div>
      <span className="vp-pct-text">{clamped}%</span>
    </div>
  );
}

const SORT_OPTIONS: { value: string; label: string }[] = [
  { value: 'invoiceCount:desc', label: 'Most Invoices' },
  { value: 'unpaidInvoiceCount:desc', label: 'Most Unpaid Invoices' },
  { value: 'paidInvoiceCount:desc', label: 'Most Paid Invoices' },
  { value: 'totalAmount:desc', label: 'Highest Total Amount' },
  { value: 'unpaidAmount:desc', label: 'Highest Unpaid Amount' },
  { value: 'paidPercent:asc', label: 'Lowest % Paid' },
  { value: 'paidPercent:desc', label: 'Highest % Paid' },
  { value: 'vendorName:asc', label: 'Vendor Name (A–Z)' },
  { value: 'vendorName:desc', label: 'Vendor Name (Z–A)' },
];

function SortIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="m3 16 4 4 4-4" />
      <path d="M7 20V4" />
      <path d="m21 8-4-4-4 4" />
      <path d="M17 4v16" />
    </svg>
  );
}

function SortDropdown({ value, onChange }: { value: string; onChange: (val: string) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function handleOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false);
    }
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleKey);
    };
  }, [open]);

  const activeLabel = SORT_OPTIONS.find((o) => o.value === value)?.label ?? 'Most Invoices';

  return (
    <div className="vp-sort-dropdown" ref={ref}>
      <button
        type="button"
        className={`vp-sort-trigger ${open ? 'open' : ''}`}
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <span className="vp-sort-trigger-left">
          <SortIcon />
          <span className="vp-sort-prefix">Sort:</span>
          <span className="vp-sort-current">{activeLabel}</span>
        </span>
        <svg
          className={`vp-sort-chevron ${open ? 'open' : ''}`}
          width="13"
          height="13"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {open && (
        <div className="vp-sort-menu" role="listbox" aria-label="Sort vendors">
          {SORT_OPTIONS.map((opt) => {
            const selected = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={selected}
                className={`vp-sort-option ${selected ? 'selected' : ''}`}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                }}
              >
                <span>{opt.label}</span>
                {selected && (
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function VendorPaymentPage() {
  const [fleet, setFleet] = useState<Fleet>('amns');
  const [view, setView] = useState<View>('detailed');
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [currencyFilter, setCurrencyFilter] = useState<string | null>(null);
  const [sortBy, setSortBy] = useState<SortColumn>(DEFAULT_SORT.by);
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>(DEFAULT_SORT.dir);
  const [exportingFleet, setExportingFleet] = useState<Fleet | 'both' | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const summaryQuery = useQuery({
    queryKey: ['vendor-payment-summary', fleet],
    queryFn: () => api.get<VendorPaymentSummaryResponse>(`/pending-items/vendor-payment-summary?fleet=${fleet}`),
    placeholderData: keepPreviousData,
  });

  const data = summaryQuery.data;

  function handleFleetChange(nextFleet: Fleet) {
    setFleet(nextFleet);
    setCurrencyFilter(null);
  }

  const baseMatchedVendors = useMemo(() => {
    if (!data) return [];
    const q = search.trim().toLowerCase();
    return data.vendors.filter((v) => {
      if (q && !v.vendorName.toLowerCase().includes(q)) return false;
      if (currencyFilter && !v.currencyTotals.some((ct) => ct.currency === currencyFilter)) return false;
      return true;
    });
  }, [data, search, currencyFilter]);

  const statusCounts = useMemo(() => {
    let unpaid = 0;
    let paid = 0;
    for (const v of baseMatchedVendors) {
      if (v.unpaidInvoiceCount > 0) unpaid += 1;
      else if (v.paidInvoiceCount > 0) paid += 1;
    }
    return { all: baseMatchedVendors.length, unpaid, paid };
  }, [baseMatchedVendors]);

  const filteredVendors = useMemo(() => {
    const base = baseMatchedVendors.filter((v) => {
      if (statusFilter === 'unpaid') return v.unpaidInvoiceCount > 0;
      if (statusFilter === 'paid') return v.unpaidInvoiceCount === 0 && v.paidInvoiceCount > 0;
      return true;
    });

    const dir = sortDir === 'asc' ? 1 : -1;
    return [...base].sort((a, b) => {
      if (sortBy === 'vendorName') {
        return a.vendorName.localeCompare(b.vendorName) * dir;
      }
      if (sortBy === 'invoiceCount' || sortBy === 'paidInvoiceCount' || sortBy === 'unpaidInvoiceCount') {
        const diff = (a[sortBy] - b[sortBy]) * dir;
        return diff !== 0 ? diff : a.vendorName.localeCompare(b.vendorName);
      }
      if (sortBy === 'paidPercent') {
        const diff = ((a.paidPercent ?? 0) - (b.paidPercent ?? 0)) * dir;
        return diff !== 0 ? diff : a.vendorName.localeCompare(b.vendorName);
      }
      if (sortBy === 'paidUsd' || sortBy === 'unpaidUsd' || sortBy === 'totalUsd') {
        const diff = (parseAmount(a[sortBy]) - parseAmount(b[sortBy])) * dir;
        return diff !== 0 ? diff : a.vendorName.localeCompare(b.vendorName);
      }
      if (sortBy === 'vendorDetailsMissingCount') {
        const diff = ((a.vendorDetailsMissingFields?.length ?? 0) - (b.vendorDetailsMissingFields?.length ?? 0)) * dir;
        return diff !== 0 ? diff : a.vendorName.localeCompare(b.vendorName);
      }
      const aPrimary = getPrimaryCurrencyTotal(a, currencyFilter);
      const bPrimary = getPrimaryCurrencyTotal(b, currencyFilter);
      const aAmt = parseAmount(aPrimary?.[sortBy]);
      const bAmt = parseAmount(bPrimary?.[sortBy]);
      const diff = (aAmt - bAmt) * dir;
      return diff !== 0 ? diff : a.vendorName.localeCompare(b.vendorName);
    });
  }, [baseMatchedVendors, statusFilter, sortBy, sortDir, currencyFilter]);

  const fleetStats = useMemo(() => {
    if (!data) return null;
    let unpaidVendors = 0;
    let settledVendors = 0;
    let sumPaidInv = 0;
    let sumUnpaidInv = 0;
    for (const v of data.vendors) {
      if (v.unpaidInvoiceCount > 0) unpaidVendors += 1;
      else settledVendors += 1;
      sumPaidInv += v.paidInvoiceCount;
      sumUnpaidInv += v.unpaidInvoiceCount;
    }
    const vendorCount = data.totals.vendorCount;
    const invoiceCount = data.totals.invoiceCount;
    const paidInvoiceCount = data.totals.paidInvoiceCount ?? sumPaidInv;
    const unpaidInvoiceCount = data.totals.unpaidInvoiceCount ?? sumUnpaidInv;
    return {
      vendorCount,
      unpaidVendors,
      settledVendors,
      vendorSettledPct: vendorCount > 0 ? (settledVendors / vendorCount) * 100 : 0,
      invoiceCount,
      paidInvoiceCount,
      unpaidInvoiceCount,
      invoicePaidPct: invoiceCount > 0 ? (paidInvoiceCount / invoiceCount) * 100 : 0,
    };
  }, [data]);

  const isFiltered = search.trim() !== '' || statusFilter !== 'all' || currencyFilter !== null;

  const tableTotals = useMemo(() => {
    if (!data) {
      return {
        invoiceCount: 0,
        paidInvoiceCount: 0,
        unpaidInvoiceCount: 0,
        currencyTotals: [] as VendorPaymentCurrencyTotal[],
        paidUsd: null as number | string | null | undefined,
        unpaidUsd: null as number | string | null | undefined,
        totalUsd: null as number | string | null | undefined,
        usdMissingCurrencies: [] as string[],
      };
    }
    if (!isFiltered && fleetStats) {
      return {
        invoiceCount: fleetStats.invoiceCount,
        paidInvoiceCount: fleetStats.paidInvoiceCount,
        unpaidInvoiceCount: fleetStats.unpaidInvoiceCount,
        currencyTotals: data.totals.currencyTotals,
        paidUsd: data.totals.paidUsd,
        unpaidUsd: data.totals.unpaidUsd,
        totalUsd: data.totals.totalUsd,
        usdMissingCurrencies: data.totals.usdMissingCurrencies ?? [],
      };
    }

    let invoiceCount = 0;
    let paidInvoiceCount = 0;
    let unpaidInvoiceCount = 0;
    const byCurrency = new Map<string, { paidCents: number; unpaidCents: number }>();
    let paidUsdCents = 0;
    let unpaidUsdCents = 0;
    let anyUsd = false;
    const usdMissing = new Set<string>();

    for (const v of filteredVendors) {
      if (v.totalUsd !== null && v.totalUsd !== undefined) {
        anyUsd = true;
        paidUsdCents += Math.round(parseAmount(v.paidUsd) * 100);
        unpaidUsdCents += Math.round(parseAmount(v.unpaidUsd) * 100);
        (v.usdMissingCurrencies ?? []).forEach((c) => usdMissing.add(c));
      }
      invoiceCount += v.invoiceCount;
      paidInvoiceCount += v.paidInvoiceCount;
      unpaidInvoiceCount += v.unpaidInvoiceCount;
      for (const ct of v.currencyTotals) {
        if (currencyFilter && ct.currency !== currencyFilter) continue;
        const entry = byCurrency.get(ct.currency) ?? { paidCents: 0, unpaidCents: 0 };
        entry.paidCents += Math.round(parseAmount(ct.paidAmount) * 100);
        entry.unpaidCents += Math.round(parseAmount(ct.unpaidAmount) * 100);
        byCurrency.set(ct.currency, entry);
      }
    }

    const currencyTotals: VendorPaymentCurrencyTotal[] = Array.from(byCurrency.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([currency, { paidCents, unpaidCents }]) => ({
        currency,
        paidAmount: paidCents / 100,
        unpaidAmount: unpaidCents / 100,
        totalAmount: (paidCents + unpaidCents) / 100,
      }));

    return {
      invoiceCount,
      paidInvoiceCount,
      unpaidInvoiceCount,
      currencyTotals,
      paidUsd: anyUsd ? paidUsdCents / 100 : null,
      unpaidUsd: anyUsd ? unpaidUsdCents / 100 : null,
      totalUsd: anyUsd ? (paidUsdCents + unpaidUsdCents) / 100 : null,
      usdMissingCurrencies: Array.from(usdMissing).sort(),
    };
  }, [data, isFiltered, fleetStats, filteredVendors, currencyFilter]);

  function handleSort(column: SortColumn) {
    if (sortBy === column) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(column);
      setSortDir(column === 'vendorName' ? 'asc' : 'desc');
    }
  }

  // Vendor Details gets its own 3-click cycle (asc -> desc -> back to the default sort) instead of
  // the plain 2-state asc/desc toggle every other column uses, so there's a way back to "unsorted".
  function handleVendorDetailsSort() {
    if (sortBy !== 'vendorDetailsMissingCount') {
      setSortBy('vendorDetailsMissingCount');
      setSortDir('asc');
    } else if (sortDir === 'asc') {
      setSortDir('desc');
    } else {
      setSortBy(DEFAULT_SORT.by);
      setSortDir(DEFAULT_SORT.dir);
    }
  }

  const sortSelectValue = `${sortBy}:${sortDir}`;
  function handleSortSelect(val: string) {
    const [col, dir] = val.split(':') as [SortColumn, 'asc' | 'desc'];
    setSortBy(col);
    setSortDir(dir);
  }

  async function handleExportExcel(targetFleet: Fleet | 'both') {
    setExportError(null);
    setExportingFleet(targetFleet);
    try {
      const params = new URLSearchParams({
        fleet: targetFleet,
        status: statusFilter,
        sort_by: sortBy,
        sort_dir: sortDir,
      });
      const q = search.trim();
      if (q) params.set('search', q);
      if (currencyFilter) params.set('currency', currencyFilter);
      const { blob, filename } = await api.getBlob(`/pending-items/vendor-payment-summary/export?${params.toString()}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      const fallbackName =
        targetFleet === 'amns'
          ? 'AMNS_Vessels_Vendor_Payment_Ledger.xlsx'
          : targetFleet === 'other'
            ? 'Other_Vessels_Vendor_Payment_Ledger.xlsx'
            : 'All_Fleets_Vendor_Payment_Ledger.xlsx';
      link.download = filename ?? fallbackName;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : 'Failed to export vendor payment Excel.');
    } finally {
      setExportingFleet(null);
    }
  }

  return (
    <div className="vendor-payment-view">
      {/* Top Fleet Selector + View Mode Bar */}
      <div className="vp-top-bar">
        <div className="vp-fleet-tabs" role="tablist" aria-label="Fleet segment">
          <button
            type="button"
            role="tab"
            aria-selected={fleet === 'amns'}
            className={`vp-fleet-tab ${fleet === 'amns' ? 'active' : ''}`}
            onClick={() => handleFleetChange('amns')}
          >
            <ShipIcon />
            <span>AMNS Vessels</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={fleet === 'other'}
            className={`vp-fleet-tab ${fleet === 'other' ? 'active' : ''}`}
            onClick={() => handleFleetChange('other')}
          >
            <ShipIcon />
            <span>Other Vessels</span>
          </button>
        </div>

        <div className="vp-top-actions">
          <div className="vp-view-toggle" role="tablist" aria-label="Vendor payment view">
            <button
              type="button"
              role="tab"
              aria-selected={view === 'dashboard'}
              className={view === 'dashboard' ? 'active' : ''}
              onClick={() => setView('dashboard')}
            >
              <GridViewIcon />
              <span>Dashboard</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'detailed'}
              className={view === 'detailed' ? 'active' : ''}
              onClick={() => setView('detailed')}
            >
              <TableViewIcon />
              <span>Detailed</span>
            </button>
          </div>

          <button
            type="button"
            className="btn-tracker-action btn-tracker-secondary vp-refresh-btn"
            onClick={() => summaryQuery.refetch()}
            disabled={summaryQuery.isFetching}
            title="Refresh vendor payment summary"
          >
            <RefreshIcon spinning={summaryQuery.isFetching} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {summaryQuery.isLoading ? (
        <div className="tracker-table-card">
          <div className="tracker-loading">
            <div className="tracker-loading-spinner" />
            <div>Loading vendor payment summary…</div>
          </div>
        </div>
      ) : summaryQuery.isError ? (
        <div className="tracker-table-card">
          <div className="tracker-error">Failed to load vendor payment summary.</div>
        </div>
      ) : data && fleetStats ? (
        <>
          {/* Executive Summary Strip: Fleet Overview + Interactive Currency Matrix */}
          <div className="vp-summary-strip">
            <div className="vp-overview-card">
              <div className="vp-panel-header">
                <span className="vp-panel-title">Fleet Summary</span>
                <span className="vp-panel-badge">{fleet === 'amns' ? 'AMNS' : 'Other'}</span>
              </div>

              <div className="vp-overview-body">
                <div className="vp-overview-metric">
                  <div className="vp-overview-metric-main">
                    <div>
                      <div className="vp-overview-label">Vendors</div>
                      <div className="vp-overview-value">{fleetStats.vendorCount}</div>
                    </div>
                    <MiniRing percent={fleetStats.vendorSettledPct} tone="ocean" />
                  </div>
                  <div className="vp-overview-meta">
                    <span className="vp-meta-item">
                      <span className="vp-meta-dot dot-unpaid" />
                      <strong>{fleetStats.unpaidVendors}</strong> unpaid
                    </span>
                    <span className="vp-meta-sep">·</span>
                    <span className="vp-meta-item">
                      <span className="vp-meta-dot dot-paid" />
                      <strong>{fleetStats.settledVendors}</strong> settled
                    </span>
                  </div>
                </div>

                <div className="vp-overview-divider" aria-hidden="true" />

                <div className="vp-overview-metric">
                  <div className="vp-overview-metric-main">
                    <div>
                      <div className="vp-overview-label">Approved Invoices</div>
                      <div className="vp-overview-value">{fleetStats.invoiceCount}</div>
                    </div>
                    <MiniRing percent={fleetStats.invoicePaidPct} tone="emerald" />
                  </div>
                  <div className="vp-overview-meta">
                    <span className="vp-meta-item">
                      <span className="vp-meta-dot dot-paid" />
                      <strong>{fleetStats.paidInvoiceCount}</strong> paid
                    </span>
                    <span className="vp-meta-sep">·</span>
                    <span className="vp-meta-item">
                      <span className="vp-meta-dot dot-unpaid" />
                      <strong>{fleetStats.unpaidInvoiceCount}</strong> unpaid
                    </span>
                  </div>
                </div>
              </div>
            </div>

            <div className="vp-currency-card">
              <div className="vp-panel-header">
                <div className="vp-panel-title-wrap">
                  <span className="vp-panel-title">Payment Totals by Currency</span>
                  <span className="vp-panel-hint">Click a currency to filter</span>
                </div>
                <div className="vp-panel-right">
                  {currencyFilter && (
                    <button
                      type="button"
                      className="vp-clear-curr-btn"
                      onClick={() => setCurrencyFilter(null)}
                    >
                      Showing {currencyFilter} ×
                    </button>
                  )}
                  <span className="vp-panel-badge">
                    {data.totals.currencyTotals.length}{' '}
                    {data.totals.currencyTotals.length === 1 ? 'currency' : 'currencies'}
                  </span>
                </div>
              </div>

              <div className="vp-curr-grid">
                {data.totals.currencyTotals.map((ct) => {
                  const totalAmt = parseAmount(ct.totalAmount);
                  const paidAmt = parseAmount(ct.paidAmount);
                  const unpaidAmt = parseAmount(ct.unpaidAmount);
                  const pct = totalAmt > 0 ? Math.round((paidAmt / totalAmt) * 100) : 0;
                  const isActiveCurr = currencyFilter === ct.currency;
                  const isDimmed = currencyFilter !== null && !isActiveCurr;
                  return (
                    <button
                      type="button"
                      key={ct.currency}
                      className={`vp-curr-tile ${getCurrencyClass(ct.currency)} ${isActiveCurr ? 'active' : ''} ${isDimmed ? 'dimmed' : ''}`}
                      onClick={() => setCurrencyFilter(isActiveCurr ? null : ct.currency)}
                      aria-pressed={isActiveCurr}
                      title={isActiveCurr ? `Clear ${ct.currency} filter` : `Filter vendors with ${ct.currency} invoices`}
                    >
                      <div className="vp-curr-tile-top">
                        <span className={`amount-currency-tag ${getCurrencyClass(ct.currency)}`}>{ct.currency}</span>
                        <span className={`vp-curr-pct ${pct === 100 ? 'full' : pct > 0 ? 'partial' : 'none'}`}>
                          {pct}% paid
                        </span>
                      </div>
                      <div className="vp-curr-total">{formatAmount(ct.totalAmount, ct.currency)}</div>
                      <div className="vp-curr-track" aria-hidden="true">
                        <div
                          className="vp-curr-fill"
                          style={{ width: `${totalAmt > 0 ? (paidAmt / totalAmt) * 100 : 0}%` }}
                        />
                      </div>
                      <div className="vp-curr-breakdown">
                        <div className="vp-curr-line">
                          <span className="vp-curr-line-lbl">Paid</span>
                          <span className={`vp-curr-line-val ${paidAmt > 0 ? 'paid' : 'muted'}`}>
                            {formatAmount(ct.paidAmount, ct.currency)}
                          </span>
                        </div>
                        <div className="vp-curr-line">
                          <span className="vp-curr-line-lbl">Unpaid</span>
                          <span className={`vp-curr-line-val ${unpaidAmt > 0 ? 'unpaid' : 'muted'}`}>
                            {formatAmount(ct.unpaidAmount, ct.currency)}
                          </span>
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Search, Status Filter & Sort Toolbar */}
          <div className="tracker-toolbar vp-toolbar">
            <div className="tracker-search-wrap vp-search-wrap">
              <SearchIcon />
              <input
                type="search"
                placeholder="Search vendor name…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              {search && (
                <button
                  type="button"
                  className="dashboard-search-clear-btn"
                  onClick={() => setSearch('')}
                  title="Clear search"
                  aria-label="Clear search"
                >
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                    <line x1="18" y1="6" x2="6" y2="18" />
                    <line x1="6" y1="6" x2="18" y2="18" />
                  </svg>
                </button>
              )}
            </div>

            <div className="vp-status-segmented" role="group" aria-label="Filter by payment status">
              <button
                type="button"
                className={`vp-status-seg-btn ${statusFilter === 'all' ? 'active' : ''}`}
                onClick={() => setStatusFilter('all')}
              >
                <span>All Vendors</span>
                <span className="vp-status-seg-count">{statusCounts.all}</span>
              </button>
              <button
                type="button"
                className={`vp-status-seg-btn seg-unpaid ${statusFilter === 'unpaid' ? 'active' : ''}`}
                onClick={() => setStatusFilter('unpaid')}
              >
                <span>Unpaid Due</span>
                <span className="vp-status-seg-count">{statusCounts.unpaid}</span>
              </button>
              <button
                type="button"
                className={`vp-status-seg-btn seg-paid ${statusFilter === 'paid' ? 'active' : ''}`}
                onClick={() => setStatusFilter('paid')}
              >
                <span>Fully Paid</span>
                <span className="vp-status-seg-count">{statusCounts.paid}</span>
              </button>
            </div>

            <div className="tracker-toolbar-spacer" />

            <div className="vp-toolbar-right">
              <SortDropdown value={sortSelectValue} onChange={handleSortSelect} />

              <span className="vp-result-pill">
                <strong>{filteredVendors.length}</strong> / {data.vendors.length} vendors
              </span>
            </div>
          </div>

          {exportError && (
            <div className="tracker-export-error">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="12" cy="12" r="10" />
                <line x1="12" y1="8" x2="12" y2="12" />
                <line x1="12" y1="16" x2="12.01" y2="16" />
              </svg>
              {exportError}
            </div>
          )}

          {filteredVendors.length === 0 ? (
            <div className="tracker-table-card vp-empty-card">
              <div className="tracker-empty">
                {search.trim()
                  ? `No vendors match "${search.trim()}"${currencyFilter ? ` in ${currencyFilter}` : ''}${statusFilter !== 'all' ? ' with the selected payment filter' : ''}.`
                  : 'No vendors match the selected filters.'}
              </div>
              {isFiltered && (
                <button
                  type="button"
                  className="btn-tracker-action btn-tracker-secondary"
                  onClick={() => {
                    setSearch('');
                    setStatusFilter('all');
                    setCurrencyFilter(null);
                  }}
                >
                  Reset filters
                </button>
              )}
            </div>
          ) : view === 'dashboard' ? (
            <div className="vp-vendor-grid">
              {filteredVendors.map((vendor) => (
                <VendorCard
                  key={vendor.vendorName}
                  vendor={vendor}
                  currencyFilter={currencyFilter}
                />
              ))}
            </div>
          ) : (
            <DetailedTable
              vendors={filteredVendors}
              totals={tableTotals}
              fxRatesAsOf={data?.fxRatesAsOf ?? null}
              fleet={fleet}
              currencyFilter={currencyFilter}
              isFiltered={isFiltered}
              sortBy={sortBy}
              sortDir={sortDir}
              onSort={handleSort}
              onSortVendorDetails={handleVendorDetailsSort}
              onExport={handleExportExcel}
              exportingFleet={exportingFleet}
            />
          )}
        </>
      ) : null}
    </div>
  );
}

function VendorCard({
  vendor,
  currencyFilter,
}: {
  vendor: VendorPaymentVendorRow;
  currencyFilter: string | null;
}) {
  const displayedCurrencies = currencyFilter
    ? vendor.currencyTotals.filter((c) => c.currency === currencyFilter)
    : vendor.currencyTotals;

  const activeCurr = currencyFilter ? displayedCurrencies[0] : undefined;
  const paidPercent = activeCurr
    ? parseAmount(activeCurr.totalAmount) > 0
      ? (parseAmount(activeCurr.paidAmount) / parseAmount(activeCurr.totalAmount)) * 100
      : 0
    : Math.max(0, Math.min(100, vendor.paidPercent ?? 0));

  const roundedPercent = Math.round(paidPercent);
  const state = getVendorPaymentState(vendor);
  const stateLabel = state === 'settled' ? 'Settled' : state === 'partial' ? 'Partial' : 'Unpaid';

  return (
    <div className="vp-vendor-card">
      <div className="vp-vendor-card-top">
        <div className="vp-vendor-identity">
          <div className={`vp-vendor-monogram state-${state}`} aria-hidden="true">
            {getVendorInitials(vendor.vendorName)}
          </div>
          <div className="vp-vendor-title-wrap">
            <div className="vp-vendor-name" title={vendor.vendorName}>
              {vendor.vendorName}
            </div>
            <div className="vp-card-inv-inline">
              <span className="vp-card-inv-chip">
                <strong>{vendor.invoiceCount}</strong> inv
              </span>
              <span className={`vp-card-inv-chip ${vendor.paidInvoiceCount > 0 ? 'chip-paid' : 'chip-muted'}`}>
                <strong>{vendor.paidInvoiceCount}</strong> paid
              </span>
              <span className={`vp-card-inv-chip ${vendor.unpaidInvoiceCount > 0 ? 'chip-unpaid' : 'chip-muted'}`}>
                <strong>{vendor.unpaidInvoiceCount}</strong> unpaid
              </span>
            </div>
          </div>
        </div>
        <span className={`vp-state-badge state-${state}`}>{stateLabel}</span>
      </div>

      {(activeCurr || vendor.primaryCurrency) && (
        <div className="vp-card-progress">
          <div className="vp-card-progress-meta">
            <span>
              {activeCurr ? `${activeCurr.currency} Settlement` : 'Payment Progress'}
              {!activeCurr && vendor.currencyTotals.length > 1 ? ` · ${vendor.primaryCurrency}` : ''}
            </span>
            <strong className={`vp-card-pct state-${state}`}>{roundedPercent}% Paid</strong>
          </div>
          <div className="vp-bar">
            <div className="vp-bar-paid" style={{ width: `${paidPercent}%` }} />
          </div>
        </div>
      )}

      <div className="vp-card-currencies">
        <div className="vp-card-currencies-header">
          <span>Currency</span>
          <span>Paid</span>
          <span>Unpaid</span>
          <span>Total</span>
        </div>
        {displayedCurrencies.map((ct) => (
          <div className="vp-card-currency-row" key={ct.currency}>
            <span className={`amount-currency-tag ${getCurrencyClass(ct.currency)}`}>{ct.currency}</span>
            <span className={`vp-card-amt ${parseAmount(ct.paidAmount) > 0 ? 'paid' : 'zero'}`}>
              {parseAmount(ct.paidAmount) > 0 ? formatAmount(ct.paidAmount, ct.currency) : '—'}
            </span>
            <span className={`vp-card-amt ${parseAmount(ct.unpaidAmount) > 0 ? 'unpaid' : 'zero'}`}>
              {parseAmount(ct.unpaidAmount) > 0 ? formatAmount(ct.unpaidAmount, ct.currency) : '—'}
            </span>
            <span className="vp-card-amt total">{formatAmount(ct.totalAmount, ct.currency)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function DetailedTable({
  vendors,
  totals,
  fxRatesAsOf,
  fleet,
  currencyFilter,
  isFiltered,
  sortBy,
  sortDir,
  onSort,
  onSortVendorDetails,
  onExport,
  exportingFleet,
}: {
  vendors: VendorPaymentVendorRow[];
  totals: {
    invoiceCount: number;
    paidInvoiceCount: number;
    unpaidInvoiceCount: number;
    currencyTotals: VendorPaymentCurrencyTotal[];
    paidUsd?: number | string | null;
    unpaidUsd?: number | string | null;
    totalUsd?: number | string | null;
    usdMissingCurrencies?: string[];
  };
  fxRatesAsOf: string | null;
  fleet: Fleet;
  currencyFilter: string | null;
  isFiltered: boolean;
  sortBy: SortColumn;
  sortDir: 'asc' | 'desc';
  onSort: (column: SortColumn) => void;
  onSortVendorDetails: () => void;
  onExport: (targetFleet: Fleet | 'both') => void;
  exportingFleet: Fleet | 'both' | null;
}) {
  function sortIndicator(col: SortColumn) {
    if (sortBy !== col) return null;
    return <span className="sort-indicator">{sortDir === 'asc' ? '▲' : '▼'}</span>;
  }

  const footerSpan = totals.currencyTotals.length;

  return (
    <div className="vp-table-card">
      <div className="vp-table-card-header">
        <div className="vp-table-card-title-group">
          <span className="vp-table-card-badge">{fleet === 'amns' ? 'AMNS Vessels' : 'Other Vessels'}</span>
          <h2 className="vp-table-card-title">
            Vendor Payment Ledger{currencyFilter ? ` · ${currencyFilter}` : ''}
          </h2>
        </div>
        <div className="vp-table-card-right">
          <div className="vp-table-card-stats">
            <span className="vp-table-stat-pill">
              <span>Vendors</span>
              <strong>{vendors.length}</strong>
            </span>
            <span className="vp-table-stat-pill paid">
              <span>Paid Inv.</span>
              <strong>{totals.paidInvoiceCount}</strong>
            </span>
            <span className="vp-table-stat-pill unpaid">
              <span>Unpaid Inv.</span>
              <strong>{totals.unpaidInvoiceCount}</strong>
            </span>
          </div>
          <div className="vp-export-actions">
            <button
              type="button"
              className="vp-export-btn vp-export-btn-primary"
              onClick={() => onExport(fleet)}
              disabled={exportingFleet !== null}
              title={`Download ${fleet === 'amns' ? 'AMNS Vessels' : 'Other Vessels'} detailed ledger to Excel`}
            >
              <ExcelIcon />
              <span>
                {exportingFleet === fleet
                  ? 'Exporting…'
                  : `Export ${fleet === 'amns' ? 'AMNS' : 'Other'} Excel`}
              </span>
            </button>
            <button
              type="button"
              className="vp-export-btn vp-export-btn-secondary"
              onClick={() => onExport('both')}
              disabled={exportingFleet !== null}
              title="Download Excel workbook with both AMNS Vessels and Other Vessels tabs"
            >
              <ExcelIcon />
              <span>{exportingFleet === 'both' ? 'Exporting…' : 'Export Both Fleets'}</span>
            </button>
          </div>
        </div>
      </div>

      <div className="vp-usd-note">
        {fxRatesAsOf
          ? `USD columns convert every currency at live exchange rates as of ${fxRatesAsOf} (refreshed daily).`
          : 'USD columns unavailable — exchange rates could not be fetched.'}
      </div>

      <div className="vendor-payment-scroll">
        <table className="data-table vendor-payment-table">
          <colgroup>
            <col style={{ width: 310 }} />
            <col style={{ width: 110 }} />
            <col style={{ width: 88 }} />
            <col style={{ width: 88 }} />
            <col style={{ width: 92 }} />
            <col style={{ width: 148 }} />
            <col style={{ width: 92 }} />
            <col style={{ width: 148 }} />
            <col style={{ width: 152 }} />
            <col style={{ width: 122 }} />
            <col style={{ width: 140 }} />
            <col style={{ width: 140 }} />
            <col style={{ width: 150 }} />
          </colgroup>
          <thead>
            <tr className="vp-thead-group-row">
              <th rowSpan={2} className="vp-th-left vp-th-single sortable-col" onClick={() => onSort('vendorName')}>
                <div className="th-content-wrap">
                  <span className="th-dot dot-owner" />
                  <span>Vendor {sortIndicator('vendorName')}</span>
                </div>
              </th>
              <th
                rowSpan={2}
                className="vp-th-single sortable-col"
                onClick={onSortVendorDetails}
                title="Which of the standard vendor details (Email, Mobile, Address + the SmartPAL Bank Details tab fields) are on file. Click to sort by fewest/most missing."
              >
                <div className="th-content-wrap center">
                  <span>Vendor Details {sortIndicator('vendorDetailsMissingCount')}</span>
                </div>
              </th>
              <th rowSpan={2} className="vp-th-single sortable-col" onClick={() => onSort('invoiceCount')}>
                <div className="th-content-wrap center">
                  <span className="th-dot dot-total" />
                  <span>Invoices {sortIndicator('invoiceCount')}</span>
                </div>
              </th>
              <th rowSpan={2} className="vp-th-single vp-th-group-end">
                <div className="th-content-wrap center">
                  <span>Currency</span>
                </div>
              </th>
              <th colSpan={2} className="vp-th-group vp-th-group-paid vp-th-group-end">
                <span className="vp-th-group-label">
                  <span className="th-dot dot-paid" />
                  Paid
                </span>
              </th>
              <th colSpan={2} className="vp-th-group vp-th-group-unpaid vp-th-group-end">
                <span className="vp-th-group-label">
                  <span className="th-dot dot-unpaid" />
                  Unpaid
                </span>
              </th>
              <th colSpan={2} className="vp-th-group vp-th-group-total">
                <span className="vp-th-group-label">
                  <span className="th-dot dot-pr" />
                  Overall
                </span>
              </th>
              <th colSpan={3} className="vp-th-group vp-th-group-usd">
                <span className="vp-th-group-label">
                  <span className="th-dot dot-usd" />
                  All Currencies (USD)
                </span>
              </th>
            </tr>
            <tr className="vp-thead-sub-row">
              <th className="vp-th-sub vp-th-sub-paid vp-th-sub-rule sortable-col" onClick={() => onSort('paidInvoiceCount')}>
                <span>Inv. Count {sortIndicator('paidInvoiceCount')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-paid vp-th-sub-num vp-th-group-end sortable-col" onClick={() => onSort('paidAmount')}>
                <span>Amount {sortIndicator('paidAmount')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-unpaid vp-th-sub-rule sortable-col" onClick={() => onSort('unpaidInvoiceCount')}>
                <span>Inv. Count {sortIndicator('unpaidInvoiceCount')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-unpaid vp-th-sub-num vp-th-group-end sortable-col" onClick={() => onSort('unpaidAmount')}>
                <span>Amount {sortIndicator('unpaidAmount')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-num sortable-col" onClick={() => onSort('totalAmount')}>
                <span>Total Amount {sortIndicator('totalAmount')}</span>
              </th>
              <th className="vp-th-sub sortable-col" onClick={() => onSort('paidPercent')}>
                <span>% Paid {sortIndicator('paidPercent')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-usd vp-th-sub-num sortable-col" onClick={() => onSort('paidUsd')}>
                <span>Paid {sortIndicator('paidUsd')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-usd vp-th-sub-num sortable-col" onClick={() => onSort('unpaidUsd')}>
                <span>Unpaid {sortIndicator('unpaidUsd')}</span>
              </th>
              <th className="vp-th-sub vp-th-sub-usd vp-th-sub-num sortable-col" onClick={() => onSort('totalUsd')}>
                <span>Total {sortIndicator('totalUsd')}</span>
              </th>
            </tr>
          </thead>

          {vendors.map((vendor, vIdx) => {
            const currencies = currencyFilter
              ? vendor.currencyTotals.filter((c) => c.currency === currencyFilter)
              : vendor.currencyTotals;
            const span = Math.max(1, currencies.length);
            const groupAlt = vIdx % 2 === 1;
            const state = getVendorPaymentState(vendor);

            if (currencies.length === 0) {
              return (
                <tbody key={vendor.vendorName} className={`vp-vendor-group ${groupAlt ? 'is-alt' : ''}`}>
                  <tr className="vp-row-first vp-row-last">
                    <td className="vp-td-spanned vp-td-vendor">
                      <div className="vp-table-vendor-row">
                        <span className={`vp-table-monogram state-${state}`}>{getVendorInitials(vendor.vendorName)}</span>
                        <div className="vp-table-vendor-wrap">
                          <span className="vp-table-vendor-name" title={vendor.vendorName}>
                            {vendor.vendorName}
                          </span>
                        </div>
                      </div>
                    </td>
                    <td className="vp-td-spanned vp-td-vendor-details">
                      <VendorDetailsPill missingFields={vendor.vendorDetailsMissingFields ?? []} allFields={vendor.vendorDetailsAllFields ?? []} />
                    </td>
                    <td className="vp-td-spanned vp-td-count">
                      <span className="vp-inv-total-num">{vendor.invoiceCount}</span>
                    </td>
                    <td className="vp-td-curr vp-td-group-end">
                      <span className="amount-empty">—</span>
                    </td>
                    <td className="vp-td-spanned vp-td-count vp-td-count-rule">
                      <span className={`vp-inv-badge ${vendor.paidInvoiceCount > 0 ? 'paid' : 'zero'}`}>
                        {vendor.paidInvoiceCount}
                      </span>
                    </td>
                    <td className="vp-amount-cell vp-td-group-end">
                      <span className="amount-empty">—</span>
                    </td>
                    <td className="vp-td-spanned vp-td-count vp-td-count-rule">
                      <span className={`vp-inv-badge ${vendor.unpaidInvoiceCount > 0 ? 'unpaid' : 'zero'}`}>
                        {vendor.unpaidInvoiceCount}
                      </span>
                    </td>
                    <td className="vp-amount-cell vp-td-group-end">
                      <span className="amount-empty">—</span>
                    </td>
                    <td className="vp-amount-cell">
                      <span className="amount-empty">—</span>
                    </td>
                    <td className="vp-pct-cell"><PercentBadge percent={0} /></td>
                    <td className="vp-amount-cell vp-td-usd"><span className="amount-empty">—</span></td>
                    <td className="vp-amount-cell vp-td-usd"><span className="amount-empty">—</span></td>
                    <td className="vp-amount-cell vp-td-usd"><span className="amount-empty">—</span></td>
                  </tr>
                </tbody>
              );
            }

            return (
              <tbody key={vendor.vendorName} className={`vp-vendor-group ${groupAlt ? 'is-alt' : ''}`}>
                {currencies.map((ct, ctIdx) => {
                  const totalAmt = parseAmount(ct.totalAmount);
                  const paidAmt = parseAmount(ct.paidAmount);
                  const pct = totalAmt > 0 ? Math.round((paidAmt / totalAmt) * 100) : 0;
                  const isFirst = ctIdx === 0;
                  const isLast = ctIdx === span - 1;

                  return (
                    <tr
                      key={ct.currency}
                      className={`${isFirst ? 'vp-row-first' : 'vp-row-cont'} ${isLast ? 'vp-row-last' : ''}`}
                    >
                      {isFirst && (
                        <>
                          <td rowSpan={span} className="vp-td-spanned vp-td-vendor">
                            <div className="vp-table-vendor-row">
                              <span className={`vp-table-monogram state-${state}`}>
                                {getVendorInitials(vendor.vendorName)}
                              </span>
                              <div className="vp-table-vendor-wrap">
                                <span className="vp-table-vendor-name" title={vendor.vendorName}>
                                  {vendor.vendorName}
                                </span>
                                {span > 1 && (
                                  <span className="vp-table-currency-count">{span} currencies</span>
                                )}
                              </div>
                            </div>
                          </td>
                          <td rowSpan={span} className="vp-td-spanned vp-td-vendor-details">
                            <VendorDetailsPill missingFields={vendor.vendorDetailsMissingFields ?? []} allFields={vendor.vendorDetailsAllFields ?? []} />
                          </td>
                          <td rowSpan={span} className="vp-td-spanned vp-td-count">
                            <span className="vp-inv-total-num">{vendor.invoiceCount}</span>
                          </td>
                        </>
                      )}
                      <td className="vp-td-curr vp-td-group-end">
                        <span className={`amount-currency-tag vp-curr-pill ${getCurrencyClass(ct.currency)}`}>
                          {ct.currency}
                        </span>
                      </td>
                      {isFirst && (
                        <td rowSpan={span} className="vp-td-spanned vp-td-count vp-td-count-rule">
                          <span className={`vp-inv-badge ${vendor.paidInvoiceCount > 0 ? 'paid' : 'zero'}`}>
                            {vendor.paidInvoiceCount}
                          </span>
                        </td>
                      )}
                      <td className="vp-amount-cell vp-td-group-end">
                        <PlainAmount currency={ct.currency} amount={ct.paidAmount} variant="paid" />
                      </td>
                      {isFirst && (
                        <td rowSpan={span} className="vp-td-spanned vp-td-count vp-td-count-rule">
                          <span className={`vp-inv-badge ${vendor.unpaidInvoiceCount > 0 ? 'unpaid' : 'zero'}`}>
                            {vendor.unpaidInvoiceCount}
                          </span>
                        </td>
                      )}
                      <td className="vp-amount-cell vp-td-group-end">
                        <PlainAmount currency={ct.currency} amount={ct.unpaidAmount} variant="unpaid" />
                      </td>
                      <td className="vp-amount-cell">
                        <PlainAmount currency={ct.currency} amount={ct.totalAmount} variant="total" />
                      </td>
                      <td className="vp-pct-cell">
                        <PercentBadge percent={pct} />
                      </td>
                      {isFirst && (
                        <>
                          <td rowSpan={span} className="vp-td-spanned vp-amount-cell vp-td-usd">
                            <UsdAmount amount={vendor.paidUsd} variant="paid" missing={vendor.usdMissingCurrencies} />
                          </td>
                          <td rowSpan={span} className="vp-td-spanned vp-amount-cell vp-td-usd">
                            <UsdAmount amount={vendor.unpaidUsd} variant="unpaid" missing={vendor.usdMissingCurrencies} />
                          </td>
                          <td rowSpan={span} className="vp-td-spanned vp-amount-cell vp-td-usd">
                            <UsdAmount amount={vendor.totalUsd} variant="total" missing={vendor.usdMissingCurrencies} />
                          </td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            );
          })}

          {footerSpan > 0 && (
            <tfoot>
              {totals.currencyTotals.map((ct, idx) => {
                const totalAmt = parseAmount(ct.totalAmount);
                const paidAmt = parseAmount(ct.paidAmount);
                const pct = totalAmt > 0 ? Math.round((paidAmt / totalAmt) * 100) : 0;
                return (
                  <tr key={ct.currency} className={idx === 0 ? 'vp-tfoot-first' : 'vp-tfoot-cont'}>
                    {idx === 0 && (
                      <>
                        <td rowSpan={footerSpan} colSpan={2} className="vp-tfoot-spanned vp-tfoot-label">
                          <span className="vp-tfoot-title">{isFiltered ? 'Filtered Total' : 'Grand Total'}</span>
                        </td>
                        <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-tfoot-count">
                          <span className="vp-inv-total-num">{totals.invoiceCount}</span>
                        </td>
                      </>
                    )}
                    <td className="vp-td-curr vp-td-group-end">
                      <span className={`amount-currency-tag vp-curr-pill ${getCurrencyClass(ct.currency)}`}>
                        {ct.currency}
                      </span>
                    </td>
                    {idx === 0 && (
                      <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-tfoot-count vp-td-count-rule">
                        <span className="vp-inv-badge paid">{totals.paidInvoiceCount}</span>
                      </td>
                    )}
                    <td className="vp-amount-cell vp-td-group-end">
                      <PlainAmount currency={ct.currency} amount={ct.paidAmount} variant="paid" />
                    </td>
                    {idx === 0 && (
                      <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-tfoot-count vp-td-count-rule">
                        <span className="vp-inv-badge unpaid">{totals.unpaidInvoiceCount}</span>
                      </td>
                    )}
                    <td className="vp-amount-cell vp-td-group-end">
                      <PlainAmount currency={ct.currency} amount={ct.unpaidAmount} variant="unpaid" />
                    </td>
                    <td className="vp-amount-cell">
                      <PlainAmount currency={ct.currency} amount={ct.totalAmount} variant="total" />
                    </td>
                    <td className="vp-pct-cell">
                      <PercentBadge percent={pct} />
                    </td>
                    {idx === 0 && (
                      <>
                        <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-amount-cell vp-td-usd">
                          <UsdAmount amount={totals.paidUsd} variant="paid" missing={totals.usdMissingCurrencies} />
                        </td>
                        <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-amount-cell vp-td-usd">
                          <UsdAmount amount={totals.unpaidUsd} variant="unpaid" missing={totals.usdMissingCurrencies} />
                        </td>
                        <td rowSpan={footerSpan} className="vp-tfoot-spanned vp-amount-cell vp-td-usd">
                          <UsdAmount amount={totals.totalUsd} variant="total" missing={totals.usdMissingCurrencies} />
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tfoot>
          )}
        </table>
      </div>
    </div>
  );
}
