import { useState } from "react";
import { NavLink } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { HouseIcon, ClipboardTextIcon, ChatCircleIcon, DotsThreeIcon, PlusIcon, MagnifyingGlassIcon, SquaresFourIcon, UsersIcon } from "@/components/ui/icons";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { useWorkspaceNav } from "./useWorkspaceNav";
import type { WorkspaceMode } from "@/stores/authStore";

export function MobileDock({ mode }: { mode?: WorkspaceMode }) {
  const { navItems, effectiveMode, user } = useWorkspaceNav(mode);
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!user) return null;
  const admin = effectiveMode === "ADMIN";
  const worker = effectiveMode === "WORKER";
  const home = "/" + effectiveMode.toLowerCase();
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <nav className="mobile-dock lg:hidden" aria-label={t("nav.dashboard")}>
        <NavLink end to={home}><HouseIcon />{t("nav.shortHome")}</NavLink>
        <NavLink end to={home + (worker ? "/applications" : "/orders")}>
          <ClipboardTextIcon />{t(worker ? "nav.shortApplications" : "nav.shortJobs")}
        </NavLink>
        {admin ? (
          <DialogTrigger className="dock-action" aria-label={t("nav.openMenu")}><SquaresFourIcon /></DialogTrigger>
        ) : (
          <NavLink className="dock-action" to={worker ? "/marketplace?tab=orders" : "/employer/orders/new"}
            aria-label={t(worker ? "nav.browseOrders" : "nav.createOrder")}>
            {worker ? <MagnifyingGlassIcon /> : <PlusIcon />}
          </NavLink>
        )}
        {admin ? (
          <NavLink to="/admin/users" aria-label={t("nav.adminUsers")}><UsersIcon />{t("nav.shortUsers")}</NavLink>
        ) : (
          <NavLink to="/dashboard/messages"><ChatCircleIcon />{t("nav.shortChat")}</NavLink>
        )}
        {admin ? (
          <NavLink to="/admin/reports"><DotsThreeIcon />{t("nav.adminReports")}</NavLink>
        ) : (
          <DialogTrigger><DotsThreeIcon />{t("nav.more")}</DialogTrigger>
        )}
      </nav>
      <DialogContent className="dock-sheet" aria-describedby={undefined}>
        <DialogTitle>{t("nav.dashboard")}</DialogTitle>
        <nav className="mt-4 grid gap-1">
          {navItems.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} onClick={() => setOpen(false)}
              className="flex min-h-11 items-center gap-3 rounded-lg px-3 aria-[current=page]:bg-accent aria-[current=page]:text-primary">
              <Icon />{label}
            </NavLink>
          ))}
        </nav>
      </DialogContent>
    </Dialog>
  );
}
