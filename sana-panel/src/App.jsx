import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import ErrorBoundary from './components/ErrorBoundary';
const Login = lazy(() => import('./pages/Login'));
import PanelLayout from './layouts/PanelLayout';
import ProtectedRoute from './components/auth/ProtectedRoute';
import PanelIndexRedirect from './components/auth/PanelIndexRedirect';
const Dashboard = lazy(() => import('./pages/Dashboard'));
const Map = lazy(() => import('./pages/Map'));
const VersaTilesMapTest = lazy(() => import('./pages/WaymorphicMapTest'));
const Vehicles = lazy(() => import('./pages/Vehicles'));
const Drivers = lazy(() => import('./pages/Drivers'));
const Devices = lazy(() => import('./pages/Devices'));
const Reports = lazy(() => import('./pages/Reports'));
const DeviceTripReport = lazy(() => import('./pages/DeviceTripReport'));
const LiveLogs = lazy(() => import('./pages/LiveLogs'));
const Alerts = lazy(() => import('./pages/Alerts'));
const Announcements = lazy(() => import('./pages/Announcements'));
const Settings = lazy(() => import('./pages/Settings'));
const Companies = lazy(() => import('./pages/Companies'));
const Users = lazy(() => import('./pages/Users'));
const Branches = lazy(() => import('./pages/Branches'));
const Subscriptions = lazy(() => import('./pages/Subscriptions'));
const SubscriptionWizard = lazy(() => import('./pages/SubscriptionWizard'));
const SubscriptionDetail = lazy(() => import('./pages/SubscriptionDetail'));

export default function App() {
  return (
    <BrowserRouter>
      <ErrorBoundary>
        <Suspense fallback={<div className="p-4 text-center" role="status">در حال بارگذاری صفحه...</div>}>
        <Routes>
          <Route path="/login" element={<Login />} />

          <Route path="/panel" element={
            <ProtectedRoute>
              <PanelLayout />
            </ProtectedRoute>
          }>
            <Route index element={<PanelIndexRedirect />} />

            <Route path="dashboard" element={<ProtectedRoute routeKey="dashboard"><Dashboard /></ProtectedRoute>} />
            <Route path="map"       element={<ProtectedRoute routeKey="map"><Map /></ProtectedRoute>} />
            <Route path="versatiles-test" element={<ProtectedRoute routeKey="versatilesTest"><VersaTilesMapTest /></ProtectedRoute>} />
            <Route path="devices"   element={<ProtectedRoute routeKey="devices"><Devices /></ProtectedRoute>} />
            <Route path="reports"   element={<ProtectedRoute routeKey="reports"><Reports /></ProtectedRoute>} />
            <Route path="reports/trips" element={<ProtectedRoute routeKey="tripReports"><DeviceTripReport /></ProtectedRoute>} />
            <Route path="reports/live-logs" element={
              <ProtectedRoute routeKey="liveLogs">
                <LiveLogs />
              </ProtectedRoute>
            } />
            <Route path="alerts"    element={<ProtectedRoute routeKey="alerts"><Alerts /></ProtectedRoute>} />
            <Route path="announcements" element={<ProtectedRoute routeKey="announcements"><Announcements /></ProtectedRoute>} />
            <Route path="settings"  element={<ProtectedRoute routeKey="settings"><Settings /></ProtectedRoute>} />

            {/* خودروها */}
            <Route path="vehicles" element={
              <ProtectedRoute routeKey="vehicles">
                <Vehicles />
              </ProtectedRoute>
            } />

            {/* رانندگان */}
            <Route path="drivers" element={
              <ProtectedRoute routeKey="drivers">
                <Drivers />
              </ProtectedRoute>
            } />

            {/* قراردادها */}
            <Route path="subscriptions" element={
              <ProtectedRoute routeKey="subscriptions">
                <Subscriptions />
              </ProtectedRoute>
            } />

            <Route path="subscriptions/new" element={
              <ProtectedRoute routeKey="subscriptionNew">
                <SubscriptionWizard />
              </ProtectedRoute>
            } />

            <Route path="subscriptions/:id" element={
              <ProtectedRoute routeKey="subscriptionDetail">
                <SubscriptionDetail />
              </ProtectedRoute>
            } />

            {/* شرکت‌ها */}
            <Route path="companies" element={
              <ProtectedRoute routeKey="companies">
                <Companies />
              </ProtectedRoute>
            } />

            {/* کاربران */}
            <Route path="users" element={
              <ProtectedRoute routeKey="users">
                <Users />
              </ProtectedRoute>
            } />

            {/* شعبه‌ها */}
            <Route path="branches" element={
              <ProtectedRoute routeKey="branches">
                <Branches />
              </ProtectedRoute>
            } />
          </Route>

          <Route path="*" element={<Navigate to="/login" replace />} />
        </Routes>
        </Suspense>
      </ErrorBoundary>
    </BrowserRouter>
  );
}