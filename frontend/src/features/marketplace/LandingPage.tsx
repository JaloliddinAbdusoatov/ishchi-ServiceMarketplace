import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  ArrowRightIcon as ArrowRight,
  BriefcaseIcon as BriefcaseBusiness,
  StackIcon as Layers,
  MagnifyingGlassIcon as Search,
  UsersIcon as Users,
} from "@/components/ui/icons";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { OrderCard } from "@/components/shared/OrderCard";
import { WorkerCard } from "@/components/shared/WorkerCard";
import { categoriesApi, ordersApi, systemApi, workersApi } from "@/services/api";
import { getLocalizedCategoryName } from "@/lib/utils";

export function LandingPage() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"orders" | "workers">("orders");

  const statsQuery = useQuery({
    queryKey: ["public-stats"],
    queryFn: systemApi.stats,
  });

  const categoriesQuery = useQuery({
    queryKey: ["categories", "root"],
    queryFn: () => categoriesApi.list({ root_only: true, page_size: 8 }),
  });

  const workersQuery = useQuery({
    queryKey: ["workers", "featured"],
    queryFn: () => workersApi.list({ is_verified: true, ordering: "-rating_avg", page_size: 4 }),
  });

  const ordersQuery = useQuery({
    queryKey: ["orders", "recent"],
    queryFn: () => ordersApi.list({ status: "PUBLISHED", ordering: "-published_at", page_size: 4 }),
  });

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const params = new URLSearchParams({ tab: searchMode });
    if (searchQuery.trim()) params.set("search", searchQuery.trim());
    navigate(`/marketplace?${params.toString()}`);
  };

  const stats = statsQuery.data;

  return (
    <div>
      <section className="container pt-4 sm:pt-7">
        <div className="hero-panel">
          <div className="hero-copy">
            <p className="text-sm font-semibold tracking-wide text-emerald-300">{t("landing.heroBadge")}</p>
            <h1>{t("landing.heroTitle")}</h1>
            <p className="max-w-xl text-base leading-relaxed text-slate-200 sm:text-lg">{t("landing.heroSubtitle")}</p>
            <div className="mt-3 flex flex-wrap gap-3">
              <Button asChild size="lg">
                <Link to="/marketplace?tab=orders"><BriefcaseBusiness size={18} />{t("landing.ctaFindWork")}</Link>
              </Button>
              <Button asChild size="lg" variant="outline" className="border-slate-400 bg-transparent text-white hover:bg-white hover:text-slate-950">
                <Link to="/marketplace?tab=workers"><Users size={18} />{t("landing.ctaFindWorkers")}</Link>
              </Button>
            </div>
          </div>
          <img className="hero-photo" src="/workshop.webp" width="960" height="640" alt="" fetchPriority="high" />
        </div>
        <form role="search" onSubmit={handleSearch} className="mt-4 grid gap-2 rounded-xl border bg-card p-3 sm:grid-cols-[auto_minmax(0,1fr)_auto]">
          <div className="flex rounded-lg bg-muted p-1">
            {(["orders", "workers"] as const).map(mode => (
              <button key={mode} type="button" aria-pressed={mode === searchMode} onClick={() => setSearchMode(mode)}
                className="min-h-10 flex-1 whitespace-nowrap rounded-md sm:flex-auto px-3 text-sm font-semibold aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm">
                {t(mode === "orders" ? "landing.searchModeOrders" : "landing.searchModeWorkers")}
              </button>
            ))}
          </div>
          <Input value={searchQuery} onChange={e => setSearchQuery(e.target.value)} aria-label={t("common.search")}
            placeholder={t("landing.searchPlaceholder")} className="h-full min-h-11" />
          <Button type="submit" className="h-full"><Search size={17} />{t("common.search")}</Button>
        </form>
      </section>

      <section className="container py-8 sm:py-12">
        <div className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-bold tracking-tight">
              {t("landing.popularCategoriesTitle")}
            </h2>
          </div>
          <Link to="/marketplace?tab=orders" className="text-sm font-medium text-primary hover:underline">
            {t("common.viewAll")} →
          </Link>
        </div>

        {categoriesQuery.isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-28" />
            ))}
          </div>
        ) : categoriesQuery.isError ? (
          <ErrorState onRetry={() => void categoriesQuery.refetch()} />
        ) : categoriesQuery.data?.results.length === 0 ? (
          <EmptyState title={t("common.noData")} />
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {(categoriesQuery.data?.results || []).map((cat) => (
              <Link key={cat.id} to={`/marketplace?tab=orders&category=${cat.id}`}>
                <Card className="h-full p-5 transition-all hover:border-primary/40 hover:shadow-md">
                  <div className="flex items-center justify-between">
                    <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
                      <Layers className="h-5 w-5" />
                    </div>
                    <ArrowRight size={16} className="text-muted-foreground" />
                  </div>
                  <h3 className="mt-3 font-semibold text-foreground">
                    {getLocalizedCategoryName(cat, i18n.language)}
                  </h3>
                  <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                    {cat.description}
                  </p>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section className="container py-8 sm:py-12">
        <div className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-bold tracking-tight">
              {t("landing.featuredWorkersTitle")}
            </h2>
          </div>
          <Link to="/marketplace?tab=workers" className="text-sm font-medium text-primary hover:underline">
            {t("common.viewAll")} →
          </Link>
        </div>

        {workersQuery.isLoading ? (
          <div className="grid gap-5 md:grid-cols-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-52" />
            ))}
          </div>
        ) : workersQuery.isError ? (
          <ErrorState onRetry={() => void workersQuery.refetch()} />
        ) : workersQuery.data?.results.length === 0 ? (
          <EmptyState title={t("common.noData")} />
        ) : (
          <div className="grid gap-5 md:grid-cols-2">
            {(workersQuery.data?.results || []).map((worker) => (
              <WorkerCard key={worker.id} worker={worker} />
            ))}
          </div>
        )}
      </section>

      <section className="container pb-8 sm:pb-12">
        <div className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-bold tracking-tight">{t("landing.recentOrdersTitle")}</h2>
          </div>
          <Link to="/marketplace?tab=orders" className="text-sm font-medium text-primary hover:underline">
            {t("common.viewAll")} →
          </Link>
        </div>

        {ordersQuery.isLoading ? (
          <div className="grid gap-5 md:grid-cols-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-52" />
            ))}
          </div>
        ) : ordersQuery.isError ? (
          <ErrorState onRetry={() => void ordersQuery.refetch()} />
        ) : ordersQuery.data?.results.length === 0 ? (
          <EmptyState title={t("common.noData")} />
        ) : (
          <div className="grid gap-5 md:grid-cols-2">
            {(ordersQuery.data?.results || []).map((order) => (
              <OrderCard key={order.id} order={order} />
            ))}
          </div>
        )}
      </section>

      <section className="border-y bg-muted/40 py-14">
        <div className="container">
          <div className="mx-auto max-w-2xl text-center">
            <h2 className="text-2xl font-bold tracking-tight">{t("landing.howItWorksTitle")}</h2>
          </div>

          <div className="mt-8 grid gap-6 md:grid-cols-3">
            {[
              { title: t("landing.step1Title"), desc: t("landing.step1Desc") },
              { title: t("landing.step2Title"), desc: t("landing.step2Desc") },
              { title: t("landing.step3Title"), desc: t("landing.step3Desc") },
            ].map((step) => (
              <Card key={step.title} className="p-6">
                <h3 className="text-base font-semibold text-primary">{step.title}</h3>
                <p className="mt-2 text-sm text-muted-foreground">{step.desc}</p>
              </Card>
            ))}
          </div>
        </div>
      </section>

      {stats && <dl className="container grid grid-cols-2 gap-4 py-8 lg:grid-cols-4">
        {([
          ["landing.statsWorkers", stats.total_workers], ["landing.statsVerified", stats.verified_workers],
          ["landing.statsOrders", stats.published_orders], ["landing.statsCompleted", stats.completed_orders],
        ] as const).map(([label, count]) => typeof count === "number" && (
          <div key={label} className="border-l-2 border-primary/40 pl-4">
            <dt className="text-sm text-muted-foreground">{t(label)}</dt>
            <dd className="text-2xl font-bold tabular-nums">{count.toLocaleString(i18n.language)}</dd>
          </div>
        ))}
      </dl>}
    </div>
  );
}
