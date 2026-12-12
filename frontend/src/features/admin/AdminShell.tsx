import { Outlet } from "react-router-dom";

import { ADMIN_NAV_ITEMS } from "../../app/navItems";
import { AppShell } from "../../components/AppShell";

export function AdminShell() {
  return (
    <AppShell navItems={ADMIN_NAV_ITEMS}>
      <Outlet />
    </AppShell>
  );
}
