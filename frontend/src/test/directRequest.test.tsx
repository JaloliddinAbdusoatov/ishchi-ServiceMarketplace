import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WorkerInvitationsPage } from "@/features/worker/WorkerInvitationsPage";
import { EmployerOrderFormPage } from "@/features/employer/EmployerOrderFormPage";
import { renderWithProviders } from "@/test/renderWithProviders";
import { categoriesApi, invitationsApi, ordersApi, workersApi } from "@/services/api";
import i18n from "@/i18n";
import type { OrderInvitation } from "@/types/api";

afterEach(() => vi.unstubAllEnvs());

it("keeps a private-order deep link unavailable by default", () => {
  vi.stubEnv("VITE_DIRECT_ORDERS_ENABLED", "false");
  const lookup = vi.spyOn(workersApi, "detail");
  renderWithProviders(<EmployerOrderFormPage />, {initialEntries:["/employer/orders/new?recipient=worker"]});
  expect(screen.getByText(i18n.t("common.directUnavailable"))).toBeVisible();
  expect(screen.queryByRole("spinbutton")).toBeNull();
  expect(lookup).not.toHaveBeenCalled();
});

it("opens a private order form with a single fixed slot", async () => {
  vi.stubEnv("VITE_DIRECT_ORDERS_ENABLED", "true");
  vi.spyOn(workersApi, "detail").mockResolvedValue({id:"worker", full_name:"Recipient", is_available:true} as Awaited<ReturnType<typeof workersApi.detail>>);
  const publicCreate = vi.spyOn(ordersApi, "create");
  vi.spyOn(categoriesApi, "list").mockResolvedValue({success:true, current_page:1, total_pages:1, count:0, next:null, previous:null, results:[]});
  renderWithProviders(<EmployerOrderFormPage />, {initialEntries:["/employer/orders/new?recipient=worker"]});
  expect(await screen.findByRole("spinbutton", {name:i18n.t("employer.capacityLabel")})).toHaveAttribute("readonly");
  expect(screen.getByRole("button", {name:i18n.t("direct.request")})).toBeDisabled();
  expect(document.getElementById("ord-status")).toBeNull();
  expect(publicCreate).not.toHaveBeenCalled();
});

it("confirms a direct request for the selected invitation before accepting", async () => {
  const actor = userEvent.setup();
  const inv = {id:"direct-id", order:"private-order", is_direct:true, status:"PENDING",
    order_title:"Private repair", expires_at:"2026-11-25T10:00:00Z"} as OrderInvitation;
  vi.spyOn(invitationsApi,"list").mockResolvedValue({success:true, current_page:1, total_pages:1, count:1, next:null, previous:null, results:[inv]});
  const accept = vi.spyOn(invitationsApi,"accept").mockResolvedValue(inv);
  const confirm = vi.spyOn(window,"confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  renderWithProviders(<WorkerInvitationsPage />);
  expect(await screen.findByText(i18n.t("direct.label"))).toBeInTheDocument();
  const button=screen.getByRole("button",{name:i18n.t("worker.acceptInvBtn")});
  await actor.click(button);
  expect(confirm).toHaveBeenCalledWith(i18n.t("direct.accept"));
  expect(accept).not.toHaveBeenCalled();
  await actor.click(button);
  await waitFor(()=>expect(accept).toHaveBeenCalledWith("direct-id"));
});
