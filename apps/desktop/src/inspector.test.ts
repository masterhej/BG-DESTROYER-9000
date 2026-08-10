import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ResultInspector } from "./ResultInspector";
import {
  DEFAULT_INSPECTOR_ZOOM,
  canInspectResult,
  DEFAULT_PREVIEW_COLOR,
  clampInspectorZoom,
  clampSplitPosition,
  fitPreviewLayout,
  normalizePreviewColor,
  resolveInspectorMode,
  stepInspectorZoom,
} from "./inspector";

describe("result inspection eligibility", () => {
  it("allows only stable terminal results with an existing output", () => {
    expect(canInspectResult("completed", "/tmp/result.png")).toBe(true);
    expect(canInspectResult("failed", "/tmp/previous.png")).toBe(true);
    expect(canInspectResult("cancelled", "/tmp/previous.png")).toBe(true);
    expect(canInspectResult("completed", undefined)).toBe(false);
    expect(canInspectResult("queued", "/tmp/previous.png")).toBe(false);
    expect(canInspectResult("loading", "/tmp/previous.png")).toBe(false);
    expect(canInspectResult("processing", "/tmp/previous.png")).toBe(false);
    expect(canInspectResult("saving", "/tmp/previous.png")).toBe(false);
  });
});

describe("inspector bounds", () => {
  it("keeps zoom between 50 and 200 percent", () => {
    expect(clampInspectorZoom(20)).toBe(50);
    expect(clampInspectorZoom(133.6)).toBe(134);
    expect(clampInspectorZoom(250)).toBe(200);
    expect(clampInspectorZoom(Number.NaN)).toBe(DEFAULT_INSPECTOR_ZOOM);
    expect(stepInspectorZoom(50, -1)).toBe(50);
    expect(stepInspectorZoom(190, 1)).toBe(200);
  });

  it("fits portrait and landscape previews on both axes before zooming", () => {
    expect(fitPreviewLayout(2_000, 1_000, 800, 600, 100)).toEqual({
      width: 800,
      height: 400,
      overflows: false,
    });
    expect(fitPreviewLayout(1_000, 2_000, 800, 600, 100)).toEqual({
      width: 300,
      height: 600,
      overflows: false,
    });
    expect(fitPreviewLayout(1_000, 2_000, 800, 600, 200)).toEqual({
      width: 600,
      height: 1_200,
      overflows: true,
    });
  });

  it("does not enlarge a small preview at fit zoom", () => {
    expect(fitPreviewLayout(200, 100, 800, 600, 100)).toEqual({
      width: 200,
      height: 100,
      overflows: false,
    });
    expect(fitPreviewLayout(0, 100, 800, 600, 100)).toEqual({
      width: 0,
      height: 0,
      overflows: false,
    });
  });

  it("keeps the comparison divider within the image", () => {
    expect(clampSplitPosition(-2)).toBe(0);
    expect(clampSplitPosition(44.7)).toBe(45);
    expect(clampSplitPosition(108)).toBe(100);
  });
});

describe("inspector mode fallback", () => {
  it("uses split only when both previews exist", () => {
    expect(resolveInspectorMode("split", true, true)).toBe("split");
    expect(resolveInspectorMode("split", true, false)).toBe("original");
    expect(resolveInspectorMode("original", false, true)).toBe("result");
  });
});

describe("custom preview colors", () => {
  it("accepts six-digit hex colors and rejects arbitrary CSS", () => {
    expect(normalizePreviewColor("#A1b2C3")).toBe("#a1b2c3");
    expect(normalizePreviewColor("red; background:url(example)")).toBe(
      DEFAULT_PREVIEW_COLOR,
    );
  });
});

it("renders an accessible, local-only result inspector contract", () => {
  const markup = renderToStaticMarkup(
    createElement(ResultInspector, {
      item: {
        id: "image-1",
        name: "sample.png",
        inputPath: "/images/sample.png",
        outputPath: "/images/sample_no_bg.png",
        engineLabel: "Graphics & Text",
        strength: 50,
      },
      originalPreview: "data:image/png;base64,b3JpZ2luYWw=",
      resultPreview: "data:image/png;base64,cmVzdWx0",
      reprocessDisabled: true,
      onClose: vi.fn(),
      onReveal: vi.fn(),
      onReprocess: vi.fn(),
    }),
  );

  expect(markup).toContain('role="dialog"');
  expect(markup).toContain('aria-modal="true"');
  expect(markup).toContain("Original");
  expect(markup).toContain("Result");
  expect(markup).toContain("Split");
  expect(markup).toContain('aria-label="Comparison divider"');
  expect(markup).toContain('role="slider"');
  expect(markup).toMatch(/disabled=""[^>]*>.*Reprocess/s);
  expect(markup).toContain("saved file remains a transparent PNG");
  expect(markup).not.toContain("invoke(");
});
