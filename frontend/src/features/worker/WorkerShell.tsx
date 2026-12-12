import { Outlet } from "react-router-dom";

import { WORKER_NAV_ITEMS } from "../../app/navItems";
import { AppShell } from "../../components/AppShell";

export function WorkerShell() {
  return (
    <AppShell navItems={WORKER_NAV_ITEMS}>
      <Outlet />
    </AppShell>
  );
}
