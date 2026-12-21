import { UsersIcon, TextTIcon, TagIcon, CheckCircleIcon, TextAlignLeftIcon, MoneyIcon, BriefcaseIcon, MapPinIcon, CalendarIcon } from "@/components/ui/icons";
import { FloatingField } from "@/components/ui/FloatingField";
import { directOrdersEnabled } from "@/lib/features";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/shared/ErrorState";
import { categoriesApi, invitationsApi, ordersApi, workersApi } from "@/services/api";
import { extractApiErrorMessage, getLocalizedCategoryName } from "@/lib/utils";

const schema = z.object({
  category: z.string().min(1, "requiredField"),
  title: z.string().trim().min(3, "requiredField"),
  description: z.string().trim().min(10, "requiredField"),
  budget: z.coerce.number().positive("positiveNumber"),
  capacity: z.coerce.number().int().min(1).max(50).default(1),
  budget_type: z.enum(["FIXED", "HOURLY", "NEGOTIABLE"]),
  work_type: z.enum(["ONSITE", "REMOTE", "HYBRID"]),
  location: z.string().trim().min(2, "requiredField"),
  district: z.string().optional(),
  address: z.string().optional(),
  start_date: z.string().optional(),
  deadline: z.string().optional(),
  status: z.enum(["DRAFT", "PUBLISHED"]).default("PUBLISHED"),
});

type FormValues = z.infer<typeof schema>;

export function EmployerOrderFormPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const { t } = useTranslation();
  if (!id && params.has("recipient") && (!directOrdersEnabled() || !params.get("recipient"))) {
    return <Card className="space-y-4 p-6">
      <h1 className="text-xl font-semibold">{t("direct.request")}</h1>
      <p>{t("common.directUnavailable")}</p>
      <Button asChild variant="outline"><Link to="/employer/find-workers">{t("nav.findWorkers")}</Link></Button>
    </Card>;
  }
  return <OrderForm key={id || params.get("recipient") || "new"} id={id} recipient={id ? null : params.get("recipient")} />;
}

function OrderForm({ id, recipient }: { id?: string; recipient: string | null }) {
  const recipientQuery = useQuery({
    queryKey: ["worker", recipient],
    queryFn: () => workersApi.detail(String(recipient)),
    enabled: Boolean(recipient),
  });
  const [requestId] = useState(() => crypto.randomUUID?.());
  const isEdit = Boolean(id);
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [savedOrderId, setSavedOrderId] = useState<string | null>(null);
  const [imageUploadFailed, setImageUploadFailed] = useState(false);
  const loadedOrderId = useRef<string | null>(null);

  const catsQuery = useQuery({
    queryKey: ["categories", "all"],
    queryFn: () => categoriesApi.list({ page_size: 100 }),
  });

  const orderQuery = useQuery({
    queryKey: ["order", id],
    queryFn: () => ordersApi.detail(id!),
    enabled: isEdit,
  });

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting, isDirty },
  } = useForm<z.input<typeof schema>, unknown, FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      budget_type: "FIXED",
      work_type: "ONSITE",
      location: "Toshkent",
      status: "PUBLISHED",
      capacity: 1,
    },
  });

  useEffect(() => {
    if (orderQuery.data && (loadedOrderId.current !== id || !isDirty)) {
      const o = orderQuery.data;
      reset({
        category: o.category,
        title: o.title,
        description: o.description,
        budget: Number(o.budget),
        capacity: o.capacity ?? 1,
        budget_type: o.budget_type,
        work_type: o.work_type,
        location: o.location,
        district: o.district || "",
        address: o.address || "",
        start_date: o.start_date || "",
        deadline: o.deadline || "",
        status: o.status === "DRAFT" ? "DRAFT" : "PUBLISHED",
      });
      loadedOrderId.current = id || null;
    }
  }, [orderQuery.data, reset, id, isDirty]);

  const onSubmit = async (values: FormValues) => {
    try {
      const payload = {
        ...values,
        budget: values.budget.toFixed(2),
        start_date: values.start_date || null,
        deadline: values.deadline || null,
      };
      if (recipient) {
        if (!window.confirm(t("direct.confirm"))) return;
        await invitationsApi.requestService(recipient, {...payload, request_id: requestId});
        await queryClient.invalidateQueries({queryKey: ["invitations"]});
        toast.success(t("direct.sent"));
        navigate("/employer/invitations");
        return;
      }
      const targetId = id || savedOrderId;
      const saved = targetId
        ? await ordersApi.update(targetId, payload)
        : await ordersApi.create(payload);
      // Creation succeeded even if the independent image request fails.
      setSavedOrderId(saved.id);
      void queryClient.invalidateQueries({ queryKey: ["orders"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard", "employer"] });

      if (imageFile) {
        try {
          await ordersApi.uploadImage(saved.id, imageFile);
        } catch {
          setImageUploadFailed(true);
          toast.error(t("employer.imageUploadFailed"));
          return;
        }
      }

      toast.success(t("common.save"));
      void queryClient.invalidateQueries({ queryKey: ["order", saved.id] });
      navigate(`/orders/${saved.id}`);
    } catch (err) {
      toast.error(extractApiErrorMessage(err));
    }
  };

  if (recipient && recipientQuery.isError) return <ErrorState onRetry={() => void recipientQuery.refetch()} />;
  if (isEdit && orderQuery.isLoading) return <Skeleton className="h-96" />;
  if (isEdit && orderQuery.isError) return <ErrorState onRetry={() => void orderQuery.refetch()} />;

  return (
    <Card className="max-w-3xl">
      <CardHeader>
        {recipient && recipientQuery.data && <p className="font-medium">{recipientQuery.data.full_name}</p>}
        <CardTitle>{recipient ? t("direct.request") : isEdit ? t("employer.editOrderTitle") : t("employer.createOrderTitle")}</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          {imageUploadFailed && <p role="alert" className="rounded-lg border border-destructive p-3 text-sm text-destructive">{t("employer.imageUploadFailed")}</p>}
          <div className="space-y-1.5">
            <FloatingField htmlFor="ord-capacity" icon={UsersIcon} label={t("employer.capacityLabel")}>
              <Input placeholder=" " id="ord-capacity" readOnly={Boolean(recipient)} type="number" min={1} max={50} {...register("capacity")} />
            </FloatingField>
            {errors.capacity && <p role="alert" className="text-xs text-destructive">{t("validation.capacityRange")}</p>}
          </div>
          <div className="space-y-1.5">
            <FloatingField htmlFor="ord-title" icon={TextTIcon} label={t("employer.orderTitleLabel")}>
              <Input placeholder=" " id="ord-title" {...register("title")} />
            </FloatingField>
            {errors.title && (
              <p className="text-xs text-destructive">{t("validation.minChars", { min: 3 })}</p>
            )}
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-cat" icon={TagIcon} label={t("marketplace.category")}>
                <NativeSelect id="ord-cat" disabled={catsQuery.isPending || catsQuery.isError} {...register("category")}>
                  <option value="">-- {t("marketplace.category")} --</option>
                  {(catsQuery.data?.results || []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {getLocalizedCategoryName(c, i18n.language)}
                    </option>
                  ))}
                </NativeSelect>
              </FloatingField>
              {catsQuery.isError && <ErrorState onRetry={() => void catsQuery.refetch()} />}
              {catsQuery.isSuccess && !catsQuery.data.results.length && <p role="status" className="text-sm text-muted-foreground">{t("employer.noCategories")}</p>}
              {errors.category && (
                <p className="text-xs text-destructive">{t("validation.requiredField")}</p>
              )}
            </div>

            {!isEdit && !recipient && (
              <div className="space-y-1.5">
                <FloatingField htmlFor="ord-status" icon={CheckCircleIcon} label={t("common.status")}>
                  <NativeSelect id="ord-status" {...register("status")}>
                    <option value="PUBLISHED">{t("employer.publishImmediately")}</option>
                    <option value="DRAFT">{t("employer.saveAsDraft")}</option>
                  </NativeSelect>
                </FloatingField>
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            <FloatingField htmlFor="ord-desc" icon={TextAlignLeftIcon} label={t("employer.orderDescLabel")}>
              <Textarea placeholder=" " id="ord-desc" rows={4} {...register("description")} />
            </FloatingField>
            {errors.description && (
              <p className="text-xs text-destructive">{t("validation.minChars", { min: 10 })}</p>
            )}
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-budget" icon={MoneyIcon} label={t("employer.budgetLabel")}>
                <Input placeholder=" " id="ord-budget" type="number" step="0.01" min="0.01" inputMode="decimal" {...register("budget")} />
              </FloatingField>
              {errors.budget && (
                <p className="text-xs text-destructive">{t("validation.positiveNumber")}</p>
              )}
            </div>

            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-btype" icon={MoneyIcon} label={t("marketplace.budgetType")}>
                <NativeSelect id="ord-btype" {...register("budget_type")}>
                  <option value="FIXED">{t("statuses.FIXED")}</option>
                  <option value="HOURLY">{t("statuses.HOURLY")}</option>
                  <option value="NEGOTIABLE">{t("statuses.NEGOTIABLE")}</option>
                </NativeSelect>
              </FloatingField>
            </div>

            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-wtype" icon={BriefcaseIcon} label={t("marketplace.workType")}>
                <NativeSelect id="ord-wtype" {...register("work_type")}>
                  <option value="ONSITE">{t("statuses.ONSITE")}</option>
                  <option value="REMOTE">{t("statuses.REMOTE")}</option>
                  <option value="HYBRID">{t("statuses.HYBRID")}</option>
                </NativeSelect>
              </FloatingField>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-loc" icon={MapPinIcon} label={t("marketplace.location")}>
                <Input placeholder=" " id="ord-loc" {...register("location")} />
              </FloatingField>
              {errors.location && <p role="alert" className="text-xs text-destructive">{t("validation.requiredField")}</p>}
            </div>
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-dist" icon={MapPinIcon} label={t("marketplace.district")}>
                <Input placeholder=" " id="ord-dist" {...register("district")} />
              </FloatingField>
            </div>
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-addr" icon={MapPinIcon} label={t("employer.addressLabel")}>
                <Input placeholder=" " id="ord-addr" {...register("address")} />
              </FloatingField>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-start" icon={CalendarIcon} label={t("employer.startDateLabel")}>
                <Input placeholder=" " id="ord-start" type="date" {...register("start_date")} />
              </FloatingField>
            </div>
            <div className="space-y-1.5">
              <FloatingField htmlFor="ord-dead" icon={CalendarIcon} label={t("employer.deadlineLabel")}>
                <Input placeholder=" " id="ord-dead" type="date" {...register("deadline")} />
              </FloatingField>
            </div>
            <div className="space-y-1.5">
              {!recipient && <><Label htmlFor="ord-img">{t("employer.imageLabel")} ({t("common.optional")})</Label>
              <Input
                id="ord-img"
                type="file"
                accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                onChange={(e) => setImageFile(e.target.files?.[0] || null)}
              /></>}
            </div>
          </div>

          <div className="flex gap-2 pt-2">
            <Button type="submit" disabled={isSubmitting || Boolean(recipient && !recipientQuery.data?.is_available) || catsQuery.isPending || catsQuery.isError || !catsQuery.data?.results.length}>
              {isSubmitting ? t("common.loading") : recipient ? t("direct.request") : t("common.save")}
            </Button>
            <Button type="button" variant="outline" onClick={() => navigate(-1)}>
              {t("common.cancel")}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
