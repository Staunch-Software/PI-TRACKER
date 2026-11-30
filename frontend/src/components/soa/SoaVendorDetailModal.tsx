import { useState } from 'react';
import type { SoaLineItem } from '../../shared';
import { formatAmount, formatDate, formatDateTime } from '../../lib/format';
import { api, ApiError } from '../../lib/api';
import { roleLabel } from '../../shared/roleLabels';
import { SoaMatchBadge } from './SoaMatchBadge';
import { SoaVendorMailModal } from './SoaVendorMailModal';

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
    case 'AMNS_INTERNAL':
      return <span className="soa-action-detail-primary">With AMNS internal approver</span>;
    case 'COMPLETED':
      return <span style={{ color: 'var(--color-text-muted)' }}>Completed</span>;
    default:
      return <span style={{ color: 'var(--color-text-muted)' }}>—</span>;
  }
}

interface Props {
  vendorLabel: string;
  canonicalDomain: string;
  items: SoaLineItem[];
  onClose: () => void;
}

function DownloadIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
      <polyline points="7 10 12 15 17 10"></polyline>
      <line x1="12" y1="15" x2="12" y2="3"></line>
    </svg>
  );
}

function MailIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

export function SoaVendorDetailModal({ vendorLabel, canonicalDomain, items, onClose }: Props) {
  const [mailModalOpen, setMailModalOpen] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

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
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
            </div>
            {vendorLabel}
            <span className="soa-modal-subtitle">
              — {items.length} line item{items.length === 1 ? '' : 's'}
            </span>
          </h2>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button
              type="button"
              className="attachment-view-btn"
              title="Download as Excel"
              onClick={handleDownload}
              disabled={downloading}
            >
              <DownloadIcon />
            </button>
            <button
              type="button"
              className="attachment-view-btn"
              title="Email these line items"
              onClick={() => setMailModalOpen(true)}
            >
              <MailIcon />
            </button>
            <button className="soa-modal-close-icon" onClick={onClose} aria-label="Close">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
            </button>
          </div>
        </div>
        {(downloadError || successMessage) && (
          <div style={{ padding: '10px 32px 0' }}>
            {downloadError && <p className="form-error" style={{ margin: 0 }}>{downloadError}</p>}
            {successMessage && <p style={{ margin: 0, color: 'var(--color-success, #16a34a)', fontSize: 13 }}>{successMessage}</p>}
          </div>
        )}
        <div className="modal-body soa-modal-body">
          <div className="pir-table-scroll" style={{ border: 'none', borderRadius: 0 }}>
            <table className="data-table" style={{ margin: 0 }}>
              <thead>
                <tr>
                  <th style={{ paddingLeft: '32px' }}>Invoice No.</th>
                  <th>Vessel</th>
                  <th>Invoice Date</th>
                  <th>Amount</th>
                  <th>Remaining</th>
                  <th>Currency</th>
                  <th style={{ whiteSpace: 'nowrap', width: '200px' }}>Match Status</th>
                  <th style={{ paddingRight: '32px', width: '220px' }}>Action / Dispute</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td style={{ paddingLeft: '32px', fontWeight: 500 }}>{item.invoiceNumber}</td>
                    <td>{item.vesselName ?? item.vesselNameRaw ?? '—'}</td>
                    <td>{formatDate(item.invoiceDate)}</td>
                    <td style={{ fontWeight: 500 }}>{formatAmount(item.amount)}</td>
                    <td style={{ fontWeight: 500 }}>{formatAmount(item.remainingAmount)}</td>
                    <td><span className="soa-currency-badge">{item.currency ?? '—'}</span></td>
                    <td style={{ whiteSpace: 'nowrap', overflow: 'visible', textOverflow: 'clip' }}>
                      <SoaMatchBadge matchSource={item.matchSource} matchStatusLabel={item.matchStatusLabel} />
                    </td>
                    <td style={{ paddingRight: '32px' }}>{renderActionDetail(item)}</td>
                  </tr>
                ))}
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
