import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AssignmentPanel, MyAssignments } from "@/features/orders/AssignmentPanel";
import { ordersApi } from "@/services/api";
import { renderWithProviders } from "@/test/renderWithProviders";
import i18n from "@/i18n";
import { notificationText } from "@/lib/notificationText";
import type { WorkerAssignment, NotificationItem } from "@/types/api";

function row(id: number, status: WorkerAssignment["status"]): WorkerAssignment {
  return {id, order:"order", order_title:"Repair", worker:`w-${id}`, worker_name:`Worker ${id}`, status,
    created_at:null, started_at:null, completed_at:null, cancelled_at:null, cancellation_reason:"", legacy_import:false, history:[]};
}

it.each(["uz", "ru", "en"])("renders independent translated controls and notification in %s", async lang => {
  await i18n.changeLanguage(lang);
  vi.spyOn(ordersApi,"assignments").mockResolvedValue([row(1,"ASSIGNED"),row(2,"IN_PROGRESS"),row(3,"COMPLETED"),row(4,"CANCELLED")]);
  renderWithProviders(<AssignmentPanel orderId="order" owner />);
  expect(await screen.findByText(i18n.t("assignments.states.ASSIGNED"))).toBeInTheDocument();
  const one=screen.getByRole("region",{name:"Worker 1"}), two=screen.getByRole("region",{name:"Worker 2"});
  expect(within(one).getByRole("button",{name:i18n.t("assignments.start")})).toBeInTheDocument();
  expect(within(one).queryByRole("button",{name:i18n.t("assignments.complete")})).not.toBeInTheDocument();
  expect(within(two).getByRole("button",{name:i18n.t("assignments.complete")})).toBeInTheDocument();
  for (const id of [3,4]) expect(within(screen.getByRole("region",{name:`Worker ${id}`})).queryByRole("button")).not.toBeInTheDocument();
  const notice: NotificationItem={id:"notice",is_read:false,read_at:null,created_at:"2026-11-18T12:00:00Z",
    event_type:"ORDER_STATUS_CHANGED",title:"Assignment status changed",message:"Assignment status changed",
    data:{assignment_status:"COMPLETED",order_title:"Repair"}};
  expect(notificationText(notice,i18n.t).title).toContain(i18n.t("assignments.states.COMPLETED"));
});

it("requires confirmation and a reason, sends only the selected assignment", async () => {
  const actor=userEvent.setup();
  vi.spyOn(ordersApi,"assignments").mockResolvedValue([row(1,"IN_PROGRESS"),row(2,"ASSIGNED")]);
  const mutate=vi.spyOn(ordersApi,"assignmentTransition").mockResolvedValue(row(1,"CANCELLED"));
  renderWithProviders(<AssignmentPanel orderId="order" owner />);
  const selected = await screen.findByRole("region",{name:"Worker 1"});
  await actor.click(within(selected).getByRole("button",{name:i18n.t("assignments.cancel")}));
  const dialog=screen.getByRole("dialog");
  const confirm=within(dialog).getByRole("button",{name:i18n.t("common.confirm")});
  expect(confirm).toBeDisabled();expect(mutate).not.toHaveBeenCalled();
  await actor.type(within(dialog).getByLabelText(i18n.t("assignments.reason")),"Scope changed");
  await actor.click(confirm);
  expect(mutate).toHaveBeenCalledWith("order",1,"cancel","Scope changed");
  expect(screen.getByRole("region",{name:"Worker 2"})).toHaveTextContent(i18n.t("assignments.states.ASSIGNED"));
});

it("starts and completes one worker while another remains in progress", async () => {
  let rows=[row(1,"ASSIGNED"),row(2,"IN_PROGRESS")];
  vi.spyOn(ordersApi,"assignments").mockImplementation(async () => [...rows]);
  const mutate=vi.spyOn(ordersApi,"assignmentTransition").mockImplementation(async (_order,id,action) => {
    rows=rows.map(item => item.id===id ? {...item,status:action==="start" ? "IN_PROGRESS" : "COMPLETED"} : item);
    return rows.find(item => item.id===id)!;
  });
  renderWithProviders(<AssignmentPanel orderId="order" owner />);
  const selected=await screen.findByRole("region",{name:"Worker 1"});
  await userEvent.click(within(selected).getByRole("button",{name:i18n.t("assignments.start")}));
  await userEvent.click(await within(selected).findByRole("button",{name:i18n.t("assignments.complete")}));
  expect(await within(selected).findByText(i18n.t("assignments.states.COMPLETED"))).toBeInTheDocument();
  expect(mutate).toHaveBeenNthCalledWith(1,"order",1,"start","");
  expect(mutate).toHaveBeenNthCalledWith(2,"order",1,"complete","");
  expect(screen.getByRole("region",{name:"Worker 2"})).toHaveTextContent(i18n.t("assignments.states.IN_PROGRESS"));
});

it("shows a failed transition and does not change other assignments", async () => {
  vi.spyOn(ordersApi,"assignments").mockResolvedValue([row(1,"IN_PROGRESS"),row(2,"ASSIGNED")]);
  vi.spyOn(ordersApi,"assignmentTransition").mockRejectedValue(new Error("Conflict"));
  renderWithProviders(<AssignmentPanel orderId="order" owner />);
  await userEvent.click(await screen.findByRole("button",{name:i18n.t("assignments.complete")}));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("region",{name:"Worker 2"})).toHaveTextContent(i18n.t("assignments.states.ASSIGNED"));
});

it("worker sees history without mutation controls", async () => {
  vi.spyOn(ordersApi,"myAssignments").mockResolvedValue({success:true,count:1,total_pages:1,current_page:1,next:null,previous:null,
    results:[{...row(1,"CANCELLED"),cancellation_reason:"Scope changed",legacy_import:true}]});
  renderWithProviders(<MyAssignments />);
  expect(await screen.findByText(i18n.t("assignments.states.CANCELLED"))).toBeInTheDocument();
  expect(screen.getByText("Scope changed")).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:i18n.t("assignments.start")})).not.toBeInTheDocument();
  expect(screen.getByText(i18n.t("assignments.legacy"))).toBeInTheDocument();
});

it("shows empty and load errors", async () => {
  vi.spyOn(ordersApi,"assignments").mockResolvedValue([]);
  const view=renderWithProviders(<AssignmentPanel orderId="empty" owner />);
  expect(await screen.findByText(i18n.t("assignments.empty"))).toBeInTheDocument();
  view.unmount();
  vi.spyOn(ordersApi,"assignments").mockRejectedValue(new Error("Unavailable"));
  renderWithProviders(<AssignmentPanel orderId="failure" owner />);
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button",{name:i18n.t("common.retry")})).toBeInTheDocument();
});

it("returns keyboard focus to the selected worker after dismissing cancellation", async () => {
  const actor = userEvent.setup();
  vi.spyOn(ordersApi, "assignments").mockResolvedValue([row(1, "ASSIGNED"), row(2, "ASSIGNED")]);
  renderWithProviders(<AssignmentPanel orderId="order" owner />);
  const region = await screen.findByRole("region", { name: "Worker 2" });
  const trigger = within(region).getByRole("button", { name: i18n.t("assignments.cancel") });
  trigger.focus();
  await actor.keyboard("{Enter}");
  const dialog = screen.getByRole("dialog");
  for (let i = 0; i < 6; i++) {
    await actor.tab();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
  }
  await actor.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(trigger).toHaveFocus();
});
