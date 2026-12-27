import { Navigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { getDefaultLandingPath } from '../../utils/panelRouteAccess.js';

export default function PanelIndexRedirect() {
  const { user } = useAuth();
  return <Navigate to={getDefaultLandingPath(user)} replace />;
}
