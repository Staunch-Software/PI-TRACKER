import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../lib/api';
import { roleLabel, type User, type Vessel } from '../../shared';
import { VesselModal } from '../../components/modals/VesselModal';
import { EditIcon } from '../../components/common/EditIcon';
import { SearchIcon } from '../../components/common/SearchIcon';
import { ModernDropdown, type ModernDropdownOption } from '../../components/common/ModernDropdown';

import './AdminUsersPage.css';
import './AdminVesselsPage.css';

const AMNS_VESSELS_UPPER = new Set(['AMNS POLAR', 'AMNS TUFMAX', 'AMNSI MAXIMUS', 'AMNSI STALLION']);

/* ── Clean SVG Icons (Zero Emojis) ── */
function ShipIcon() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
      <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
      <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
      <path d="M12 2v3" />
    </svg>
  );
}

function AnchorIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="5" r="3" />
      <line x1="12" y1="22" x2="12" y2="8" />
      <path d="M5 12H2a10 10 0 0 0 20 0h-3" />
    </svg>
  );
}

function ZapIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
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

const PI_STATUS_OPTIONS: ModernDropdownOption[] = [
  { value: 'ALL', label: 'All PI Statuses' },
  { value: 'ACTIVE', label: 'Shown in PI Dropdown' },
  { value: 'HIDDEN', label: 'Hidden from PI Dropdown' },
];

export function AdminVesselsPage() {
  const [modalVessel, setModalVessel] = useState<Vessel | null>(null);
  const [isAdding, setIsAdding] = useState(false);

  const [search, setSearch] = useState('');
  const [tsiFilter, setTsiFilter] = useState('ALL');
  const [taFilter, setTaFilter] = useState('ALL');
  const [piFilter, setPiFilter] = useState('ALL');

  const queryClient = useQueryClient();

  const vesselsQuery = useQuery({
    queryKey: ['admin-vessels'],
    queryFn: () => api.get<Vessel[]>('/vessels?include_inactive=true'),
  });

  const usersQuery = useQuery({
    queryKey: ['users'],
    queryFn: () => api.get<User[]>('/users'),
  });

  const allVessels = vesselsQuery.data ?? [];
  const usersById = useMemo(() => {
    const map = new Map<string, User>();
    for (const u of usersQuery.data ?? []) {
      map.set(u.id, u);
    }
    return map;
  }, [usersQuery.data]);

  const tsiFilterOptions = useMemo<ModernDropdownOption[]>(() => {
    const seen = new Map<string, string>();
    for (const u of usersQuery.data ?? []) {
      if (u.rank === 'TSI') seen.set(u.id, u.fullName);
    }
    for (const v of allVessels) {
      if (v.assignedTsiId && v.assignedTsiName && !seen.has(v.assignedTsiId)) {
        seen.set(v.assignedTsiId, v.assignedTsiName);
      }
    }
    return [
      { value: 'ALL', label: `All ${roleLabel('TSI')}s (TSI)` },
      { value: 'UNASSIGNED', label: 'Unassigned TSI' },
      ...[...seen.entries()]
        .sort((a, b) => a[1].localeCompare(b[1]))
        .map(([id, name]) => ({
          value: id,
          label: name,
          badge: <span className="badge-rank-tsi">TSI</span>,
        })),
    ];
  }, [usersQuery.data, allVessels]);

  const taFilterOptions = useMemo<ModernDropdownOption[]>(() => {
    const seen = new Map<string, string>();
    for (const u of usersQuery.data ?? []) {
      if (u.rank === 'TA') seen.set(u.id, u.fullName);
    }
    for (const v of allVessels) {
      if (v.assignedTaId && v.assignedTaName && !seen.has(v.assignedTaId)) {
        seen.set(v.assignedTaId, v.assignedTaName);
      }
    }
    return [
      { value: 'ALL', label: `All ${roleLabel('TA')}s (TA)` },
      { value: 'UNASSIGNED', label: 'Unassigned TA' },
      ...[...seen.entries()]
        .sort((a, b) => a[1].localeCompare(b[1]))
        .map(([id, name]) => ({
          value: id,
          label: name,
          badge: <span className="badge-rank-ta">TA</span>,
        })),
    ];
  }, [usersQuery.data, allVessels]);

  const stats = useMemo(() => {
    return {
      total: allVessels.length,
      activePi: allVessels.filter((v) => v.isActive).length,
      withTsi: allVessels.filter((v) => Boolean(v.assignedTsiId)).length,
      withTa: allVessels.filter((v) => Boolean(v.assignedTaId)).length,
      missingOwner: allVessels.filter((v) => !v.assignedTsiId || !v.assignedTaId).length,
    };
  }, [allVessels]);

  const filteredVessels = useMemo(() => {
    return allVessels.filter((v) => {
      if (search) {
        const q = search.toLowerCase().trim();
        const hit =
          v.name.toLowerCase().includes(q) ||
          (v.imoNumber ?? '').toLowerCase().includes(q) ||
          (v.assignedTsiName ?? '').toLowerCase().includes(q) ||
          (v.assignedTaName ?? '').toLowerCase().includes(q);
        if (!hit) return false;
      }
      if (tsiFilter === 'UNASSIGNED' && v.assignedTsiId) return false;
      if (tsiFilter !== 'ALL' && tsiFilter !== 'UNASSIGNED' && v.assignedTsiId !== tsiFilter) return false;

      if (taFilter === 'UNASSIGNED' && v.assignedTaId) return false;
      if (taFilter !== 'ALL' && taFilter !== 'UNASSIGNED' && v.assignedTaId !== taFilter) return false;

      if (piFilter === 'ACTIVE' && !v.isActive) return false;
      if (piFilter === 'HIDDEN' && v.isActive) return false;

      return true;
    });
  }, [allVessels, search, tsiFilter, taFilter, piFilter]);

  const hasActiveFilters = search !== '' || tsiFilter !== 'ALL' || taFilter !== 'ALL' || piFilter !== 'ALL';

  function resetFilters() {
    setSearch('');
    setTsiFilter('ALL');
    setTaFilter('ALL');
    setPiFilter('ALL');
  }

  // Controls ONLY whether the vessel shows up in the PI vessel dropdown, not whether the vessel
  // entity itself is active in Pending Items / SOA.
  const toggleApplicableMutation = useMutation({
    mutationFn: (vessel: Vessel) => api.patch<Vessel>(`/vessels/${vessel.id}`, { isActive: !vessel.isActive }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vessels'] });
      queryClient.invalidateQueries({ queryKey: ['vessels'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
    },
  });

  function renderOwnerCell(
    userId: string | null,
    userName: string | null,
    userEmail: string | null,
    expectedRank: 'TSI' | 'TA',
  ) {
    if (!userId || !userName) {
      return <span className="vessel-unassigned-pill">Unassigned</span>;
    }
    const matchedUser = usersById.get(userId);
    const mismatch = matchedUser && (!matchedUser.isActive || matchedUser.rank !== expectedRank);
    const badgeCls = expectedRank === 'TSI' ? 'badge-rank-tsi' : 'badge-rank-ta';

    return (
      <div className="vessel-owner-cell">
        <div className="vessel-owner-top">
          <span className={badgeCls}>{userName}</span>
          {mismatch && (
            <span
              className="vessel-owner-warn"
              title={
                !matchedUser.isActive
                  ? 'Assigned user account is inactive'
                  : `Assigned user's rank is currently ${matchedUser.rank || 'None'}, not ${expectedRank}`
              }
            >
              {!matchedUser.isActive ? 'Inactive' : `Rank: ${matchedUser.rank || 'None'}`}
            </span>
          )}
        </div>
        {userEmail && <span className="vessel-owner-email">{userEmail}</span>}
      </div>
    );
  }

  return (
    <>
      <div className="admin-page-header">
        <div>
          <div className="admin-title-row">
            <h1 className="admin-page-title">Vessel Management</h1>
            <div className="admin-page-count">
              <span className="count-number">{filteredVessels.length}</span>
              <span className="count-label">{hasActiveFilters ? 'Filtered Vessels' : 'Total Vessels'}</span>
            </div>
          </div>
          <p className="admin-page-subtitle">
            Manage fleet vessels, IMO numbers, {roleLabel('TSI')} (TSI) &amp; {roleLabel('TA')} (TA) owners, and PI dropdown visibility.
          </p>
        </div>
        <button className="admin-btn-primary" onClick={() => setIsAdding(true)}>
          <span style={{ fontSize: 16, lineHeight: 1 }}>+</span> Add New Vessel
        </button>
      </div>

      <div className="admin-page-body">
        {/* Quick Stats Strip */}
        <div className="user-stats-strip">
          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#2563EB' }}>
              <ShipIcon />
            </div>
            <div>
              <div className="user-stat-val">{stats.total}</div>
              <div className="user-stat-lbl">Fleet Vessels</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#DCFCE7', color: '#16A34A' }}>
              <CheckCircleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#16A34A' }}>{stats.activePi}</div>
              <div className="user-stat-lbl">Active in PI</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#EFF6FF', color: '#1E40AF' }}>
              <AnchorIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#1E40AF' }}>{stats.withTsi}</div>
              <div className="user-stat-lbl">TSI Assigned</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div className="user-stat-icon-wrap" style={{ background: '#FAF5FF', color: '#6D28D9' }}>
              <ZapIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: '#6D28D9' }}>{stats.withTa}</div>
              <div className="user-stat-lbl">TA Assigned</div>
            </div>
          </div>

          <div className="user-stat-card">
            <div
              className="user-stat-icon-wrap"
              style={{
                background: stats.missingOwner > 0 ? '#FEF3C7' : '#F1F5F9',
                color: stats.missingOwner > 0 ? '#D97706' : '#64748B',
              }}
            >
              <AlertTriangleIcon />
            </div>
            <div>
              <div className="user-stat-val" style={{ color: stats.missingOwner > 0 ? '#D97706' : '#64748B' }}>
                {stats.missingOwner}
              </div>
              <div className="user-stat-lbl">Needs Owner</div>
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
              placeholder="Search vessel by name, IMO, TSI, or TA…"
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
              options={tsiFilterOptions}
              value={tsiFilter}
              onChange={setTsiFilter}
              ariaLabel="Filter by TSI owner"
            />

            <ModernDropdown
              options={taFilterOptions}
              value={taFilter}
              onChange={setTaFilter}
              align="auto"
              ariaLabel="Filter by TA owner"
            />

            <ModernDropdown
              options={PI_STATUS_OPTIONS}
              value={piFilter}
              onChange={setPiFilter}
              align="right"
              ariaLabel="Filter by PI dropdown status"
            />

            {hasActiveFilters && (
              <button type="button" className="user-reset-filters-btn" onClick={resetFilters}>
                Reset Filters
              </button>
            )}
          </div>
        </div>

        {/* Vessels Table Card */}
        <div className="admin-card admin-table-wrapper">
          {filteredVessels.length === 0 ? (
            <div className="user-empty-state">
              <div className="user-empty-state-icon">
                <SearchIcon />
              </div>
              <div className="user-empty-state-title">No matching vessels found</div>
              <div className="user-empty-state-desc">
                {hasActiveFilters
                  ? 'Try adjusting your search query or owner filters to find what you are looking for.'
                  : 'No vessels have been registered yet.'}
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
                  <th>Vessel</th>
                  <th>IMO Number</th>
                  <th>Assigned TSI ({roleLabel('TSI')})</th>
                  <th>Assigned TA ({roleLabel('TA')})</th>
                  <th style={{ textAlign: 'center' }}>PI Dropdown</th>
                  <th style={{ textAlign: 'center', width: 90 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredVessels.map((v) => {
                  const isAmns = AMNS_VESSELS_UPPER.has(v.name.trim().toUpperCase());
                  return (
                    <tr key={v.id}>
                      <td>
                        <div className="vessel-identity-cell">
                          <div className={`vessel-avatar ${isAmns ? 'amns' : ''}`}>
                            <ShipIcon />
                          </div>
                          <div className="vessel-name-row">
                            <span className="vessel-name-title">{v.name}</span>
                            {isAmns && <span className="vessel-fleet-tag">AMNS Fleet</span>}
                          </div>
                        </div>
                      </td>
                      <td>
                        {v.imoNumber ? (
                          <span className="vessel-imo-pill">{v.imoNumber}</span>
                        ) : (
                          <span style={{ color: '#94A3B8' }}>—</span>
                        )}
                      </td>
                      <td>{renderOwnerCell(v.assignedTsiId, v.assignedTsiName, v.assignedTsiEmail, 'TSI')}</td>
                      <td>{renderOwnerCell(v.assignedTaId, v.assignedTaName, v.assignedTaEmail, 'TA')}</td>
                      <td style={{ textAlign: 'center' }}>
                        <button
                          type="button"
                          className={`vessel-pi-toggle ${v.isActive ? 'active' : ''}`}
                          disabled={toggleApplicableMutation.isPending}
                          title="Toggle whether this vessel appears in the PI vessel dropdown"
                          onClick={() => toggleApplicableMutation.mutate(v)}
                        >
                          <span className="vessel-pi-switch">
                            <span className="vessel-pi-knob" />
                          </span>
                          <span>{v.isActive ? 'Shown' : 'Hidden'}</span>
                        </button>
                      </td>
                      <td>
                        <div className="user-actions-group" style={{ justifyContent: 'center' }}>
                          <button
                            type="button"
                            className="btn-user-action edit"
                            title={`Edit ${v.name}`}
                            aria-label={`Edit ${v.name}`}
                            onClick={() => setModalVessel(v)}
                          >
                            <EditIcon />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {(isAdding || modalVessel) && (
        <VesselModal
          vessel={modalVessel}
          onClose={() => {
            setIsAdding(false);
            setModalVessel(null);
          }}
        />
      )}
    </>
  );
}
