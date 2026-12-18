import { isValidElement } from "react";
import type { ReactElement, ReactNode } from "react";
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  ImagePipelineV2,
  RemovalEngineCatalog,
  WorkflowHistorySnapshot,
} from "./types";

const tauri = vi.hoisted(() => ({
  invoke: vi.fn(),
  listen: vi.fn(() => Promise.resolve(vi.fn())),
  onDragDropEvent: vi.fn(() => Promise.resolve(vi.fn())),
  open: vi.fn(),
  save: vi.fn(),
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
vi.mock("@tauri-apps/plugin-dialog", () => ({
  open: tauri.open,
  save: tauri.save,
}));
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

const exactHistoryPipeline: ImagePipelineV2 = {
  schemaVersion: 2,
  operations: {
    backgroundRemoval: {
      engineId: "graphics-text",
      strength: 63,
      graphicsBackgroundPolicy: "edgeConnected",
      graphicsMatteMode: "backgroundUnmixV1",
    },
    size: {
      kind: "resize",
      options: { width: 640, height: 480, aspectPolicy: "fit" },
    },
    composite: null,
  },
  encode: { format: "png", compression: "smallest", metadata: "strip" },
  persistence: {
    location: { kind: "alongsideInput" },
    naming: {
      kind: "sourceStemTemplate",
      prefix: "proof_",
      suffix: "_cutout",
      sequence: { start: 7, padding: 3 },
    },
    collision: "rename",
  },
};

function historySnapshot(): WorkflowHistorySnapshot {
  return {
    version: 1,
    retentionDays: 30,
    maximumRuns: 100,
    maximumResults: 20_000,
    documentBytes: 1_234,
    runs: [
      {
        id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        startedAtUnixMs: 1_700_000_000_000,
        finishedAtUnixMs: 1_700_000_001_000,
        engine: {
          kind: "graphicsMethod",
          id: "graphics-text",
          displayName: "Graphics & Text",
          modelVersion: null,
          modelSha256: null,
          modelSizeBytes: null,
        },
        pipeline: exactHistoryPipeline,
        results: [
          {
            requestId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            inputPath: "/inputs/history-source.png",
            inputName: "history-source.png",
            inputSizeBytes: 1_024,
            state: "completed",
            output: {
              path: "/inputs/proof_history-source_cutout_007.png",
              sizeBytes: 512,
              width: 640,
              height: 480,
              format: "png",
            },
            outputSizeDelta: { kind: "smaller", bytes: 512 },
            elapsedMs: 1_000,
            error: null,
          },
        ],
        completed: 1,
        skipped: 0,
        failed: 0,
        cancelled: 0,
        completedInputBytes: 1_024,
        completedOutputBytes: 512,
        generatedStorageBytes: 512,
        outputSizeDelta: { kind: "smaller", bytes: 512 },
      },
    ],
  };
}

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
  tauri.save.mockResolvedValue("/exports/workflow-history.json");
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
    if (command === "load_workflow_history") {
      return Promise.resolve({
        version: 1,
        retentionDays: 30,
        maximumRuns: 100,
        maximumResults: 20_000,
        documentBytes: 0,
        runs: [],
      });
    }
    if (command === "load_watch_folders") {
      return Promise.resolve({
        version: 1,
        paused: true,
        autoProcess: false,
        stabilityMs: 750,
        roots: [],
        quarantined: [],
      });
    }
    if (command === "context_action_status") {
      return Promise.resolve({
        platform: "linux",
        installed: false,
        reversible: true,
        executablePath: "/tmp/bg-destroyer",
        detail: "Not installed",
      });
    }
    if (command === "app_version") {
      return Promise.resolve({
        version: "0.1.0",
        channel: "stable",
        updatePolicy: "manual-opt-in",
        manifestUrl: "https://example.invalid/stable-update-manifest.json",
      });
    }
    if (command === "check_for_updates") {
      return Promise.resolve({
        status: "upToDate",
        installedVersion: "0.1.0",
        offeredVersion: "0.1.0",
        channel: "stable",
        releaseNotes: "Current release.",
        rollbackGuidance: "Reinstall the previous signed package.",
        artifactUrl: null,
        artifactSha256: null,
        artifactSizeBytes: null,
        manifestUrl: "https://example.invalid/stable-update-manifest.json",
        error: null,
      });
    }
    if (command === "take_pending_launch_paths") {
      return Promise.resolve([]);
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
        paused: false,
        completedInputBytes: 1_024,
        completedOutputBytes: 512,
        outputsByFormat: { png: 1 },
      });
    }
    return Promise.resolve(undefined);
  });
});

describe("App removal-engine contract", () => {
  it("applies exact-dimension templates and saves only path-free user presets", async () => {
    tauri.invoke.mockImplementation((command: string, payload?: unknown) => {
      if (command === "removal_engines") return Promise.resolve(catalog);
      if (command === "load_user_presets") return Promise.resolve([]);
      if (command === "save_user_preset") {
        return Promise.resolve([(payload as { preset: unknown }).preset]);
      }
      return Promise.resolve(undefined);
    });
    let tree = await loadCatalog();
    const outputTrigger = findElement(
      tree,
      (element) => element.props.className === "output-command",
    );
    (outputTrigger.props.onClick as () => void)();
    tree = renderApp();
    const exactSquare = findElement(
      tree,
      (element) => textContent(element) === "SQUARE 1080",
    );
    (exactSquare.props.onClick as () => void)();
    tree = renderApp();
    expect(
      findElement(tree, (element) => element.props.id === "resize-enabled")
        .props.checked,
    ).toBe(true);
    expect(
      allElements(tree).filter(
        (element) => element.props["aria-label"] === "Output width in pixels",
      )[0].props.value,
    ).toBe("1080");

    const name = findElement(
      tree,
      (element) => element.props["aria-label"] === "Preset name",
    );
    (name.props.onChange as (event: { target: { value: string } }) => void)({
      target: { value: "Product square" },
    });
    tree = renderApp();
    const save = findElement(
      tree,
      (element) => element.type === "button" && textContent(element) === "SAVE",
    );
    await (save.props.onClick as () => Promise<void>)();
    await settleAsyncWork();
    expect(tauri.invoke).toHaveBeenCalledWith(
      "save_user_preset",
      expect.objectContaining({
        preset: expect.objectContaining({
          name: "Product square",
          settings: expect.objectContaining({
            graphicsBackgroundPolicy: "edgeConnected",
          }),
        }),
      }),
    );
    expect(tauri.invoke).toHaveBeenCalledWith(
      "save_user_preset",
      expect.objectContaining({
        preset: expect.objectContaining({
          settings: expect.not.objectContaining({
            outputDirectory: expect.anything(),
            backgroundImagePath: expect.anything(),
          }),
        }),
      }),
    );
  });

  it("keeps DESTROY controls in the workspace and lets Output Settings toggle", async () => {
    let tree = await loadCatalog();
    const outputTrigger = findElement(
      tree,
      (element) => element.props.className === "output-command",
    );

    expect(outputTrigger.props["aria-expanded"]).toBe(false);
    expect(textContent(tree)).toContain("BG DESTROYER");
    expect(textContent(tree)).toContain("CONTROL RAIL");

    (outputTrigger.props.onClick as () => void)();
    tree = renderApp();
    expect(
      findElement(
        tree,
        (element) => element.props.className === "output-command",
      ).props["aria-expanded"],
    ).toBe(true);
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

  it("defaults Graphics & Text to protected details and sends the explicit toggle", async () => {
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

    const protect = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element) === "PROTECT ENCLOSED",
    );
    const removeAll = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === "REMOVE ALL",
    );
    expect(protect.props["aria-pressed"]).toBe(true);
    expect(removeAll.props["aria-pressed"]).toBe(false);

    (removeAll.props.onClick as () => void)();
    tree = renderApp();
    expect(
      findElement(
        tree,
        (element) =>
          element.type === "button" && textContent(element) === "REMOVE ALL",
      ).props["aria-pressed"],
    ).toBe(true);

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

    const processCall = tauri.invoke.mock.calls
      .filter(([command]) => command === "process_batch")
      .at(-1);
    expect(processCall?.[1]).toMatchObject({
      pipeline: {
        operations: {
          backgroundRemoval: {
            engineId: "graphics-text",
            graphicsBackgroundPolicy: "allMatching",
            graphicsMatteMode: "backgroundUnmixV3",
          },
        },
      },
    });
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
        recordHistory: false,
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
              graphicsMatteMode: "legacyDistance",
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

  it("records path-bearing workflow history only after explicit opt-in", async () => {
    let tree = await loadCatalog();
    const history = findElement(
      tree,
      (element) => element.props.className === "history-command",
    );
    (history.props.onClick as () => void)();
    tree = renderApp();

    const optIn = findElement(
      tree,
      (element) => element.props.id === "history-enabled",
    );
    expect(optIn.props.checked).toBe(false);
    (optIn.props.onChange as (event: { target: { checked: boolean } }) => void)(
      { target: { checked: true } },
    );
    tree = renderApp();
    expect(
      findElement(tree, (element) => element.props.id === "history-enabled")
        .props.checked,
    ).toBe(true);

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

    const processCall = tauri.invoke.mock.calls
      .filter(([command]) => command === "process_batch")
      .at(-1);
    expect(processCall?.[1]).toMatchObject({ recordHistory: true });
  });

  it("revalidates and repeats a retained run with its exact saved pipeline", async () => {
    const snapshot = historySnapshot();
    tauri.invoke.mockImplementation((command: string) => {
      if (command === "removal_engines") return Promise.resolve(catalog);
      if (command === "load_workflow_history") return Promise.resolve(snapshot);
      if (command === "prepare_workflow_history_rerun") {
        return Promise.resolve({
          runId: snapshot.runs[0].id,
          ready: true,
          pipeline: exactHistoryPipeline,
          candidates: [
            {
              path: "/inputs/history-source.png",
              name: "history-source.png",
              sizeBytes: 1_024,
            },
          ],
          blockers: [],
        });
      }
      if (command === "process_batch") {
        return Promise.resolve({
          completed: 1,
          skipped: 0,
          failed: 0,
          cancelled: 0,
          paused: false,
          completedInputBytes: 1_024,
          completedOutputBytes: 512,
          outputsByFormat: { png: 1 },
        });
      }
      if (command === "image_thumbnail") {
        return Promise.reject(new Error("thumbnail omitted in component test"));
      }
      return Promise.resolve(undefined);
    });

    let tree = await loadCatalog();
    const history = findElement(
      tree,
      (element) => element.props.className === "history-command",
    );
    (history.props.onClick as () => void)();
    tree = renderApp();
    const rerun = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("RE-RUN EXACT"),
    );
    (rerun.props.onClick as () => void)();
    await settleAsyncWork();

    expect(tauri.invoke).toHaveBeenCalledWith(
      "prepare_workflow_history_rerun",
      { id: snapshot.runs[0].id },
    );
    const processCall = tauri.invoke.mock.calls
      .filter(([command]) => command === "process_batch")
      .at(-1);
    expect(processCall?.[1]).toEqual({
      requests: [
        expect.objectContaining({ inputPath: "/inputs/history-source.png" }),
      ],
      pipeline: exactHistoryPipeline,
      recordHistory: false,
    });
  });

  it("does not start a partial history re-run when Rust reports blockers", async () => {
    const snapshot = historySnapshot();
    tauri.invoke.mockImplementation((command: string) => {
      if (command === "removal_engines") return Promise.resolve(catalog);
      if (command === "load_workflow_history") return Promise.resolve(snapshot);
      if (command === "prepare_workflow_history_rerun") {
        return Promise.resolve({
          runId: snapshot.runs[0].id,
          ready: false,
          pipeline: exactHistoryPipeline,
          candidates: [],
          blockers: [
            {
              kind: "missingInput",
              path: "/inputs/history-source.png",
              message: "input is missing: /inputs/history-source.png",
            },
          ],
        });
      }
      return Promise.resolve(undefined);
    });

    let tree = await loadCatalog();
    const history = findElement(
      tree,
      (element) => element.props.className === "history-command",
    );
    (history.props.onClick as () => void)();
    tree = renderApp();
    const rerun = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("RE-RUN EXACT"),
    );
    (rerun.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    expect(textContent(tree)).toContain(
      "input is missing: /inputs/history-source.png",
    );
    expect(
      tauri.invoke.mock.calls.some(([command]) => command === "process_batch"),
    ).toBe(false);
  });

  it("uses the native save dialog and confirms destructive history clearing", async () => {
    const snapshot = historySnapshot();
    tauri.invoke.mockImplementation((command: string) => {
      if (command === "removal_engines") return Promise.resolve(catalog);
      if (command === "load_workflow_history") return Promise.resolve(snapshot);
      if (command === "clear_workflow_history") {
        return Promise.resolve({ ...snapshot, documentBytes: 0, runs: [] });
      }
      return Promise.resolve(undefined);
    });

    let tree = await loadCatalog();
    const history = findElement(
      tree,
      (element) => element.props.className === "history-command",
    );
    (history.props.onClick as () => void)();
    tree = renderApp();

    const exportButton = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("EXPORT JSON"),
    );
    (exportButton.props.onClick as () => void)();
    await settleAsyncWork();
    expect(tauri.save).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "Export workflow history",
        filters: [{ name: "JSON", extensions: ["json"] }],
      }),
    );
    expect(tauri.invoke).toHaveBeenCalledWith("export_workflow_history", {
      destination: "/exports/workflow-history.json",
    });

    let clear = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element).includes("CLEAR ALL"),
    );
    (clear.props.onClick as () => void)();
    tree = renderApp();
    expect(textContent(tree)).toContain("CONFIRM CLEAR");
    clear = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("CONFIRM CLEAR"),
    );
    (clear.props.onClick as () => void)();
    await settleAsyncWork();
    expect(tauri.invoke).toHaveBeenCalledWith("clear_workflow_history");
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
      paused: false,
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
      paused: false,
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

  it("runs a completed image again as a current-settings variant", async () => {
    let tree = await loadCatalog();
    const addImages = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addImages.props.onClick as () => void)();
    await settleAsyncWork();
    hooks.runEffects();
    tree = renderApp();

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
    listener?.({
      payload: {
        id: row.key,
        state: "completed",
        progress: 100,
        outputPath: "/renders/sample_no_bg.png",
      },
    });
    tree = renderApp();

    const strength = findElement(
      tree,
      (element) => element.props.id === "removal-strength",
    );
    (strength.props.onChange as (event: { target: { value: string } }) => void)(
      { target: { value: "72" } },
    );
    tree = renderApp();

    const variant = findElement(tree, (element) =>
      String(element.props["aria-label"]).startsWith("Run a new variant of "),
    );
    (variant.props.onClick as () => void)();
    await settleAsyncWork();

    const processCall = (
      tauri.invoke.mock.calls as unknown as Array<
        [string, Record<string, unknown>]
      >
    )
      .filter(([command]) => command === "process_batch")
      .at(-1);
    const requests = processCall?.[1].requests as Array<{
      id: string;
      inputPath: string;
    }>;
    expect(requests).toHaveLength(1);
    expect(requests[0]?.inputPath).toBe("/inputs/sample.png");
    expect(requests[0]?.id).not.toBe(row.key);
    expect(processCall?.[1].pipeline).toMatchObject({
      operations: { backgroundRemoval: { strength: 72 } },
    });
    const rows = allElements(renderApp()).filter(
      (element) =>
        element.type === "article" &&
        String(element.props.className).includes("queue-item"),
    );
    expect(rows).toHaveLength(2);
    expect(textContent(renderApp())).toContain("V2");
    expect(textContent(renderApp())).toContain(
      "sample.png, variant 2, is running.",
    );

    listener?.({
      payload: {
        id: requests[0]?.id,
        state: "completed",
        progress: 100,
        outputPath: "/renders/sample_no_bg_1.png",
      },
    });
    const finishedRows = allElements(renderApp()).filter(
      (element) =>
        element.type === "article" &&
        String(element.props.className).includes("state-completed"),
    );
    expect(finishedRows).toHaveLength(2);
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

  it("keeps the destroy action visible at the native minimum window", () => {
    const styles = readFileSync(
      new URL("./styles.css", import.meta.url),
      "utf8",
    );
    const tauriConfig = JSON.parse(
      readFileSync(
        new URL("../src-tauri/tauri.conf.json", import.meta.url),
        "utf8",
      ),
    ) as {
      app: {
        windows: Array<{
          height: number;
          minHeight: number;
          minWidth: number;
        }>;
      };
    };
    const [mainWindow] = tauriConfig.app.windows;

    expect(mainWindow).toMatchObject({
      height: 860,
      minHeight: 780,
      minWidth: 1020,
    });
    expect(styles).toContain(
      ".settings-column {\n  min-height: 0;\n  display: flex;",
    );
    expect(styles).toContain(
      "grid-template-columns: minmax(300px, 0.82fr) minmax(360px, 1.18fr);\n  gap: 0;\n  align-items: stretch;",
    );
    expect(styles).toContain("  overflow: hidden;\n  background:");
    expect(styles).toContain(".destroy-rail-heading {\n  flex: 0 0 auto;");
    expect(styles).toContain(".engine-card {\n  flex: 1 1 0;");
    expect(styles).toContain(
      ".launch-button,\n.stop-button {\n  flex: 0 0 auto;",
    );
    expect(styles).toContain("@media (max-width: 540px), (max-height: 380px)");
    expect(styles).toContain("grid-template-rows: 48px minmax(0, 1fr)");
    expect(styles).toContain(
      "grid-template-columns: minmax(150px, 0.68fr) minmax(285px, 1.32fr)",
    );
    expect(styles).not.toContain(".controls-open .settings-column");
    expect(styles).toContain(".queue-list {\n  max-height: none;");
  });

  it("supports Format / Resize mode without background removal or model preparation", async () => {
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

    const summaryBeforeRun = findElement(
      tree,
      (element) =>
        element.type === "section" &&
        String(element.props.className).includes("batch-summary"),
    );
    expect(textContent(summaryBeforeRun)).toContain("Ready");
    expect(textContent(summaryBeforeRun)).not.toContain("Complete");

    const formatResizeButton = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        textContent(element).includes("FORMAT / RESIZE"),
    );
    (formatResizeButton.props.onClick as () => void)();
    tree = renderApp();

    const processButton = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        String(element.props.className).includes("launch-button"),
    );
    expect(textContent(processButton)).toContain("PROCESS IMAGES");

    (processButton.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    expect(tauri.invoke).not.toHaveBeenCalledWith(
      "ensure_model_ready",
      expect.anything(),
    );
    expect(tauri.invoke).toHaveBeenCalledWith(
      "process_batch",
      expect.objectContaining({
        pipeline: expect.objectContaining({
          schemaVersion: 2,
          operations: expect.objectContaining({
            backgroundRemoval: null,
          }),
        }),
      }),
    );

    const summaryAfterRun = findElement(
      tree,
      (element) =>
        element.type === "section" &&
        String(element.props.className).includes("batch-summary"),
    );
    expect(textContent(summaryAfterRun)).toContain("Complete");
  });

  it("opens the System drawer exclusively and exposes throughput, watch folders, and updates", async () => {
    let tree = await loadCatalog();

    const systemButton = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        element.props["aria-controls"] === "system-controls",
    );
    expect(systemButton.props["aria-expanded"]).toBe(false);

    (systemButton.props.onClick as () => void)();
    tree = renderApp();

    const drawer = findElement(
      tree,
      (element) =>
        element.type === "section" && element.props.id === "system-controls",
    );
    expect(drawer.props.hidden).toBe(false);
    const drawerText = textContent(drawer);
    expect(drawerText).toContain("Batch throughput");
    expect(drawerText).toContain("Watch folders");
    expect(drawerText).toContain("Open with");
    expect(drawerText).toContain("GNU AGPLv3 License");
    expect(drawerText).toContain("ALEKSANDR ORESHKIN");
    expect(drawerText).toContain("CYBER FRACTURE");

    const historyButton = findElement(
      tree,
      (element) =>
        element.type === "button" &&
        element.props["aria-controls"] === "history-controls",
    );
    (historyButton.props.onClick as () => void)();
    tree = renderApp();

    const closedSystem = findElement(
      tree,
      (element) =>
        element.type === "section" && element.props.id === "system-controls",
    );
    const openHistory = findElement(
      tree,
      (element) =>
        element.type === "section" && element.props.id === "history-controls",
    );
    expect(closedSystem.props.hidden).toBe(true);
    expect(openHistory.props.hidden).toBe(false);
  });

  it("deduplicates already-queued paths when adding the same image again", async () => {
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

    const addMore = findElement(
      tree,
      (element) =>
        element.type === "button" && textContent(element) === " Add images",
    );
    (addMore.props.onClick as () => void)();
    await settleAsyncWork();
    tree = renderApp();

    const rows = allElements(tree).filter(
      (element) =>
        element.type === "article" &&
        String(element.props.className).includes("queue-item"),
    );
    expect(rows).toHaveLength(1);
    expect(tauri.invoke).toHaveBeenCalledWith("image_thumbnail", {
      path: "/inputs/sample.png",
    });
    expect(textContent(tree)).not.toContain("Added 1 image to the queue.");
  });

  it("dispatches Ctrl+Enter against the latest queue instead of a stale closure", async () => {
    const keydownListeners: Array<(event: KeyboardEvent) => void> = [];
    const originalAdd = globalThis.addEventListener;
    const originalRemove = globalThis.removeEventListener;
    globalThis.addEventListener = ((
      type: string,
      listener: EventListenerOrEventListenerObject,
    ) => {
      if (type === "keydown" && typeof listener === "function") {
        keydownListeners.push(listener as (event: KeyboardEvent) => void);
      }
    }) as typeof globalThis.addEventListener;
    globalThis.removeEventListener = ((
      type: string,
      listener: EventListenerOrEventListenerObject,
    ) => {
      if (type !== "keydown" || typeof listener !== "function") return;
      const idx = keydownListeners.indexOf(
        listener as (event: KeyboardEvent) => void,
      );
      if (idx >= 0) keydownListeners.splice(idx, 1);
    }) as typeof globalThis.removeEventListener;

    try {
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

      expect(keydownListeners.length).toBeGreaterThan(0);
      const preventDefault = vi.fn();
      keydownListeners[keydownListeners.length - 1]({
        key: "Enter",
        ctrlKey: true,
        metaKey: false,
        target: null,
        preventDefault,
      } as unknown as KeyboardEvent);
      await settleAsyncWork();

      expect(preventDefault).toHaveBeenCalled();
      expect(tauri.invoke).toHaveBeenCalledWith(
        "process_batch",
        expect.objectContaining({
          requests: [
            expect.objectContaining({
              inputPath: "/inputs/sample.png",
            }),
          ],
        }),
      );
    } finally {
      globalThis.addEventListener = originalAdd;
      globalThis.removeEventListener = originalRemove;
    }
  });
});
