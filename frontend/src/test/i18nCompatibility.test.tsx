import { fireEvent, render, screen } from "@testing-library/react";
import { createInstance } from "i18next";
import { describe, expect, it } from "vitest";
import { LanguageSwitcher } from "@/components/navigation/LanguageSwitcher";
import i18n from "@/i18n";
import { useUIStore } from "@/stores/uiStore";

describe("marketplace translations", () => {
  it("switches all three catalogs, interpolates counts and persists the selected language", async () => {
    render(<LanguageSwitcher />);
    const select = screen.getByRole("combobox");
    for (const [language, expected] of [
      ["en", "Page 2 of 3 (5 total)"],
      ["ru", "Страница 2 из 3 (всего 5)"],
      ["uz", "2 / 3-sahifa (jami 5)"],
    ] as const) {
      fireEvent.change(select, { target: { value: language } });
      expect(document.documentElement.lang).toBe(language);
      expect(i18n.t("common.pageInfo", { current: 2, total: 3, count: 5 })).toBe(expected);
      expect(select).toHaveAccessibleName(i18n.t("common.language"));
      expect(JSON.parse(localStorage.getItem("ishchi_ui")!).state.language).toBe(language);
    }
    const persisted = localStorage.getItem("ishchi_ui")!;
    useUIStore.getState().setLanguage("en");
    localStorage.setItem("ishchi_ui", persisted);
    await useUIStore.persist.rehydrate();
    expect(useUIStore.getState().language).toBe("uz");
  });

  it("selects plural forms for Uzbek, Russian and English counts", async () => {
    const instance = createInstance();
    const translation = { items_one: "one", items_few: "few", items_many: "many", items_other: "other" };
    await instance.init({ resources: { uz: { translation }, ru: { translation }, en: { translation } }, lng: "uz" });
    for (const [lng, count, expected] of [
      ["uz", 1, "one"], ["uz", 2, "other"], ["ru", 1, "one"], ["ru", 2, "few"],
      ["ru", 5, "many"], ["en", 1, "one"], ["en", 3, "other"],
    ] as const) {
      expect(instance.t("items", { lng, count })).toBe(expected);
    }
  });
});
