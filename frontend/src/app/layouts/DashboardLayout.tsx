import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { SidebarIcon } from "@/components/ui/icons";
import { Navbar } from "@/components/navigation/Navbar";
import { MobileDock } from "@/components/navigation/MobileDock";
import { useWorkspaceNav } from "@/components/navigation/useWorkspaceNav";
import type { WorkspaceMode } from "@/stores/authStore";

export function DashboardLayout({ mode }: { mode?: WorkspaceMode }) {
  const [collapsed, setCollapsed] = useState(false);
  const { t } = useTranslation();
  const { navItems, effectiveMode, user } = useWorkspaceNav(mode);
  const admin = effectiveMode === "ADMIN";

  return (
    <div className="workspace min-h-screen">
      <Navbar />
      <div className="container flex items-start gap-6 py-6">
        <aside className={`workspace-side hidden lg:block ${admin ? "admin-side" : ""} ${collapsed ? "compact" : ""}`}>
          <div className="flex items-center justify-between gap-2 border-b border-current/20 pb-3">
            <div className={collapsed ? "sr-only" : "min-w-0 pl-2"}>
              <p className="truncate font-semibold">{user?.full_name}</p>
              <p className="text-xs opacity-80">
                {admin ? "ADMIN" : t(effectiveMode === "EMPLOYER" ? "auth.roleEmployer" : "auth.roleWorker")}
              </p>
            </div>
            <button type="button" className="grid size-11 shrink-0 place-items-center rounded-lg hover:bg-emerald-400/10"
              aria-label={t(collapsed ? "nav.openMenu" : "nav.closeMenu")} aria-expanded={!collapsed}
              aria-controls="workspace-links" onClick={() => setCollapsed(!collapsed)}>
              <SidebarIcon size={23} />
            </button>
          </div>
          <nav id="workspace-links" aria-label={t("nav.dashboard")} className="mt-3 grid gap-1">
            {navItems.map(({ to, label, icon: Icon, end }) => (
              <NavLink key={to} to={to} end={end} title={label}>
                <Icon className="size-5 shrink-0" />
                <span className={collapsed ? "sr-only" : ""}>{label}</span>
              </NavLink>
            ))}
          </nav>
        </aside>
        <main id="main-content" tabIndex={-1} className="min-w-0 flex-1">
          <Outlet />
        </main>
      </div>
      <MobileDock mode={effectiveMode} />
    </div>
  );
}
