import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import type { OwnerRecipient } from '../../shared';
import { ConfirmDialog } from '../../components/modals/ConfirmDialog';
import { OwnerRecipientModal } from '../../components/modals/OwnerRecipientModal';
import { EditIcon } from '../../components/common/EditIcon';
import { SearchIcon } from '../../components/common/SearchIcon';
import { Toast } from '../../components/common/Toast';
import { ModernDropdown, type ModernDropdownOption } from '../../components/common/ModernDropdown';

import './AdminUsersPage.css';
import './AdminVesselsPage.css';

/* ── Clean SVG Icons (Zero Emojis) ── */
function MailIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function CheckCircleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
      <polyline points="22 4 12 14.01 9 11.01" />
    </svg>
  );
}

function PauseCircleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <line x1="10" y1="15" x2="10" y2="9" />
      <line x1="14" y1="15" x2="14" y2="9" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function StatusToggleIcon({ active }: { active: boolean }) {
  return active ? (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <line x1="4.93" y1="4.93" x2="19.07" y2="19.07" />
    </svg>
  ) : (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="23 4 23 10 17 10" />
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
    </svg>
  );
}

function getInitials(name: string | null, email: string): string {
  const source = (name && name.trim()) || email.split('@')[0];
  const parts = source.trim().split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (source.slice(0, 2) || '--').toUpperCase();
}

const STATUS_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All Statuses' },
  { value: 'ACTIVE', label: 'Active Only' },
  { value: 'INACTIVE', label: 'Inactive Only' },
];

export function AdminOwnerRecipientsPage() {
  const [modalRecipient, setModalRecipient] = useState<OwnerRecipient | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [confirmRecipient, setConfirmRecipient] = useState<OwnerRecipient | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const queryClient = useQueryClient();

  const recipientsQuery = useQuery({
    queryKey: ['admin-owner-recipients'],
    queryFn: () => api.get<OwnerRecipient[]>('/owner-recipients?include_inactive=true'),
  });

  const allRecipients = recipientsQuery.data ?? [];

  const stats = useMemo(() => {
    const active = allRecipients.filter((r) => r.isActive).length;
    return {
      total: allRecipients.length,
      active,
      inactive: allRecipients.length - active,
    };
  }, [allRecipients]);

  const filteredRecipients = useMemo(() => {
    return allRecipients.filter((r) => {
      if (search) {
        const q = search.toLowerCase().trim();
        const hit = (r.name ?? '').toLowerCase().includes(q) || r.email.toLowerCase().includes(q);
        if (!hit) return false;
      }
      if (statusFilter === 'ACTIVE' && !r.isActive) return false;
      if (statusFilter === 'INACTIVE' && r.isActive) return false;
      return true;
    });
  }, [allRecipients, search, statusFilter]);

  const hasActiveFilters = search !== '' || statusFilter !== 'ALL';

  function resetFilters() {
    setSearch('');
    setStatusFilter('ALL');
  }

  const deactivateMutation = useMutation({
    mutationFn: (recipient: OwnerRecipient) =>
      api.patch<OwnerRecipient>(`/owner-recipients/${recipient.id}`, { isActive: !recipient.isActive }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-owner-recipients'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
    },
    onError: (err) => setActionError(err instanceof ApiError ? err.message : 'Failed to update recipient.'),
    onSettled: () => setConfirmRecipient(null),
  });

  function handleToggleActive(recipient: OwnerRecipient) {
    setActionError(null);
    setConfirmRecipient(recipient);
  }

  return (
    <>
      <div className="admin-page-header">
        <div>
          <div className="admin-title-row">
            <h1 className="admin-page-title">Owner Recipients</h1>
            <div className="admin-page-count">
              <span className="count-number">{filteredRecipients.length}</span>
              <span className="count-label">{hasActiveFilters ? 'Filtered Recipients' : 'Total Recipients'}</span>
            </div>
          </div>
          <p className="admin-page-subtitle">
            Manage distribution contacts who receive &ldquo;send owner reminder&rdquo; emails from the PI Tracker.
          </p>
        </div>
        <button className="admin-btn-primary" onClick={() => setIsAdding(true)}>
          <span style={{ fontSize: 16, lineHeight: 1 }}>+</span> Add Recipient
        </button>
      </div>

      <div className="admin-page-body">
        {/* Quick Stats Strip */}
        <div className="user-stats-strip">
          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#2563EB' }}>
              <MailIcon />
            </div>
            <div>
              <div className="user-stat-val">{stats.total}</div>
              <div className="user-stat-lbl">Total Recipients</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#DCFCE7', color: '#16A34A' }}>
              <CheckCircleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#16A34A' }}>{stats.active}</div>
              <div className="user-stat-lbl">Active Delivery</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#F1F5F9', color: '#64748B' }}>
              <PauseCircleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#64748B' }}>{stats.inactive}</div>
              <div className="user-stat-lbl">Inactive</div>
            </div>
          </div>
        </div>

        {/* Search & Filter Toolbar */}
        <div className="user-toolbar">
          <div className="user-search-wrap">
            <span className="user-search-icon">
              <SearchIcon />
            </span>
            <input
              type="text"
              className="user-search-input"
              placeholder="Search recipient by name or email…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {search && (
              <button
                type="button"
                className="user-search-clear"
                onClick={() => setSearch('')}
                title="Clear search"
                aria-label="Clear search"
              >
                <CloseIcon />
              </button>
            )}
          </div>

          <div className="user-filters-group">
            <ModernDropdown
              options={STATUS_OPTIONS}
              value={statusFilter}
              onChange={setStatusFilter}
              align="right"
              ariaLabel="Filter by status"
            />
            {hasActiveFilters && (
              <button type="button" className="user-reset-filters-btn" onClick={resetFilters}>
                Reset Filters
              </button>
            )}
          </div>
        </div>

        {/* Table Card */}
        <div className="admin-card admin-table-wrapper">
          {filteredRecipients.length === 0 ? (
            <div className="user-empty-state">
              <div className="user-empty-state-icon">
                <SearchIcon />
              </div>
              <div className="user-empty-state-title">No matching recipients found</div>
              <div className="user-empty-state-desc">
                {hasActiveFilters
                  ? 'Try adjusting your search query or status filter.'
                  : 'No owner recipients have been added yet.'}
              </div>
              {hasActiveFilters && (
                <button type="button" className="admin-btn-secondary" onClick={resetFilters}>
                  Clear All Filters
                </button>
              )}
            </div>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Recipient</th>
                  <th>Email Address</th>
                  <th>Status</th>
                  <th style={{ textAlign: 'center', width: 110 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredRecipients.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <div className="vessel-identity-cell">
                        <div className="admin-entity-avatar recipient">{getInitials(r.name, r.email)}</div>
                        <span className="vessel-name-title">{r.name || <span style={{ color: '#94A3B8', fontWeight: 500 }}>Unnamed contact</span>}</span>
                      </div>
                    </td>
                    <td style={{ color: '#334155', fontWeight: 500 }}>{r.email}</td>
                    <td>
                      <span className={`user-status-pill ${r.isActive ? 'active' : 'inactive'}`}>
                        <span className="user-status-dot" />
                        {r.isActive ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td>
                      <div className="user-actions-group" style={{ justifyContent: 'center' }}>
                        <button
                          type="button"
                          className="btn-user-action edit"
                          title={`Edit ${r.name ?? r.email}`}
                          aria-label={`Edit ${r.name ?? r.email}`}
                          onClick={() => setModalRecipient(r)}
                        >
                          <EditIcon />
                        </button>
                        <button
                          type="button"
                          className="btn-user-action status-toggle"
                          title={r.isActive ? `Deactivate ${r.email}` : `Reactivate ${r.email}`}
                          aria-label={r.isActive ? `Deactivate ${r.email}` : `Reactivate ${r.email}`}
                          onClick={() => handleToggleActive(r)}
                          disabled={deactivateMutation.isPending}
                        >
                          <StatusToggleIcon active={r.isActive} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {(isAdding || modalRecipient) && (
        <OwnerRecipientModal
          recipient={modalRecipient}
          onClose={() => {
            setIsAdding(false);
            setModalRecipient(null);
          }}
        />
      )}

      {confirmRecipient && (
        <ConfirmDialog
          title={confirmRecipient.isActive ? 'Deactivate Owner Recipient' : 'Reactivate Owner Recipient'}
          message={
            confirmRecipient.isActive
              ? `Deactivate ${confirmRecipient.name ?? confirmRecipient.email}? They will stop receiving owner reminder emails.`
              : `Reactivate ${confirmRecipient.name ?? confirmRecipient.email}? They will start receiving owner reminder emails again.`
          }
          confirmLabel={confirmRecipient.isActive ? 'Deactivate' : 'Reactivate'}
          confirmingLabel={confirmRecipient.isActive ? 'Deactivating…' : 'Reactivating…'}
          variant={confirmRecipient.isActive ? 'danger' : 'primary'}
          isConfirming={deactivateMutation.isPending}
          onConfirm={() => deactivateMutation.mutate(confirmRecipient)}
          onCancel={() => setConfirmRecipient(null)}
        />
      )}

      {actionError && <Toast type="error" message={actionError} onClose={() => setActionError(null)} duration={5000} />}
    </>
  );
}
