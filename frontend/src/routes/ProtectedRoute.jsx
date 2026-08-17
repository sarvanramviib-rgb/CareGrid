import { useAuth } from '../context/AuthContext';

export default function ProtectedRoute({ roles = [], children }) {
  const { user } = useAuth();
  if (!user) return <section className="panel accessDenied"><h2>Access restricted</h2><p>Your current role does not have permission to access this area.</p></section>;
  if (roles.length && !roles.includes(user.role)) return <section className="panel accessDenied"><h2>Access restricted</h2><p>Your current role does not have permission to access this area.</p><button className="primary" onClick={() => window.location.hash = '#dashboard'}>Return to Dashboard</button></section>;
  return children;
}
