import { useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import { formatPlainEmailBodyHtml } from '../../lib/emailBodyFormat';
import { useDirectoryUserSearch } from '../../lib/useDirectoryUserSearch';
import { DirectoryAutocompleteDropdown } from '../shared/DirectoryAutocompleteDropdown';
import type { SoaVendorMailPreview, SoaVendorMailSendResult } from '../../shared';
import '../modals/PendingItemsMailModal.css';

interface Props {
  canonicalDomain: string;
  onClose: () => void;
  onSuccess: (message: string) => void;
}

function MailIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function SendIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="22" y1="2" x2="11" y2="13" />
      <polygon points="22 2 15 22 11 13 2 9 22 2" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function CheckCircleIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
      <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
      <polyline points="22 4 12 14.01 9 11.01" />
    </svg>
  );
}

function FileSpreadsheetIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <polyline points="14 2 14 8 20 8" />
      <path d="M8 13h8" />
      <path d="M8 17h8" />
      <path d="M10 9H8" />
    </svg>
  );
}

function AlertTriangleIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
      <line x1="12" y1="9" x2="12" y2="13" />
      <line x1="12" y1="17" x2="12.01" y2="17" />
    </svg>
  );
}

function EyeIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function EditIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
      <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
    </svg>
  );
}

function EmailChipsInput({
  emails,
  onAdd,
  onRemove,
  placeholder,
}: {
  emails: string[];
  onAdd: (email: string) => void;
  onRemove: (email: string) => void;
  placeholder: string;
}) {
  const [input, setInput] = useState('');
  const { results: suggestions } = useDirectoryUserSearch(input);

  function commit(val: string = input.trim()) {
    if (val) onAdd(val);
    setInput('');
  }

  function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      commit();
    }
  }

  return (
    <div className="pending-mail-chips-box">
      {emails.map((e) => (
        <span key={e} className="pending-mail-chip">
          <span className="pending-mail-chip-text">{e}</span>
          <button type="button" className="pending-mail-chip-remove" onClick={() => onRemove(e)} aria-label={`Remove ${e}`}>
            ×
          </button>
        </span>
      ))}
      <input
        type="email"
        className="pending-mail-chip-input"
        placeholder={placeholder}
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={handleKeyDown}
        onBlur={() => commit()}
      />
      <DirectoryAutocompleteDropdown users={suggestions} exclude={emails} onSelect={commit} />
    </div>
  );
}

export function SoaVendorMailModal({ canonicalDomain, onClose, onSuccess }: Props) {
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [toEmails, setToEmails] = useState<string[]>([]);
  const [ccEmails, setCcEmails] = useState<string[]>([]);
  const [activeTab, setActiveTab] = useState<'details' | 'preview'>('details');
  const [sendError, setSendError] = useState<string | null>(null);

  const { data: previewData, isLoading, error: fetchError } = useQuery({
    queryKey: ['soa-vendor-mail-preview', canonicalDomain],
    queryFn: () => api.post<SoaVendorMailPreview>(`/soa-entries/vendor/${encodeURIComponent(canonicalDomain)}/mail-preview`),
    staleTime: 60_000,
    refetchInterval: false,
  });

  useEffect(() => {
    if (previewData) {
      setSubject(previewData.subject);
      setBody(previewData.body ?? '');
      setToEmails(previewData.defaultToEmails);
      setCcEmails(previewData.defaultCcEmails);
    }
  }, [previewData]);

  const isBodyEdited = previewData ? body !== (previewData.body ?? '') : body.trim().length > 0;

  const previewHtml = useMemo(() => {
    const rawHtml = previewData?.htmlBody ?? '';
    if (!rawHtml || !isBodyEdited) return rawHtml;
    const replacement = formatPlainEmailBodyHtml(body);
    return rawHtml.replace(
      /<!-- SOA_BODY_START -->[\s\S]*?<!-- SOA_BODY_END -->/,
      () => `<!-- SOA_BODY_START -->\n${replacement}\n<!-- SOA_BODY_END -->`
    );
  }, [previewData?.htmlBody, body, isBodyEdited]);

  const sendMutation = useMutation({
    mutationFn: () =>
      api.post<SoaVendorMailSendResult>(`/soa-entries/vendor/${encodeURIComponent(canonicalDomain)}/mail-send`, {
        subject,
        body: isBodyEdited ? body : null,
        toEmails,
        ccEmails,
      }),
    onSuccess: (res) => {
      onSuccess(`Email successfully dispatched to ${res.recipients.length} recipient(s) with attachment "${res.attachmentFilename}".`);
      onClose();
    },
    onError: (err) => setSendError(err instanceof ApiError ? err.message : 'Failed to send email.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSendError(null);
    sendMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel pending-mail-modal" onClick={(e) => e.stopPropagation()}>
        <div className="pending-mail-modal-header">
          <div className="pending-mail-header-left">
            <div className="pending-mail-header-icon">
              <MailIcon />
            </div>
            <div className="pending-mail-title-wrap">
              <h2>
                <span>Send SOA Line Items{previewData ? ` — ${previewData.vendorLabel}` : ''}</span>
              </h2>
              <p className="pending-mail-title-desc">
                Review recipients, customize subject &amp; body, preview the email, and send with the Excel workbook attached.
              </p>
            </div>
          </div>
          <button className="modal-close" onClick={onClose} aria-label="Close modal">
            <CloseIcon />
          </button>
        </div>

        {isLoading ? (
          <div className="pending-mail-loading-state">
            <div className="pending-mail-spinner" />
            <div>Generating email preview…</div>
          </div>
        ) : fetchError ? (
          <div className="modal-body">
            <div className="pending-mail-error-banner">
              <AlertTriangleIcon />
              <span>{fetchError instanceof ApiError ? fetchError.message : 'Failed to generate preview.'}</span>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
            <div className="pending-mail-modal-body">
              <div className="pending-mail-sender-card">
                <div className="pending-mail-sender-info">
                  <span className="pending-mail-sender-label">From Mailbox:</span>
                  <span className="pending-mail-sender-addr">{previewData?.fromMailbox}</span>
                </div>
                <span className="pending-mail-verified-badge">
                  <CheckCircleIcon />
                  <span>Verified Sender</span>
                </span>
              </div>

              <div className="pending-mail-attachment-card">
                <div className="pending-mail-attachment-left">
                  <div className="pending-mail-attachment-icon">
                    <FileSpreadsheetIcon />
                  </div>
                  <div>
                    <div className="pending-mail-attachment-name">{previewData?.attachmentFilename}</div>
                    <div className="pending-mail-attachment-desc" style={{ marginTop: '4px' }}>
                      Generated Excel workbook (.xlsx) with this vendor's current SOA line items
                    </div>
                  </div>
                </div>
                <span className="pending-mail-attachment-badge">{previewData?.itemsCount} Items</span>
              </div>

              <div className="pending-mail-preview-wrapper">
                <div className="pending-mail-preview-top">
                  <span className="pending-mail-preview-title">
                    {activeTab === 'details' ? (
                      <>
                        <EditIcon /> Email Configuration &amp; Recipients
                      </>
                    ) : (
                      <>
                        <EyeIcon /> Preview
                      </>
                    )}
                  </span>
                  <div className="pending-mail-tab-pills">
                    <button
                      type="button"
                      className={`pending-mail-tab-btn ${activeTab === 'details' ? 'active' : ''}`}
                      onClick={() => setActiveTab('details')}
                    >
                      Email Details
                    </button>
                    <button
                      type="button"
                      className={`pending-mail-tab-btn ${activeTab === 'preview' ? 'active' : ''}`}
                      onClick={() => setActiveTab('preview')}
                    >
                      Preview
                    </button>
                  </div>
                </div>

                {activeTab === 'details' ? (
                  <div className="pending-mail-section-card" style={{ padding: 0, border: 'none', boxShadow: 'none' }}>
                    <div className="pending-mail-field-row">
                      <div className="pending-mail-field-header">
                        <label className="pending-mail-field-label">
                          <span>To (Recipients):</span>
                        </label>
                      </div>
                      <EmailChipsInput
                        emails={toEmails}
                        onAdd={(e) => setToEmails((prev) => (prev.includes(e) ? prev : [...prev, e]))}
                        onRemove={(e) => setToEmails((prev) => prev.filter((x) => x !== e))}
                        placeholder="Type email &amp; press Enter to add…"
                      />
                    </div>

                    <div className="pending-mail-field-row">
                      <div className="pending-mail-field-header">
                        <label className="pending-mail-field-label">
                          <span>CC (Optional):</span>
                        </label>
                      </div>
                      <EmailChipsInput
                        emails={ccEmails}
                        onAdd={(e) => setCcEmails((prev) => (prev.includes(e) ? prev : [...prev, e]))}
                        onRemove={(e) => setCcEmails((prev) => prev.filter((x) => x !== e))}
                        placeholder="Add CC email &amp; press Enter…"
                      />
                    </div>

                    <div className="pending-mail-field-row">
                      <label className="pending-mail-field-label">
                        <span>Subject Line:</span>
                      </label>
                      <input
                        type="text"
                        className="pending-mail-text-input"
                        value={subject}
                        onChange={(e) => setSubject(e.target.value)}
                        placeholder="Enter email subject"
                        required
                      />
                    </div>

                    <div className="pending-mail-field-row">
                      <div className="pending-mail-field-header">
                        <label className="pending-mail-field-label" htmlFor="soa-mail-body-input">
                          <span>Body:</span>
                          <span style={{ color: '#64748B', fontWeight: 400 }}>
                            (Message shown above the SOA line-items table)
                          </span>
                        </label>
                        {isBodyEdited && previewData?.body !== undefined && (
                          <button
                            type="button"
                            className="pending-mail-action-btn"
                            onClick={() => setBody(previewData.body ?? '')}
                          >
                            Reset Default
                          </button>
                        )}
                      </div>
                      <textarea
                        id="soa-mail-body-input"
                        className="pending-mail-textarea"
                        value={body}
                        onChange={(e) => setBody(e.target.value)}
                        placeholder="Enter email message (optional)…"
                        rows={4}
                      />
                    </div>
                  </div>
                ) : (
                  <div>
                    <div className="pending-mail-iframe-container">
                      <iframe title="Email Body Preview" className="pending-mail-iframe" srcDoc={previewHtml} sandbox="allow-same-origin" />
                    </div>
                  </div>
                )}
              </div>

              {sendError && (
                <div className="pending-mail-error-banner">
                  <AlertTriangleIcon />
                  <span>{sendError}</span>
                </div>
              )}
            </div>

            <div className="pending-mail-modal-footer">
              <div className="pending-mail-footer-summary">
                Delivery: <strong>{toEmails.length}</strong> recipient{toEmails.length !== 1 ? 's' : ''}
                {ccEmails.length > 0 && (
                  <span>
                    {' '}· <strong>{ccEmails.length}</strong> CC
                  </span>
                )}
              </div>
              <div className="pending-mail-footer-actions">
                <button type="button" className="btn btn-secondary" onClick={onClose} disabled={sendMutation.isPending}>
                  Cancel
                </button>
                <button type="submit" className="pending-mail-btn-send" disabled={sendMutation.isPending || toEmails.length === 0}>
                  <SendIcon />
                  <span>{sendMutation.isPending ? 'Sending Email…' : 'Send Email Now'}</span>
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
