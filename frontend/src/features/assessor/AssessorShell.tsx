import { Outlet } from "react-router-dom";

import { ASSESSOR_NAV_ITEMS } from "../../app/navItems";
import { AppShell } from "../../components/AppShell";
import { useAssessorEvidenceRuntime } from "../evidence/useEvidenceRuntime";

export function AssessorShell() {
  useAssessorEvidenceRuntime();

  return (
    <AppShell navItems={ASSESSOR_NAV_ITEMS}>
      <Outlet />
    </AppShell>
  );
}
