import { useTranslation } from "react-i18next";
import {
  BellIcon as Bell,
  BriefcaseIcon as Briefcase,
  FileTextIcon as FileText,
  FlagIcon as Flag,
  FolderOpenIcon as FolderKanban,
  HeartIcon as Heart,
  SquaresFourIcon as LayoutDashboard,
  EnvelopeIcon as Mail,
  ChatCircleIcon as MessageSquare,
  PlusCircleIcon as PlusCircle,
  MagnifyingGlassIcon as Search,
  GearIcon as Settings,
  StarIcon as Star,
  TagIcon as Tag,
  UserCheckIcon as UserCheck,
  UserGearIcon as UserCog,
  UsersIcon as Users,
} from "@/components/ui/icons";
import { useAuthStore, type WorkspaceMode } from "@/stores/authStore";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  end?: boolean;
}

export function useWorkspaceNav(mode?: WorkspaceMode) {
  const { t } = useTranslation();
  const { user, activeWorkspace } = useAuthStore();
  const effectiveMode: WorkspaceMode =
    mode ?? (user?.role === "ADMIN" ? "ADMIN" : activeWorkspace);

  const workerNav: NavItem[] = [
    { to: "/worker", label: t("nav.dashboard"), icon: LayoutDashboard, end: true },
    { to: "/worker/profile", label: t("nav.profile"), icon: UserCog },
    { to: "/worker/categories", label: t("nav.categories"), icon: Tag },
    { to: "/marketplace?tab=orders", label: t("nav.browseOrders"), icon: Search },
    { to: "/worker/applications", label: t("nav.applications"), icon: FileText },
    { to: "/worker/invitations", label: t("nav.invitations"), icon: Mail },
    { to: "/dashboard/messages", label: t("nav.messages"), icon: MessageSquare },
    { to: "/worker/favorites", label: t("nav.favorites"), icon: Heart },
    { to: "/worker/reviews", label: t("nav.reviews"), icon: Star },
    { to: "/notifications", label: t("nav.notifications"), icon: Bell },
    { to: "/settings", label: t("nav.settings"), icon: Settings },
  ];

  const employerNav: NavItem[] = [
    { to: "/employer", label: t("nav.dashboard"), icon: LayoutDashboard, end: true },
    { to: "/employer/orders", label: t("nav.myOrders"), end: true, icon: FolderKanban },
    { to: "/employer/orders/new", label: t("nav.createOrder"), icon: PlusCircle },
    { to: "/employer/applications", label: t("nav.applications"), icon: FileText },
    { to: "/employer/find-workers", label: t("nav.findWorkers"), icon: Users },
    { to: "/employer/invitations", label: t("nav.invitations"), icon: Mail },
    { to: "/dashboard/messages", label: t("nav.messages"), icon: MessageSquare },
    { to: "/employer/favorites", label: t("nav.favorites"), icon: Heart },
    { to: "/employer/reviews", label: t("nav.reviews"), icon: Star },
    { to: "/employer/profile", label: t("nav.profile"), icon: UserCog },
    { to: "/notifications", label: t("nav.notifications"), icon: Bell },
    { to: "/settings", label: t("nav.settings"), icon: Settings },
  ];

  const adminNav: NavItem[] = [
    { to: "/admin", label: t("nav.adminOverview"), icon: LayoutDashboard, end: true },
    { to: "/admin/users", label: t("nav.adminUsers"), icon: Users },
    { to: "/admin/verification", label: t("nav.adminVerification"), icon: UserCheck },
    { to: "/admin/categories", label: t("nav.adminCategories"), icon: Tag },
    { to: "/admin/orders", label: t("nav.adminOrders"), icon: Briefcase },
    { to: "/admin/reports", label: t("nav.adminReports"), icon: Flag },
    { to: "/settings", label: t("nav.settings"), icon: Settings },
  ];

  const navItems =
    effectiveMode === "ADMIN" ? adminNav : effectiveMode === "EMPLOYER" ? employerNav : workerNav;

  return { navItems, effectiveMode, user };
}
