import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../lib/api';
import { formatAmount, formatDate, formatDateTime } from '../../lib/format';
import type { VendorOrderInvoice, VendorOrderPo, VendorOrdersDetail, VendorOrdersVendor } from '../../shared';
import { SearchableSelect } from '../common/SearchableSelect';

import '../../pages/Dashboard.css';
import '../../pages/PIR.css';
import '../../pages/Tracker.css';
import './VendorOrders.css';

type Tab = 'ALL' | 'NOT_RECEIVED' | 'UNPAID' | 'NO_INVOICE';

const TABS: { key: Tab; label: string }[] = [
  { key: 'ALL', label: 'All POs' },
  { key: 'NOT_RECEIVED', label: 'Not received' },
  { key: 'UNPAID', label: 'Awaiting payment' },
  { key: 'NO_INVOICE', label: 'No invoice yet' },
];

const dash = (v: number | null | undefined, suffix = '') => (v === null || v === undefined ? '—' : `${v}${suffix}`);
// Fractional-day figures (averages, registered→approved): always one decimal so 0 / 1 / 5 read as 0.0 / 1.0 / 5.0.
const dec = (v: number | null | undefined, suffix = '') => (v === null || v === undefined ? '—' : `${v.toFixed(1)}${suffix}`);

const isUnpaid = (p: VendorOrderPo) => p.invoices.some((i) => !i.paid);
const longestWait = (p: VendorOrderPo): number | null => {
  const waits = p.invoices.map((i) => i.waitingDays).filter((w): w is number => w !== null);
  return waits.length ? Math.max(...waits) : null;
};

interface KpiProps {
  color: string;
  value: string;
  label: string;
  icon: React.ReactNode;
}

function Kpi({ color, value, label, icon }: KpiProps) {
  return (
    <div className="kpi-card-premium">
      <div className="kpi-accent-bar" style={{ background: color }} />
      <div className="kpi-icon-glass" style={{ background: `${color}1a`, color }}>
        {icon}
      </div>
      <div className="kpi-content">
        <div className="kpi-value-premium">{value}</div>
        <div className="kpi-label-premium">{label}</div>
      </div>
    </div>
  );
}

const svgProps = {
  width: 24,
  height: 24,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2.5,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
};
const ICON_PO = (
  <svg {...svgProps}><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /><line x1="16" y1="13" x2="8" y2="13" /><line x1="16" y1="17" x2="8" y2="17" /></svg>
);
const ICON_BOX = (
  <svg {...svgProps}><path d="M21 8 12 3 3 8v8l9 5 9-5z" /><path d="m3 8 9 5 9-5" /><line x1="12" y1="13" x2="12" y2="21" /></svg>
);
const ICON_PAID = (
  <svg {...svgProps}><rect x="2" y="5" width="20" height="14" rx="2" /><line x1="2" y1="10" x2="22" y2="10" /></svg>
);
const ICON_CLOCK = (
  <svg {...svgProps}><circle cx="12" cy="12" r="9" /><polyline points="12 7 12 12 15 14" /></svg>
);
const ICON_HOURGLASS = (
  <svg {...svgProps}><path d="M6 2h12M6 22h12M7 2v4l5 6-5 6v4M17 2v4l-5 6 5 6v4" /></svg>
);

function InvoiceRows({ invoices }: { invoices: VendorOrderInvoice[] }) {
  if (invoices.length === 0) return <div className="vo-empty">No invoice linked to this PO yet.</div>;
  const missing = (title: string) => <span className="vo-na" title={title}>—</span>;
  return (
    <table className="data-table vo-inner">
      <thead>
        <tr>
          <th>Invoice</th>
          <th>Vendor Inv. No</th>
          <th>Amount</th>
          <th>Registered</th>
          <th>Finally Approved</th>
          <th>Registered → Approved</th>
          <th>Payment</th>
          <th>Paid On</th>
          <th>Approved → Paid</th>
        </tr>
      </thead>
      <tbody>
        {invoices.map((i) => (
          <tr key={i.smartpalInvoiceId}>
            <td>{i.invoiceNo ?? '—'}</td>
            <td>{i.vendorInvoiceNo ?? '—'}</td>
            <td>{i.currencyCode} {formatAmount(i.amount)}</td>
            <td>{i.registeredAt ? formatDateTime(i.registeredAt) : missing('Registration date not captured yet')}</td>
            <td>{i.finallyApprovedAt ? formatDateTime(i.finallyApprovedAt) : missing('Approval date not captured yet — fills in on the next scraper runs')}</td>
            <td>{i.approvalDays !== null ? <strong>{dec(i.approvalDays, ' d')}</strong> : missing('Needs both dates')}</td>
            <td><span className={`vo-badge ${i.paid ? 'vo-ok' : 'vo-warn'}`}>{i.paid ? 'Paid' : 'Unpaid'}</span></td>
            <td>{i.paidAt ? formatDate(i.paidAt) : '—'}</td>
            <td>
              {i.paymentDays !== null ? (
                <strong>{i.paymentDays} d</strong>
              ) : i.waitingDays !== null ? (
                <span className="vo-wait">waiting {i.waitingDays} d</span>
              ) : (
                missing(i.paid ? 'Approval date not captured yet' : 'Needs the approval date')
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function VendorOrdersPage() {
  const [vendorCode, setVendorCode] = useState('');
  const [tab, setTab] = useState<Tab>('ALL');
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState<Set<string>>(new Set());

  const vendorsQ = useQuery({
    queryKey: ['vendor-orders', 'vendors'],
    queryFn: () => api.get<VendorOrdersVendor[]>('/vendor-orders/vendors'),
  });
  const detailQ = useQuery({
    queryKey: ['vendor-orders', 'detail', vendorCode],
    queryFn: () => api.get<VendorOrdersDetail>(`/vendor-orders/${encodeURIComponent(vendorCode)}`),
    enabled: !!vendorCode,
  });

  const options = useMemo(
    () => (vendorsQ.data ?? []).map((v) => ({ value: v.vendorCode, label: `${v.vendorName ?? v.vendorCode} (${v.totalPos} POs)` })),
    [vendorsQ.data],
  );
  const d = detailQ.data;
  const s = d?.summary;

  const counts = useMemo(() => {
    const pos = d?.pos ?? [];
    return {
      ALL: pos.length,
      NOT_RECEIVED: pos.filter((p) => !p.received).length,
      UNPAID: pos.filter(isUnpaid).length,
      NO_INVOICE: pos.filter((p) => p.invoices.length === 0).length,
    } as Record<Tab, number>;
  }, [d]);

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (d?.pos ?? []).filter((p) => {
      if (tab === 'NOT_RECEIVED' && p.received) return false;
      if (tab === 'UNPAID' && !isUnpaid(p)) return false;
      if (tab === 'NO_INVOICE' && p.invoices.length > 0) return false;
      if (!q) return true;
      return [p.poNo, p.vesselName, p.title, p.grnNos, ...p.invoices.flatMap((i) => [i.invoiceNo, i.vendorInvoiceNo])]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q));
    });
  }, [d, tab, search]);

  const toggle = (po: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(po)) next.delete(po);
      else next.add(po);
      return next;
    });

  return (
    <div className="dash-page vo-page">
      {/* ── HEADER ── */}
      <div className="dash-header">
        <div className="dash-header-left">
          <p className="dash-greeting">Vendor Orders</p>
          <h1 className="dash-title">Orders, Receipts &amp; Payment Ageing</h1>
          <p className="dash-subtitle">
            {d
              ? `${d.vendorName ?? d.vendorCode} — ${d.summary.totalPos} PO${d.summary.totalPos === 1 ? '' : 's'}, ${d.summary.totalInvoices} invoice${d.summary.totalInvoices === 1 ? '' : 's'}`
              : 'Pick a vendor from the Vendor Tracker to see its POs, goods receipt, invoices and payments'}
          </p>
        </div>
        <div className="vo-picker">
          <SearchableSelect options={options} value={vendorCode} onChange={(v) => { setVendorCode(v); setOpen(new Set()); }} placeholder="Select a tracked vendor…" />
        </div>
      </div>

      {detailQ.isLoading && <div className="card pir-empty-card">Loading…</div>}
      {detailQ.isError && <div className="card pir-empty-card">Could not load this vendor's orders.</div>}

      {d && s && (
        <>
          {/* ── KPIs ── */}
          <div className="kpi-row vo-kpi-row">
            <Kpi color="#0ea5e9" value={String(s.totalPos)} label="POs raised" icon={ICON_PO} />
            <Kpi color={s.pendingReceiptPos ? '#f59e0b' : '#10b981'} value={`${s.receivedPos} / ${s.totalPos}`} label="Received (GRN)" icon={ICON_BOX} />
            <Kpi color={s.unpaidInvoices ? '#f59e0b' : '#10b981'} value={`${s.paidInvoices} / ${s.totalInvoices}`} label="Invoices paid" icon={ICON_PAID} />
            <Kpi color="#6366f1" value={dec(s.avgInvoiceApprovalDays, ' d')} label="Avg registered → approved" icon={ICON_CLOCK} />
            <Kpi color="#8b5cf6" value={dec(s.avgDaysToPay, ' d')} label="Avg approved → paid" icon={ICON_CLOCK} />
            <Kpi color={s.oldestUnpaidWaitingDays ? '#ef4444' : '#94a3b8'} value={dash(s.oldestUnpaidWaitingDays, ' d')} label="Oldest unpaid waiting" icon={ICON_HOURGLASS} />
          </div>

          {/* ── CONTROLS ── */}
          <div className="pir-controls">
            <div className="pir-tabs-container">
              <div className="pir-tabs-premium">
                {TABS.map((t) => (
                  <button key={t.key} className={`pir-tab-premium${tab === t.key ? ' active' : ''}`} onClick={() => setTab(t.key)}>
                    {t.label}
                    <span className="pir-tab-count">{counts[t.key]}</span>
                  </button>
                ))}
              </div>
            </div>
            <div className="pir-filters">
              <div className="pir-search">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="11" cy="11" r="8" /><path d="m21 21-4.35-4.35" />
                </svg>
                <input type="search" placeholder="Search PO no., vessel, title, GRN, invoice…" value={search} onChange={(e) => setSearch(e.target.value)} />
              </div>
            </div>
          </div>

          <p className="pir-record-count">{rows.length} PO{rows.length === 1 ? '' : 's'} shown</p>

          {/* ── PO TABLE ── */}
          <div className="tracker-table-shell vo-shell">
            <table className="data-table vo-table">
              <thead>
                <tr>
                  <th />
                  <th>PO No</th>
                  <th>Vessel</th>
                  <th>Title</th>
                  <th>Amount</th>
                  <th>Created</th>
                  <th>Approved</th>
                  <th>PO Approval</th>
                  <th>Goods Receipt</th>
                  <th>Invoices</th>
                  <th>Payment</th>
                  <th>Longest Wait</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && (
                  <tr><td colSpan={12} className="vo-empty">{d.pos.length === 0 ? 'No POs found for this vendor name.' : 'No POs match this filter.'}</td></tr>
                )}
                {rows.map((p) => {
                  const paid = p.invoices.filter((i) => i.paid).length;
                  const isOpen = open.has(p.poNo);
                  const wait = longestWait(p);
                  return (
                    <Fragment key={p.poNo}>
                      <tr className="vo-row" onClick={() => toggle(p.poNo)}>
                        <td className="vo-caret">{isOpen ? '▾' : '▸'}</td>
                        <td><strong>{p.poNo}</strong></td>
                        <td>{p.vesselName ?? '—'}</td>
                        <td className="vo-title">{p.title ?? '—'}</td>
                        <td>{p.baseCurrency} {formatAmount(p.baseAmount)}</td>
                        <td>{formatDate(p.createdDate)}</td>
                        <td>{formatDate(p.approvedDate)}</td>
                        <td>{p.poApprovalDays !== null ? `${p.poApprovalDays} d` : '—'}</td>
                        <td>
                          <span className={`vo-badge ${p.received ? 'vo-ok' : 'vo-warn'}`}>{p.received ? 'Received' : 'Not received'}</span>
                          {p.grnNos ? <div className="vo-sub">{p.grnNos}</div> : null}
                        </td>
                        <td>{p.invoices.length}</td>
                        <td>
                          {p.invoices.length === 0 ? (
                            <span className="vo-badge vo-muted">No invoice</span>
                          ) : (
                            <span className={`vo-badge ${paid === p.invoices.length ? 'vo-ok' : 'vo-warn'}`}>{paid}/{p.invoices.length} paid</span>
                          )}
                        </td>
                        <td>{wait !== null ? <span className="vo-wait">{wait} d</span> : '—'}</td>
                      </tr>
                      {isOpen && (
                        <tr className="vo-detail">
                          <td />
                          <td colSpan={11}><InvoiceRows invoices={p.invoices} /></td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          {d.unlinkedInvoices.length > 0 && (
            <div className="vo-unlinked">
              <h3>Invoices not linked to a listed PO ({d.unlinkedInvoices.length})</h3>
              <div className="tracker-table-shell vo-shell">
                <InvoiceRows invoices={d.unlinkedInvoices} />
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
