import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../lib/api';
import type { Vendor } from '../../shared';
import { VendorModal } from '../../components/modals/VendorModal';
import { EditIcon } from '../../components/common/EditIcon';
import { SearchIcon } from '../../components/common/SearchIcon';
import { ModernDropdown, type ModernDropdownOption } from '../../components/common/ModernDropdown';

import './AdminUsersPage.css';
import './AdminVesselsPage.css';

/* ── Clean SVG Icons (Zero Emojis) ── */
function BuildingIcon() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="4" y="2" width="16" height="20" rx="2" ry="2" />
      <path d="M9 22v-4h6v4" />
      <path d="M8 6h.01" />
      <path d="M16 6h.01" />
      <path d="M12 6h.01" />
      <path d="M12 10h.01" />
      <path d="M12 14h.01" />
      <path d="M16 10h.01" />
      <path d="M16 14h.01" />
      <path d="M8 10h.01" />
      <path d="M8 14h.01" />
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

function MailIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function AlertTriangleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
      <line x1="12" y1="9" x2="12" y2="13" />
      <line x1="12" y1="17" x2="12.01" y2="17" />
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

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (name.slice(0, 2) || '--').toUpperCase();
}

const EMAIL_FILTER_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All Email States' },
  { value: 'WITH_EMAIL', label: 'Has Notice Email' },
  { value: 'MISSING_EMAIL', label: 'Missing Email' },
];

const STATUS_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All Statuses' },
  { value: 'ACTIVE', label: 'Active Only' },
  { value: 'INACTIVE', label: 'Inactive Only' },
];

export function AdminVendorsPage() {
  const [modalVendor, setModalVendor] = useState<Vendor | null>(null);
  const [isAdding, setIsAdding] = useState(false);

  const [search, setSearch] = useState('');
  const [emailFilter, setEmailFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');

  const vendorsQuery = useQuery({
    queryKey: ['admin-vendors'],
    queryFn: () => api.get<Vendor[]>('/vendors?include_inactive=true'),
  });

  const allVendors = vendorsQuery.data ?? [];

  const stats = useMemo(() => {
    const withEmail = allVendors.filter((v) => Boolean(v.email && v.email.trim())).length;
    return {
      total: allVendors.length,
      active: allVendors.filter((v) => v.isActive).length,
      withEmail,
      missingEmail: allVendors.length - withEmail,
    };
  }, [allVendors]);

  const filteredVendors = useMemo(() => {
    return allVendors.filter((v) => {
      if (search) {
        const q = search.toLowerCase().trim();
        const hit = v.name.toLowerCase().includes(q) || (v.email ?? '').toLowerCase().includes(q);
        if (!hit) return false;
      }
      const hasEmail = Boolean(v.email && v.email.trim());
      if (emailFilter === 'WITH_EMAIL' && !hasEmail) return false;
      if (emailFilter === 'MISSING_EMAIL' && hasEmail) return false;

      if (statusFilter === 'ACTIVE' && !v.isActive) return false;
      if (statusFilter === 'INACTIVE' && v.isActive) return false;

      return true;
    });
  }, [allVendors, search, emailFilter, statusFilter]);

  const hasActiveFilters = search !== '' || emailFilter !== 'ALL' || statusFilter !== 'ALL';

  function resetFilters() {
    setSearch('');
    setEmailFilter('ALL');
    setStatusFilter('ALL');
  }

  return (
    <>
      <div className="admin-page-header">
        <div>
          <div className="admin-title-row">
            <h1 className="admin-page-title">Vendor Management</h1>
            <div className="admin-page-count">
              <span className="count-number">{filteredVendors.length}</span>
              <span className="count-label">{hasActiveFilters ? 'Filtered Vendors' : 'Total Vendors'}</span>
            </div>
          </div>
          <p className="admin-page-subtitle">
            Manage master vendor profiles, PI notice email contacts, and active directory status.
          </p>
        </div>
        <button className="admin-btn-primary" onClick={() => setIsAdding(true)}>
          <span style={{ fontSize: 16, lineHeight: 1 }}>+</span> Add New Vendor
        </button>
      </div>

      <div className="admin-page-body">
        {/* Quick Stats Strip */}
        <div className="user-stats-strip">
          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#2563EB' }}>
              <BuildingIcon />
            </div>
            <div>
              <div className="user-stat-val">{stats.total}</div>
              <div className="user-stat-lbl">Total Vendors</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#DCFCE7', color: '#16A34A' }}>
              <CheckCircleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#16A34A' }}>{stats.active}</div>
              <div className="user-stat-lbl">Active Vendors</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#F0FDFA', color: '#0D9488' }}>
              <MailIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#0D9488' }}>{stats.withEmail}</div>
              <div className="user-stat-lbl">With Email</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div
              className="user-stat-icon-wrap"
              style={{
                background: stats.missingEmail > 0 ? '#FEF3C7' : '#F1F5F9',
                color: stats.missingEmail > 0 ? '#D97706' : '#64748B',
              }}
            >
              <AlertTriangleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: stats.missingEmail > 0 ? '#D97706' : '#64748B' }}>
                {stats.missingEmail}
              </div>
              <div className="user-stat-lbl">Missing Email</div>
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
              placeholder="Search vendor by name or email…"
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
              options={EMAIL_FILTER_OPTIONS}
              value={emailFilter}
              onChange={setEmailFilter}
              ariaLabel="Filter by email presence"
            />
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
          {filteredVendors.length === 0 ? (
            <div className="user-empty-state">
              <div className="user-empty-state-icon">
                <SearchIcon />
              </div>
              <div className="user-empty-state-title">No matching vendors found</div>
              <div className="user-empty-state-desc">
                {hasActiveFilters
                  ? 'Try adjusting your search query or email/status filters.'
                  : 'No vendors have been registered yet.'}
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
                  <th>Vendor</th>
                  <th>Notice Email</th>
                  <th>Status</th>
                  <th style={{ textAlign: 'center', width: 90 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredVendors.map((v) => (
                  <tr key={v.id}>
                    <td>
                      <div className="vessel-identity-cell">
                        <div className="admin-entity-avatar vendor">{getInitials(v.name)}</div>
                        <span className="vessel-name-title">{v.name}</span>
                      </div>
                    </td>
                    <td>
                      {v.email ? (
                        <span style={{ color: '#334155', fontWeight: 500 }}>{v.email}</span>
                      ) : (
                        <span className="vessel-unassigned-pill">No email</span>
                      )}
                    </td>
                    <td>
                      <span className={`user-status-pill ${v.isActive ? 'active' : 'inactive'}`}>
                        <span className="user-status-dot" />
                        {v.isActive ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td>
                      <div className="user-actions-group" style={{ justifyContent: 'center' }}>
                        <button
                          type="button"
                          className="btn-user-action edit"
                          title={`Edit ${v.name}`}
                          aria-label={`Edit ${v.name}`}
                          onClick={() => setModalVendor(v)}
                        >
                          <EditIcon />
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

      {(isAdding || modalVendor) && (
        <VendorModal
          vendor={modalVendor}
          onClose={() => {
            setIsAdding(false);
            setModalVendor(null);
          }}
        />
      )}
    </>
  );
}
