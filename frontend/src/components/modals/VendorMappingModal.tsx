import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../lib/api';
import { DEPARTMENT_LABELS, Department, type VendorMapping } from '../../shared';

interface DropdownOption {
  value: string;
  label: string;
}

function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function LinkIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
      <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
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

function DepartmentDropdown({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (value: string) => void;
  options: DropdownOption[];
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
    const openUp = spaceBelow < 100 && spaceAbove > spaceBelow;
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
        <span className="mailbox-dropdown-value">{selected?.label}</span>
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
              >
                {o.label}
              </div>
            ))}
          </div>,
          document.body,
        )}
    </>
  );
}

interface Props {
  mapping: VendorMapping | null;
  onClose: () => void;
}

export function VendorMappingModal({ mapping, onClose }: Props) {
  const isEdit = mapping !== null;
  const [vendorName, setVendorName] = useState(mapping?.vendorName ?? '');
  const [department, setDepartment] = useState<Department>(mapping?.department ?? Department.TECHNICAL);
  const [active, setActive] = useState(mapping?.active ?? true);
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () =>
      isEdit
        ? api.patch<VendorMapping>(`/vendor-mapping/${mapping.id}`, { vendorName, department, active })
        : api.post<VendorMapping>('/vendor-mapping', { vendorName, department }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-vendor-mapping'] });
      queryClient.invalidateQueries({ queryKey: ['vendor-mapping-health'] });
      queryClient.invalidateQueries({ queryKey: ['audit-log'] });
      onClose();
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Failed to save vendor mapping.'),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-panel admin-user-modal" style={{ maxWidth: 560 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="user-modal-header-text">
            <h2>{isEdit ? `Edit Mapping — ${mapping.vendorName}` : 'Add Vendor Mapping'}</h2>
            <p className="user-modal-header-desc">
              Assign a supplier name to its PIR department for automatic invoice classification.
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
                    <span className="user-modal-card-title-icon"><LinkIcon /></span>
                    <h3 className="user-modal-card-title">Mapping Details</h3>
                  </div>
                </div>

                <div className="user-modal-grid-2col">
                  <div className="user-modal-field">
                    <label>Vendor Name</label>
                    <input
                      type="text"
                      value={vendorName}
                      onChange={(e) => setVendorName(e.target.value)}
                      placeholder="Exact SmartPAL vendor name"
                      required
                      autoFocus
                    />
                  </div>

                  <div className="user-modal-field">
                    <label>Department</label>
                    <DepartmentDropdown
                      value={department}
                      onChange={(v) => setDepartment(v as Department)}
                      options={Object.values(Department).map((d) => ({ value: d, label: DEPARTMENT_LABELS[d] }))}
                    />
                  </div>
                </div>
              </div>

              {isEdit && (
                <div className="user-modal-card">
                  <div className="user-modal-card-header">
                    <div className="user-modal-card-title-wrap">
                      <span className="user-modal-card-title-icon"><ShieldIcon /></span>
                      <h3 className="user-modal-card-title">Mapping Status</h3>
                    </div>
                  </div>

                  <div
                    className={`user-active-toggle-card ${active ? 'active' : 'inactive'}`}
                    onClick={() => setActive(!active)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === ' ' || e.key === 'Enter') {
                        e.preventDefault();
                        setActive(!active);
                      }
                    }}
                  >
                    <div className="user-active-toggle-left">
                      <span className="user-active-toggle-title">
                        Rule Status: {active ? 'Active' : 'Inactive'}
                      </span>
                      <span className="user-active-toggle-desc">
                        {active
                          ? 'Matching PIR invoices are automatically tagged under this department.'
                          : 'Rule is paused and skipped during PIR department classification.'}
                      </span>
                    </div>
                    <span className={`user-status-pill ${active ? 'active' : 'inactive'}`}>
                      {active ? 'Active' : 'Inactive'}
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
              {saveMutation.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Mapping'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
