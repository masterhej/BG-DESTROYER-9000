import { describe, expect, it } from "vitest";
import { compactPath } from "./format";
import {
  EN_MESSAGES,
  formatMessage,
  pseudoLocalize,
  resolveLocale,
  type MessageKey,
} from "./i18n";

describe("localization, pseudo-localization, and long-path formatting", () => {
  it("resolves supported locales and defaults safely to English", () => {
    expect(resolveLocale(undefined)).toBe("en");
    expect(resolveLocale("")).toBe("en");
    expect(resolveLocale("en-US")).toBe("en");
    expect(resolveLocale("pseudo")).toBe("pseudo");
    expect(resolveLocale("qps-PLOC")).toBe("pseudo");
  });

  it("expands every catalog string deterministically under pseudo-localization", () => {
    for (const key of Object.keys(EN_MESSAGES) as MessageKey[]) {
      const english = formatMessage(key, undefined, "en");
      const pseudo = formatMessage(key, undefined, "pseudo");
      expect(pseudo.startsWith("[")).toBe(true);
      expect(pseudo.endsWith("]")).toBe(true);
      expect(pseudo.length).toBeGreaterThanOrEqual(
        Math.ceil(english.length * 1.25),
      );
      expect(pseudo).not.toBe(english);
    }
  });

  it("preserves interpolation tokens during pseudo-localization", () => {
    const rendered = formatMessage(
      "summary.batchCompleted",
      { completed: 12, skipped: 1, failed: 0, cancelled: 2 },
      "pseudo",
    );
    expect(rendered).toContain("12");
    expect(rendered).toContain("1");
    expect(rendered).toContain("0");
    expect(rendered).toContain("2");
    expect(rendered).not.toContain("{completed}");
    expect(pseudoLocalize("Save {count} items")).toContain("{count}");
  });

  it("bounds extremely long Unix, Windows, and Unicode paths cleanly", () => {
    const longUnix =
      "/home/user/" +
      "nested-portfolio-directory/".repeat(12) +
      "ultra_high_resolution_product_cutout_final_v2.png";
    const compactedUnix = compactPath(longUnix, 58);
    expect(compactedUnix.length).toBeLessThanOrEqual(58);
    expect(compactedUnix.startsWith("…/")).toBe(true);
    expect(compactedUnix.endsWith(".png")).toBe(true);

    const longWindows =
      "C:\\Users\\Aleksandr\\Documents\\" +
      "ClientAssets\\2026\\".repeat(16) +
      "cyber_fracture_banner_hero.webp";
    const compactedWindows = compactPath(longWindows, 58);
    expect(compactedWindows.length).toBeLessThanOrEqual(58);
    expect(compactedWindows.startsWith("…\\")).toBe(true);
    expect(compactedWindows.endsWith(".webp")).toBe(true);

    const unicodePath =
      "/mnt/media/фотографии/背景切り抜き/café_résumé_über_logo_2026_edition_export.tiff";
    const compactedUnicode = compactPath(unicodePath, 44);
    expect(compactedUnicode.length).toBeLessThanOrEqual(44);
    expect(compactedUnicode.endsWith(".tiff")).toBe(true);
  });
});
