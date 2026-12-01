import React from 'react';
import { Navigate, Link } from 'react-router-dom';
import { AlertCircle, Loader2 } from 'lucide-react';
import { useAuth } from '@/lib/auth/AuthContext';
import { Button } from '@/components/ui/button';

export const RequireAdmin: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { loading, profileLoading, profileError, profile, refreshProfile } = useAuth();

  // 1. Check load state first: never redirect before auth and profile have loaded.
  if (loading || profileLoading || (!profile && !profileError)) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-accent" />
      </div>
    );
  }

  // 2. Check profile error second: surface the error rather than redirecting.
  if (profileError) {
    return (
      <div className="max-w-md mx-auto mt-12 rounded-lg border border-border bg-surface p-6 space-y-4">
        <div className="flex items-start gap-3 text-status-noncompliant-text">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <h2 className="text-sm font-semibold">Could not verify admin access</h2>
            <p className="text-xs text-muted">{profileError}</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="primary" size="sm" onClick={() => void refreshProfile()}>
            Try again
          </Button>
          <Button variant="secondary" size="sm" asChild>
            <Link to="/evaluations">Back to evaluations</Link>
          </Button>
        </div>
      </div>
    );
  }

  // 3. Check is_admin third: redirect non-admin users.
  if (!profile?.is_admin) {
    return <Navigate to="/evaluations" replace />;
  }

  return <>{children}</>;
};

export default RequireAdmin;
