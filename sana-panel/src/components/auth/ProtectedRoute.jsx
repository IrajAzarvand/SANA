import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { canAccessPanelRoute, isKnownPanelRole } from '../../utils/panelRouteAccess.js';
import SanaLogo from '../SanaLogo';

export default function ProtectedRoute({ children, allowRoles = null, routeKey = null }) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="min-h-screen bg-bg-base flex flex-col items-center justify-center gap-6">
        <SanaLogo size="md" showSubtitle />
        <div className="flex items-center gap-2 text-text-muted text-sm">
          <div className="w-4 h-4 border-2 border-brand-500 border-t-transparent rounded-full animate-spin" />
          در حال بارگذاری...
        </div>
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  // Invalid or unknown roles must never enter the panel shell. Redirecting
  // them to the dashboard would recursively reject the same route.
  if (!isKnownPanelRole(user.role)) {
    return <Navigate to="/login" replace />;
  }

  // ادمین کل سایت از تمام مسیرهای پنل عبور می‌کند؛ سیاست هر مسیر
  // برای سایر نقش‌ها از ماتریس متمرکز مسیرها خوانده می‌شود.
  const isSiteAdmin = user.role === 'site_admin';
  if (routeKey && !canAccessPanelRoute(user.role, routeKey)) {
    return <Navigate to="/panel/dashboard" replace />;
  }
  if (!routeKey && allowRoles && !isSiteAdmin && !allowRoles.includes(user.role)) {
    return <Navigate to="/panel/dashboard" replace />;
  }

  return children;
}