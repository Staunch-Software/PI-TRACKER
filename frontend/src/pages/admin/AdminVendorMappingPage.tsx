import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import { DEPARTMENT_LABELS, Department, type VendorMapping, type VendorMappingHealthCheck } from '../../shared';
import { ConfirmDialog } from '../../components/modals/ConfirmDialog';
import { VendorMappingModal } from '../../components/modals/VendorMappingModal';
import { VendorMappingImportWizardModal } from '../../components/modals/VendorMappingImportWizardModal';
import { EditIcon } from '../../components/common/EditIcon';
import { SearchIcon } from '../../components/common/SearchIcon';
import { Toast } from '../../components/common/Toast';
import { ModernDropdown, type ModernDropdownOption } from '../../components/common/ModernDropdown';
import { formatDate } from '../../lib/format';

import './AdminUsersPage.css';
import './AdminVesselsPage.css';

/* ── Clean SVG Icons (Zero Emojis) ── */
function LinkIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
      <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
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

function LayersIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="12 2 2 7 12 12 22 7 12 2" />
      <polyline points="2 17 12 22 22 17" />
      <polyline points="2 12 12 17 22 12" />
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

function UploadIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="17 8 12 3 7 8" />
      <line x1="12" y1="3" x2="12" y2="15" />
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

const DEPT_CLASS: Record<Department, string> = {
  [Department.TECHNICAL]: 'technical',
  [Department.MANNING]: 'manning',
};

const DEPARTMENT_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All Departments' },
  ...Object.values(Department).map((d) => ({
    value: d,
    label: DEPARTMENT_LABELS[d],
    badge: <span className={`dept-pill ${DEPT_CLASS[d]}`}>{DEPARTMENT_LABELS[d]}</span>,
  })),
];

const STATUS_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All Statuses' },
  { value: 'ACTIVE', label: 'Active Only' },
  { value: 'INACTIVE', label: 'Inactive Only' },
];

export function AdminVendorMappingPage() {
  const [modalMapping, setModalMapping] = useState<VendorMapping | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [isImporting, setIsImporting] = useState(false);
  const [confirmMapping, setConfirmMapping] = useState<VendorMapping | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [department, setDepartment] = useState<string>('ALL');
  const [statusFilter, setStatusFilter] = useState<string>('ALL');
  const queryClient = useQueryClient();

  const mappingsQuery = useQuery({
    queryKey: ['admin-vendor-mapping'],
    queryFn: () => api.get<VendorMapping[]>('/vendor-mapping?include_inactive=true'),
  });

  // Surfaces every active Manning mapping with zero matching PIR invoices plus fuzzy-suggested
  // real PIR vendor names so spelling mismatches get caught proactively.
  const healthQuery = useQuery({
    queryKey: ['vendor-mapping-health'],
    queryFn: () => api.get<VendorMappingHealthCheck>('/vendor-mapping/health-check'),
  });

  const allMappings = mappingsQuery.data ?? [];

  const stats = useMemo(() => {
    return {
      total: allMappings.length,
      active: allMappings.filter((m) => m.active).length,
      technical: allMappings.filter((m) => m.department === Department.TECHNICAL).length,
      manning: allMappings.filter((m) => m.department === Department.MANNING).length,
      unmatched: healthQuery.data?.unmatchedCount ?? 0,
    };
  }, [allMappings, healthQuery.data]);

  const filtered = useMemo(() => {
    return allMappings.filter((m) => {
      if (department !== 'ALL' && m.department !== department) return false;
      if (statusFilter === 'ACTIVE' && !m.active) return false;
      if (statusFilter === 'INACTIVE' && m.active) return false;
      if (search && !m.vendorName.toLowerCase().includes(search.toLowerCase().trim())) return false;
      return true;
    });
  }, [allMappings, department, statusFilter, search]);

  const hasActiveFilters = search !== '' || department !== 'ALL' || statusFilter !== 'ALL';

  function resetFilters() {
    setSearch('');
    setDepartment('ALL');
    setStatusFilter('ALL');
  }

  const deactivateMutation = useMutation({
    mutationFn: (mapping: VendorMapping) =>
      api.patch<VendorMapping>(`/vendor-mapping/${mapping.id}`, { active: !mapping.active }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vendor-mapping'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
    },
    onError: (err) => setActionError(err instanceof ApiError ? err.message : 'Failed to update vendor mapping.'),
    onSettled: () => setConfirmMapping(null),
  });

  const renameMutation = useMutation({
    mutationFn: ({ mappingId, vendorName }: { mappingId: string; vendorName: string }) =>
      api.patch<VendorMapping>(`/vendor-mapping/${mappingId}`, { vendorName }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vendor-mapping'] });
      queryClient.invalidateQueries({ queryKey: ['vendor-mapping-health'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
    },
  });

  function handleToggleStatus(mapping: VendorMapping) {
    setActionError(null);
    setConfirmMapping(mapping);
  }

  return (
    <>
      <div className="admin-page-header">
        <div>
          <div className="admin-title-row">
            <h1 className="admin-page-title">Vendor Mapping</h1>
            <div className="admin-page-count">
              <span className="count-number">{filtered.length}</span>
              <span className="count-label">{hasActiveFilters ? 'Filtered Mappings' : 'Total Mappings'}</span>
            </div>
          </div>
          <p className="admin-page-subtitle">
            Map supplier names to PIR departments (Technical &amp; Manning) and detect spelling mismatches.
          </p>
        </div>
        <div className="admin-btn-group">
          <button className="admin-btn-secondary admin-btn-icon" onClick={() => setIsImporting(true)}>
            <UploadIcon />
            <span>Import Excel</span>
          </button>
          <button className="admin-btn-primary" onClick={() => setIsAdding(true)}>
            <span style={{ fontSize: 16, lineHeight: 1 }}>+</span> Add Mapping
          </button>
        </div>
      </div>

      <div className="admin-page-body">
        {/* Quick Stats Strip */}
        <div className="user-stats-strip">
          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#2563EB' }}>
              <LayersIcon />
            </div>
            <div>
              <div className="user-stat-val">{stats.total}</div>
              <div className="user-stat-lbl">Total Mappings</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#DCFCE7', color: '#16A34A' }}>
              <CheckCircleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#16A34A' }}>{stats.active}</div>
              <div className="user-stat-lbl">Active</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#FAF5FF', color: '#6D28D9' }}>
              <LinkIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#6D28D9' }}>{stats.manning}</div>
              <div className="user-stat-lbl">Manning</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#1E40AF' }}>
              <LinkIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#1E40AF' }}>{stats.technical}</div>
              <div className="user-stat-lbl">Technical</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div
              className="user-stat-icon-wrap"
              style={{
                background: stats.unmatched > 0 ? '#FEF3C7' : '#F1F5F9',
                color: stats.unmatched > 0 ? '#D97706' : '#64748B',
              }}
            >
              <AlertTriangleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: stats.unmatched > 0 ? '#D97706' : '#64748B' }}>
                {stats.unmatched}
              </div>
              <div className="user-stat-lbl">Health Alerts</div>
            </div>
          </div>
        </div>

        {/* Mapping Health Check Banner */}
        {healthQuery.data && healthQuery.data.unmatchedCount > 0 && (
          <details className="admin-health-banner">
            <summary>
              <span className="admin-health-summary-left">
                <AlertTriangleIcon />
                <span>
                  {healthQuery.data.unmatchedCount} Manning mapping{healthQuery.data.unmatchedCount === 1 ? '' : 's'} with no matching PIR invoices — possible spelling mismatch
                </span>
              </span>
              <span className="admin-health-toggle-hint">Review suggestions</span>
            </summary>
            <div className="admin-health-banner-body">
              <p style={{ margin: '0 0 8px', fontSize: 12.5, color: '#991B1B', lineHeight: 1.45 }}>
                Zero matches isn&apos;t necessarily a problem — the vendor may simply have no open PIR invoices right now.
                Suggestions below are fuzzy-matched real PIR vendor names; review before applying.
              </p>
              {healthQuery.data.issues.map((issue) => (
                <div key={issue.mappingId} className="admin-health-issue-row">
                  <strong style={{ fontSize: 13, color: '#7F1D1D' }}>{issue.vendorName}</strong>
                  <span className={`dept-pill ${DEPT_CLASS[issue.department]}`}>{DEPARTMENT_LABELS[issue.department]}</span>
                  {issue.candidates.length === 0 ? (
                    <span style={{ fontSize: 12, color: '#991B1B', opacity: 0.75 }}>— no similar PIR vendor found</span>
                  ) : (
                    issue.candidates.map((c) => (
                      <button
                        key={c.vendorName}
                        type="button"
                        className="admin-btn-secondary"
                        style={{ fontSize: 12, padding: '4px 10px', height: 'auto', background: '#FFFFFF', borderColor: '#FCA5A5' }}
                        disabled={renameMutation.isPending}
                        onClick={() => renameMutation.mutate({ mappingId: issue.mappingId, vendorName: c.vendorName })}
                        title="Rename this mapping to match the real PIR vendor name"
                      >
                        Rename to &ldquo;{c.vendorName}&rdquo; ({c.invoiceCount})
                      </button>
                    ))
                  )}
                </div>
              ))}
            </div>
          </details>
        )}

        {/* Search & Filter Toolbar */}
        <div className="user-toolbar">
          <div className="user-search-wrap">
            <span className="user-search-icon">
              <SearchIcon />
            </span>
            <input
              type="text"
              className="user-search-input"
              placeholder="Search mapped vendor name…"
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
              options={DEPARTMENT_OPTIONS}
              value={department}
              onChange={setDepartment}
              ariaLabel="Filter by department"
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
          {filtered.length === 0 ? (
            <div className="user-empty-state">
              <div className="user-empty-state-icon">
                <SearchIcon />
              </div>
              <div className="user-empty-state-title">No matching vendor mappings found</div>
              <div className="user-empty-state-desc">
                {hasActiveFilters
                  ? 'Try adjusting your search or department/status filters.'
                  : 'No vendor mappings have been configured yet.'}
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
                  <th>Vendor Name</th>
                  <th>Department</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th style={{ textAlign: 'center', width: 110 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((m) => (
                  <tr key={m.id}>
                    <td>
                      <div className="vessel-identity-cell">
                        <div className="admin-entity-avatar mapping">
                          <LinkIcon />
                        </div>
                        <span className="vessel-name-title">{m.vendorName}</span>
                      </div>
                    </td>
                    <td>
                      <span className={`dept-pill ${DEPT_CLASS[m.department]}`}>
                        {DEPARTMENT_LABELS[m.department]}
                      </span>
                    </td>
                    <td>
                      <span className={`user-status-pill ${m.active ? 'active' : 'inactive'}`}>
                        <span className="user-status-dot" />
                        {m.active ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td style={{ color: '#64748B', fontSize: 12.5 }}>{formatDate(m.createdAt)}</td>
                    <td>
                      <div className="user-actions-group" style={{ justifyContent: 'center' }}>
                        <button
                          type="button"
                          className="btn-user-action edit"
                          title={`Edit ${m.vendorName}`}
                          aria-label={`Edit ${m.vendorName}`}
                          onClick={() => setModalMapping(m)}
                        >
                          <EditIcon />
                        </button>
                        <button
                          type="button"
                          className="btn-user-action status-toggle"
                          title={m.active ? `Deactivate ${m.vendorName}` : `Reactivate ${m.vendorName}`}
                          aria-label={m.active ? `Deactivate ${m.vendorName}` : `Reactivate ${m.vendorName}`}
                          onClick={() => handleToggleStatus(m)}
                          disabled={deactivateMutation.isPending}
                        >
                          <StatusToggleIcon active={m.active} />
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

      {(isAdding || modalMapping) && (
        <VendorMappingModal
          mapping={modalMapping}
          onClose={() => {
            setIsAdding(false);
            setModalMapping(null);
          }}
        />
      )}

      {isImporting && <VendorMappingImportWizardModal onClose={() => setIsImporting(false)} />}

      {confirmMapping && (
        <ConfirmDialog
          title={confirmMapping.active ? 'Deactivate Vendor Mapping' : 'Reactivate Vendor Mapping'}
          message={`${confirmMapping.active ? 'Deactivate' : 'Reactivate'} ${confirmMapping.vendorName}?`}
          confirmLabel={confirmMapping.active ? 'Deactivate' : 'Reactivate'}
          confirmingLabel={confirmMapping.active ? 'Deactivating…' : 'Reactivating…'}
          variant={confirmMapping.active ? 'danger' : 'primary'}
          isConfirming={deactivateMutation.isPending}
          onConfirm={() => deactivateMutation.mutate(confirmMapping)}
          onCancel={() => setConfirmMapping(null)}
        />
      )}

      {actionError && <Toast type="error" message={actionError} onClose={() => setActionError(null)} duration={5000} />}
    </>
  );
}
