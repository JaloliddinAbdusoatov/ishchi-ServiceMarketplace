import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Navbar } from "@/components/navigation/Navbar";
import { LoginPage } from "@/features/auth/LoginPage";
import { LandingPage } from "@/features/marketplace/LandingPage";
import { renderWithProviders } from "@/test/renderWithProviders";
import { categoriesApi, ordersApi, workersApi, systemApi } from "@/services/api";
import i18n from "@/i18n";

it("exposes both discovery destinations and omits unavailable statistics", async () => {
  for (const api of [categoriesApi, ordersApi, workersApi]) {
    vi.spyOn(api, "list").mockRejectedValue(new Error("Offline"));
  }
  vi.spyOn(systemApi, "stats").mockRejectedValue(new Error("Offline"));
  renderWithProviders(<LandingPage />);
  for (const [key, tab] of [["ctaFindWork", "orders"], ["ctaFindWorkers", "workers"]]) {
    expect(screen.getByRole("link", { name: i18n.t("landing." + key) })).toHaveAttribute("href", "/marketplace?tab=" + tab);
  }
  await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(3));
  expect(screen.queryByText(i18n.t("landing.statsWorkers"))).toBeNull();
});

it("restores mobile menu focus on Escape and identifies the active discovery route", async () => {
  const actor = userEvent.setup();
  renderWithProviders(<Navbar />, { initialEntries: ["/marketplace?tab=workers"] });
  expect(screen.getByRole("link", { name: i18n.t("nav.workers") })).toHaveAttribute("aria-current", "page");
  const toggle = screen.getByRole("button", { name: i18n.t("nav.openMenu") });
  toggle.focus();
  await actor.keyboard("{Enter}{Tab}{Escape}");
  expect(toggle).toHaveFocus();
  expect(toggle).toHaveAttribute("aria-expanded", "false");
});

it("reveals a password without submitting and associates invalid fields with their messages", async () => {
  const actor = userEvent.setup();
  renderWithProviders(<LoginPage />);
  const password = screen.getByLabelText(i18n.t("auth.passwordLabel"));
  await actor.type(password, "example");
  await actor.click(screen.getByRole("button", { name: i18n.t("common.showPassword") }));
  expect(password).toHaveAttribute("type", "text");
  expect(password).toHaveValue("example");
  await actor.click(screen.getByRole("button", { name: i18n.t("nav.login") }));
  expect(screen.getByLabelText(i18n.t("auth.phoneLabel"))).toHaveAccessibleDescription(i18n.t("validation.phoneInvalid"));
});
