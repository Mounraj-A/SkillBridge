import { Outlet } from "react-router-dom";

import {
  ADMIN_NAV_ITEMS,
  ASSESSOR_NAV_ITEMS,
  REVIEWER_NAV_ITEMS,
  WORKER_NAV_ITEMS,
} from "../app/navItems";
import { useAuthStore } from "../features/auth/store";
import { AppShell } from "./AppShell";

export function AuthenticatedRoleShell() {
  const user = useAuthStore((s) => s.user);
  const navItems =
    user?.role === "ADMIN"
      ? ADMIN_NAV_ITEMS
      : user?.role === "ASSESSOR"
        ? ASSESSOR_NAV_ITEMS
        : user?.role === "AWARDING_REVIEWER"
          ? REVIEWER_NAV_ITEMS
          : WORKER_NAV_ITEMS;

  return (
    <AppShell navItems={navItems}>
      <Outlet />
    </AppShell>
  );
}
