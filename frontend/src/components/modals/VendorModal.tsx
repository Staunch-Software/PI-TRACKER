import { useState, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { Vendor } from '../../shared';

function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function BuildingIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="4" y="2" width="16" height="20" rx="2" ry="2" />
      <path d="M9 22v-4h6v4" />
      <path d="M8 6h.01" />
      <path d="M16 6h.01" />
      <path d="M12 6h.01" />
      <path d="M12 10h.01" />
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
  vendor: Vendor | null;
  onClose: () => void;
}

export function VendorModal({ vendor, onClose }: Props) {
  const isEdit = vendor !== null;
  const [name, setName] = useState(vendor?.name ?? '');
  const [email, setEmail] = useState(vendor?.email ?? '');
  const [isActive, setIsActive] = useState(vendor?.isActive ?? true);
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () =>
      isEdit
        ? api.patch<Vendor>(`/vendors/${vendor.id}`, { name, email: email || null, isActive })
        : api.post<Vendor>('/vendors', { name }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vendors'] });
      queryClient.invalidateQueries({ queryKey: ['vendors'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
      onClose();
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to save vendor.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel admin-user-modal" style={{ maxWidth: 540 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="user-modal-header-text">
            <h2>{isEdit ? `Edit Vendor — ${vendor.name}` : 'Add New Vendor'}</h2>
            <p className="user-modal-header-desc">
              {isEdit
                ? 'Update vendor directory name, notice email, and active availability.'
                : 'Register a new vendor name for the PI Tracker dropdown.'}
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
                    <span className="user-modal-card-title-icon"><BuildingIcon /></span>
                    <h3 className="user-modal-card-title">Vendor Profile</h3>
                  </div>
                </div>

                <div className="user-modal-field">
                  <label>Vendor Name</label>
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. WARTSILA SERVICES SWITZERLAND"
                    required
                    autoFocus
                  />
                </div>

                {isEdit && (
                  <div className="user-modal-field" style={{ marginTop: 14 }}>
                    <label>Notice Email</label>
                    <input
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="vendor@example.com"
                    />
                    <span className="user-modal-field-hint">
                      Used by the &ldquo;send vendor notice&rdquo; button on the Tracker page.
                    </span>
                  </div>
                )}
              </div>

              {isEdit && (
                <div className="user-modal-card">
                  <div className="user-modal-card-header">
                    <div className="user-modal-card-title-wrap">
                      <span className="user-modal-card-title-icon"><ShieldIcon /></span>
                      <h3 className="user-modal-card-title">Directory Status</h3>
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
                        Vendor Status: {isActive ? 'Active' : 'Inactive'}
                      </span>
                      <span className="user-active-toggle-desc">
                        {isActive
                          ? 'Appears in PI entry vendor dropdowns.'
                          : 'Hidden from new PI entry vendor dropdowns.'}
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
              {saveMutation.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Vendor'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
