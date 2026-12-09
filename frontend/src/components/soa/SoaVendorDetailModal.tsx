import { useMemo, useState } from 'react';
import { SoaMatchSource, type SoaLineItem } from '../../shared';
import { formatAmount, formatDate, formatDateTime } from '../../lib/format';
import { api, ApiError } from '../../lib/api';
import { roleLabel } from '../../shared/roleLabels';
import { SoaMatchBadge } from './SoaMatchBadge';
import { SoaVendorMailModal } from './SoaVendorMailModal';

import './SoaVendorDetailModal.css';

interface Props {
  vendorLabel: string;
  canonicalDomain: string;
  items: SoaLineItem[];
  onClose: () => void;
}

function DownloadIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="7 10 12 15 17 10" />
      <line x1="12" y1="15" x2="12" y2="3" />
    </svg>
  );
}

function MailIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function getCurrencyClass(currency: string | null | undefined): string {
  const c = (currency ?? '').trim().toUpperCase();
  if (c === 'USD') return 'currency-usd';
  if (c === 'EUR') return 'currency-eur';
  if (c === 'INR') return 'currency-inr';
  return 'currency-other';
}

function toNumeric(val: number | string | null | undefined): number {
  if (val === null || val === undefined || val === '') return 0;
  const n = typeof val === 'string' ? Number(val) : val;
  return Number.isNaN(n) ? 0 : n;
}

function renderActionDetail(item: SoaLineItem) {
  switch (item.actionOwnerRole) {
    case 'DISPUTED':
      return (
        <div className="soa-action-detail soa-action-detail-disputed">
          <span className="soa-action-detail-primary">Disputed by {item.disputedBy ?? 'Unknown'}</span>
          {item.disputedAt && <span className="soa-action-detail-secondary">{formatDateTime(item.disputedAt)}</span>}
          {item.disputedRemarks && <span className="soa-action-detail-secondary">{item.disputedRemarks}</span>}
        </div>
      );
    case 'TSI':
    case 'TA':
      return (
        <div className="soa-action-detail">
          <span className="soa-action-detail-primary">Pending with {roleLabel(item.actionOwnerRole)}</span>
          <span className="soa-action-detail-secondary">{item.actionOwnerName}</span>
        </div>
      );
    case 'PIR':
      return (
        <div className="soa-action-detail">
          <span className="soa-action-detail-primary">Pending with PIR</span>
          <span className="soa-action-detail-secondary">{item.actionOwnerName}</span>
        </div>
      );
    case 'AMNS_INTERNAL':
      return <span className="soa-action-detail-primary">With AMNS internal approver</span>;
    case 'COMPLETED':
      return <span style={{ color: 'var(--color-text-muted)' }}>Completed</span>;
    default:
      return <span style={{ color: 'var(--color-text-muted)' }}>—</span>;
  }
}

export function SoaVendorDetailModal({ vendorLabel, canonicalDomain, items, onClose }: Props) {
  const [mailModalOpen, setMailModalOpen] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const summary = useMemo(() => {
    const totalsByCurrency: Record<string, number> = {};
    let matchedCount = 0;
    let triageCount = 0;

    for (const item of items) {
      if (item.matchSource === SoaMatchSource.NONE) {
        triageCount += 1;
      } else {
        matchedCount += 1;
      }
      const cur = (item.currency ?? '').trim().toUpperCase() || 'OTHER';
      const val = toNumeric(item.remainingAmount ?? item.amount);
      totalsByCurrency[cur] = (totalsByCurrency[cur] ?? 0) + val;
    }

    return {
      totals: Object.entries(totalsByCurrency),
      matchedCount,
      triageCount,
    };
  }, [items]);

  async function handleDownload() {
    setDownloadError(null);
    setDownloading(true);
    try {
      const { blob, filename } = await api.getBlob(`/soa-entries/vendor/${encodeURIComponent(canonicalDomain)}/export`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename ?? `SOA_${vendorLabel}.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setDownloadError(err instanceof ApiError ? err.message : 'Failed to download Excel.');
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="modal-overlay soa-modal-overlay" onClick={onClose}>
      <div className="modal-panel soa-modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header soa-modal-header">
          <h2 className="soa-modal-title">
            <div className="soa-modal-icon-wrap">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="16" y1="13" x2="8" y2="13" />
                <line x1="16" y1="17" x2="8" y2="17" />
                <polyline points="10 9 9 9 8 9" />
              </svg>
            </div>
            <span>{vendorLabel}</span>
            <span className="soa-modal-subtitle">
              — {items.length} line item{items.length === 1 ? '' : 's'}
            </span>
          </h2>
          <div className="soa-modal-header-actions">
            <button
              type="button"
              className="soa-modal-action-btn download"
              title="Download line items as Excel"
              onClick={handleDownload}
              disabled={downloading}
            >
              <DownloadIcon />
              <span>{downloading ? 'Downloading…' : 'Download Excel'}</span>
            </button>
            <button
              type="button"
              className="soa-modal-action-btn mail"
              title="Compose and send email with these line items"
              onClick={() => setMailModalOpen(true)}
            >
              <MailIcon />
              <span>Send Email</span>
            </button>
            <button className="soa-modal-close-icon" onClick={onClose} aria-label="Close">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        </div>

        <div className="soa-detail-summary-strip">
          <div className="soa-detail-summary-left">
            <span className="soa-detail-summary-label">Total Outstanding:</span>
            {summary.totals.map(([cur, total]) => (
              <span key={cur} className="soa-detail-total-chip">
                <span className={`soa-detail-currency-tag ${getCurrencyClass(cur)}`}>{cur}</span>
                <strong>{formatAmount(total)}</strong>
              </span>
            ))}
          </div>
          <div className="soa-detail-summary-right">
            <span className="soa-detail-match-pill matched">{summary.matchedCount} Matched</span>
            {summary.triageCount > 0 && (
              <span className="soa-detail-match-pill triage">{summary.triageCount} Needs Triage</span>
            )}
          </div>
        </div>

        {downloadError && (
          <div className="soa-detail-feedback error">
            <span>{downloadError}</span>
          </div>
        )}
        {successMessage && (
          <div className="soa-detail-feedback success">
            <span>{successMessage}</span>
          </div>
        )}

        <div className="modal-body soa-modal-body">
          <div className="soa-detail-scroll">
            <table className="soa-detail-table">
              <colgroup>
                <col style={{ width: 195 }} />
                <col style={{ width: 160 }} />
                <col style={{ width: 115 }} />
                <col style={{ width: 125 }} />
                <col style={{ width: 125 }} />
                <col style={{ width: 130 }} />
                <col style={{ width: 185 }} />
                <col style={{ width: 165 }} />
              </colgroup>
              <thead>
                <tr>
                  <th>Invoice No.</th>
                  <th>Vessel</th>
                  <th>Invoice Date</th>
                  <th className="soa-col-num">Amount</th>
                  <th className="soa-col-num">Remaining</th>
                  <th className="soa-col-center">Currency</th>
                  <th>Match Status</th>
                  <th>Action / Dispute</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const remVal = toNumeric(item.remainingAmount);
                  const isSettled = item.remainingAmount !== null && item.remainingAmount !== undefined && remVal <= 0;
                  return (
                    <tr key={item.id} className="soa-detail-row">
                      <td className="soa-detail-invoice-no">
                        {item.invoiceNumber}
                      </td>
                      <td className="soa-detail-vessel">
                        {item.vesselName ?? item.vesselNameRaw ?? '—'}
                      </td>
                      <td className="soa-detail-date">{formatDate(item.invoiceDate)}</td>
                      <td className="soa-col-num soa-detail-amount">{formatAmount(item.amount)}</td>
                      <td className={`soa-col-num soa-detail-remaining${isSettled ? ' settled' : ''}`}>
                        {formatAmount(item.remainingAmount)}
                      </td>
                      <td className="soa-col-center">
                        {item.currency ? (
                          <span className={`soa-detail-currency-tag ${getCurrencyClass(item.currency)}`}>
                            {item.currency.trim().toUpperCase()}
                          </span>
                        ) : (
                          <span className="soa-detail-muted-dash">—</span>
                        )}
                      </td>
                      <td className="soa-detail-status-cell">
                        <SoaMatchBadge matchSource={item.matchSource} matchStatusLabel={item.matchStatusLabel} />
                      </td>
                      <td className="soa-detail-action-cell">
                        {renderActionDetail(item)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="modal-footer soa-modal-footer">
          <button type="button" className="soa-btn-close" onClick={onClose}>
            Close
          </button>
        </div>
      </div>

      {mailModalOpen && (
        <SoaVendorMailModal
          canonicalDomain={canonicalDomain}
          onClose={() => setMailModalOpen(false)}
          onSuccess={(message) => setSuccessMessage(message)}
        />
      )}
    </div>
  );
}
