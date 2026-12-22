import { Navigate, Route, BrowserRouter, Routes } from 'react-router-dom';
import { AuthProvider } from './auth/AuthContext';
import { ProtectedRoute } from './auth/ProtectedRoute';
import { ModuleGate } from './auth/ModuleGate';
import { useFirstAvailableModulePath } from './auth/firstAvailableModulePath';
import { AppShell } from './components/layout/AppShell';
import { LoginPage } from './pages/LoginPage';
import { DashboardPage } from './pages/DashboardPage';
import { TrackerPage } from './pages/TrackerPage';
import { FeedPage } from './pages/FeedPage';
import { PIRPage } from './pages/PIRPage';
import { SOAPage } from './pages/SOAPage';
import { LandingReportsPage } from './components/landingreport/LandingReportsPage';
import { DdTrackerPage } from './components/ddtracker/DdTrackerPage';
import { PdTrackerPage } from './components/ddtracker/PdTrackerPage';
import { VendorManagementPage } from './components/vendormanagement/VendorManagementPage';
import { VendorOrdersPage } from './components/vendororders/VendorOrdersPage';
import { PendingItemsPage } from './components/pendingitems/PendingItemsPage';
import { AdminLayout } from './pages/admin/AdminLayout';
import { AdminUsersPage } from './pages/admin/AdminUsersPage';
import { AdminVesselsPage } from './pages/admin/AdminVesselsPage';
import { AdminVendorMappingPage } from './pages/admin/AdminVendorMappingPage';
import { AdminVendorsPage } from './pages/admin/AdminVendorsPage';
import { AdminOwnerRecipientsPage } from './pages/admin/AdminOwnerRecipientsPage';

// "/" lands the user on their actual first-available module directly (pi -> pir -> soa ->
// landing, same priority ModuleGate uses) instead of always navigating to /dashboard first and
// relying on ModuleGate to redirect a second time when the user lacks PI access.
function HomeRedirect() {
  const path = useFirstAvailableModulePath();
  if (path) return <Navigate to={path} replace />;
  return (
    <div style={{ padding: '2rem', color: 'var(--color-text-muted)' }}>
      You don't have access to any module. Contact your administrator.
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route element={<ProtectedRoute />}>
            <Route element={<AppShell />}>
              <Route path="/" element={<HomeRedirect />} />
              <Route element={<ModuleGate module="pi" />}>
                <Route path="/dashboard" element={<DashboardPage />} />
                <Route path="/tracker" element={<TrackerPage />} />
                <Route path="/feed" element={<FeedPage />} />
              </Route>
              <Route element={<ModuleGate module="pir" />}>
                <Route path="/pir" element={<PIRPage />} />
              </Route>
              <Route element={<ModuleGate module="soa" />}>
                <Route path="/soa" element={<SOAPage />} />
              </Route>
              <Route element={<ModuleGate module="landing" />}>
                <Route path="/landing-reports" element={<LandingReportsPage />} />
              </Route>
              <Route element={<ModuleGate module="dd" />}>
                <Route path="/dd-tracker" element={<DdTrackerPage />} />
              </Route>
              <Route element={<ModuleGate module="pd" />}>
                <Route path="/pd-tracker" element={<PdTrackerPage />} />
              </Route>
              <Route element={<ModuleGate module="pendingItems" />}>
                <Route path="/pending-items" element={<PendingItemsPage />} />
              </Route>
              <Route element={<ModuleGate module="vendor" />}>
                <Route path="/vendor-management" element={<VendorManagementPage />} />
              </Route>
              <Route element={<ModuleGate module="vendorOrders" />}>
                <Route path="/vendor-orders" element={<VendorOrdersPage />} />
              </Route>
            </Route>
            <Route path="/admin" element={<AdminLayout />}>
              <Route index element={<Navigate to="/admin/users" replace />} />
              <Route path="users" element={<AdminUsersPage />} />
              <Route path="vessels" element={<AdminVesselsPage />} />
              <Route path="vendor-mapping" element={<AdminVendorMappingPage />} />
              <Route path="vendors" element={<AdminVendorsPage />} />
              <Route path="owner-recipients" element={<AdminOwnerRecipientsPage />} />
            </Route>
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}
