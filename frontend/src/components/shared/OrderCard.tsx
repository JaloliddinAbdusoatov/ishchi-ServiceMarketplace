import { Link } from "react-router-dom";
import {
  BriefcaseIcon as Briefcase,
  CalendarIcon as Calendar,
  HeartIcon as Heart,
  MapPinIcon as MapPin,
  UsersIcon as Users,
} from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { formatCurrencyUZS, formatDate } from "@/lib/utils";
import type { ServiceOrder } from "@/types/api";

interface OrderCardProps {
  order: ServiceOrder;
  isFavorite?: boolean;
  onToggleFavorite?: (orderId: string) => void;
}

export function OrderCard({ order, isFavorite = false, onToggleFavorite }: OrderCardProps) {
  const { t, i18n } = useTranslation();

  return (
    <Card className="listing group flex flex-col justify-between p-5">
      <div>
        <div className="listing-head">
          <div className="mb-3 flex items-start justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="default">{order.category_name}</Badge>
              <StatusBadge status={order.status} />
            </div>
            {onToggleFavorite && (
              <button
                type="button"
                onClick={() => onToggleFavorite(order.id)}
                aria-pressed={isFavorite}
                aria-label={
                  isFavorite ? t("marketplace.removeFavorite") : t("marketplace.addFavorite")
                }
                className="grid h-10 w-10 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-red-500 transition-colors"
              >
                <Heart className={`h-4 w-4 ${isFavorite ? "fill-red-500 text-red-500" : ""}`} />
              </button>
            )}
          </div>

          <Link
            to={`/orders/${order.id}`}
            className="line-clamp-2 text-base font-semibold text-white hover:text-emerald-200 transition-colors"
          >
            {order.title}
          </Link>
        </div>

        <p className="mt-2 line-clamp-2 text-sm text-muted-foreground">{order.description}</p>

        <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
          <span className="inline-flex items-center gap-1">
            <MapPin className="h-3.5 w-3.5 text-primary/70" />
            {order.location}
            {order.district ? `, ${order.district}` : ""}
          </span>
          <span className="inline-flex items-center gap-1">
            <Briefcase className="h-3.5 w-3.5 text-primary/70" />
            {t(`statuses.${order.work_type}`, order.work_type)}
          </span>
          <span className="inline-flex items-center gap-1">
            <Users className="h-3.5 w-3.5 text-primary/70" />
            {t("marketplace.applicationsCount", { count: order.applications_count })}
          </span>
          {order.hired_worker_count != null && order.capacity != null && <span>
            {t("assignments.capacity", { hired: order.hired_worker_count, total: order.capacity })}
          </span>}
        </div>
      </div>

      <div className="listing-footer mt-4 flex flex-wrap items-center justify-between">
        <div>
          <p className="text-xs text-muted-foreground">{order.employer_name}</p>
          <p className="text-lg font-bold tabular-nums text-primary">
            {formatCurrencyUZS(order.budget)}{" "}
            <span className="block text-xs font-normal text-muted-foreground">
              {t(`statuses.${order.budget_type}`, order.budget_type)}
            </span>
          </p>
        </div>
        <div className="text-right">
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            <Calendar className="h-3 w-3" />
            {formatDate(order.published_at || order.created_at, i18n.language)}
          </span>
          <div>
            <Link
              to={`/orders/${order.id}`}
              className="ui-gradient inline-flex min-h-11 items-center rounded-lg px-4 text-sm font-semibold"
            >
              {t("common.details")} →
            </Link>
          </div>
        </div>
      </div>
    </Card>
  );
}
