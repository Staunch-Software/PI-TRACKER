import { useEffect, useState, type ReactNode } from 'react';
import { NavLink, Navigate, Outlet, useLocation } from 'react-router-dom';
import { useRole } from '../../auth/useRole';
import './AdminLayout.css';

const ShieldIcon = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
  </svg>
);

const ArrowLeftIcon = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <line x1="19" y1="12" x2="5" y2="12" />
    <polyline points="12 19 5 12 12 5" />
  </svg>
);

const UsersIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
    <circle cx="9" cy="7" r="4" />
    <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
    <path d="M16 3.13a4 4 0 0 1 0 7.75" />
  </svg>
);

const ShipIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.5 0 2.5 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1" />
    <path d="M19.38 20A11.6 11.6 0 0 0 21 14l-9-4-9 4c0 2.9.94 5.34 2.81 7.76" />
    <path d="M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6" />
    <path d="M12 2v3" />
  </svg>
);

const LinkIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
    <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
  </svg>
);

const BuildingIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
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

const MailIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="2" y="4" width="20" height="16" rx="2" />
    <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
  </svg>
);

const MenuIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
    <line x1="3" y1="6" x2="21" y2="6" />
    <line x1="3" y1="12" x2="21" y2="12" />
    <line x1="3" y1="18" x2="21" y2="18" />
  </svg>
);

const CloseIcon = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
    <line x1="18" y1="6" x2="6" y2="18" />
    <line x1="6" y1="6" x2="18" y2="18" />
  </svg>
);

interface NavGroup {
  label: string;
  items: { to: string; label: string; icon: ReactNode }[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: 'Access & Fleet',
    items: [
      { to: '/admin/users', label: 'All Users', icon: <UsersIcon /> },
      { to: '/admin/vessels', label: 'All Vessels', icon: <ShipIcon /> },
    ],
  },
  {
    label: 'Vendors & Alerts',
    items: [
      { to: '/admin/vendor-mapping', label: 'Vendor Mapping', icon: <LinkIcon /> },
      { to: '/admin/vendors', label: 'All Vendors', icon: <BuildingIcon /> },
      { to: '/admin/owner-recipients', label: 'Owner Recipients', icon: <MailIcon /> },
    ],
  },
];

function AdminSidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <aside id="admin-sidebar" className={`admin-sidebar${open ? ' open' : ''}`} aria-label="Admin navigation">
      {/* Brand header */}
      <div className="admin-sidebar-header">
        <div className="admin-sidebar-icon">
          <ShieldIcon />
        </div>
        <div className="admin-sidebar-title-container">
          <div className="admin-sidebar-title">Admin Panel</div>
          <div className="admin-sidebar-subtitle">Ozellar Marine</div>
        </div>
        <button type="button" className="admin-sidebar-close" aria-label="Close menu" onClick={onClose}>
          <CloseIcon />
        </button>
      </div>

      {/* Subtle return link */}
      <div className="admin-back-wrap">
        <NavLink to="/tracker" className="admin-back-link" onClick={onClose}>
          <ArrowLeftIcon />
          <span>Back to Tracker</span>
        </NavLink>
      </div>

      {/* Grouped navigation */}
      <nav className="admin-nav-sections" aria-label="Admin sections" onClick={onClose}>
        {NAV_GROUPS.map((group) => (
          <div key={group.label} className="admin-nav-group">
            <div className="admin-nav-group-label">{group.label}</div>
            <div className="admin-nav-group-items">
              {group.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end
                  className={({ isActive }) => `admin-nav-link${isActive ? ' active' : ''}`}
                >
                  <span className="admin-nav-icon">{item.icon}</span>
                  <span className="admin-nav-text">{item.label}</span>
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>

      {/* Quiet footer */}
      <div className="admin-sidebar-footer">
        <span className="admin-sidebar-footer-dot" />
        <span>Administrator Console</span>
      </div>
    </aside>
  );
}

export function AdminLayout() {
  const { isAdmin } = useRole();
  const { pathname } = useLocation();
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // Close the drawer whenever the route changes
  useEffect(() => {
    setSidebarOpen(false);
  }, [pathname]);

  // While open: close on Escape and lock background scroll
  useEffect(() => {
    if (!sidebarOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSidebarOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [sidebarOpen]);

  // Reset the drawer if the screen grows to desktop width (e.g. rotating a tablet)
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1024px)');
    const onChange = (e: MediaQueryListEvent) => {
      if (e.matches) setSidebarOpen(false);
    };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  if (!isAdmin) {
    return <Navigate to="/tracker" replace />;
  }

  return (
    <div className="admin-shell">
      {/* Top bar with hamburger (phones and tablets only) */}
      <header className="admin-topbar">
        <button
          type="button"
          className="admin-menu-btn"
          aria-label="Open menu"
          aria-expanded={sidebarOpen}
          aria-controls="admin-sidebar"
          onClick={() => setSidebarOpen(true)}
        >
          <MenuIcon />
        </button>
        <div className="admin-topbar-title">Admin Panel</div>
      </header>

      <div
        className={`admin-backdrop${sidebarOpen ? ' visible' : ''}`}
        onClick={() => setSidebarOpen(false)}
        aria-hidden="true"
      />

      <AdminSidebar open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
      <div className="admin-content">
        <Outlet />
      </div>
    </div>
  );
}
