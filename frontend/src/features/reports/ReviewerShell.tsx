import { Outlet } from "react-router-dom";

import { REVIEWER_NAV_ITEMS } from "../../app/navItems";
import { AppShell } from "../../components/AppShell";

export function ReviewerShell() {
  return (
    <AppShell navItems={REVIEWER_NAV_ITEMS}>
      <Outlet />
    </AppShell>
  );
}
