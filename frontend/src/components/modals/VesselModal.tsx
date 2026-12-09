import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import { roleLabel, type Vessel, type User } from '../../shared';

interface OwnerOption {
  value: string;
  label: string;
  sublabel?: string;
  tag?: string;
  tagCls?: string;
}

/* ── Clean SVG Icons (Zero Emojis) ── */
function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function ShipIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
      <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
      <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
      <path d="M12 2v3" />
    </svg>
  );
}

function UsersIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
      <circle cx="9" cy="7" r="4" />
      <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
      <path d="M16 3.13a4 4 0 0 1 0 7.75" />
    </svg>
  );
}

function EyeIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z" />
      <circle cx="12" cy="12" r="3" />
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

function OwnerDropdown({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (value: string) => void;
  options: OwnerOption[];
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [pos, setPos] = useState<{
    left: number;
    width: number;
    maxHeight: number;
    top?: number;
    bottom?: number;
  } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const selected = options.find((o) => o.value === value) ?? options[0];

  function updatePosition() {
    const el = triggerRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const spaceBelow = window.innerHeight - r.bottom - 12;
    const spaceAbove = r.top - 12;
    const openUp = spaceBelow < 140 && spaceAbove > spaceBelow;
    setPos({
      left: r.left,
      width: r.width,
      maxHeight: Math.min(280, openUp ? spaceAbove : spaceBelow),
      ...(openUp ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    });
  }

  function openPanel() {
    const idx = options.findIndex((o) => o.value === value);
    setActiveIndex(idx >= 0 ? idx : 0);
    setOpen(true);
  }

  function choose(v: string) {
    onChange(v);
    setOpen(false);
    triggerRef.current?.focus();
  }

  useLayoutEffect(() => {
    if (open) updatePosition();
    else setPos(null);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      const t = e.target as Node;
      if (!triggerRef.current?.contains(t) && !panelRef.current?.contains(t)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open || !pos) return;
    panelRef.current
      ?.querySelector<HTMLElement>('[data-active="true"]')
      ?.scrollIntoView({ block: 'nearest' });
  }, [open, activeIndex, pos !== null]);

  function handleTriggerKeyDown(e: React.KeyboardEvent) {
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        openPanel();
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((i) => Math.min(i + 1, options.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((i) => Math.max(i - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(options[activeIndex].value);
    }
  }

  return (
    <>
      <button
        type="button"
        ref={triggerRef}
        className={`mailbox-dropdown-trigger${open ? ' open' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => (open ? setOpen(false) : openPanel())}
        onKeyDown={handleTriggerKeyDown}
        style={{ height: 40, borderRadius: 8 }}
      >
        <span className="mailbox-dropdown-value" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span>{selected?.label}</span>
          {selected?.tag && <span className={selected.tagCls}>{selected.tag}</span>}
        </span>
        <svg className="mailbox-dropdown-caret" width="14" height="14" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M5 7.5l5 5 5-5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open &&
        pos &&
        createPortal(
          <div
            ref={panelRef}
            className="mailbox-dropdown-panel"
            role="listbox"
            style={{
              left: pos.left,
              width: pos.width,
              maxHeight: pos.maxHeight,
              top: pos.top,
              bottom: pos.bottom,
            }}
          >
            {options.map((o, i) => (
              <div
                key={o.value || 'none'}
                role="option"
                aria-selected={o.value === value}
                data-active={i === activeIndex}
                className={`mailbox-dropdown-option${o.value === value ? ' selected' : ''}${i === activeIndex ? ' active' : ''}`}
                onMouseEnter={() => setActiveIndex(i)}
                onClick={() => choose(o.value)}
                style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, padding: '8px 12px' }}
              >
                <div style={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
                  <span style={{ fontWeight: o.value ? 600 : 500, fontSize: 13 }}>{o.label}</span>
                  {o.sublabel && <span style={{ fontSize: 11.5, color: '#64748B' }}>{o.sublabel}</span>}
                </div>
                {o.tag && <span className={o.tagCls}>{o.tag}</span>}
              </div>
            ))}
          </div>,
          document.body,
        )}
    </>
  );
}

interface Props {
  vessel: Vessel | null; // null = create mode
  onClose: () => void;
}

export function VesselModal({ vessel, onClose }: Props) {
  const isEdit = vessel !== null;
  const [name, setName] = useState(vessel?.name ?? '');
  const [imoNumber, setImoNumber] = useState(vessel?.imoNumber ?? '');
  const [isActive, setIsActive] = useState(vessel?.isActive ?? true);
  const [assignedTsiId, setAssignedTsiId] = useState(vessel?.assignedTsiId ?? '');
  const [assignedTaId, setAssignedTaId] = useState(vessel?.assignedTaId ?? '');
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const usersQuery = useQuery({
    queryKey: ['users'],
    queryFn: () => api.get<User[]>('/users'),
    refetchInterval: false,
  });
  const allUsers = usersQuery.data ?? [];
  const eligibleTsis = allUsers.filter((u) => (u.isActive && u.rank === 'TSI') || (isEdit && u.id === vessel?.assignedTsiId));
  const eligibleTas = allUsers.filter((u) => (u.isActive && u.rank === 'TA') || (isEdit && u.id === vessel?.assignedTaId));

  const saveMutation = useMutation({
    mutationFn: () =>
      isEdit
        ? api.patch<Vessel>(`/vessels/${vessel.id}`, {
            name,
            imoNumber,
            isActive,
            assignedTsiId: assignedTsiId || null,
            assignedTaId: assignedTaId || null,
          })
        : api.post<Vessel>('/vessels', {
            name,
            imoNumber,
            assignedTsiId: assignedTsiId || null,
            assignedTaId: assignedTaId || null,
          }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vessels'] });
      queryClient.invalidateQueries({ queryKey: ['vessels'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
      queryClient.invalidateQueries({ queryKey: ['pending-items'] });
      queryClient.invalidateQueries({ queryKey: ['pending-items-dashboard-summary'] });
      queryClient.invalidateQueries({ queryKey: ['pending-items-stage-summary'] });
      queryClient.invalidateQueries({ queryKey: ['pending-items-counts'] });
      queryClient.invalidateQueries({ queryKey: ['pending-items-filter-options'] });
      onClose();
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to save vessel.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel admin-user-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="user-modal-header-text">
            <h2>{isEdit ? `Edit Vessel — ${vessel.name}` : 'Add New Vessel'}</h2>
            <p className="user-modal-header-desc">
              Configure vessel details, {roleLabel('TSI')} (TSI) &amp; {roleLabel('TA')} (TA) ownership, and PI visibility.
            </p>
          </div>
          <button className="modal-close" onClick={onClose} aria-label="Close modal">
            <CloseIcon />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body">
            <div className="user-modal-form-shell">
              {/* Card 1: Vessel Identity */}
              <div className="user-modal-card">
                <div className="user-modal-card-header">
                  <div className="user-modal-card-title-wrap">
                    <span className="user-modal-card-title-icon"><ShipIcon /></span>
                    <h3 className="user-modal-card-title">Vessel Identity</h3>
                  </div>
                </div>

                <div className="user-modal-grid-2col">
                  <div className="user-modal-field">
                    <label>Vessel Name</label>
                    <input
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="e.g. GCL GANGA"
                      required
                      autoFocus
                    />
                  </div>

                  <div className="user-modal-field">
                    <label>IMO Number</label>
                    <input
                      type="text"
                      value={imoNumber}
                      onChange={(e) => setImoNumber(e.target.value)}
                      placeholder="e.g. 9481219"
                      required
                    />
                  </div>
                </div>
              </div>

              {/* Card 2: Fleet Ownership (TSI & TA) */}
              <div className="user-modal-card">
                <div className="user-modal-card-header">
                  <div className="user-modal-card-title-wrap">
                    <span className="user-modal-card-title-icon"><UsersIcon /></span>
                    <h3 className="user-modal-card-title">Fleet Ownership (TSI &amp; TA)</h3>
                  </div>
                </div>

                <div className="user-modal-grid-2col">
                  <div className="user-modal-field">
                    <label>Assigned TSI ({roleLabel('TSI')})</label>
                    <OwnerDropdown
                      value={assignedTsiId}
                      onChange={setAssignedTsiId}
                      options={[
                        { value: '', label: '— None (unassigned) —' },
                        ...eligibleTsis.map((u) => {
                          const ok = u.isActive && u.rank === 'TSI';
                          return {
                            value: u.id,
                            label: u.fullName,
                            sublabel: ok ? u.email : `${u.email} · current (${!u.isActive ? 'inactive' : `rank: ${u.rank || 'None'}`})`,
                            tag: ok ? 'TSI' : 'Mismatch',
                            tagCls: ok ? 'badge-rank-tsi' : 'vessel-owner-warn',
                          };
                        }),
                      ]}
                    />
                    <span className="user-modal-field-hint">
                      Owns TSI-stage Pending Items, SOA actions, and PR review emails.
                    </span>
                  </div>

                  <div className="user-modal-field">
                    <label>Assigned TA ({roleLabel('TA')})</label>
                    <OwnerDropdown
                      value={assignedTaId}
                      onChange={setAssignedTaId}
                      options={[
                        { value: '', label: '— None (fallback mailbox) —' },
                        ...eligibleTas.map((u) => {
                          const ok = u.isActive && u.rank === 'TA';
                          return {
                            value: u.id,
                            label: u.fullName,
                            sublabel: ok ? u.email : `${u.email} · current (${!u.isActive ? 'inactive' : `rank: ${u.rank || 'None'}`})`,
                            tag: ok ? 'TA' : 'Mismatch',
                            tagCls: ok ? 'badge-rank-ta' : 'vessel-owner-warn',
                          };
                        }),
                      ]}
                    />
                    <span className="user-modal-field-hint">
                      Owns TA-stage Pending Items, SOA actions, and PI reminder mailbox.
                    </span>
                  </div>
                </div>
              </div>

              {/* Card 3: PI Dropdown Visibility */}
              {isEdit && (
                <div className="user-modal-card">
                  <div className="user-modal-card-header">
                    <div className="user-modal-card-title-wrap">
                      <span className="user-modal-card-title-icon"><EyeIcon /></span>
                      <h3 className="user-modal-card-title">PI Tracker Visibility</h3>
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
                        PI Dropdown: {isActive ? 'Visible' : 'Hidden'}
                      </span>
                      <span className="user-active-toggle-desc">
                        {isActive
                          ? 'This vessel appears in the PI entry vessel selector.'
                          : 'Hidden from the PI entry selector (Pending Items & SOA still use its TSI/TA owners).'}
                      </span>
                    </div>
                    <span className={`user-status-pill ${isActive ? 'active' : 'inactive'}`}>
                      {isActive ? 'Shown' : 'Hidden'}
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
              {saveMutation.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Vessel'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
