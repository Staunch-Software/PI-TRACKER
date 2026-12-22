import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../lib/api';
import { formatAmount, formatDate, formatDateTime } from '../../lib/format';
import type { VendorOrderInvoice, VendorOrdersDetail, VendorOrdersVendor } from '../../shared';
import { SearchableSelect } from '../common/SearchableSelect';

import '../../pages/Tracker.css';
import './VendorOrders.css';

const dash = (v: number | null | undefined, suffix = '') => (v === null || v === undefined ? '—' : `${v}${suffix}`);
// Fractional-day figures (averages, registered→approved): always one decimal so 0 / 1 / 5 read as 0.0 / 1.0 / 5.0.
const dec = (v: number | null | undefined, suffix = '') => (v === null || v === undefined ? '—' : `${v.toFixed(1)}${suffix}`);

function Kpi({ label, value, tone }: { label: string; value: string; tone?: 'warn' | 'ok' }) {
  return (
    <div className={`vo-kpi${tone ? ` vo-kpi-${tone}` : ''}`}>
      <div className="vo-kpi-value">{value}</div>
      <div className="vo-kpi-label">{label}</div>
    </div>
  );
}

function InvoiceRows({ invoices }: { invoices: VendorOrderInvoice[] }) {
  if (invoices.length === 0) return <div className="vo-empty">No invoice linked to this PO yet.</div>;
  return (
    <table className="data-table vo-inner">
      <thead>
        <tr>
          <th>Invoice</th>
          <th>Vendor Inv. No</th>
          <th>Amount</th>
          <th>Registered</th>
          <th>Finally Approved</th>
          <th>Approval (days)</th>
          <th>Paid</th>
          <th>Paid On</th>
          <th>Approved → Paid (days)</th>
        </tr>
      </thead>
      <tbody>
        {invoices.map((i) => (
          <tr key={i.smartpalInvoiceId}>
            <td>{i.invoiceNo ?? '—'}</td>
            <td>{i.vendorInvoiceNo ?? '—'}</td>
            <td>{i.currencyCode} {formatAmount(i.amount)}</td>
            <td>{formatDateTime(i.registeredAt)}</td>
            <td>{formatDateTime(i.finallyApprovedAt)}</td>
            <td>{dec(i.approvalDays)}</td>
            <td><span className={`vo-badge ${i.paid ? 'vo-ok' : 'vo-warn'}`}>{i.paid ? 'Paid' : 'Unpaid'}</span></td>
            <td>{formatDate(i.paidAt)}</td>
            <td>
              {i.paymentDays !== null ? i.paymentDays : i.waitingDays !== null ? `waiting ${i.waitingDays}` : '—'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function VendorOrdersPage() {
  const [vendorCode, setVendorCode] = useState('');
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

  const toggle = (po: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(po)) next.delete(po);
      else next.add(po);
      return next;
    });

  return (
    <div className="vo-page">
      <div className="vo-header">
        <h1>Vendor Orders</h1>
        <div className="vo-picker">
          <SearchableSelect options={options} value={vendorCode} onChange={setVendorCode} placeholder="Select a tracked vendor…" />
        </div>
      </div>

      {!vendorCode && <div className="vo-empty">Pick a vendor from the Vendor Tracker to see its POs, receipts, invoices and payments.</div>}
      {detailQ.isLoading && <div className="vo-empty">Loading…</div>}
      {detailQ.isError && <div className="vo-empty">Could not load this vendor's orders.</div>}

      {d && s && (
        <>
          <div className="vo-kpis">
            <Kpi label="POs raised" value={String(s.totalPos)} />
            <Kpi label="Received (GRN)" value={`${s.receivedPos} / ${s.totalPos}`} tone={s.pendingReceiptPos ? 'warn' : 'ok'} />
            <Kpi label="Invoices paid" value={`${s.paidInvoices} / ${s.totalInvoices}`} tone={s.unpaidInvoices ? 'warn' : 'ok'} />
            <Kpi label="Avg PO approval" value={dec(s.avgPoApprovalDays, ' d')} />
            <Kpi label="Avg invoice approval" value={dec(s.avgInvoiceApprovalDays, ' d')} />
            <Kpi label="Avg approved → paid" value={dec(s.avgDaysToPay, ' d')} />
            <Kpi label="Oldest unpaid waiting" value={dash(s.oldestUnpaidWaitingDays, ' d')} tone={s.oldestUnpaidWaitingDays ? 'warn' : undefined} />
          </div>

          <div className="tracker-table-shell">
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
                  <th>PO Approval (days)</th>
                  <th>Received</th>
                  <th>Invoices</th>
                  <th>Payment</th>
                </tr>
              </thead>
              <tbody>
                {d.pos.length === 0 && (
                  <tr><td colSpan={11} className="vo-empty">No POs found for this vendor name.</td></tr>
                )}
                {d.pos.map((p) => {
                  const paid = p.invoices.filter((i) => i.paid).length;
                  const isOpen = open.has(p.poNo);
                  return (
                    <Fragment key={p.poNo}>
                      <tr className="vo-row" onClick={() => toggle(p.poNo)}>
                        <td>{isOpen ? '▾' : '▸'}</td>
                        <td>{p.poNo}</td>
                        <td>{p.vesselName ?? '—'}</td>
                        <td>{p.title ?? '—'}</td>
                        <td>{p.baseCurrency} {formatAmount(p.baseAmount)}</td>
                        <td>{formatDate(p.createdDate)}</td>
                        <td>{formatDate(p.approvedDate)}</td>
                        <td>{dash(p.poApprovalDays)}</td>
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
                      </tr>
                      {isOpen && (
                        <tr className="vo-detail">
                          <td />
                          <td colSpan={10}><InvoiceRows invoices={p.invoices} /></td>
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
              <InvoiceRows invoices={d.unlinkedInvoices} />
            </div>
          )}
        </>
      )}
    </div>
  );
}
