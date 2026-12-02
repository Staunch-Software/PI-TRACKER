import { useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api } from '../../lib/api';
import type { VendorPaymentCurrencyTotal, VendorPaymentSummaryResponse, VendorPaymentVendorRow } from '../../shared';
import { SearchIcon } from '../common/SearchIcon';

type Fleet = 'amns' | 'other';
type View = 'dashboard' | 'detailed';

function ShipIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
      <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
      <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
    </svg>
  );
}

function parseAmount(amount: number | string | null | undefined): number {
  if (amount === null || amount === undefined || amount === '') return 0;
  const num = typeof amount === 'string' ? Number(amount) : amount;
  return Number.isNaN(num) ? 0 : num;
}

function getCurrencyClass(currency: string): string {
  const c = currency.trim().toUpperCase();
  if (c === 'USD') return 'currency-usd';
  if (c === 'EUR') return 'currency-eur';
  if (c === 'INR') return 'currency-inr';
  return 'currency-other';
}

function formatAmount(amount: number | string | null | undefined, currency: string): string {
  const num = parseAmount(amount);
  const locale = currency.trim().toUpperCase() === 'INR' ? 'en-IN' : 'en-US';
  return num.toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function CurrencyAmount({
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
  return (
    <span className="amount-display">
      <span className={`amount-currency-tag ${getCurrencyClass(currency)}`}>{currency}</span>
      <span className={`amount-value ${valueClass}`}>{formatAmount(amount, currency)}</span>
    </span>
  );
}

export function VendorPaymentPage() {
  const [fleet, setFleet] = useState<Fleet>('amns');
  const [view, setView] = useState<View>('dashboard');
  const [search, setSearch] = useState('');

  const summaryQuery = useQuery({
    queryKey: ['vendor-payment-summary', fleet],
    queryFn: () => api.get<VendorPaymentSummaryResponse>(`/pending-items/vendor-payment-summary?fleet=${fleet}`),
    placeholderData: keepPreviousData,
  });

  const data = summaryQuery.data;

  const filteredVendors = useMemo(() => {
    if (!data) return [];
    const q = search.trim().toLowerCase();
    if (!q) return data.vendors;
    return data.vendors.filter((v) => v.vendorName.toLowerCase().includes(q));
  }, [data, search]);

  return (
    <div className="vendor-payment-view">
      <div className="fleet-row">
        <div className="fleet-tabs" role="tablist" aria-label="Fleet segment">
          <button
            type="button"
            role="tab"
            aria-selected={fleet === 'amns'}
            className={`fleet-tab ${fleet === 'amns' ? 'active' : ''}`}
            onClick={() => setFleet('amns')}
          >
            <ShipIcon />
            <span>AMNS Vessels</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={fleet === 'other'}
            className={`fleet-tab ${fleet === 'other' ? 'active' : ''}`}
            onClick={() => setFleet('other')}
          >
            <ShipIcon />
            <span>Other Vessels</span>
          </button>
        </div>

        <div className="view-toggle" role="tablist" aria-label="Vendor payment view">
          <button type="button" className={view === 'dashboard' ? 'active' : ''} onClick={() => setView('dashboard')}>
            Dashboard
          </button>
          <button type="button" className={view === 'detailed' ? 'active' : ''} onClick={() => setView('detailed')}>
            Detailed
          </button>
        </div>
      </div>

      <div className="tracker-toolbar vendor-payment-toolbar">
        <div className="tracker-search-wrap">
          <SearchIcon />
          <input
            type="search"
            placeholder="Search vendor name…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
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
      ) : data ? (
        <>
          <div className="vp-kpis">
            <div className="vp-kpi">
              <span className="vp-kpi-label">Vendors</span>
              <span className="vp-kpi-value">{data.totals.vendorCount}</span>
            </div>
            <div className="vp-kpi">
              <span className="vp-kpi-label">Invoices</span>
              <span className="vp-kpi-value">{data.totals.invoiceCount}</span>
            </div>
            {data.totals.currencyTotals.map((ct) => (
              <div className="vp-kpi vp-kpi-currency" key={ct.currency}>
                <span className="vp-kpi-label">{ct.currency} Total</span>
                <span className="vp-kpi-value">{formatAmount(ct.totalAmount, ct.currency)}</span>
                <div className="vp-kpi-split">
                  <span className="vp-kpi-paid">Paid {formatAmount(ct.paidAmount, ct.currency)}</span>
                  <span className="vp-kpi-unpaid">Unpaid {formatAmount(ct.unpaidAmount, ct.currency)}</span>
                </div>
              </div>
            ))}
          </div>

          {filteredVendors.length === 0 ? (
            <div className="tracker-table-card">
              <div className="tracker-empty">No vendors match &ldquo;{search}&rdquo;.</div>
            </div>
          ) : view === 'dashboard' ? (
            <div className="vp-vendor-list">
              {filteredVendors.map((vendor) => (
                <VendorCard key={vendor.vendorName} vendor={vendor} />
              ))}
            </div>
          ) : (
            <DetailedTable vendors={filteredVendors} totals={data.totals.currencyTotals} />
          )}
        </>
      ) : null}
    </div>
  );
}

function VendorCard({ vendor }: { vendor: VendorPaymentVendorRow }) {
  const paidPercent = vendor.paidPercent ?? 0;
  return (
    <div className="vp-vendor-card">
      <div className="vp-vendor-card-top">
        <div>
          <div className="vp-vendor-name">{vendor.vendorName}</div>
          <div className="vp-vendor-meta">
            {vendor.invoiceCount} invoice{vendor.invoiceCount === 1 ? '' : 's'} · {vendor.paidInvoiceCount} paid, {vendor.unpaidInvoiceCount} unpaid
          </div>
        </div>
      </div>
      {vendor.primaryCurrency && (
        <div className="vp-bar">
          <div className="vp-bar-paid" style={{ width: `${paidPercent}%` }} />
          <div className="vp-bar-unpaid" style={{ width: `${100 - paidPercent}%` }} />
        </div>
      )}
      <div className="vp-currency-breakdown">
        {vendor.currencyTotals.map((ct) => (
          <span className="vp-currency-chip" key={ct.currency}>
            <span className={`amount-currency-tag ${getCurrencyClass(ct.currency)}`}>{ct.currency}</span>
            Paid {formatAmount(ct.paidAmount, ct.currency)} · Unpaid {formatAmount(ct.unpaidAmount, ct.currency)}
          </span>
        ))}
      </div>
    </div>
  );
}

function DetailedTable({
  vendors,
  totals,
}: {
  vendors: VendorPaymentVendorRow[];
  totals: VendorPaymentCurrencyTotal[];
}) {
  const rows: { vendorName: string; invoiceCount: number; currency: VendorPaymentCurrencyTotal }[] = [];
  for (const vendor of vendors) {
    for (const ct of vendor.currencyTotals) {
      rows.push({ vendorName: vendor.vendorName, invoiceCount: vendor.invoiceCount, currency: ct });
    }
  }

  return (
    <div className="tracker-table-shell">
      <div className="vendor-payment-scroll">
        <table className="data-table vendor-payment-table">
          <colgroup>
            <col style={{ width: 280 }} />
            <col style={{ width: 100 }} />
            <col style={{ width: 170 }} />
            <col style={{ width: 170 }} />
            <col style={{ width: 170 }} />
            <col style={{ width: 90 }} />
          </colgroup>
          <thead>
            <tr>
              <th>Vendor</th>
              <th>Invoices</th>
              <th>Paid Amount</th>
              <th>Unpaid Amount</th>
              <th>Total</th>
              <th>% Paid</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, idx) => {
              const pct = row.currency.totalAmount
                ? Math.round((parseAmount(row.currency.paidAmount) / parseAmount(row.currency.totalAmount)) * 100)
                : 0;
              return (
                <tr key={`${row.vendorName}-${row.currency.currency}-${idx}`}>
                  <td className="vendor-cell">{row.vendorName}</td>
                  <td>{row.invoiceCount}</td>
                  <td><CurrencyAmount currency={row.currency.currency} amount={row.currency.paidAmount} variant="paid" /></td>
                  <td><CurrencyAmount currency={row.currency.currency} amount={row.currency.unpaidAmount} variant="unpaid" /></td>
                  <td><CurrencyAmount currency={row.currency.currency} amount={row.currency.totalAmount} variant="total" /></td>
                  <td>{pct}%</td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            {totals.map((ct) => (
              <tr key={ct.currency}>
                <td>Total ({ct.currency})</td>
                <td></td>
                <td><CurrencyAmount currency={ct.currency} amount={ct.paidAmount} variant="paid" /></td>
                <td><CurrencyAmount currency={ct.currency} amount={ct.unpaidAmount} variant="unpaid" /></td>
                <td><CurrencyAmount currency={ct.currency} amount={ct.totalAmount} variant="total" /></td>
                <td></td>
              </tr>
            ))}
          </tfoot>
        </table>
      </div>
    </div>
  );
}
