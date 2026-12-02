import { useState, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { OwnerRecipient } from '../../shared';

function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function MailIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function ShieldIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    </svg>
  );
}

function AlertCircleIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <line x1="12" y1="8" x2="12" y2="12" />
      <line x1="12" y1="16" x2="12.01" y2="16" />
    </svg>
  );
}

interface Props {
  recipient: OwnerRecipient | null;
  onClose: () => void;
}

export function OwnerRecipientModal({ recipient, onClose }: Props) {
  const isEdit = recipient !== null;
  const [name, setName] = useState(recipient?.name ?? '');
  const [email, setEmail] = useState(recipient?.email ?? '');
  const [isActive, setIsActive] = useState(recipient?.isActive ?? true);
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () =>
      isEdit
        ? api.patch<OwnerRecipient>(`/owner-recipients/${recipient.id}`, { name: name || null, email, isActive })
        : api.post<OwnerRecipient>('/owner-recipients', { name: name || null, email }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-owner-recipients'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
      onClose();
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to save recipient.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel admin-user-modal" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="user-modal-header-text">
            <h2>{isEdit ? `Edit Recipient — ${recipient.email}` : 'Add Owner Recipient'}</h2>
            <p className="user-modal-header-desc">
              Configure who receives automated owner reminder emails from the Tracker.
            </p>
          </div>
          <button className="modal-close" onClick={onClose} aria-label="Close modal">
            <CloseIcon />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body">
            <div className="user-modal-form-shell">
              <div className="user-modal-card">
                <div className="user-modal-card-header">
                  <div className="user-modal-card-title-wrap">
                    <span className="user-modal-card-title-icon"><MailIcon /></span>
                    <h3 className="user-modal-card-title">Recipient Details</h3>
                  </div>
                </div>

                <div className="user-modal-grid-2col">
                  <div className="user-modal-field">
                    <label>Name (Optional)</label>
                    <input
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="e.g. Fleet Manager"
                    />
                  </div>

                  <div className="user-modal-field">
                    <label>Email Address</label>
                    <input
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="recipient@ozellar.com"
                      required
                      autoFocus
                    />
                  </div>
                </div>
              </div>

              {isEdit && (
                <div className="user-modal-card">
                  <div className="user-modal-card-header">
                    <div className="user-modal-card-title-wrap">
                      <span className="user-modal-card-title-icon"><ShieldIcon /></span>
                      <h3 className="user-modal-card-title">Delivery Status</h3>
                    </div>
                  </div>

                  <div
                    className={`user-active-toggle-card ${isActive ? 'active' : 'inactive'}`}
                    onClick={() => setIsActive(!isActive)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === ' ' || e.key === 'Enter') {
                        e.preventDefault();
                        setIsActive(!isActive);
                      }
                    }}
                  >
                    <div className="user-active-toggle-left">
                      <span className="user-active-toggle-title">
                        Email Delivery: {isActive ? 'Active' : 'Paused'}
                      </span>
                      <span className="user-active-toggle-desc">
                        {isActive
                          ? 'Included in owner reminder email dispatches.'
                          : 'Excluded from owner reminder email dispatches.'}
                      </span>
                    </div>
                    <span className={`user-status-pill ${isActive ? 'active' : 'inactive'}`}>
                      {isActive ? 'Active' : 'Inactive'}
                    </span>
                  </div>
                </div>
              )}
            </div>

            {error && (
              <div className="admin-delete-modal-error" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <AlertCircleIcon />
                <span>{error}</span>
              </div>
            )}
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saveMutation.isPending}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saveMutation.isPending}>
              {saveMutation.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Recipient'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
