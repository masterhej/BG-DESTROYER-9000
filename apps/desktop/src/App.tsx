import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open } from "@tauri-apps/plugin-dialog";
import { openUrl, revealItemInDir } from "@tauri-apps/plugin-opener";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  CircleStop,
  Crosshair,
  Download,
  ExternalLink,
  FileImage,
  FolderOpen,
  ImagePlus,
  LoaderCircle,
  Play,
  RotateCcw,
  ScanSearch,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import {
  compactPath,
  formatElapsed,
  formatEta,
  formatBytes,
  formatSizeChange,
  stageLabel,
  stateLabel,
} from "./format";
import { canInspectResult } from "./inspector";
import {
  buildEncodeStage,
  describeSavedOutput,
  outputFormatLabel,
  type OutputFormat,
} from "./conversion";
import { buildImagePipeline } from "./pipeline";
import { ResultInspector } from "./ResultInspector";
import type {
  BatchSummary,
  CollisionPolicy,
  DesktopPreferences,
  DownloadProgress,
  ImageCandidate,
  ImagePipeline,
  JobProgress,
  OutputNamePreview,
  OutputSizeEstimate,
  PngCompression,
  QueueItem,
  ResizeAspectPolicy,
  RemovalEngineCatalog,
  RemovalEngineStatus,
} from "./types";

interface InspectorLoadState {
  itemId: string;
  originalPreview: string | null;
  resultPreview: string | null;
  loading: boolean;
  error: string | null;
}

type WorkspacePanel = "background" | "output";

const IMAGE_FILTER = {
  name: "Images",
  extensions: ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"],
};

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function resultFormatLabel(format: string): string {
  switch (format.toLowerCase()) {
    case "png":
      return "PNG";
    case "jpg":
    case "jpeg":
      return "JPEG";
    case "webp":
      return "WebP";
    case "bmp":
      return "BMP";
    case "tif":
    case "tiff":
      return "TIFF";
    default:
      return format.toUpperCase();
  }
}

function previewDispositionLabel(
  disposition: OutputNamePreview["disposition"],
): string {
  switch (disposition) {
    case "available":
      return "Available";
    case "renamed":
      return "Renamed safely";
    case "skipped":
      return "Will skip · existing file remains untouched";
    case "replaceExisting":
      return "Will replace existing output";
  }
}

function isTerminalJobState(state: JobProgress["state"]): boolean {
  return ["completed", "skipped", "failed", "cancelled"].includes(state);
}

function App() {
  const [items, setItems] = useState<QueueItem[]>([]);
  const [engineCatalog, setEngineCatalog] =
    useState<RemovalEngineCatalog | null>(null);
  const [engineId, setEngineId] = useState("");
  const [strength, setStrength] = useState(50);
  const [download, setDownload] = useState<DownloadProgress | null>(null);
  const [outputDirectory, setOutputDirectory] = useState<string | null>(null);
  const [prefix, setPrefix] = useState("");
  const [suffix, setSuffix] = useState("_no_bg");
  const [numberingEnabled, setNumberingEnabled] = useState(false);
  const [sequenceStart, setSequenceStart] = useState("1");
  const [sequencePadding, setSequencePadding] = useState("3");
  const [collisionPolicy, setCollisionPolicy] =
    useState<CollisionPolicy>("rename");
  const [resizeEnabled, setResizeEnabled] = useState(false);
  const [resizeWidth, setResizeWidth] = useState("1920");
  const [resizeHeight, setResizeHeight] = useState("1080");
  const [resizeAspect, setResizeAspect] = useState<ResizeAspectPolicy>("fit");
  const [outputFormat, setOutputFormat] = useState<OutputFormat>("png");
  const [pngCompression, setPngCompression] =
    useState<PngCompression>("balanced");
  const [jpegQuality, setJpegQuality] = useState(90);
  const [jpegBackground, setJpegBackground] = useState("#ffffff");
  const [preferencesLoaded, setPreferencesLoaded] = useState(false);
  const [namePreviews, setNamePreviews] = useState<OutputNamePreview[]>([]);
  const [sizeEstimate, setSizeEstimate] = useState<OutputSizeEstimate | null>(
    null,
  );
  const [batchResult, setBatchResult] = useState<BatchSummary | null>(null);
  const [running, setRunning] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [estimating, setEstimating] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  const [inspector, setInspector] = useState<InspectorLoadState | null>(null);
  const [activeWorkspacePanel, setActiveWorkspacePanel] =
    useState<WorkspacePanel | null>(null);
  const [enginePickerOpen, setEnginePickerOpen] = useState(false);
  const [batchClockMs, setBatchClockMs] = useState(() => Date.now());
  const inspectorRequest = useRef(Date.now());
  const namePreviewRequest = useRef(0);
  const sizeEstimateRequest = useRef(0);
  const thumbnailQueue = useRef<QueueItem[]>([]);
  const thumbnailWorkerActive = useRef(false);
  const queueItemRefs = useRef(new Map<string, HTMLElement>());
  const queueItemsById = useRef(new Map<string, QueueItem>());
  const [selectedQueueId, setSelectedQueueId] = useState<string | null>(null);
  const busy = running || installing || estimating;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const outputPanelOpen = activeWorkspacePanel === "output";
  const controlsOpen = activeWorkspacePanel === "background";

  const preferences = useMemo<DesktopPreferences>(
    () => ({
      version: 1,
      engineId,
      strength,
      prefix,
      suffix,
      numberingEnabled,
      sequenceStart,
      sequencePadding,
      collisionPolicy,
      resizeEnabled,
      resizeWidth,
      resizeHeight,
      resizeAspect,
      outputFormat,
      pngCompression,
      jpegQuality,
      jpegBackground,
    }),
    [
      collisionPolicy,
      engineId,
      jpegBackground,
      jpegQuality,
      numberingEnabled,
      outputFormat,
      pngCompression,
      prefix,
      resizeAspect,
      resizeEnabled,
      resizeHeight,
      resizeWidth,
      sequencePadding,
      sequenceStart,
      strength,
      suffix,
    ],
  );

  const announce = useCallback((message: string) => {
    setLiveAnnouncement(message);
  }, []);

  useEffect(() => {
    queueItemsById.current = new Map(items.map((item) => [item.id, item]));
    setSelectedQueueId((current) => {
      if (current && items.some((item) => item.id === current)) return current;
      return items[0]?.id ?? null;
    });
  }, [items]);

  useEffect(() => {
    void invoke<DesktopPreferences | null>("load_preferences")
      .then((saved) => {
        if (!saved) return;
        setEngineId(saved.engineId);
        setStrength(saved.strength);
        setPrefix(saved.prefix);
        setSuffix(saved.suffix);
        setNumberingEnabled(saved.numberingEnabled);
        setSequenceStart(saved.sequenceStart);
        setSequencePadding(saved.sequencePadding);
        setCollisionPolicy(saved.collisionPolicy);
        setResizeEnabled(saved.resizeEnabled);
        setResizeWidth(saved.resizeWidth);
        setResizeHeight(saved.resizeHeight);
        setResizeAspect(saved.resizeAspect);
        setOutputFormat(saved.outputFormat);
        setPngCompression(saved.pngCompression);
        setJpegQuality(saved.jpegQuality);
        setJpegBackground(saved.jpegBackground);
      })
      .catch((error) => setNotice(messageFrom(error)))
      .finally(() => setPreferencesLoaded(true));
  }, []);

  useEffect(() => {
    if (!preferencesLoaded) return;
    const timer = globalThis.setTimeout(() => {
      void invoke("save_preferences", { preferences }).catch((error) =>
        setNotice(messageFrom(error)),
      );
    }, 250);
    return () => globalThis.clearTimeout(timer);
  }, [preferences, preferencesLoaded]);

  const focusQueueItem = useCallback((id: string) => {
    queueItemRefs.current.get(id)?.focus();
  }, []);

  const closeInspector = useCallback(() => {
    const requestId = inspectorRequest.current + 1;
    inspectorRequest.current = requestId;
    setInspector(null);
    void invoke("cancel_comparison_preview", { requestId }).catch(
      () => undefined,
    );
  }, []);

  const updateJob = useCallback(
    (progress: JobProgress) => {
      const observedAtMs = Date.now();
      const previous = queueItemsById.current.get(progress.id);
      if (
        previous &&
        isTerminalJobState(progress.state) &&
        previous.state !== progress.state
      ) {
        announce(`${previous.name}: ${stateLabel(progress.state)}.`);
      }
      setItems((current) =>
        current.map((item) => {
          if (item.id !== progress.id) return item;
          const completed = progress.state === "completed";
          const terminal =
            completed ||
            progress.state === "skipped" ||
            progress.state === "failed" ||
            progress.state === "cancelled";
          return {
            ...item,
            state: progress.state,
            progress: progress.progress,
            stage: terminal ? undefined : (progress.stage ?? item.stage),
            elapsedMs: progress.elapsedMs ?? item.elapsedMs,
            stageObservedAtMs:
              terminal ||
              progress.stage === undefined ||
              progress.stage === null
                ? item.stageObservedAtMs
                : observedAtMs,
            outputPath: progress.outputPath ?? item.outputPath,
            outputSizeBytes: progress.outputSizeBytes ?? item.outputSizeBytes,
            outputWidth: progress.outputWidth ?? item.outputWidth,
            outputHeight: progress.outputHeight ?? item.outputHeight,
            outputFormat: progress.outputFormat ?? item.outputFormat,
            error: progress.error ?? undefined,
            lastAttemptPipeline: progress.pipeline ?? item.lastAttemptPipeline,
            pipelineUsed: completed
              ? (progress.pipeline ?? item.pipelineUsed)
              : item.pipelineUsed,
            engineLabelUsed: completed
              ? (item.pendingEngineLabel ?? item.engineLabelUsed)
              : item.engineLabelUsed,
            strengthUsed: completed
              ? (item.pendingStrength ?? item.strengthUsed)
              : item.strengthUsed,
            pendingEngineLabel: terminal ? undefined : item.pendingEngineLabel,
            pendingStrength: terminal ? undefined : item.pendingStrength,
          };
        }),
      );
    },
    [announce],
  );

  useEffect(() => {
    if (!running) return;
    const interval = globalThis.setInterval(
      () => setBatchClockMs(Date.now()),
      250,
    );
    return () => globalThis.clearInterval(interval);
  }, [running]);

  const enqueueThumbnails = useCallback((newItems: QueueItem[]) => {
    thumbnailQueue.current.push(...newItems);
    if (thumbnailWorkerActive.current) return;
    thumbnailWorkerActive.current = true;

    void (async () => {
      try {
        while (thumbnailQueue.current.length > 0) {
          const item = thumbnailQueue.current.shift();
          if (!item) continue;
          try {
            const preview = await invoke<string>("image_thumbnail", {
              path: item.path,
            });
            setItems((current) =>
              current.map((candidate) =>
                candidate.id === item.id
                  ? { ...candidate, preview }
                  : candidate,
              ),
            );
          } catch {
            // A thumbnail is optional; import and processing remain available.
          }
        }
      } finally {
        thumbnailWorkerActive.current = false;
      }
    })();
  }, []);

  const addPaths = useCallback(
    async (paths: string[]) => {
      if (!paths.length || busyRef.current) return;
      setNotice(null);
      try {
        const candidates = await invoke<ImageCandidate[]>("discover_paths", {
          paths,
          recursive: true,
        });
        const newItems: QueueItem[] = candidates.map((candidate) => ({
          ...candidate,
          id: crypto.randomUUID(),
          state: "queued" as const,
          progress: 0,
        }));
        setItems((current) => {
          const existing = new Set(current.map((item) => item.path));
          return [
            ...current,
            ...newItems.filter((candidate) => !existing.has(candidate.path)),
          ];
        });

        enqueueThumbnails(newItems.slice(0, 40));

        if (!candidates.length) {
          setNotice("No supported images were found in that selection.");
        } else {
          announce(
            `${candidates.length} image${candidates.length === 1 ? "" : "s"} added to the queue.`,
          );
        }
      } catch (error) {
        setNotice(messageFrom(error));
      }
    },
    [announce, enqueueThumbnails],
  );

  useEffect(() => {
    invoke<RemovalEngineCatalog>("removal_engines")
      .then((catalog) => {
        setEngineCatalog(catalog);
        setEngineId((current) => current || catalog.defaultEngine);
      })
      .catch((error) => setNotice(messageFrom(error)));

    const cleanups = [
      listen<JobProgress>("job-progress", (event) => updateJob(event.payload)),
      listen<DownloadProgress>("model-download-progress", (event) =>
        setDownload(event.payload),
      ),
      getCurrentWebview().onDragDropEvent((event) => {
        if (event.payload.type === "over" && !busyRef.current)
          setDragging(true);
        if (event.payload.type === "leave") setDragging(false);
        if (event.payload.type === "drop") {
          setDragging(false);
          if (!busyRef.current) void addPaths(event.payload.paths);
        }
      }),
    ];
    return () => {
      for (const cleanup of cleanups)
        void cleanup.then((unlisten) => unlisten());
    };
  }, [addPaths, updateJob]);

  const queued = items.filter(
    (item) => item.state !== "completed" && item.state !== "skipped",
  );
  const selectedEngine = useMemo(
    () => engineCatalog?.engines.find((engine) => engine.id === engineId),
    [engineCatalog, engineId],
  );
  const photoEngine = useMemo(
    () =>
      engineCatalog?.engines.find(
        (engine) => engine.id === engineCatalog.defaultEngine,
      ) ?? engineCatalog?.engines.find((engine) => engine.kind === "aiModel"),
    [engineCatalog],
  );
  const graphicsEngine = useMemo(
    () =>
      engineCatalog?.engines.find((engine) => engine.kind === "graphicsMethod"),
    [engineCatalog],
  );
  const queueMembershipSignature = items
    .map((item) => `${item.id}\u0000${item.path}`)
    .join("\u0001");
  const runnableQueueSignature = queued
    .map((item) => `${item.id}\u0000${item.path}`)
    .join("\u0001");
  const createPipeline = useCallback(() => {
    if (!selectedEngine) {
      throw new Error("Choose a removal engine before starting the batch.");
    }
    return buildImagePipeline({
      backgroundRemoval: { engineId: selectedEngine.id, strength },
      resize: resizeEnabled
        ? {
            width: Number(resizeWidth),
            height: Number(resizeHeight),
            aspectPolicy: resizeAspect,
          }
        : null,
      encode: buildEncodeStage(
        outputFormat,
        jpegQuality,
        jpegBackground,
        pngCompression,
      ),
      outputDirectory,
      prefix,
      suffix,
      sequence: numberingEnabled
        ? {
            start:
              sequenceStart.trim() === "" ? Number.NaN : Number(sequenceStart),
            padding:
              sequencePadding.trim() === ""
                ? Number.NaN
                : Number(sequencePadding),
          }
        : null,
      collision: collisionPolicy,
    });
  }, [
    collisionPolicy,
    jpegBackground,
    jpegQuality,
    numberingEnabled,
    outputDirectory,
    outputFormat,
    prefix,
    pngCompression,
    resizeAspect,
    resizeEnabled,
    resizeHeight,
    resizeWidth,
    selectedEngine?.id,
    sequencePadding,
    sequenceStart,
    strength,
    suffix,
  ]);

  useEffect(() => {
    sizeEstimateRequest.current += 1;
    setBatchResult(null);
    setSizeEstimate(null);
  }, [createPipeline, queueMembershipSignature, runnableQueueSignature]);

  useEffect(() => {
    const previewId = namePreviewRequest.current + 1;
    namePreviewRequest.current = previewId;
    if (!queued.length || busy) {
      setNamePreviews([]);
      return;
    }
    let pipeline: ImagePipeline;
    try {
      pipeline = createPipeline();
    } catch {
      setNamePreviews([]);
      return;
    }
    const requests = queued.map((item) => ({
      id: item.id,
      inputPath: item.path,
    }));
    const timer = globalThis.setTimeout(() => {
      void invoke<OutputNamePreview[]>("preview_outputs", {
        requests,
        pipeline,
      })
        .then((previews) => {
          if (
            previewId === namePreviewRequest.current &&
            Array.isArray(previews)
          ) {
            setNamePreviews(previews);
          }
        })
        .catch(() => {
          if (previewId === namePreviewRequest.current) setNamePreviews([]);
        });
    }, 120);
    return () => globalThis.clearTimeout(timer);
    // `runnableQueueSignature` changes only when the batch target set or paths
    // change, not for intermediate progress events.
  }, [busy, createPipeline, runnableQueueSignature]);
  const completedCount = items.filter(
    (item) => item.state === "completed",
  ).length;
  const failedCount = items.filter((item) => item.state === "failed").length;
  const skippedCount = items.filter((item) => item.state === "skipped").length;
  const cancelledCount = items.filter(
    (item) => item.state === "cancelled",
  ).length;
  const overallProgress = useMemo(() => {
    if (!items.length) return 0;
    const rawProgress = Math.round(
      items.reduce((total, item) => total + item.progress, 0) / items.length,
    );
    return completedCount === items.length ? 100 : Math.min(99, rawProgress);
  }, [completedCount, items]);
  const activeItem = items.find((item) =>
    ["loading", "processing", "saving"].includes(item.state),
  );
  const elapsedForItem = useCallback(
    (item: QueueItem) => {
      const recorded = item.elapsedMs ?? 0;
      if (
        item !== activeItem ||
        item.stageObservedAtMs === undefined ||
        !running
      ) {
        return recorded;
      }
      return recorded + Math.max(0, batchClockMs - item.stageObservedAtMs);
    },
    [activeItem, batchClockMs, running],
  );
  const batchEtaMs = useMemo(() => {
    if (!running) return null;
    const completedDurations = items
      .filter((item) => item.state === "completed" && (item.elapsedMs ?? 0) > 0)
      .map((item) => item.elapsedMs ?? 0);
    if (!completedDurations.length) return null;
    const averageMs =
      completedDurations.reduce((total, elapsed) => total + elapsed, 0) /
      completedDurations.length;
    const remainingCount = items.filter(
      (item) =>
        item.state !== "completed" &&
        item.state !== "failed" &&
        item.state !== "skipped" &&
        item.state !== "cancelled",
    ).length;
    return Math.max(
      0,
      Math.round(
        averageMs * remainingCount -
          (activeItem ? elapsedForItem(activeItem) : 0),
      ),
    );
  }, [activeItem, elapsedForItem, items, running]);

  async function pickImages() {
    try {
      const selection = await open({
        title: "Add images",
        multiple: true,
        directory: false,
        filters: [IMAGE_FILTER],
      });
      if (selection)
        await addPaths(Array.isArray(selection) ? selection : [selection]);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function pickFolder() {
    try {
      const selection = await open({
        title: "Add image folder",
        multiple: false,
        directory: true,
      });
      if (selection) await addPaths([selection]);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function pickOutput() {
    try {
      const selection = await open({
        title: "Choose output folder",
        multiple: false,
        directory: true,
      });
      if (selection) setOutputDirectory(selection);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function installEngine(engine: RemovalEngineStatus) {
    if (!engine.requiresDownload) return;
    setInstalling(true);
    setDownload({
      downloadedBytes: 0,
      totalBytes: engine.sizeBytes,
      percent: 0,
    });
    setNotice(null);
    try {
      const prepared = await invoke<RemovalEngineStatus>("prepare_engine", {
        engineId: engine.id,
      });
      setEngineCatalog((current) =>
        current
          ? {
              ...current,
              engines: current.engines.map((candidate) =>
                candidate.id === prepared.id ? prepared : candidate,
              ),
            }
          : current,
      );
    } catch (error) {
      setNotice(messageFrom(error));
      throw error;
    } finally {
      setInstalling(false);
    }
  }

  async function startBatch() {
    const targets = items.filter(
      (item) => item.state !== "completed" && item.state !== "skipped",
    );
    if (!targets.length || busy) return;
    if (!selectedEngine) {
      setNotice("Choose a removal engine before starting the batch.");
      return;
    }
    let pipeline: ImagePipeline;
    try {
      pipeline = createPipeline();
    } catch (error) {
      setNotice(messageFrom(error));
      return;
    }
    setNotice(null);
    thumbnailQueue.current = [];
    setItems((current) =>
      current.map((item) =>
        item.state === "completed" || item.state === "skipped"
          ? item
          : {
              ...item,
              state: "queued",
              progress: 0,
              stage: undefined,
              elapsedMs: undefined,
              stageObservedAtMs: undefined,
              error: undefined,
              pendingEngineLabel: selectedEngine?.displayName,
              pendingStrength: strength,
            },
      ),
    );
    try {
      if (
        selectedEngine?.requiresDownload &&
        selectedEngine.state !== "ready"
      ) {
        await installEngine(selectedEngine);
      }
      setRunning(true);
      const summary = await invoke<BatchSummary>("process_batch", {
        requests: targets.map((item) => ({
          id: item.id,
          inputPath: item.path,
        })),
        pipeline,
      });
      setBatchResult(summary);
      if (summary.failed) {
        setNotice(
          `${summary.failed} image${summary.failed === 1 ? "" : "s"} could not be processed.`,
        );
      } else if (summary.skipped) {
        setNotice(
          `${summary.skipped} image${summary.skipped === 1 ? " was" : "s were"} skipped because the planned output already exists.`,
        );
      }
    } catch (error) {
      setNotice(messageFrom(error));
    } finally {
      setRunning(false);
    }
  }

  async function estimateFirstOutput() {
    const first = queued[0];
    if (!first || busy) return;
    const requestId = sizeEstimateRequest.current + 1;
    sizeEstimateRequest.current = requestId;
    let pipeline: ImagePipeline;
    try {
      pipeline = createPipeline();
    } catch (error) {
      setNotice(messageFrom(error));
      return;
    }
    setNotice(null);
    setSizeEstimate(null);
    try {
      if (
        selectedEngine?.requiresDownload &&
        selectedEngine.state !== "ready"
      ) {
        await installEngine(selectedEngine);
      }
      setEstimating(true);
      const estimate = await invoke<OutputSizeEstimate>(
        "estimate_output_size",
        {
          request: { id: first.id, inputPath: first.path },
          pipeline,
        },
      );
      if (requestId === sizeEstimateRequest.current) {
        setSizeEstimate(estimate);
      }
    } catch (error) {
      if (requestId === sizeEstimateRequest.current) {
        setNotice(messageFrom(error));
      }
    } finally {
      setEstimating(false);
    }
  }

  async function cancel() {
    try {
      await invoke("cancel_batch");
      setNotice("Stop requested — cancelling active inference…");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  function removeItem(id: string) {
    const index = items.findIndex((item) => item.id === id);
    const removed = index >= 0 ? items[index] : undefined;
    const next =
      (index >= 0 ? items[index + 1] : undefined) ??
      (index > 0 ? items[index - 1] : undefined);
    thumbnailQueue.current = thumbnailQueue.current.filter(
      (item) => item.id !== id,
    );
    setItems((current) => current.filter((item) => item.id !== id));
    setSelectedQueueId((current) =>
      current === id ? (next?.id ?? null) : current,
    );
    if (removed) announce(`${removed.name} removed from the queue.`);
    if (next) globalThis.setTimeout(() => focusQueueItem(next.id), 0);
  }

  function clearItems() {
    const count = items.length;
    thumbnailQueue.current = [];
    setItems([]);
    setSelectedQueueId(null);
    if (count) announce("Queue cleared.");
  }

  function resetItem(id: string) {
    const item = items.find((candidate) => candidate.id === id);
    setItems((current) =>
      current.map((item) =>
        item.id === id
          ? {
              ...item,
              state: "queued",
              progress: 0,
              stage: undefined,
              elapsedMs: undefined,
              stageObservedAtMs: undefined,
              error: undefined,
              pendingEngineLabel: undefined,
              pendingStrength: undefined,
            }
          : item,
      ),
    );
    setSelectedQueueId(id);
    if (item) announce(`${item.name} queued for retry.`);
  }

  function handleQueueItemKeyDown(
    event: ReactKeyboardEvent<HTMLElement>,
    item: QueueItem,
    index: number,
  ) {
    // Buttons inside a queue row retain their normal keyboard behavior.
    if (event.target !== event.currentTarget) return;

    const moveTo = (nextIndex: number) => {
      const next = items[nextIndex];
      if (!next) return;
      event.preventDefault();
      setSelectedQueueId(next.id);
      focusQueueItem(next.id);
    };

    switch (event.key) {
      case "ArrowDown":
        moveTo(Math.min(items.length - 1, index + 1));
        return;
      case "ArrowUp":
        moveTo(Math.max(0, index - 1));
        return;
      case "Home":
        moveTo(0);
        return;
      case "End":
        moveTo(items.length - 1);
        return;
      case "Delete":
      case "Backspace":
        if (!busy) {
          event.preventDefault();
          removeItem(item.id);
        }
        return;
      case "r":
      case "R":
        if (!busy && isTerminalJobState(item.state)) {
          event.preventDefault();
          resetItem(item.id);
        }
        return;
      case "Enter":
        if (canInspectResult(item.state, item.outputPath)) {
          event.preventDefault();
          void openInspector(item);
        }
        return;
    }
  }

  async function openInspector(item: QueueItem) {
    if (!canInspectResult(item.state, item.outputPath)) return;
    const request = inspectorRequest.current + 1;
    inspectorRequest.current = request;
    setInspector({
      itemId: item.id,
      originalPreview: null,
      resultPreview: null,
      loading: true,
      error: null,
    });

    const [original, result] = await Promise.allSettled([
      invoke<string>("comparison_preview", {
        path: item.path,
        requestId: request,
      }),
      invoke<string>("comparison_preview", {
        path: item.outputPath,
        requestId: request,
      }),
    ]);
    if (request !== inspectorRequest.current) return;

    const errors = [original, result]
      .filter(
        (preview): preview is PromiseRejectedResult =>
          preview.status === "rejected",
      )
      .map((preview) => messageFrom(preview.reason));
    setInspector((current) =>
      current?.itemId === item.id
        ? {
            ...current,
            originalPreview:
              original.status === "fulfilled" ? original.value : null,
            resultPreview: result.status === "fulfilled" ? result.value : null,
            loading: false,
            error: errors.length
              ? `Some preview data could not be loaded: ${errors.join(" · ")}`
              : null,
          }
        : current,
    );
  }

  function reprocessFromInspector(item: QueueItem) {
    if (busy) {
      setNotice(
        "Wait for the current operation to finish before reprocessing.",
      );
      return;
    }
    resetItem(item.id);
    closeInspector();
    setNotice(
      `${item.name} is queued for reprocessing. Its existing result remains available unless a new result succeeds. The batch uses the settings shown when you start it.`,
    );
  }

  function openWorkspacePanel(panel: WorkspacePanel) {
    setEnginePickerOpen(false);
    setActiveWorkspacePanel(panel);
  }

  function toggleWorkspacePanel(panel: WorkspacePanel) {
    setEnginePickerOpen(false);
    setActiveWorkspacePanel((current) => (current === panel ? null : panel));
  }

  useEffect(() => {
    if (typeof globalThis.addEventListener !== "function") return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      ) {
        return;
      }

      if (event.key === "Escape") {
        if (enginePickerOpen) {
          event.preventDefault();
          setEnginePickerOpen(false);
        } else if (activeWorkspacePanel) {
          event.preventDefault();
          setActiveWorkspacePanel(null);
        }
        return;
      }

      if (!(event.metaKey || event.ctrlKey)) return;
      if (event.key.toLowerCase() === "o") {
        event.preventDefault();
        if (event.shiftKey) void pickFolder();
        else void pickImages();
      }
      if (event.key === "Enter" && !busy) {
        event.preventDefault();
        void startBatch();
      }
    };

    globalThis.addEventListener("keydown", onKeyDown);
    return () => globalThis.removeEventListener("keydown", onKeyDown);
  }, [activeWorkspacePanel, busy, enginePickerOpen]);

  const inspectedItem = inspector
    ? items.find((item) => item.id === inspector.itemId)
    : undefined;
  const inspectedPipeline = inspectedItem?.pipelineUsed;
  const inspectedRemoval = inspectedPipeline?.operations.backgroundRemoval;
  const inspectedEngineLabel = inspectedRemoval
    ? (engineCatalog?.engines.find(
        (engine) => engine.id === inspectedRemoval.engineId,
      )?.displayName ?? inspectedRemoval.engineId)
    : "Conversion only";

  return (
    <>
      <div
        className={`app-shell ${controlsOpen ? "controls-open" : ""} ${outputPanelOpen ? "output-open" : ""}`}
        inert={Boolean(inspector)}
        aria-hidden={inspector ? true : undefined}
      >
        <header className="topbar">
          <div className="brand-lockup" aria-label="BG Destroyer 9000">
            <span className="brand-title">
              <span>BG</span>
              <span>DESTROYER</span>
            </span>
            <span className="brand-series">9000</span>
          </div>
          <div className="topbar-actions">
            <button
              className="button secondary command-button"
              onClick={() => void pickImages()}
              disabled={busy}
              data-tooltip="Add files (Ctrl/Cmd+O)"
            >
              <ImagePlus size={16} /> Add images
            </button>
            <button
              className="button secondary command-button folder-command"
              onClick={() => void pickFolder()}
              disabled={busy}
              data-tooltip="Add a folder (Ctrl/Cmd+Shift+O)"
            >
              <FolderOpen size={16} /> Add folder
            </button>
          </div>
          <div className="topbar-spacer" />
          <button
            className="output-command"
            aria-expanded={outputPanelOpen}
            aria-controls="output-controls"
            onClick={() => toggleWorkspacePanel("output")}
            disabled={busy}
            data-tooltip="Output format, size, destination, and naming"
          >
            <SlidersHorizontal size={14} aria-hidden="true" />
            <span>OUTPUT SETTINGS</span>
            <strong>{outputFormatLabel(outputFormat)}</strong>
            <ChevronRight size={15} />
          </button>
          <span
            className="local-indicator"
            aria-label="All processing runs locally"
            data-tooltip="All processing runs locally"
          >
            <ShieldCheck size={17} />
          </span>
          <button
            className="button destroy-command controls-button"
            aria-label={
              controlsOpen
                ? "Close DESTROY controls"
                : "Open DESTROY controls: choose removal method and strength"
            }
            aria-expanded={controlsOpen}
            aria-controls="background-controls"
            onClick={() => toggleWorkspacePanel("background")}
            disabled={busy}
            data-tooltip="Choose removal method and strength"
          >
            <Crosshair size={17} aria-hidden="true" />
            <span>DESTROY</span>
          </button>
        </header>

        <main>
          <p
            className="sr-only"
            role="status"
            aria-live="polite"
            aria-atomic="true"
          >
            {liveAnnouncement}
          </p>
          {notice && (
            <div className="notice" role="status" aria-live="polite">
              <AlertCircle size={17} />
              <span>{notice}</span>
              <button onClick={() => setNotice(null)} aria-label="Dismiss">
                <X size={16} />
              </button>
            </div>
          )}

          <div className="workspace-grid">
            <section className="queue-card">
              <div className="section-heading">
                <div>
                  <h2>INPUT QUEUE</h2>
                  <p>
                    {items.length
                      ? `${items.length} TARGET${items.length === 1 ? "" : "S"}`
                      : "READY FOR TARGETS"}
                  </p>
                </div>
                {items.length > 0 && !busy && (
                  <button
                    className="text-button danger"
                    onClick={clearItems}
                    data-tooltip="Clear every queued image"
                  >
                    <Trash2 size={15} /> CLEAR
                  </button>
                )}
              </div>

              {items.length === 0 ? (
                <button
                  className="empty-drop"
                  onClick={() => void pickImages()}
                  data-tooltip="Click to add image files. You can also drop folders anywhere."
                >
                  <span className="drop-icon">
                    <Crosshair size={24} />
                  </span>
                  <strong>DROP IMAGES / FOLDERS</strong>
                  <span>CLICK TO LOAD FILES</span>
                </button>
              ) : (
                <div
                  className="queue-list"
                  role="list"
                  aria-label="Input queue"
                  aria-describedby="queue-keyboard-help"
                >
                  <p id="queue-keyboard-help" className="sr-only">
                    Use the arrow keys, Home, or End to select an image. Press
                    Delete to remove the selected image, R to retry a finished
                    image, and Enter to inspect a completed output.
                  </p>
                  {items.map((item, index) => {
                    const selected =
                      selectedQueueId === item.id ||
                      (!selectedQueueId && index === 0);
                    return (
                      <article
                        className={`queue-item state-${item.state}${selected ? " is-selected" : ""}`}
                        key={item.id}
                        role="listitem"
                        aria-current={selected ? "true" : undefined}
                        aria-label={`${item.name}, ${stateLabel(item.state)}`}
                        tabIndex={selected ? 0 : -1}
                        ref={(element) => {
                          if (element)
                            queueItemRefs.current.set(item.id, element);
                          else queueItemRefs.current.delete(item.id);
                        }}
                        onFocus={() => setSelectedQueueId(item.id)}
                        onKeyDown={(event) =>
                          handleQueueItemKeyDown(event, item, index)
                        }
                      >
                        <div className="thumbnail checkerboard">
                          {item.preview ? (
                            <img src={item.preview} alt="" />
                          ) : (
                            <FileImage size={23} />
                          )}
                        </div>
                        <div className="item-body">
                          <div className="item-title-row">
                            <strong title={item.path}>{item.name}</strong>
                            <span className={`status-badge ${item.state}`}>
                              {item.state === "completed" && (
                                <Check size={12} />
                              )}
                              {item.state === "failed" && (
                                <AlertCircle size={12} />
                              )}
                              {["loading", "processing", "saving"].includes(
                                item.state,
                              ) && <LoaderCircle size={12} className="spin" />}
                              {stateLabel(item.state)}
                            </span>
                          </div>
                          <div className="item-meta">
                            <span title={item.path}>
                              {compactPath(item.path)}
                            </span>
                            <span>{formatBytes(item.sizeBytes)}</span>
                          </div>
                          {item.state !== "skipped" &&
                            item.outputSizeBytes !== undefined &&
                            item.outputWidth !== undefined &&
                            item.outputHeight !== undefined &&
                            item.outputFormat !== undefined && (
                              <div className="item-meta item-output-meta">
                                <span
                                  title={`${resultFormatLabel(item.outputFormat)} output, ${item.outputWidth} by ${item.outputHeight} pixels, ${formatBytes(item.outputSizeBytes)}`}
                                >
                                  Output ·{" "}
                                  {resultFormatLabel(item.outputFormat)}
                                  {" · "}
                                  {item.outputWidth}×{item.outputHeight} ·{" "}
                                  {formatBytes(item.outputSizeBytes)}
                                </span>
                              </div>
                            )}
                          {item.error && (
                            <p className="item-error" title={item.error}>
                              {item.error}
                            </p>
                          )}
                          {item.stage &&
                            ["loading", "processing", "saving"].includes(
                              item.state,
                            ) && (
                              <div className="item-stage">
                                <span>{stageLabel(item.stage)}</span>
                                <time>
                                  {formatElapsed(elapsedForItem(item))}
                                </time>
                              </div>
                            )}
                          {item.stage &&
                            ["loading", "processing", "saving"].includes(
                              item.state,
                            ) && (
                              <div
                                className="item-progress timed"
                                aria-hidden="true"
                              >
                                <span />
                              </div>
                            )}
                        </div>
                        <div className="item-actions">
                          {canInspectResult(item.state, item.outputPath) && (
                            <button
                              aria-label={`Inspect original and result for ${item.name}`}
                              data-tooltip="Inspect before and after (Enter)"
                              onClick={() => void openInspector(item)}
                            >
                              <ScanSearch size={16} />
                            </button>
                          )}
                          {item.outputPath && item.state !== "skipped" && (
                            <button
                              aria-label={`Reveal output for ${item.name}`}
                              data-tooltip="Reveal output"
                              onClick={() =>
                                void revealItemInDir(item.outputPath!).catch(
                                  (error) => setNotice(messageFrom(error)),
                                )
                              }
                            >
                              <FolderOpen size={16} />
                            </button>
                          )}
                          {(item.state === "failed" ||
                            item.state === "skipped" ||
                            item.state === "cancelled") && (
                            <button
                              aria-label={`Retry ${item.name}`}
                              data-tooltip="Retry (R)"
                              disabled={busy}
                              onClick={() => resetItem(item.id)}
                            >
                              <RotateCcw size={16} />
                            </button>
                          )}
                          {!busy && (
                            <button
                              aria-label={`Remove ${item.name} from the queue`}
                              data-tooltip="Remove from queue (Delete)"
                              onClick={() => removeItem(item.id)}
                            >
                              <X size={17} />
                            </button>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>

            <aside id="background-controls" className="settings-column">
              <button
                className="mobile-controls-close icon-button"
                aria-label="Close background controls"
                onClick={() => setActiveWorkspacePanel(null)}
              >
                <X size={18} />
              </button>
              <section className="settings-card model-card engine-card">
                <fieldset className="engine-type-fieldset">
                  <legend>TARGET TYPE</legend>
                  <div className="engine-type-choices">
                    <button
                      type="button"
                      aria-pressed={selectedEngine?.kind === "aiModel"}
                      disabled={busy || !photoEngine}
                      onClick={() => {
                        if (photoEngine) setEngineId(photoEngine.id);
                        setDownload(null);
                        setEnginePickerOpen(false);
                      }}
                    >
                      <strong>PHOTO / PRODUCT</strong>
                      <small>
                        People, vehicles, animals, and real-world objects
                      </small>
                    </button>
                    <button
                      type="button"
                      aria-pressed={selectedEngine?.kind === "graphicsMethod"}
                      disabled={busy || !graphicsEngine}
                      onClick={() => {
                        if (graphicsEngine) setEngineId(graphicsEngine.id);
                        setDownload(null);
                        setEnginePickerOpen(false);
                      }}
                    >
                      <strong>LOGO / TEXT</strong>
                      <small>
                        Lettering and marks on flat or gradient backgrounds
                      </small>
                    </button>
                  </div>
                </fieldset>

                <div
                  className="engine-picker"
                  onBlur={(event) => {
                    if (!event.currentTarget.contains(event.relatedTarget)) {
                      setEnginePickerOpen(false);
                    }
                  }}
                >
                  <span id="removal-engine-label" className="field-label">
                    ENGINE
                  </span>
                  <button
                    id="removal-engine"
                    type="button"
                    className="engine-picker-trigger"
                    aria-labelledby="removal-engine-label removal-engine-value"
                    aria-haspopup="menu"
                    aria-expanded={enginePickerOpen}
                    aria-controls="removal-engine-menu"
                    disabled={busy || !engineCatalog}
                    onClick={() => setEnginePickerOpen((open) => !open)}
                    data-tooltip="Choose the removal engine"
                  >
                    <span className="engine-picker-reticle" aria-hidden="true">
                      <Crosshair size={15} />
                    </span>
                    <span className="engine-picker-copy">
                      <small>
                        {selectedEngine?.kind === "graphicsMethod"
                          ? "GRAPHICS METHOD"
                          : "AI SUBJECT ENGINE"}
                      </small>
                      <strong id="removal-engine-value">
                        {selectedEngine?.displayName ?? "LOADING ENGINES"}
                      </strong>
                    </span>
                    <ChevronDown
                      className={enginePickerOpen ? "is-open" : undefined}
                      size={17}
                      aria-hidden="true"
                    />
                  </button>
                  {enginePickerOpen && (
                    <div
                      id="removal-engine-menu"
                      className="engine-picker-menu"
                      role="menu"
                      aria-labelledby="removal-engine-label"
                    >
                      {engineCatalog?.engines.map((engine) => (
                        <button
                          type="button"
                          role="menuitemradio"
                          aria-checked={engine.id === engineId}
                          className={
                            engine.id === engineId
                              ? "engine-picker-option selected"
                              : "engine-picker-option"
                          }
                          data-engine-id={engine.id}
                          key={engine.id}
                          disabled={busy}
                          onClick={() => {
                            setEngineId(engine.id);
                            setDownload(null);
                            setEnginePickerOpen(false);
                          }}
                        >
                          <span className="engine-picker-option-mark">
                            {engine.kind === "aiModel" ? "AI" : "FX"}
                          </span>
                          <span>
                            <strong>{engine.displayName}</strong>
                            <small>{engine.bestFor}</small>
                          </span>
                          <span className="engine-picker-option-state">
                            {engine.requiresDownload
                              ? engine.state === "ready"
                                ? "READY"
                                : "GET"
                              : "BUILT-IN"}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {selectedEngine && (
                  <div className="engine-copy">
                    <p>{selectedEngine.description}</p>
                    <small>
                      <strong>Best for:</strong> {selectedEngine.bestFor}
                    </small>
                    {selectedEngine.kind === "graphicsMethod" && (
                      <small className="engine-warning">
                        <strong>Watch for:</strong> Border-touching or
                        low-contrast artwork can be mistaken for background.
                      </small>
                    )}
                  </div>
                )}

                <div className="strength-heading">
                  <label className="field-label" htmlFor="removal-strength">
                    STRENGTH
                  </label>
                  <output htmlFor="removal-strength">
                    {strength}% ·{" "}
                    {strength === 50
                      ? "standard"
                      : strength < 50
                        ? "gentler"
                        : "stronger"}
                  </output>
                </div>
                <input
                  id="removal-strength"
                  className="strength-range"
                  type="range"
                  min="0"
                  max="100"
                  step="1"
                  value={strength}
                  disabled={busy}
                  onChange={(event) => setStrength(Number(event.target.value))}
                  aria-describedby="strength-help"
                  aria-valuetext={`${strength} percent, ${strength === 50 ? "standard" : strength < 50 ? "gentler removal" : "stronger removal"}`}
                />
                <div className="range-labels" aria-hidden="true">
                  <span>Preserve</span>
                  <span>Standard</span>
                  <span>Aggressive</span>
                </div>
                <p id="strength-help" className="strength-help">
                  {selectedEngine?.kind === "graphicsMethod"
                    ? "Higher values remove a wider range of colors around the estimated border background; 50 is standard."
                    : "Below 50 keeps more uncertain mask pixels; above 50 removes more. Exact model background stays removed."}
                </p>

                {!selectedEngine ? (
                  <div className="model-download">
                    <p>Loading the local engine catalog…</p>
                  </div>
                ) : selectedEngine.requiresDownload &&
                  selectedEngine.state !== "ready" ? (
                  <div className="model-download">
                    <p>
                      MODEL REQUIRED ·{" "}
                      {formatBytes(selectedEngine?.sizeBytes ?? 0)}
                    </p>
                    {installing ? (
                      <div className="download-progress">
                        <div>
                          <span>Downloading model</span>
                          <strong>{download?.percent ?? 0}%</strong>
                        </div>
                        <div className="progress-track">
                          <span
                            style={{ width: `${download?.percent ?? 0}%` }}
                          />
                        </div>
                      </div>
                    ) : (
                      <button
                        className="button model-button"
                        disabled={busy}
                        onClick={() =>
                          selectedEngine &&
                          void installEngine(selectedEngine).catch(
                            () => undefined,
                          )
                        }
                      >
                        <Download size={16} /> Download and verify
                      </button>
                    )}
                  </div>
                ) : null}
                {selectedEngine?.sourceUrl && (
                  <button
                    className="source-link"
                    onClick={() =>
                      void openUrl(selectedEngine.sourceUrl!).catch((error) =>
                        setNotice(messageFrom(error)),
                      )
                    }
                  >
                    {selectedEngine.license} model source{" "}
                    <ExternalLink size={12} />
                  </button>
                )}
                <button
                  className="output-summary"
                  aria-expanded={outputPanelOpen}
                  aria-controls="output-controls"
                  onClick={() => openWorkspacePanel("output")}
                  disabled={busy}
                  data-tooltip="Open output settings"
                >
                  <span>OUTPUT SETTINGS</span>
                  <strong>
                    {outputFormatLabel(outputFormat)} ·{" "}
                    {outputDirectory
                      ? compactPath(outputDirectory, 18)
                      : "ORIGINAL FOLDER"}
                  </strong>
                  <ChevronRight size={15} />
                </button>
              </section>

              <section
                id="output-controls"
                className="settings-card output-drawer"
                hidden={!outputPanelOpen}
                role="region"
                aria-label="Output controls"
              >
                <div className="output-drawer-heading">
                  <div>
                    <span>OUTPUT SETTINGS</span>
                    <h2>
                      {outputFormatLabel(outputFormat)} ·{" "}
                      {resizeEnabled ? "RESIZE ON" : "ORIGINAL SIZE"}
                    </h2>
                  </div>
                  <button
                    className="icon-button"
                    aria-label="Close output controls"
                    onClick={() => setActiveWorkspacePanel(null)}
                    data-tooltip="Close output controls (Escape)"
                  >
                    <X size={18} />
                  </button>
                </div>
                <div className="output-drawer-scroll">
                  <div className="section-heading compact">
                    <div>
                      <h2>FORMAT &amp; SIZE</h2>
                      <p>FORMAT · SIZE · DESTINATION · NAME</p>
                    </div>
                  </div>

                  <label className="field-label" htmlFor="output-format">
                    File format
                  </label>
                  <select
                    id="output-format"
                    className="select-input"
                    value={outputFormat}
                    disabled={busy}
                    onChange={(event) =>
                      setOutputFormat(event.target.value as OutputFormat)
                    }
                  >
                    <option value="png">PNG — lossless alpha</option>
                    <option value="jpeg">
                      JPEG — explicit solid background
                    </option>
                    <option value="webp">WebP — lossless alpha</option>
                    <option value="bmp">BMP — uncompressed alpha</option>
                    <option value="tiff">TIFF — uncompressed alpha</option>
                  </select>

                  {outputFormat === "png" && (
                    <>
                      <label className="field-label" htmlFor="png-compression">
                        PNG compression effort
                      </label>
                      <select
                        id="png-compression"
                        className="select-input"
                        value={pngCompression}
                        disabled={busy}
                        onChange={(event) =>
                          setPngCompression(
                            event.target.value as PngCompression,
                          )
                        }
                      >
                        <option value="fast">Fast</option>
                        <option value="balanced">Balanced</option>
                        <option value="smallest">Best compression</option>
                      </select>
                      <p className="field-help">
                        Lossless in every mode. Effort changes encoding time,
                        not pixel quality; final size is content-dependent and
                        the smallest file is not guaranteed.
                      </p>
                    </>
                  )}

                  {outputFormat === "jpeg" && (
                    <fieldset className="settings-fieldset">
                      <legend>JPEG flattening</legend>
                      <div className="strength-heading">
                        <label className="field-label" htmlFor="jpeg-quality">
                          Quality
                        </label>
                        <output htmlFor="jpeg-quality">{jpegQuality}</output>
                      </div>
                      <input
                        id="jpeg-quality"
                        className="strength-range"
                        type="range"
                        min="1"
                        max="100"
                        step="1"
                        value={jpegQuality}
                        disabled={busy}
                        onChange={(event) =>
                          setJpegQuality(Number(event.target.value))
                        }
                      />
                      <label className="field-label" htmlFor="jpeg-background">
                        Solid background
                      </label>
                      <div className="color-input-row">
                        <input
                          id="jpeg-background"
                          type="color"
                          value={jpegBackground}
                          disabled={busy}
                          onChange={(event) =>
                            setJpegBackground(event.target.value)
                          }
                        />
                        <code>{jpegBackground.toUpperCase()}</code>
                      </div>
                      <p className="field-help">
                        JPEG has no alpha. The saved pixels are explicitly
                        composited over this color in linear light; quality 100
                        is still lossy.
                      </p>
                    </fieldset>
                  )}

                  {outputFormat === "webp" && (
                    <p className="field-help prominent">
                      The pinned pure-Rust encoder writes lossless WebP. No fake
                      quality slider is shown.
                    </p>
                  )}
                  {(outputFormat === "bmp" || outputFormat === "tiff") && (
                    <p className="field-help prominent">
                      {outputFormatLabel(outputFormat)} is uncompressed in this
                      release and preserves RGBA pixels.
                    </p>
                  )}

                  <fieldset className="settings-fieldset resize-fieldset">
                    <legend>Dimensions</legend>
                    <label className="check-row">
                      <input
                        id="resize-enabled"
                        type="checkbox"
                        checked={resizeEnabled}
                        disabled={busy}
                        onChange={(event) =>
                          setResizeEnabled(event.target.checked)
                        }
                      />
                      <span>
                        <strong>Resize output</strong>
                        <small>Scene-linear, alpha-safe Lanczos-3.</small>
                      </span>
                    </label>
                    {resizeEnabled && (
                      <>
                        <div className="dimension-grid">
                          <label>
                            <span>Width</span>
                            <input
                              className="text-input"
                              inputMode="numeric"
                              value={resizeWidth}
                              disabled={busy}
                              onChange={(event) =>
                                setResizeWidth(event.target.value)
                              }
                              aria-label="Output width in pixels"
                            />
                          </label>
                          <label>
                            <span>Height</span>
                            <input
                              className="text-input"
                              inputMode="numeric"
                              value={resizeHeight}
                              disabled={busy}
                              onChange={(event) =>
                                setResizeHeight(event.target.value)
                              }
                              aria-label="Output height in pixels"
                            />
                          </label>
                        </div>
                        <label className="field-label" htmlFor="resize-aspect">
                          Aspect policy
                        </label>
                        <select
                          id="resize-aspect"
                          className="select-input"
                          value={resizeAspect}
                          disabled={busy}
                          onChange={(event) =>
                            setResizeAspect(
                              event.target.value as ResizeAspectPolicy,
                            )
                          }
                        >
                          <option value="fit">Fit inside · no crop</option>
                          <option value="fill">Fill · center crop</option>
                          <option value="stretch">Stretch · exact size</option>
                        </select>
                      </>
                    )}
                  </fieldset>

                  <p
                    className="metadata-policy"
                    data-tooltip="Metadata is stripped. This decoder cannot safely preserve EXIF or colour profiles after orientation."
                  >
                    <ShieldCheck size={14} /> METADATA: STRIP ONLY
                  </p>

                  <label className="field-label">Destination</label>
                  <button
                    className="path-picker"
                    onClick={() => void pickOutput()}
                    disabled={busy}
                    aria-label={`Choose output destination. Current destination: ${outputDirectory ?? "beside each original"}`}
                  >
                    <FolderOpen size={17} />
                    <span>
                      {outputDirectory
                        ? compactPath(outputDirectory, 28)
                        : "Beside each original"}
                    </span>
                    <ChevronRight size={15} />
                  </button>
                  {outputDirectory && (
                    <button
                      className="text-button reset-destination"
                      onClick={() => setOutputDirectory(null)}
                      disabled={busy}
                    >
                      Use original folders
                    </button>
                  )}

                  <label className="field-label" htmlFor="prefix">
                    Filename prefix
                  </label>
                  <input
                    id="prefix"
                    className="text-input"
                    value={prefix}
                    maxLength={64}
                    disabled={busy}
                    onChange={(event) => setPrefix(event.target.value)}
                  />
                  <label className="field-label" htmlFor="suffix">
                    Filename suffix
                  </label>
                  <input
                    id="suffix"
                    className="text-input"
                    value={suffix}
                    maxLength={64}
                    disabled={busy}
                    onChange={(event) => setSuffix(event.target.value)}
                  />
                  <label className="check-row">
                    <input
                      id="numbering-enabled"
                      type="checkbox"
                      checked={numberingEnabled}
                      disabled={busy}
                      onChange={(event) =>
                        setNumberingEnabled(event.target.checked)
                      }
                    />
                    <span>
                      <strong>Add deterministic numbering</strong>
                      <small>
                        Uses queue order, beginning at the chosen number.
                      </small>
                    </span>
                  </label>
                  {numberingEnabled && (
                    <div className="dimension-grid">
                      <label>
                        <span>Start number</span>
                        <input
                          id="sequence-start"
                          className="text-input"
                          inputMode="numeric"
                          value={sequenceStart}
                          disabled={busy}
                          onChange={(event) =>
                            setSequenceStart(event.target.value)
                          }
                        />
                      </label>
                      <label>
                        <span>Zero-padding</span>
                        <input
                          id="sequence-padding"
                          className="text-input"
                          inputMode="numeric"
                          value={sequencePadding}
                          disabled={busy}
                          onChange={(event) =>
                            setSequencePadding(event.target.value)
                          }
                        />
                      </label>
                    </div>
                  )}
                  <p className="field-help naming-order">
                    Order:{" "}
                    <code>
                      {"<prefix><source stem><suffix>_<number>.<format>"}
                    </code>
                    . The <code>_&lt;number&gt;</code> part is omitted when
                    numbering is off; numbering is the start plus zero-based
                    queue position and is padded to at least the chosen width.
                  </p>

                  <label className="field-label" htmlFor="collision-policy">
                    If an output already exists
                  </label>
                  <select
                    id="collision-policy"
                    className="select-input"
                    value={collisionPolicy}
                    disabled={busy}
                    aria-describedby="collision-policy-help"
                    onChange={(event) =>
                      setCollisionPolicy(event.target.value as CollisionPolicy)
                    }
                  >
                    <option value="rename">Rename safely</option>
                    <option value="skip">Skip existing</option>
                    <option value="replaceExistingOutput">
                      Replace existing output
                    </option>
                  </select>
                  <p
                    id="collision-policy-help"
                    className="field-help prominent"
                  >
                    {collisionPolicy === "rename"
                      ? "Resolves conflicts with an additional deterministic suffix."
                      : collisionPolicy === "skip"
                        ? "Leaves an existing destination untouched and marks that item skipped."
                        : "Replaces only the planned output file after a successful atomic encode."}{" "}
                    An input file is never overwritten under any policy.
                  </p>

                  {namePreviews.length > 0 && (
                    <div className="naming-preview">
                      <strong>Filename preview</strong>
                      {namePreviews.slice(0, 3).map((preview) => (
                        <div
                          className={`naming-preview-row disposition-${preview.disposition}`}
                          key={preview.requestId}
                        >
                          <span title={preview.outputPath}>
                            {compactPath(preview.outputPath, 34)}
                          </span>
                          <small>
                            {previewDispositionLabel(preview.disposition)}
                          </small>
                        </div>
                      ))}
                      {namePreviews.length > 3 && (
                        <small>+{namePreviews.length - 3} more</small>
                      )}
                      <small>
                        Provisional only. Runnable names are reserved together
                        exactly when the run starts; skipped paths are never
                        claimed.
                      </small>
                    </div>
                  )}

                  {queued.length > 0 && (
                    <div className="size-estimate">
                      <button
                        className="button secondary"
                        disabled={busy}
                        onClick={() => void estimateFirstOutput()}
                      >
                        {estimating
                          ? "Calculating exact sample…"
                          : "Calculate sample size"}
                      </button>
                      {sizeEstimate && (
                        <p role="status">
                          First image: {formatBytes(sizeEstimate.inputBytes)} →{" "}
                          {formatBytes(sizeEstimate.outputBytes)} ·{" "}
                          {sizeEstimate.width}×{sizeEstimate.height}{" "}
                          {sizeEstimate.format.toUpperCase()}. Batch sizes vary
                          by image content.
                        </p>
                      )}
                    </div>
                  )}
                </div>
              </section>

              {items.length > 0 && (
                <section className="batch-summary">
                  <div>
                    <span>{running ? "Saved" : "Complete"}</span>
                    <strong>
                      {completedCount}/{items.length}
                    </strong>
                  </div>
                  <div
                    className="progress-track"
                    aria-label={`Saved ${completedCount} of ${items.length} images`}
                  >
                    <span style={{ width: `${overallProgress}%` }} />
                  </div>
                  {running && (
                    <small
                      className="batch-eta"
                      title="Measured from completed, atomically saved images in this batch."
                    >
                      {formatEta(batchEtaMs)}
                    </small>
                  )}
                  {failedCount > 0 && (
                    <small>{failedCount} failed · retry is available</small>
                  )}
                  {skippedCount > 0 && (
                    <small className="skipped-summary">
                      {skippedCount} skipped · retry is available
                    </small>
                  )}
                  {cancelledCount > 0 && (
                    <small className="cancelled-summary">
                      {cancelledCount} cancelled
                    </small>
                  )}
                  {batchResult && (
                    <div
                      className="final-summary"
                      role="status"
                      aria-live="polite"
                    >
                      <strong>
                        {batchResult.completed} completed ·{" "}
                        {batchResult.skipped} skipped · {batchResult.failed}{" "}
                        failed · {batchResult.cancelled} cancelled
                      </strong>
                      <span>
                        Completed files:{" "}
                        {formatBytes(batchResult.completedInputBytes ?? 0)} →{" "}
                        {formatBytes(batchResult.completedOutputBytes ?? 0)}
                      </span>
                      {Object.entries(batchResult.outputsByFormat ?? {}).some(
                        ([, count]) => count > 0,
                      ) && (
                        <span>
                          Formats:{" "}
                          {Object.entries(batchResult.outputsByFormat ?? {})
                            .filter(([, count]) => count > 0)
                            .map(
                              ([format, count]) =>
                                `${resultFormatLabel(format)} × ${count}`,
                            )
                            .join(" · ")}
                        </span>
                      )}
                      <span>
                        {formatSizeChange(
                          batchResult.completedInputBytes ?? 0,
                          batchResult.completedOutputBytes ?? 0,
                        )}
                      </span>
                    </div>
                  )}
                </section>
              )}

              {running ? (
                <button
                  className="button stop-button"
                  onClick={() => void cancel()}
                  title="Cancel queued work and interrupt active AI inference. An image already encoding may finish."
                >
                  <CircleStop size={18} /> STOP BATCH
                </button>
              ) : (
                <button
                  className="button launch-button"
                  disabled={!queued.length || busy || !selectedEngine}
                  onClick={() => void startBatch()}
                >
                  <Play size={18} fill="currentColor" />
                  DESTROY BACKGROUNDS
                  {queued.length > 0 && <span>{queued.length}</span>}
                </button>
              )}
            </aside>
          </div>
        </main>

        {dragging && (
          <div className="drag-overlay">
            <div>
              <Crosshair size={38} />
              <strong>RELEASE TO LOAD</strong>
              <span>IMAGES / FOLDERS</span>
            </div>
          </div>
        )}
      </div>

      {inspector && inspectedItem && (
        <ResultInspector
          item={{
            id: inspectedItem.id,
            name: inspectedItem.name,
            inputPath: inspectedItem.path,
            outputPath: inspectedItem.outputPath,
            engineLabel: inspectedPipeline
              ? inspectedEngineLabel
              : (inspectedItem.engineLabelUsed ?? "Previous operation"),
            strength: inspectedPipeline
              ? inspectedRemoval?.strength
              : inspectedItem.strengthUsed,
            outputDescription: inspectedPipeline
              ? describeSavedOutput(inspectedPipeline)
              : undefined,
          }}
          originalPreview={inspector.originalPreview}
          resultPreview={inspector.resultPreview}
          loading={inspector.loading}
          error={inspector.error}
          reprocessDisabled={busy}
          onClose={closeInspector}
          onReveal={() => {
            if (!inspectedItem.outputPath) return;
            void revealItemInDir(inspectedItem.outputPath).catch((error) =>
              setInspector((current) =>
                current ? { ...current, error: messageFrom(error) } : current,
              ),
            );
          }}
          onReprocess={() => reprocessFromInspector(inspectedItem)}
        />
      )}
    </>
  );
}

export default App;
