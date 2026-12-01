import { useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { PaymentStatusCheckResult, PaymentStatusRow } from '../../shared';
import { formatAmount, formatDate } from '../../lib/format';

interface Props {
  onClose: () => void;
}

type FilterMode = 'ALL' | 'NOT_FOUND' | 'FOUND';

export function SoaPaymentStatusModal({ onClose }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PaymentStatusCheckResult | null>(null);
  const [filter, setFilter] = useState<FilterMode>('NOT_FOUND');
  const fileInputRef = useRef<HTMLInputElement>(null);

  const checkMutation = useMutation({
    mutationFn: () => {
      if (!file) throw new ApiError(400, 'Please choose a file to upload');
      const formData = new FormData();
      formData.append('file', file);
      return api.postForm<PaymentStatusCheckResult>('/soa-entries/payment-status-check', formData);
    },
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to check payment status.'),
  });

  const rows: PaymentStatusRow[] = result
    ? result.rows.filter((r) => (filter === 'ALL' ? true : filter === 'NOT_FOUND' ? !r.found : r.found))
    : [];

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal-panel user-modal soa-upload-modal-panel"
        style={result ? { maxWidth: 900 } : undefined}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <h2>Check Payment Status</h2>
          <button className="modal-close" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        {!result ? (
          <>
            <div className="modal-body">
              <p style={{ marginTop: 0, color: 'var(--color-text-muted)', fontSize: 13 }}>
                Upload the daily SAP "Payment Status" export (already-paid invoices). Each row is checked against
                SmartPAL, PIR, invoice mail, Local Invoice Approval, and PI Tracker, so anything paid with no record on our side stands out.
                This is a one-off report — nothing is saved.
              </p>
              <div className="field">
                <label>Payment Status File (.xlsx)</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".xlsx,.xlsm,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  required
                />
              </div>
              {error && <p className="form-error" style={{ marginTop: 14 }}>{error}</p>}
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!file || checkMutation.isPending}
                onClick={() => checkMutation.mutate()}
              >
                {checkMutation.isPending ? 'Checking…' : 'Check'}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="modal-body">
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 14 }}>
                <span style={{ fontSize: 13, color: 'var(--color-text-muted)' }}>
                  {result.totalRows} rows — {result.notFoundCount} not found, {result.foundCount} found
                </span>
                <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                  {(['NOT_FOUND', 'FOUND', 'ALL'] as FilterMode[]).map((m) => (
                    <button
                      key={m}
                      type="button"
                      className={`soa-filter-chip${filter === m ? ' active' : ''}`}
                      onClick={() => setFilter(m)}
                    >
                      {m === 'NOT_FOUND' ? 'Not Found' : m === 'FOUND' ? 'Found' : 'All'}
                    </button>
                  ))}
                </div>
              </div>

              <div className="pir-table-scroll" style={{ maxHeight: 420, border: '1px solid var(--color-border)', borderRadius: 8 }}>
                <table className="data-table" style={{ margin: 0 }}>
                  <thead>
                    <tr>
                      <th>Doc Ref</th>
                      <th>Vendor</th>
                      <th>Amount</th>
                      <th>Date</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr key={i}>
                        <td style={{ fontWeight: 500 }}>{r.docRef}</td>
                        <td>{r.vendorName ?? '—'}</td>
                        <td>
                          {r.amount !== null ? `${r.currency ?? ''} ${formatAmount(r.amount)}` : '—'}
                        </td>
                        <td>{r.docDate ? formatDate(r.docDate) : '—'}</td>
                        <td>
                          {r.found ? (
                            <span className="pir-status-badge soa-status-badge-info">
                              {r.matchSource}
                              {r.matchStatusLabel ? ` — ${r.matchStatusLabel}` : ''}
                            </span>
                          ) : (
                            <span className="pir-status-badge soa-status-badge-danger">Not Found</span>
                          )}
                        </td>
                      </tr>
                    ))}
                    {rows.length === 0 && (
                      <tr>
                        <td colSpan={5} style={{ textAlign: 'center', color: 'var(--color-text-muted)', padding: 24 }}>
                          No rows match this filter.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setResult(null)}>
                Check Another File
              </button>
              <button type="button" className="btn btn-primary" onClick={onClose}>
                Done
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
