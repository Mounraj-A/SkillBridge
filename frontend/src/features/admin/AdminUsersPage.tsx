import { Search, UserPlus, Users } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  AdminUser,
  RoleLiteral,
  useAdminUsersQuery,
  useChangeUserRoleMutation,
  useCreateAdminUserMutation,
  useSetAdminUserActiveMutation,
} from "./api";

export function AdminUsersPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [search, setSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [confirmDeactivate, setConfirmDeactivate] = useState<AdminUser | null>(null);

  // Create Admin / Assessor user account form
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newMobile, setNewMobile] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<"ASSESSOR" | "ADMIN" | "AWARDING_REVIEWER">("ASSESSOR");

  const usersQuery = useAdminUsersQuery({
    search: search || undefined,
    role: roleFilter || undefined,
    status: statusFilter || undefined,
  });
  const createUserMut = useCreateAdminUserMutation();
  const activeMut = useSetAdminUserActiveMutation();
  const roleMut = useChangeUserRoleMutation();

  const handleError = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await createUserMut.mutateAsync({
        name: newName.trim(),
        email: newEmail.trim() || undefined,
        mobile: newMobile.trim() || undefined,
        password: newPassword,
        role: newRole,
        language: "en",
      });
      pushToast({
        variant: "success",
        title: t("admin.users.title"),
        message: t("admin.users.createdSuccess"),
      });
      setNewName("");
      setNewEmail("");
      setNewMobile("");
      setNewPassword("");
      setShowCreate(false);
    } catch (err) {
      handleError(err);
    }
  };

  const handleToggleActive = async (user: AdminUser, activate: boolean) => {
    try {
      await activeMut.mutateAsync({ userId: user.id, active: activate });
      pushToast({
        variant: "success",
        title: user.name,
        message: activate ? t("admin.users.activatedMsg") : t("admin.users.deactivatedMsg"),
      });
      setConfirmDeactivate(null);
    } catch (err) {
      setConfirmDeactivate(null);
      handleError(err);
    }
  };

  const handleRoleChange = async (user: AdminUser, role: RoleLiteral) => {
    if (user.role === role) return;
    try {
      await roleMut.mutateAsync({ userId: user.id, role });
      pushToast({
        variant: "success",
        title: user.name,
        message: t("admin.users.roleUpdatedMsg", { role }),
      });
    } catch (err) {
      handleError(err);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <Users className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("admin.users.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("admin.users.subtitle")}</p>
          </div>
          <Button
            type="button"
            variant="primary"
            onClick={() => setShowCreate((prev) => !prev)}
          >
            <UserPlus className="h-4 w-4" aria-hidden="true" />
            <span>{t("admin.users.createBtn")}</span>
          </Button>
        </div>

        {showCreate && (
          <form
            onSubmit={(e) => void handleCreateUser(e)}
            className="mt-5 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 md:grid-cols-2"
          >
            <input
              type="text"
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={t("auth.fullName")}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <select
              aria-label={t("admin.users.colRole")}
              value={newRole}
              onChange={(e) =>
                setNewRole(e.target.value as "ASSESSOR" | "ADMIN" | "AWARDING_REVIEWER")
              }
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="ASSESSOR">ASSESSOR</option>
              <option value="AWARDING_REVIEWER">AWARDING_REVIEWER</option>
              <option value="ADMIN">ADMIN</option>
            </select>
            <input
              type="email"
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              placeholder={t("auth.emailOptional")}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <input
              type="text"
              value={newMobile}
              onChange={(e) => setNewMobile(e.target.value)}
              placeholder={t("auth.mobile")}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <input
              type="password"
              required
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder={t("auth.password")}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <div className="flex items-center gap-2">
              <Button type="submit" variant="primary" disabled={createUserMut.isPending}>
                {t("admin.users.saveUserBtn")}
              </Button>
              <Button type="button" variant="ghost" onClick={() => setShowCreate(false)}>
                {t("admin.qualifications.cancel")}
              </Button>
            </div>
          </form>
        )}

        <div className="mt-5 grid gap-3 sm:grid-cols-3">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-3.5 h-4 w-4 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label={t("admin.users.searchLabel")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t("admin.users.searchPlaceholder")}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 pl-9 pr-3 text-sm"
            />
          </div>
          <select
            aria-label={t("admin.users.filterRole")}
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("admin.users.allRoles")}</option>
            <option value="WORKER">WORKER</option>
            <option value="ASSESSOR">ASSESSOR</option>
            <option value="AWARDING_REVIEWER">AWARDING_REVIEWER</option>
            <option value="ADMIN">ADMIN</option>
          </select>
          <select
            aria-label={t("admin.users.filterStatus")}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("admin.users.allStatuses")}</option>
            <option value="ACTIVE">ACTIVE</option>
            <option value="INACTIVE">INACTIVE</option>
          </select>
        </div>
      </section>

      {confirmDeactivate && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="deactivate-user-title"
          className="rounded-2xl border border-rose-300 bg-rose-50 p-5"
        >
          <h2 id="deactivate-user-title" className="text-base font-bold text-rose-950">
            {t("admin.users.confirmDeactivateTitle")}
          </h2>
          <p className="mt-1 text-sm text-rose-900">
            {t("admin.users.confirmDeactivateBody", { name: confirmDeactivate.name })}
          </p>
          <div className="mt-3 flex gap-2">
            <Button
              type="button"
              variant="danger"
              disabled={activeMut.isPending}
              onClick={() => void handleToggleActive(confirmDeactivate, false)}
            >
              {t("admin.users.deactivateBtn")}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setConfirmDeactivate(null)}>
              {t("admin.qualifications.cancel")}
            </Button>
          </div>
        </div>
      )}

      {usersQuery.isLoading ? (
        <LoadingState />
      ) : usersQuery.error ? (
        <ErrorState
          message={mapApiError(usersQuery.error).message}
          onRetry={() => void usersQuery.refetch()}
        />
      ) : !usersQuery.data || usersQuery.data.length === 0 ? (
        <EmptyState description={t("admin.users.empty")} />
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
          <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
            <thead className="bg-slate-50 text-xs font-bold uppercase text-slate-700">
              <tr>
                <th className="px-4 py-3">{t("admin.users.colName")}</th>
                <th className="px-4 py-3">{t("admin.users.colContact")}</th>
                <th className="px-4 py-3">{t("admin.users.colRole")}</th>
                <th className="px-4 py-3">{t("admin.users.colStatus")}</th>
                <th className="px-4 py-3">{t("admin.users.colActions")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {usersQuery.data.map((u) => (
                <tr key={u.id}>
                  <td className="px-4 py-3 font-semibold text-slate-900">{u.name}</td>
                  <td className="px-4 py-3 text-xs text-slate-600">
                    {u.email || u.mobile || "—"}
                  </td>
                  <td className="px-4 py-3">
                    <select
                      aria-label={`Role for ${u.name}`}
                      value={u.role}
                      disabled={roleMut.isPending}
                      onChange={(e) => void handleRoleChange(u, e.target.value as RoleLiteral)}
                      className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-2 text-xs font-semibold"
                    >
                      <option value="WORKER">WORKER</option>
                      <option value="ASSESSOR">ASSESSOR</option>
                      <option value="AWARDING_REVIEWER">AWARDING_REVIEWER</option>
                      <option value="ADMIN">ADMIN</option>
                    </select>
                  </td>
                  <td className="px-4 py-3">
                    <StatusChip
                      label={u.status}
                      tone={u.status === "ACTIVE" ? "success" : "neutral"}
                    />
                  </td>
                  <td className="px-4 py-3">
                    {u.status === "ACTIVE" ? (
                      <Button
                        type="button"
                        variant="danger"
                        onClick={() => setConfirmDeactivate(u)}
                        className="min-h-[36px] px-3 py-1.5 text-xs"
                      >
                        {t("admin.users.deactivateBtn")}
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={activeMut.isPending}
                        onClick={() => void handleToggleActive(u, true)}
                        className="min-h-[36px] px-3 py-1.5 text-xs"
                      >
                        {t("admin.users.activateBtn")}
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
