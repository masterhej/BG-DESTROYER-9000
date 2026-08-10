import { isValidElement } from "react";
import type { ReactElement, ReactNode } from "react";
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RemovalEngineCatalog } from "./types";

const tauri = vi.hoisted(() => ({
  invoke: vi.fn(),
  listen: vi.fn(() => Promise.resolve(vi.fn())),
  onDragDropEvent: vi.fn(() => Promise.resolve(vi.fn())),
  open: vi.fn(),
  openUrl: vi.fn(() => Promise.resolve()),
  revealItemInDir: vi.fn(() => Promise.resolve()),
}));

const hooks = vi.hoisted(() => {
  interface MemoSlot {
    dependencies?: readonly unknown[];
    value: unknown;
  }

  interface EffectSlot {
    cleanup?: () => void;
    dependencies?: readonly unknown[];
  }

  const states: unknown[] = [];
  const refs: Array<{ current: unknown }> = [];
  const callbacks: MemoSlot[] = [];
  const memos: MemoSlot[] = [];
  const effects: EffectSlot[] = [];
  const pendingEffects: Array<{
    effect: () => void | (() => void);
    index: number;
  }> = [];

  let stateCursor = 0;
  let refCursor = 0;
  let callbackCursor = 0;
  let memoCursor = 0;
  let effectCursor = 0;

  function dependenciesMatch(
    left: readonly unknown[] | undefined,
    right: readonly unknown[] | undefined,
  ) {
    return (
      left !== undefined &&
      right !== undefined &&
      left.length === right.length &&
      left.every((value, index) => Object.is(value, right[index]))
    );
  }

  function beginRender() {
    stateCursor = 0;
    refCursor = 0;
    callbackCursor = 0;
    memoCursor = 0;
    effectCursor = 0;
  }

  function reset() {
    for (const effect of effects) effect.cleanup?.();
    states.length = 0;
    refs.length = 0;
    callbacks.length = 0;
    memos.length = 0;
    effects.length = 0;
    pendingEffects.length = 0;
    beginRender();
  }

  function useState<T>(initial: T | (() => T)) {
    const index = stateCursor++;
    if (!(index in states)) {
      states[index] =
        typeof initial === "function" ? (initial as () => T)() : initial;
    }
    const setState = (next: T | ((current: T) => T)) => {
      const current = states[index] as T;
      states[index] =
        typeof next === "function" ? (next as (value: T) => T)(current) : next;
    };
    return [states[index] as T, setState] as const;
  }

  function useRef<T>(initial: T) {
    const index = refCursor++;
    refs[index] ??= { current: initial };
    return refs[index] as { current: T };
  }

  function useCallback<T>(
    callback: T,
    dependencies: readonly unknown[] | undefined,
  ): T {
    const index = callbackCursor++;
    const slot = callbacks[index];
    if (!slot || !dependenciesMatch(slot.dependencies, dependencies)) {
      callbacks[index] = { value: callback, dependencies };
    }
    return callbacks[index].value as T;
  }

  function useMemo<T>(
    factory: () => T,
    dependencies: readonly unknown[] | undefined,
  ): T {
    const index = memoCursor++;
    const slot = memos[index];
    if (!slot || !dependenciesMatch(slot.dependencies, dependencies)) {
      memos[index] = { value: factory(), dependencies };
    }
    return memos[index].value as T;
  }

  function useEffect(
    effect: () => void | (() => void),
    dependencies: readonly unknown[] | undefined,
  ) {
    const index = effectCursor++;
    const slot = effects[index];
    if (!slot || !dependenciesMatch(slot.dependencies, dependencies)) {
      effects[index] = { cleanup: slot?.cleanup, dependencies };
      pendingEffects.push({ effect, index });
    }
  }

  function runEffects() {
    for (const pending of pendingEffects.splice(0)) {
      effects[pending.index].cleanup?.();
      const cleanup = pending.effect();
      effects[pending.index].cleanup =
        typeof cleanup === "function" ? cleanup : undefined;
    }
  }

  return {
    beginRender,
    reset,
    runEffects,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
  };
});

vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useCallback: hooks.useCallback,
  useEffect: hooks.useEffect,
  useMemo: hooks.useMemo,
  useRef: hooks.useRef,
  useState: hooks.useState,
}));

vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));
vi.mock("@tauri-apps/api/event", () => ({ listen: tauri.listen }));
vi.mock("@tauri-apps/api/webview", () => ({
  getCurrentWebview: () => ({ onDragDropEvent: tauri.onDragDropEvent }),
}));
vi.mock("@tauri-apps/plugin-dialog", () => ({ open: tauri.open }));
vi.mock("@tauri-apps/plugin-opener", () => ({
  openUrl: tauri.openUrl,
  revealItemInDir: tauri.revealItemInDir,
}));

import App from "./App";

type TestElement = ReactElement<Record<string, unknown>>;

const catalog: RemovalEngineCatalog = {
  defaultEngine: "balanced-local",
  engines: [
    {
      id: "graphics-text",
      displayName: "Graphics & Text",
      description: "Preserves crisp marks on a smooth background.",
      bestFor: "Logos, lettering, rules, and dealership banners",
      kind: "graphicsMethod",
      state: "ready",
      requiresDownload: false,
      sizeBytes: 0,
      license: "Built in",
    },
    {
      id: "balanced-local",
      displayName: "Balanced Local",
      description: "A qualified local subject model.",
      bestFor: "People and products",
      kind: "aiModel",
      state: "ready",
      requiresDownload: true,
      sizeBytes: 42,
      license: "MIT",
    },
    {
      id: "portable-local",
      displayName: "Portable Local",
      description: "A compact local subject model.",
      bestFor: "Fast CPU batches",
      kind: "aiModel",
      state: "ready",
      requiresDownload: true,
      sizeBytes: 21,
      license: "Apache-2.0",
    },
  ],
};

function renderApp() {
  hooks.beginRender();
  return App();
}

function allElements(node: ReactNode): TestElement[] {
  const elements: TestElement[] = [];
  const visit = (candidate: ReactNode) => {
    if (Array.isArray(candidate)) {
      for (const child of candidate) visit(child);
      return;
    }
    if (!isValidElement<Record<string, unknown>>(candidate)) return;
    elements.push(candidate);
    visit(candidate.props.children as ReactNode);
  };
  visit(node);
  return elements;
}

function textContent(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") {
    return String(node);
  }
  if (Array.isArray(node)) return node.map(textContent).join("");
  if (!isValidElement<Record<string, unknown>>(node)) return "";
  return textContent(node.props.children as ReactNode);
}

function findElement(
  tree: ReactNode,
  predicate: (element: TestElement) => boolean,
) {
  const element = allElements(tree).find(predicate);
  if (!element) throw new Error("Expected App element was not rendered");
  return element;
}

async function settleAsyncWork() {
  await Promise.resolve();
  await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await Promise.resolve();
}

async function loadCatalog() {
  let tree = renderApp();
  hooks.runEffects();
  await settleAsyncWork();
  tree = renderApp();
  return tree;
}

beforeEach(() => {
  hooks.reset();
  vi.clearAllMocks();
  tauri.open.mockResolvedValue("/inputs/sample.png");
  tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
    if (command === "removal_engines") return Promise.resolve(catalog);
    if (command === "discover_paths") {
      return Promise.resolve([
        {
          path: "/inputs/sample.png",
          name: "sample.png",
          sizeBytes: 1_024,
        },
      ]);
    }
    if (command === "image_thumbnail") {
      return Promise.reject(new Error("thumbnail omitted in component test"));
    }
    if (command === "preview_outputs") {
      const requests = (payload as { requests?: Array<{ id: string }> })
        ?.requests;
      return Promise.resolve(
        (requests ?? []).map((request) => ({
          requestId: request.id,
          inputPath: "/inputs/sample.png",
          outputPath: "/rust-planned/sample_no_bg.png",
          disposition: "available",
        })),
      );
    }
    if (command === "estimate_output_size") {
      return Promise.resolve({
        inputBytes: 1_024,
        outputBytes: 640,
        width: 800,
        height: 600,
        format: "png",
      });
    }
    if (command === "process_batch") {
      return Promise.resolve({
        completed: 1,
        skipped: 0,
        failed: 0,
        cancelled: 0,
        completedInputBytes: 1_024,
        completedOutputBytes: 512,
        outputsByFormat: { png: 1 },
      });
    }
    return Promise.resolve(undefined);
  });
});

describe("App removal-engine contract", () => {
  it("keeps the top-right panels mutually exclusive and lets their triggers close them", async () => {
    let tree = await loadCatalog();
    const outputTrigger = findElement(
      tree,
      (element) => element.props.className === "output-command",
    );
    const controlsTrigger = findElement(tree, (element) =>
      String(element.props.className).includes("controls-button"),
    );

    expect(outputTrigger.props["aria-expanded"]).toBe(false);
    expect(controlsTrigger.props["aria-expanded"]).toBe(false);
    expect(controlsTrigger.props["aria-label"]).toBe(
      "Open DESTROY controls: choose removal method and strength",
    );
    expect(textContent(controlsTrigger.props.children as ReactNode)).toContain(
      "DESTROY",
    );

    (outputTrigger.props.onClick as () => void)();
    tree = renderApp();
    expect(
      findElement(
        tree,
        (element) => element.props.className === "output-command",
      ).props["aria-expanded"],
    ).toBe(true);
    expect(
      findElement(tree, (element) =>
        String(element.props.className).includes("controls-button"),
      ).props["aria-expanded"],
    ).toBe(false);
    expect(
      findElement(tree, (element) => element.props.id === "output-controls")
        .props.hidden,
    ).toBe(false);
    expect(
      String(
        findElement(tree, (element) =>
          String(element.props.className).includes("app-shell"),
        ).props.className,
      ),
    ).toContain("output-open");

    const openControls = findElement(tree, (element) =>
      String(element.props.className).includes("controls-button"),
    ).props.onClick as () => void;
    openControls();
    tree = renderApp();
    expect(
      findElement(
        tree,
        (element) => element.props.className === "output-command",
      ).props["aria-expanded"],
    ).toBe(false);
    expect(
      findElement(tree, (element) =>
        String(element.props.className).includes("controls-button"),
      ).props["aria-expanded"],
    ).toBe(true);
    expect(
      findElement(tree, (element) =>
        String(element.props.className).includes("controls-button"),
      ).props["aria-label"],
    ).toBe("Close DESTROY controls");
    expect(
      findElement(tree, (element) => element.props.id === "output-controls")
        .props.hidden,
    ).toBe(true);
    expect(
      String(
        findElement(tree, (element) =>
          String(element.props.className).includes("app-shell"),
        ).props.className,
      ),
    ).not.toContain("output-open");
    expect(
      String(
        findElement(tree, (element) =>
          String(element.props.className).includes("app-shell"),
        ).props.className,
      ),
    ).toContain("controls-open");

    const closeControls = findElement(tree, (element) =>
      String(element.props.className).includes("controls-button"),
    ).props.onClick as () => void;
    closeControls();
    tree = renderApp();
    expect(
      findElement(tree, (element) =>
        String(element.props.className).includes("controls-button"),
      ).props["aria-expanded"],
    ).toBe(false);

    const openOutput = findElement(
      tree,
      (element) => element.props.className === "output-command",
    ).props.onClick as () => void;
    openOutput();
    tree = renderApp();
    const closeOutput = findElement(
      tree,
      (element) => element.props.className === "output-command",
    ).props.onClick as () => void;
    closeOutput();
    tree = renderApp();
    expect(
      findElement(
        tree,
        (element) => element.props.className === "output-command",
      ).props["aria-expanded"],
    ).toBe(false);
    expect(
      findElement(tree, (element) => element.props.id === "output-controls")
        .props.hidden,
    ).toBe(true);
  });

  it("renders catalog order, catalog default, strength 50, and engine controls before output", async () => {
    const tree = await loadCatalog();
    const elements = allElements(tree);
    const selector = findElement(
      tree,
      (element) => element.props.id === "removal-engine",
    );
    expect(selector.props["aria-expanded"]).toBe(false);
    (selector.props.onClick as () => void)();
    const expandedTree = renderApp();
    const options = allElements(expandedTree).filter(
      (element) => element.props.role === "menuitemradio",
    );

    expect(options.map((option) => option.props["data-engine-id"])).toEqual(
      catalog.engines.map((engine) => engine.id),
    );
    expect(options[1].props["aria-checked"]).toBe(true);

    const strength = findElement(
      tree,
      (element) => element.props.id === "removal-strength",
    );
    expect(strength.props.value).toBe(50);
    expect(strength.props.min).toBe("0");
    expect(strength.props.max).toBe("100");
    expect(textContent(tree)).toContain("TARGET TYPE");
    expect(textContent(tree)).toContain("PHOTO / PRODUCT");
    expect(textContent(tree)).toContain("LOGO / TEXT");
    expect(textContent(tree)).toContain("Best compression");
    expect(textContent(tree)).toContain(
      "final size is content-dependent and the smallest file is not guaranteed",
    );

    const engineCardIndex = elements.findIndex(
      (element) =>
        element.type === "section" &&
        String(element.props.className).includes("engine-card"),
    );
    const outputCardIndex = elements.findIndex(
      (element) => element.props.id === "output-controls",
    );
    expect(engineCardIndex).toBeGreaterThanOrEqual(0);
    expect(outputCardIndex).toBeGreaterThan(engineCardIndex);
  });

  it("shows the explicit Graphics & Text mistaken-background warning", async () => {
    let tree = await loadCatalog();
    const selector = findElement(
      tree,
      (element) => element.props.id === "removal-engine",
    );
    (selector.props.onClick as () => void)();
    tree = renderApp();
    const graphicsOption = findElement(
      tree,
      (element) => element.props["data-engine-id"] === "graphics-text",
    );
    (graphicsOption.props.onClick as () => void)();
    tree = renderApp();

    const warning = findElement(
      tree,
      (element) => element.props.className === "engine-warning",
    );
    const warningText = textContent(warning).toLowerCase();
    expect(warningText).toContain("border-touching");
    expect(warningText).toContain("low-contrast");
    expect(warningText).toContain("mistaken for background");
  });

  it("passes both strength endpoints through the typed process_batch payload", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    for (const endpoint of [0, 100]) {
      const strength = findElement(
        tree,
        (element) => element.props.id === "removal-strength",
      );
      const changeStrength = strength.props.onChange as (event: {
        target: { value: string };
      }) => void;
      changeStrength({ target: { value: String(endpoint) } });
      tree = renderApp();

      const start = findElement(
        tree,
        (element) =>
          element.type === "button" &&
          textContent(element).includes("DESTROY BACKGROUNDS"),
      );
      expect(start.props.disabled).toBe(false);
      (start.props.onClick as () => void)();
      await settleAsyncWork();
      tree = renderApp();
    }

    const processCalls = tauri.invoke.mock.calls.filter(
      ([command]) => command === "process_batch",
    );
    expect(processCalls).toHaveLength(2);
    expect(
      processCalls.map(
        ([, payload]) =>
          (
            payload as {
              pipeline: {
                operations: { backgroundRemoval: { strength: number } };
              };
            }
          ).pipeline.operations.backgroundRemoval.strength,
      ),
    ).toEqual([0, 100]);
    for (const [, payload] of processCalls) {
      expect(payload).toMatchObject({
        requests: [
          {
            inputPath: "/inputs/sample.png",
          },
        ],
        pipeline: {
          schemaVersion: 2,
          operations: {
            backgroundRemoval: {
              engineId: catalog.defaultEngine,
            },
            size: null,
          },
          encode: {
            format: "png",
            compression: "balanced",
            metadata: "strip",
          },
          persistence: {
            location: { kind: "alongsideInput" },
            naming: {
              kind: "sourceStemTemplate",
              prefix: "",
              suffix: "_no_bg",
              sequence: null,
            },
            collision: "rename",
          },
        },
      });
    }
  });

  it("submits literal affixes, deterministic numbering, and the selected collision policy", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    for (const [id, value] of [
      ["prefix", "campaign_"],
      ["suffix", "_finished"],
    ] as const) {
      const input = findElement(tree, (element) => element.props.id === id);
      (input.props.onChange as (event: { target: { value: string } }) => void)({
        target: { value },
      });
    }
    const numbering = findElement(
      tree,
      (element) => element.props.id === "numbering-enabled",
    );
    (
      numbering.props.onChange as (event: {
        target: { checked: boolean };
      }) => void
    )({ target: { checked: true } });
    tree = renderApp();

    for (const [id, value] of [
      ["sequence-start", "7"],
      ["sequence-padding", "4"],
    ] as const) {
      const input = findElement(tree, (element) => element.props.id === id);
      (input.props.onChange as (event: { target: { value: string } }) => void)({
        target: { value },
      });
    }
    const collision = findElement(
      tree,
      (element) => element.props.id === "collision-policy",
    );
    (
      collision.props.onChange as (event: { target: { value: string } }) => void
    )({ target: { value: "skip" } });
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();

    const processCall = tauri.invoke.mock.calls.find(
      ([command]) => command === "process_batch",
    );
    expect(processCall?.[1]).toMatchObject({
      pipeline: {
        persistence: {
          naming: {
            kind: "sourceStemTemplate",
            prefix: "campaign_",
            suffix: "_finished",
            sequence: { start: 7, padding: 4 },
          },
          collision: "skip",
        },
      },
    });
  });

  it("accepts prefix-only and numbering-only output templates", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const prefix = findElement(
      tree,
      (element) => element.props.id === "prefix",
    );
    const suffix = findElement(
      tree,
      (element) => element.props.id === "suffix",
    );
    (prefix.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "ready_" },
    });
    (suffix.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "" },
    });
    tree = renderApp();

    let start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();

    tree = renderApp();
    const currentPrefix = findElement(
      tree,
      (element) => element.props.id === "prefix",
    );
    (
      currentPrefix.props.onChange as (event: {
        target: { value: string };
      }) => void
    )({ target: { value: "" } });
    const numbering = findElement(
      tree,
      (element) => element.props.id === "numbering-enabled",
    );
    (
      numbering.props.onChange as (event: {
        target: { checked: boolean };
      }) => void
    )({ target: { checked: true } });
    tree = renderApp();
    start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();

    const processCalls = tauri.invoke.mock.calls.filter(
      ([command]) => command === "process_batch",
    );
    expect(processCalls).toHaveLength(2);
    expect(processCalls[0]?.[1]).toMatchObject({
      pipeline: {
        persistence: {
          naming: {
            kind: "sourceStemTemplate",
            prefix: "ready_",
            suffix: "",
            sequence: null,
          },
        },
      },
    });
    expect(processCalls[1]?.[1]).toMatchObject({
      pipeline: {
        persistence: {
          naming: {
            kind: "sourceStemTemplate",
            prefix: "",
            suffix: "",
            sequence: { start: 1, padding: 3 },
          },
        },
      },
    });
  });

  it("rejects blank numbering instead of silently coercing it to zero", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const numbering = findElement(
      tree,
      (element) => element.props.id === "numbering-enabled",
    );
    (
      numbering.props.onChange as (event: {
        target: { checked: boolean };
      }) => void
    )({ target: { checked: true } });
    tree = renderApp();
    const startNumber = findElement(
      tree,
      (element) => element.props.id === "sequence-start",
    );
    (
      startNumber.props.onChange as (event: {
        target: { value: string };
      }) => void
    )({ target: { value: "" } });
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    expect(
      tauri.invoke.mock.calls.some(([command]) => command === "process_batch"),
    ).toBe(false);
    expect(textContent(tree)).toContain(
      "The numbering start must be an integer from 0 through 4294967295.",
    );
  });

  it("always sends the selected removal engine and omits the conversion toggle", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    expect(
      allElements(tree).some(
        (element) => element.props.id === "remove-background",
      ),
    ).toBe(false);
    expect(textContent(tree)).not.toContain("CONVERT ONLY");
    expect(textContent(tree)).not.toContain("ARMED");
    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    expect(start.props.disabled).toBe(false);
    (start.props.onClick as () => void)();
    await settleAsyncWork();

    const processCall = tauri.invoke.mock.calls.find(
      ([command]) => command === "process_batch",
    );
    expect(processCall?.[1]).toMatchObject({
      pipeline: {
        schemaVersion: 2,
        operations: {
          backgroundRemoval: { engineId: "balanced-local", strength: 50 },
          size: null,
        },
        encode: {
          format: "png",
          compression: "balanced",
          metadata: "strip",
        },
        persistence: { naming: { suffix: "_no_bg" } },
      },
    });
  });

  it("serializes explicit resize and JPEG matte controls", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const format = findElement(
      tree,
      (element) => element.props.id === "output-format",
    );
    (format.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "jpeg" },
    });
    const resize = findElement(
      tree,
      (element) => element.props.id === "resize-enabled",
    );
    (
      resize.props.onChange as (event: { target: { checked: boolean } }) => void
    )({ target: { checked: true } });
    tree = renderApp();

    for (const [label, value] of [
      ["Output width in pixels", "800"],
      ["Output height in pixels", "600"],
    ] as const) {
      const input = findElement(
        tree,
        (element) => element.props["aria-label"] === label,
      );
      (input.props.onChange as (event: { target: { value: string } }) => void)({
        target: { value },
      });
    }
    const aspect = findElement(
      tree,
      (element) => element.props.id === "resize-aspect",
    );
    (aspect.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "fill" },
    });
    const quality = findElement(
      tree,
      (element) => element.props.id === "jpeg-quality",
    );
    (quality.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "77" },
    });
    const background = findElement(
      tree,
      (element) => element.props.id === "jpeg-background",
    );
    (
      background.props.onChange as (event: {
        target: { value: string };
      }) => void
    )({ target: { value: "#123456" } });
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();
    const processCall = tauri.invoke.mock.calls.find(
      ([command]) => command === "process_batch",
    );
    expect(processCall?.[1]).toMatchObject({
      pipeline: {
        operations: {
          size: {
            kind: "resize",
            options: { width: 800, height: 600, aspectPolicy: "fill" },
          },
        },
        encode: {
          format: "jpeg",
          quality: 77,
          background: { red: 18, green: 52, blue: 86 },
          metadata: "strip",
        },
      },
    });
  });

  it("shows Rust-planned names and runs exact sample estimation only on request", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();
    hooks.runEffects();
    await new Promise((resolve) => setTimeout(resolve, 140));
    await settleAsyncWork();
    tree = renderApp();
    expect(textContent(tree)).toContain("sample_no_bg.png");

    const estimate = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("Calculate sample size"),
    );
    (estimate.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();
    expect(
      tauri.invoke.mock.calls.some(
        ([command]) => command === "estimate_output_size",
      ),
    ).toBe(true);
    expect(textContent(tree)).toContain("1.0 KB → 640 B");
    expect(textContent(tree)).toContain("Batch sizes vary by image content");
  });

  it("drops completed items from Rust filename previews and shows their exact output facts", async () => {
    const defaultInvoke = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "discover_paths") {
        return Promise.resolve([
          {
            path: "/inputs/first.png",
            name: "first.png",
            sizeBytes: 1_024,
          },
          {
            path: "/inputs/second.png",
            name: "second.png",
            sizeBytes: 2_048,
          },
        ]);
      }
      return defaultInvoke?.(command, payload);
    });

    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();
    hooks.runEffects();
    await new Promise((resolve) => setTimeout(resolve, 140));
    await settleAsyncWork();

    const previewCalls = () =>
      tauri.invoke.mock.calls.filter(
        ([command]) => command === "preview_outputs",
      );
    const initialPreview = previewCalls().at(-1)?.[1] as {
      requests: Array<{ id: string; inputPath: string }>;
    };
    expect(initialPreview.requests.map((request) => request.inputPath)).toEqual(
      ["/inputs/first.png", "/inputs/second.png"],
    );

    const listenCalls = tauri.listen.mock.calls as unknown as Array<
      [string, (event: unknown) => void]
    >;
    const progressListener = listenCalls.find(
      ([eventName]) => eventName === "job-progress",
    )?.[1] as
      | ((event: {
          payload: {
            id: string;
            state: "completed";
            progress: number;
            outputPath: string;
            outputSizeBytes: number;
            outputWidth: number;
            outputHeight: number;
            outputFormat: string;
            pipeline: null;
            error: null;
          };
        }) => void)
      | undefined;
    expect(progressListener).toBeTypeOf("function");
    progressListener?.({
      payload: {
        id: initialPreview.requests[0].id,
        state: "completed",
        progress: 100,
        outputPath: "/renders/first_no_bg.png",
        outputSizeBytes: 512,
        outputWidth: 320,
        outputHeight: 240,
        outputFormat: "png",
        pipeline: null,
        error: null,
      },
    });

    tree = renderApp();
    expect(textContent(tree)).toContain("Output · PNG · 320×240 · 512 B");
    hooks.runEffects();
    await new Promise((resolve) => setTimeout(resolve, 140));
    await settleAsyncWork();

    const refreshedPreview = previewCalls().at(-1)?.[1] as {
      requests: Array<{ id: string; inputPath: string }>;
    };
    expect(
      refreshedPreview.requests.map((request) => request.inputPath),
    ).toEqual(["/inputs/second.png"]);
  });

  it("keeps skipped items terminal and retryable without exposing their planned path", async () => {
    let resolveBatch: ((value: unknown) => void) | undefined;
    const pendingBatch = new Promise((resolve) => {
      resolveBatch = resolve;
    });
    const defaultInvoke = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "process_batch") return pendingBatch;
      return defaultInvoke?.(command, payload);
    });

    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await Promise.resolve();

    const processCall = tauri.invoke.mock.calls.find(
      ([command]) => command === "process_batch",
    );
    const requestId = (
      processCall?.[1] as { requests?: Array<{ id: string }> } | undefined
    )?.requests?.[0]?.id;
    expect(requestId).toBeTypeOf("string");

    const listenCalls = tauri.listen.mock.calls as unknown as Array<
      [string, (event: unknown) => void]
    >;
    const progressListener = listenCalls.find(
      ([eventName]) => eventName === "job-progress",
    )?.[1];
    expect(progressListener).toBeTypeOf("function");
    progressListener?.({
      payload: {
        id: requestId,
        state: "skipped",
        progress: 99,
        // A skipped event currently sends null output facts. Deliberately pass
        // values here so this regression proves the UI still cannot expose a
        // provisional destination as a completed artifact.
        outputPath: "/existing/sample_no_bg.png",
        outputSizeBytes: 999,
        outputWidth: 10,
        outputHeight: 10,
        outputFormat: "png",
        pipeline: null,
        error: null,
      },
    });
    resolveBatch?.({
      completed: 0,
      skipped: 1,
      failed: 0,
      cancelled: 0,
      completedInputBytes: 0,
      completedOutputBytes: 0,
      outputsByFormat: {},
    });
    await settleAsyncWork();
    tree = renderApp();

    const skippedItem = findElement(
      tree,
      (element) =>
        element.type === "article" &&
        String(element.props.className).includes("state-skipped"),
    );
    const actionLabels = allElements(skippedItem).map((element) =>
      String(element.props["aria-label"] ?? ""),
    );
    expect(textContent(skippedItem)).toContain("Skipped");
    expect(textContent(skippedItem)).not.toContain("Output ·");
    expect(actionLabels.some((label) => label.startsWith("Retry "))).toBe(true);
    expect(
      actionLabels.some((label) => label.startsWith("Reveal output")),
    ).toBe(false);
    expect(
      actionLabels.some((label) => label.startsWith("Inspect original")),
    ).toBe(false);
    expect(textContent(tree)).toContain("1 skipped · retry is available");
    expect(textContent(tree)).toContain(
      "0 completed · 1 skipped · 0 failed · 0 cancelled",
    );
  });

  it("uses measured stages and saved-image timing instead of guessed item percentages", async () => {
    let resolveBatch: ((value: unknown) => void) | undefined;
    const pendingBatch = new Promise((resolve) => {
      resolveBatch = resolve;
    });
    const defaultInvoke = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "process_batch") return pendingBatch;
      if (command === "discover_paths") {
        return Promise.resolve([
          { path: "/inputs/first.png", name: "first.png", sizeBytes: 1_024 },
          { path: "/inputs/second.png", name: "second.png", sizeBytes: 2_048 },
        ]);
      }
      return defaultInvoke?.(command, payload);
    });

    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await Promise.resolve();

    const processCall = tauri.invoke.mock.calls.find(
      ([command]) => command === "process_batch",
    );
    const requestIds = (
      processCall?.[1] as { requests?: Array<{ id: string }> } | undefined
    )?.requests?.map((request) => request.id);
    expect(requestIds).toHaveLength(2);

    const listenCalls = tauri.listen.mock.calls as unknown as Array<
      [string, (event: { payload: Record<string, unknown> }) => void]
    >;
    const progressListener = listenCalls.find(
      ([eventName]) => eventName === "job-progress",
    )?.[1];
    expect(progressListener).toBeTypeOf("function");
    progressListener?.({
      payload: {
        id: requestIds?.[0],
        state: "processing",
        progress: 0,
        stage: "inference",
        elapsedMs: 1_200,
      },
    });

    tree = renderApp();
    expect(textContent(tree)).toContain("Running removal engine");
    expect(textContent(tree)).toContain("1.2s");
    expect(textContent(tree)).toContain(
      "ETA calibrating after first saved image",
    );

    progressListener?.({
      payload: {
        id: requestIds?.[0],
        state: "completed",
        progress: 100,
        elapsedMs: 2_000,
        outputPath: "/renders/first_no_bg.png",
        outputSizeBytes: 512,
        outputWidth: 320,
        outputHeight: 240,
        outputFormat: "png",
        pipeline: null,
        error: null,
      },
    });

    tree = renderApp();
    expect(textContent(tree)).toContain("ETA 2.0s");
    const batchProgress = findElement(
      tree,
      (element) =>
        element.props.className === "progress-track" &&
        element.props["aria-label"] === "Saved 1 of 2 images",
    );
    const batchFill = findElement(
      batchProgress,
      (element) => element.type === "span",
    );
    expect((batchFill.props.style as { width?: string }).width).toBe("50%");

    resolveBatch?.({
      completed: 1,
      skipped: 0,
      failed: 0,
      cancelled: 1,
      completedInputBytes: 100,
      completedOutputBytes: 50,
      outputsByFormat: { png: 1 },
    });
    await settleAsyncWork();
  });

  it("suppresses an exact size result after its queue or configuration generation changes", async () => {
    let resolveEstimate: ((value: unknown) => void) | undefined;
    const pendingEstimate = new Promise((resolve) => {
      resolveEstimate = resolve;
    });
    const defaultInvoke = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "estimate_output_size") return pendingEstimate;
      return defaultInvoke?.(command, payload);
    });

    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();
    hooks.runEffects();

    const suffix = findElement(
      tree,
      (element) => element.props.id === "suffix",
    );
    const estimate = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("Calculate sample size"),
    );
    (estimate.props.onClick as () => void)();
    await Promise.resolve();
    (suffix.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "_new_settings" },
    });
    tree = renderApp();
    hooks.runEffects();

    resolveEstimate?.({
      inputBytes: 1_024,
      outputBytes: 640,
      width: 800,
      height: 600,
      format: "png",
    });
    await settleAsyncWork();
    tree = renderApp();

    expect(textContent(tree)).not.toContain("First image:");
  });

  it("shows exact completed-byte and output-format batch summaries", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const start = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("DESTROY BACKGROUNDS"),
    );
    (start.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    expect(textContent(tree)).toContain("Completed files: 1.0 KB → 512 B");
    expect(textContent(tree)).toContain("Formats: PNG × 1");
    expect(textContent(tree)).toContain("512 B smaller (50.0%)");
  });

  it("keeps queue selection, removal, and retry available from the keyboard", async () => {
    const defaultInvoke = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "discover_paths") {
        return Promise.resolve([
          { path: "/inputs/first.png", name: "first.png", sizeBytes: 1 },
          { path: "/inputs/second.png", name: "second.png", sizeBytes: 1 },
        ]);
      }
      return defaultInvoke?.(command, payload);
    });

    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const rows = () =>
      allElements(tree).filter(
        (element) =>
          element.type === "article" &&
          String(element.props.className).includes("queue-item"),
      );
    expect(rows()).toHaveLength(2);
    expect(rows()[0].props.tabIndex).toBe(0);
    expect(rows()[1].props.tabIndex).toBe(-1);

    const preventDefault = vi.fn();
    const first = rows()[0];
    (first.props.onKeyDown as (event: unknown) => void)({
      key: "ArrowDown",
      target: first,
      currentTarget: first,
      preventDefault,
    });
    tree = renderApp();
    expect(preventDefault).toHaveBeenCalledOnce();
    expect(rows()[1].props.tabIndex).toBe(0);

    const second = rows()[1];
    (second.props.onKeyDown as (event: unknown) => void)({
      key: "Delete",
      target: second,
      currentTarget: second,
      preventDefault: vi.fn(),
    });
    tree = renderApp();
    expect(rows()).toHaveLength(1);
    expect(textContent(tree)).toContain("second.png removed from the queue.");

    hooks.runEffects();
    const listener = (
      tauri.listen.mock.calls as unknown as Array<
        [string, (event: { payload: Record<string, unknown> }) => void]
      >
    ).find(([eventName]) => eventName === "job-progress")?.[1];
    listener?.({
      payload: {
        id: rows()[0].key,
        state: "skipped",
        progress: 99,
      },
    });
    tree = renderApp();
    const retry = findElement(tree, (element) =>
      String(element.props["aria-label"]).startsWith("Retry "),
    );
    expect(retry.props.disabled).toBe(false);

    const skipped = rows()[0];
    (skipped.props.onKeyDown as (event: unknown) => void)({
      key: "r",
      target: skipped,
      currentTarget: skipped,
      preventDefault: vi.fn(),
    });
    tree = renderApp();
    expect(String(rows()[0].props.className)).toContain("state-queued");
    expect(textContent(tree)).toContain("first.png queued for retry.");
  });

  it("announces terminal work once without narrating stage updates", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();
    hooks.runEffects();

    const row = findElement(
      tree,
      (element) =>
        element.type === "article" &&
        String(element.props.className).includes("queue-item"),
    );
    const listener = (
      tauri.listen.mock.calls as unknown as Array<
        [string, (event: { payload: Record<string, unknown> }) => void]
      >
    ).find(([eventName]) => eventName === "job-progress")?.[1];
    expect(listener).toBeTypeOf("function");

    listener?.({
      payload: {
        id: row.key,
        state: "processing",
        progress: 0,
        stage: "inference",
      },
    });
    tree = renderApp();
    expect(textContent(tree)).not.toContain("sample.png: Processing.");

    listener?.({
      payload: {
        id: row.key,
        state: "completed",
        progress: 100,
        outputPath: "/renders/sample_no_bg.png",
      },
    });
    tree = renderApp();
    expect(textContent(tree)).toContain("sample.png: Completed.");
  });

  it("defines a fixed-shell compact layout for a 200% minimum-window zoom", () => {
    const styles = readFileSync(
      new URL("./styles.css", import.meta.url),
      "utf8",
    );
    expect(styles).toContain("@media (max-width: 540px), (max-height: 380px)");
    expect(styles).toContain("grid-template-rows: 48px minmax(0, 1fr)");
    expect(styles).toContain(".queue-list {\n  max-height: none;");
  });
});
