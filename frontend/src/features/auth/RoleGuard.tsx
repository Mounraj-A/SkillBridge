import { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { roleHomePath, useAuthStore, UserRole } from "./store";

interface RoleGuardProps {
  allowedRoles: UserRole[];
  children: ReactNode;
}

export function RoleGuard({ allowedRoles, children }: RoleGuardProps) {
  // NOTE: Route guards are UX only; the backend enforces all permissions.
  // Never trust a client-stored role for security.
  const location = useLocation();
  const { accessToken, user } = useAuthStore();

  if (!accessToken || !user) {
    if (
      location.pathname.startsWith("/assessor/offline") &&
      typeof navigator !== "undefined" &&
      navigator.onLine === false
    ) {
      return <Navigate to="/offline" replace state={{ from: location }} />;
    }
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  if (!allowedRoles.includes(user.role)) {
    return <Navigate to={roleHomePath(user.role)} replace />;
  }

  return <>{children}</>;
}
