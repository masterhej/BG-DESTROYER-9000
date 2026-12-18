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
import { open, save as saveDialog } from "@tauri-apps/plugin-dialog";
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
  FileDown,
  History as HistoryIcon,
  FolderOpen,
  ImagePlus,
  Layers,
  LoaderCircle,
  Play,
  RotateCcw,
  ScanSearch,
  Settings2,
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
import ResultInspector from "./ResultInspector";
import {
  buildEncodeStage,
  describeSavedOutput,
  hexToRgb,
  outputFormatLabel,
  type OutputFormat,
} from "./conversion";
import { buildImagePipeline } from "./pipeline";
import {
  isBatchSchedulerActive,
  reduceBatchScheduler,
  type BatchSchedulerPhase,
} from "./queueScheduler";
import type {
  AppVersionInfo,
  BatchPerformanceMode,
  BatchSummary,
  CollisionPolicy,
  CompositeImageFit,
  CompositeStage,
  DesktopPreferences,
  DownloadProgress,
  GraphicsBackgroundPolicy,
  HistoryRerunPreparation,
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
  UpdateCheckResult,
  UserPreset,
  UserPresetSettings,
  WorkflowHistorySnapshot,
  WorkflowHistoryRun,
  WatchCandidateReady,
  WatchFolderStatus,
  WatchFoldersDocument,
  ContextActionStatus,
} from "./types";

interface InspectorLoadState {
  itemId: string;
  originalPreview: string | null;
  resultPreview: string | null;
  loading: boolean;
  error: string | null;
}

type WorkspacePanel = "output" | "history" | "system";
type SavedBackgroundMode = "none" | "solid" | "blurredSource" | "image";

const NUMERIC_PREF_PATTERN = /^\d{1,10}$/;
const HEX_COLOR_PATTERN = /^#[0-9a-f]{6}$/i;

function canPersistPreferences(preferences: DesktopPreferences): boolean {
  return (
    Boolean(preferences.engineId) &&
    NUMERIC_PREF_PATTERN.test(preferences.sequenceStart) &&
    NUMERIC_PREF_PATTERN.test(preferences.sequencePadding) &&
    NUMERIC_PREF_PATTERN.test(preferences.resizeWidth) &&
    NUMERIC_PREF_PATTERN.test(preferences.resizeHeight) &&
    HEX_COLOR_PATTERN.test(preferences.jpegBackground) &&
    HEX_COLOR_PATTERN.test(preferences.savedBackgroundColor ?? "#ffffff")
  );
}

const EXACT_DIMENSION_TEMPLATES = [
  { label: "SQUARE 1080", width: "1080", height: "1080" },
  { label: "LANDSCAPE 1920×1080", width: "1920", height: "1080" },
  { label: "PORTRAIT 1080×1350", width: "1080", height: "1350" },
] as const;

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

function historyTime(unixMs: number): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(unixMs));
}

function historyDeltaLabel(run: WorkflowHistoryRun): string {
  switch (run.outputSizeDelta.kind) {
    case "smaller":
      return `${formatBytes(run.outputSizeDelta.bytes)} smaller than sources`;
    case "larger":
      return `${formatBytes(run.outputSizeDelta.bytes)} larger than sources`;
    case "unchanged":
      return "Same size as sources";
  }
}

function App() {
  const [items, setItems] = useState<QueueItem[]>([]);
  const [engineCatalog, setEngineCatalog] =
    useState<RemovalEngineCatalog | null>(null);
  const [removalEnabled, setRemovalEnabled] = useState(true);
  const [engineId, setEngineId] = useState("");
  const [strength, setStrength] = useState(50);
  const [graphicsBackgroundPolicy, setGraphicsBackgroundPolicy] =
    useState<GraphicsBackgroundPolicy>("edgeConnected");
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
  const [savedBackgroundMode, setSavedBackgroundMode] =
    useState<SavedBackgroundMode>("none");
  const [savedBackgroundColor, setSavedBackgroundColor] = useState("#ffffff");
  const [blurRadius, setBlurRadius] = useState(18);
  const [backgroundImagePath, setBackgroundImagePath] = useState<string | null>(
    null,
  );
  const [backgroundImageFit, setBackgroundImageFit] =
    useState<CompositeImageFit>("cover");
  const [userPresets, setUserPresets] = useState<UserPreset[]>([]);
  const [presetName, setPresetName] = useState("");
  const [selectedPresetId, setSelectedPresetId] = useState<string | null>(null);
  const [preferencesLoaded, setPreferencesLoaded] = useState(false);
  const [historyEnabled, setHistoryEnabled] = useState(false);
  const [batchPerformanceMode, setBatchPerformanceMode] =
    useState<BatchPerformanceMode>("standard");
  const [historySnapshot, setHistorySnapshot] =
    useState<WorkflowHistorySnapshot | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyClearArmed, setHistoryClearArmed] = useState(false);
  const [historyDeleteArmedId, setHistoryDeleteArmedId] = useState<
    string | null
  >(null);
  const [watchDocument, setWatchDocument] =
    useState<WatchFoldersDocument | null>(null);
  const [watchStatus, setWatchStatus] = useState<WatchFolderStatus | null>(
    null,
  );
  const [contextActionStatus, setContextActionStatus] =
    useState<ContextActionStatus | null>(null);
  const watchSourcedPaths = useRef(new Set<string>());
  const pendingWatchPaths = useRef<string[]>([]);
  const watchAutoProcessRef = useRef(false);
  const watchPausedRef = useRef(true);
  const startBatchRef = useRef<
    (targets?: QueueItem[], pipelineOverride?: ImagePipeline) => Promise<void>
  >(() => Promise.resolve());
  const pickImagesRef = useRef<() => Promise<void>>(() => Promise.resolve());
  const pickFolderRef = useRef<() => Promise<void>>(() => Promise.resolve());
  const [namePreviews, setNamePreviews] = useState<OutputNamePreview[]>([]);
  const [sizeEstimate, setSizeEstimate] = useState<OutputSizeEstimate | null>(
    null,
  );
  const [appVersion, setAppVersion] = useState<AppVersionInfo | null>(null);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheckResult | null>(
    null,
  );
  const [updateChecking, setUpdateChecking] = useState(false);
  const [batchPhase, setBatchPhase] = useState<BatchSchedulerPhase>("idle");
  const [batchResult, setBatchResult] = useState<BatchSummary | null>(null);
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
  const batchLaunchActive = useRef(false);
  const queueItemRefs = useRef(new Map<string, HTMLElement>());
  const queueItemsById = useRef(new Map<string, QueueItem>());
  const [selectedQueueId, setSelectedQueueId] = useState<string | null>(null);
  const batchActive = isBatchSchedulerActive(batchPhase);
  const batchActiveRef = useRef(batchActive);
  batchActiveRef.current = batchActive;
  const busy = batchActive || installing || estimating;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const inspectorOpenRef = useRef(false);
  inspectorOpenRef.current = Boolean(inspector);
  const outputPanelOpen = activeWorkspacePanel === "output";
  const historyPanelOpen = activeWorkspacePanel === "history";
  const systemPanelOpen = activeWorkspacePanel === "system";
  const workspacePanelOpen =
    outputPanelOpen || historyPanelOpen || systemPanelOpen;

  const preferences = useMemo<DesktopPreferences>(
    () => ({
      version: 2,
      historyEnabled,
      batchPerformanceMode,
      removalEnabled,
      engineId,
      strength,
      graphicsBackgroundPolicy,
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
      savedBackgroundMode:
        savedBackgroundMode === "image" ? "none" : savedBackgroundMode,
      savedBackgroundColor,
      blurRadius,
    }),
    [
      batchPerformanceMode,
      blurRadius,
      collisionPolicy,
      engineId,
      graphicsBackgroundPolicy,
      historyEnabled,
      jpegBackground,
      jpegQuality,
      numberingEnabled,
      outputFormat,
      pngCompression,
      prefix,
      removalEnabled,
      resizeAspect,
      resizeEnabled,
      resizeHeight,
      resizeWidth,
      savedBackgroundColor,
      savedBackgroundMode,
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
    void invoke<AppVersionInfo>("app_version")
      .then((version) => setAppVersion(version))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    void invoke<DesktopPreferences | null>("load_preferences")
      .then((saved) => {
        if (!saved) return;
        if (saved.engineId) setEngineId(saved.engineId);
        if (typeof saved.removalEnabled === "boolean") {
          setRemovalEnabled(saved.removalEnabled);
        }
        setHistoryEnabled(saved.historyEnabled);
        setBatchPerformanceMode(saved.batchPerformanceMode ?? "standard");
        setStrength(saved.strength);
        setGraphicsBackgroundPolicy(saved.graphicsBackgroundPolicy);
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
        if (saved.savedBackgroundMode) {
          setSavedBackgroundMode(saved.savedBackgroundMode);
        }
        if (saved.savedBackgroundColor) {
          setSavedBackgroundColor(saved.savedBackgroundColor);
        }
        if (typeof saved.blurRadius === "number") {
          setBlurRadius(saved.blurRadius);
        }
      })
      .catch((error) => setNotice(messageFrom(error)))
      .finally(() => setPreferencesLoaded(true));
  }, []);

  useEffect(() => {
    void invoke<UserPreset[]>("load_user_presets")
      .then((presets) => setUserPresets(Array.isArray(presets) ? presets : []))
      .catch((error) => setNotice(messageFrom(error)));
  }, []);

  const refreshHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const snapshot = await invoke<WorkflowHistorySnapshot>(
        "load_workflow_history",
      );
      setHistorySnapshot(snapshot);
    } catch (error) {
      setNotice(messageFrom(error));
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshHistory();
  }, [refreshHistory]);

  useEffect(() => {
    if (!preferencesLoaded || !canPersistPreferences(preferences)) return;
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

  const currentPresetSettings = useCallback(
    (): UserPresetSettings => ({
      removalEnabled,
      engineId,
      strength,
      graphicsBackgroundPolicy,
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
      savedBackgroundMode:
        savedBackgroundMode === "image" ? "none" : savedBackgroundMode,
      savedBackgroundColor,
      blurRadius,
    }),
    [
      blurRadius,
      collisionPolicy,
      engineId,
      graphicsBackgroundPolicy,
      jpegBackground,
      jpegQuality,
      numberingEnabled,
      outputFormat,
      pngCompression,
      prefix,
      removalEnabled,
      resizeAspect,
      resizeEnabled,
      resizeHeight,
      resizeWidth,
      savedBackgroundColor,
      savedBackgroundMode,
      sequencePadding,
      sequenceStart,
      strength,
      suffix,
    ],
  );

  const applyPreset = useCallback(
    (preset: UserPreset) => {
      const settings = preset.settings;
      setRemovalEnabled(settings.removalEnabled ?? true);
      setEngineId(settings.engineId);
      setStrength(settings.strength);
      setGraphicsBackgroundPolicy(settings.graphicsBackgroundPolicy);
      setPrefix(settings.prefix);
      setSuffix(settings.suffix);
      setNumberingEnabled(settings.numberingEnabled);
      setSequenceStart(settings.sequenceStart);
      setSequencePadding(settings.sequencePadding);
      setCollisionPolicy(settings.collisionPolicy);
      setResizeEnabled(settings.resizeEnabled);
      setResizeWidth(settings.resizeWidth);
      setResizeHeight(settings.resizeHeight);
      setResizeAspect(settings.resizeAspect);
      setOutputFormat(settings.outputFormat);
      setPngCompression(settings.pngCompression);
      setJpegQuality(settings.jpegQuality);
      setJpegBackground(settings.jpegBackground);
      setSavedBackgroundMode(settings.savedBackgroundMode);
      setSavedBackgroundColor(settings.savedBackgroundColor);
      setBlurRadius(settings.blurRadius);
      setBackgroundImagePath(null);
      setSelectedPresetId(preset.id);
      setPresetName(preset.name);
      announce(`${preset.name} applied.`);
    },
    [announce],
  );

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
        if (
          progress.state === "failed" &&
          watchSourcedPaths.current.has(previous.path)
        ) {
          void invoke("report_watch_failure", {
            path: previous.path,
            reason: progress.error ?? "processing failed",
          }).catch(() => undefined);
        }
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
    if (!batchActive) return;
    const interval = globalThis.setInterval(
      () => setBatchClockMs(Date.now()),
      250,
    );
    return () => globalThis.clearInterval(interval);
  }, [batchActive]);

  const drainThumbnails = useCallback(() => {
    if (thumbnailWorkerActive.current || batchActiveRef.current) return;
    if (thumbnailQueue.current.length === 0) return;
    thumbnailWorkerActive.current = true;

    void (async () => {
      try {
        while (thumbnailQueue.current.length > 0 && !batchActiveRef.current) {
          const item = thumbnailQueue.current.shift();
          if (!item) continue;
          if (!queueItemsById.current.has(item.id)) continue;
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

  const enqueueThumbnails = useCallback(
    (newItems: QueueItem[]) => {
      if (!newItems.length) return;
      for (const item of newItems) {
        queueItemsById.current.set(item.id, item);
      }
      thumbnailQueue.current.push(...newItems);
      drainThumbnails();
    },
    [drainThumbnails],
  );

  useEffect(() => {
    if (!batchActive && thumbnailQueue.current.length > 0) {
      drainThumbnails();
    }
  }, [batchActive, drainThumbnails]);

  const addPaths = useCallback(
    async (
      paths: string[],
      options?: { autoStart?: boolean; watchSourced?: boolean },
    ): Promise<QueueItem[]> => {
      if (!paths.length || busyRef.current) return [];
      setNotice(null);
      try {
        const candidates = await invoke<ImageCandidate[]>("discover_paths", {
          paths,
          recursive: true,
        });
        const existingPaths = new Set(
          Array.from(queueItemsById.current.values(), (item) => item.path),
        );
        const added: QueueItem[] = [];
        for (const candidate of candidates) {
          if (existingPaths.has(candidate.path)) continue;
          existingPaths.add(candidate.path);
          added.push({
            ...candidate,
            id: crypto.randomUUID(),
            state: "queued" as const,
            progress: 0,
          });
        }
        if (options?.watchSourced) {
          for (const candidate of added) {
            watchSourcedPaths.current.add(candidate.path);
          }
        }
        if (added.length > 0) {
          setItems((current) => {
            const currentPaths = new Set(current.map((item) => item.path));
            const uniqueAdded = added.filter(
              (candidate) => !currentPaths.has(candidate.path),
            );
            return uniqueAdded.length ? [...current, ...uniqueAdded] : current;
          });
          enqueueThumbnails(added);
        }

        if (!candidates.length) {
          setNotice("No supported images were found in that selection.");
        } else if (!added.length) {
          setNotice(
            candidates.length === 1
              ? "That image is already in the queue."
              : "Those images are already in the queue.",
          );
        } else {
          announce(
            `${added.length} image${added.length === 1 ? "" : "s"} added to the queue.`,
          );
        }
        if (options?.autoStart && added.length && !busyRef.current) {
          void startBatchRef.current(added);
        }
        return added;
      } catch (error) {
        setNotice(messageFrom(error));
        return [];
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
      listen<WatchCandidateReady>("watch-candidate-ready", (event) => {
        if (watchPausedRef.current) return;
        if (busyRef.current) {
          if (!pendingWatchPaths.current.includes(event.payload.path)) {
            pendingWatchPaths.current.push(event.payload.path);
          }
          return;
        }
        void addPaths([event.payload.path], {
          autoStart: watchAutoProcessRef.current,
          watchSourced: true,
        });
      }),
      listen<WatchFolderStatus>("watch-folder-status", (event) =>
        setWatchStatus(event.payload),
      ),
      listen<string[]>("launch-paths-ready", (event) => {
        if (event.payload.length) {
          void addPaths(event.payload);
        }
      }),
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

  useEffect(() => {
    void invoke<WatchFoldersDocument>("load_watch_folders")
      .then((document) => {
        setWatchDocument(document);
        watchAutoProcessRef.current = document.autoProcess;
        watchPausedRef.current = document.paused;
      })
      .catch((error) => setNotice(messageFrom(error)));
    void invoke<ContextActionStatus>("context_action_status")
      .then(setContextActionStatus)
      .catch((error) => setNotice(messageFrom(error)));
    void invoke<string[]>("take_pending_launch_paths")
      .then((paths) => {
        if (paths.length) void addPaths(paths);
      })
      .catch(() => undefined);
  }, [addPaths]);

  useEffect(() => {
    if (watchDocument) {
      watchAutoProcessRef.current = watchDocument.autoProcess;
      watchPausedRef.current = watchDocument.paused;
    }
  }, [watchDocument]);

  useEffect(() => {
    if (busy || watchPausedRef.current || !pendingWatchPaths.current.length) {
      return;
    }
    const buffered = pendingWatchPaths.current.splice(0);
    void addPaths(buffered, {
      autoStart: watchAutoProcessRef.current,
      watchSourced: true,
    });
  }, [addPaths, busy, watchDocument]);

  const queued = items.filter(
    (item) => item.state !== "completed" && item.state !== "skipped",
  );
  const selectedCompletedItem = useMemo(
    () =>
      items.find(
        (item) => item.id === selectedQueueId && item.state === "completed",
      ),
    [items, selectedQueueId],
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
    if (removalEnabled && !selectedEngine) {
      throw new Error("Choose a removal engine before starting the batch.");
    }
    return buildImagePipeline({
      backgroundRemoval: removalEnabled
        ? {
            engineId: selectedEngine!.id,
            strength,
            graphicsBackgroundPolicy:
              selectedEngine!.kind === "graphicsMethod"
                ? graphicsBackgroundPolicy
                : "allMatching",
            graphicsMatteMode:
              selectedEngine!.kind === "graphicsMethod"
                ? "backgroundUnmixV3"
                : "legacyDistance",
          }
        : null,
      resize: resizeEnabled
        ? {
            width: Number(resizeWidth),
            height: Number(resizeHeight),
            aspectPolicy: resizeAspect,
          }
        : null,
      composite: (() => {
        const stage: CompositeStage | null =
          savedBackgroundMode === "none"
            ? null
            : savedBackgroundMode === "solid"
              ? {
                  kind: "solid",
                  options: {
                    color: hexToRgb(
                      savedBackgroundColor,
                      "saved background color",
                    ),
                  },
                }
              : savedBackgroundMode === "blurredSource"
                ? { kind: "blurredSource", options: { radius: blurRadius } }
                : backgroundImagePath
                  ? {
                      kind: "image",
                      options: {
                        path: backgroundImagePath,
                        fit: backgroundImageFit,
                      },
                    }
                  : null;
        if (savedBackgroundMode === "image" && stage === null) {
          throw new Error("Choose a local image for the saved background.");
        }
        return stage;
      })(),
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
    graphicsBackgroundPolicy,
    jpegBackground,
    jpegQuality,
    numberingEnabled,
    outputDirectory,
    outputFormat,
    prefix,
    pngCompression,
    removalEnabled,
    resizeAspect,
    resizeEnabled,
    resizeHeight,
    resizeWidth,
    selectedEngine,
    backgroundImageFit,
    backgroundImagePath,
    blurRadius,
    savedBackgroundColor,
    savedBackgroundMode,
    sequencePadding,
    sequenceStart,
    strength,
    suffix,
  ]);

  useEffect(() => {
    sizeEstimateRequest.current += 1;
    setSizeEstimate(null);
  }, [createPipeline, queueMembershipSignature, runnableQueueSignature]);

  useEffect(() => {
    setBatchResult(null);
  }, [createPipeline, queueMembershipSignature]);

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
        !batchActive
      ) {
        return recorded;
      }
      return recorded + Math.max(0, batchClockMs - item.stageObservedAtMs);
    },
    [activeItem, batchClockMs, batchActive],
  );
  const batchEtaMs = useMemo(() => {
    if (!batchActive) return null;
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
  }, [activeItem, elapsedForItem, items, batchActive]);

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

  pickImagesRef.current = pickImages;
  pickFolderRef.current = pickFolder;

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

  async function pickBackgroundImage() {
    try {
      const selection = await open({
        title: "Choose saved background image",
        multiple: false,
        directory: false,
        filters: [IMAGE_FILTER],
      });
      if (selection) setBackgroundImagePath(selection);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function saveCurrentPreset() {
    const name = presetName.trim();
    if (!name) {
      setNotice("Name the preset before saving it.");
      return;
    }
    if (name.length > 48) {
      setNotice("Preset names can be at most 48 characters.");
      return;
    }
    const existing = userPresets.find(
      (preset) => preset.id === selectedPresetId,
    );
    const preset: UserPreset = {
      version: 1,
      id: existing?.id ?? crypto.randomUUID(),
      name,
      settings: currentPresetSettings(),
    };
    try {
      const saved = await invoke<UserPreset[]>("save_user_preset", { preset });
      setUserPresets(saved);
      setSelectedPresetId(preset.id);
      setNotice(null);
      announce(`${name} saved locally.`);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function deleteSelectedPreset() {
    if (!selectedPresetId) return;
    try {
      const remaining = await invoke<UserPreset[]>("delete_user_preset", {
        id: selectedPresetId,
      });
      setUserPresets(remaining);
      setSelectedPresetId(null);
      setPresetName("");
      setNotice(null);
      announce("Preset removed.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function exportWorkflowHistory() {
    try {
      const destination = await saveDialog({
        title: "Export workflow history",
        defaultPath: `bg-destroyer-history-${new Date().toISOString().slice(0, 10)}.json`,
        filters: [{ name: "JSON", extensions: ["json"] }],
      });
      if (!destination) return;
      await invoke("export_workflow_history", { destination });
      setNotice(null);
      announce("Workflow history exported with its retained local paths.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function deleteHistoryRun(id: string) {
    if (historyDeleteArmedId !== id) {
      setHistoryDeleteArmedId(id);
      return;
    }
    try {
      const snapshot = await invoke<WorkflowHistorySnapshot>(
        "delete_workflow_history_run",
        { id },
      );
      setHistorySnapshot(snapshot);
      setHistoryDeleteArmedId(null);
      setNotice(null);
      announce("History run deleted.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function clearWorkflowHistory() {
    if (!historyClearArmed) {
      setHistoryClearArmed(true);
      return;
    }
    try {
      const snapshot = await invoke<WorkflowHistorySnapshot>(
        "clear_workflow_history",
      );
      setHistorySnapshot(snapshot);
      setHistoryClearArmed(false);
      setHistoryDeleteArmedId(null);
      setNotice(null);
      announce("Workflow history and its retained paths were cleared.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function rerunHistory(run: WorkflowHistoryRun) {
    if (busy) return;
    try {
      const preparation = await invoke<HistoryRerunPreparation>(
        "prepare_workflow_history_rerun",
        { id: run.id },
      );
      if (!preparation.ready) {
        const details = preparation.blockers
          .slice(0, 3)
          .map((blocker) => blocker.message)
          .join(" · ");
        const remaining = Math.max(0, preparation.blockers.length - 3);
        setNotice(
          `${details}${remaining ? ` · ${remaining} more blocker${remaining === 1 ? "" : "s"}` : ""}`,
        );
        return;
      }

      const nextVariantByPath = new Map<string, number>();
      for (const item of items) {
        nextVariantByPath.set(
          item.path,
          Math.max(
            nextVariantByPath.get(item.path) ?? 1,
            item.variantNumber ?? 1,
          ),
        );
      }
      const targets = preparation.candidates.map((candidate) => {
        const previous = nextVariantByPath.get(candidate.path);
        const variantNumber = previous === undefined ? undefined : previous + 1;
        nextVariantByPath.set(candidate.path, variantNumber ?? 1);
        return {
          ...candidate,
          id: crypto.randomUUID(),
          variantNumber,
          state: "queued" as const,
          progress: 0,
        };
      });
      if (!targets.length) {
        setNotice("The saved run contains no files to repeat.");
        return;
      }
      setItems((current) => [...current, ...targets]);
      setSelectedQueueId(targets[0].id);
      enqueueThumbnails(targets.slice(0, 40));
      setActiveWorkspacePanel(null);
      announce(
        `${targets.length} history target${targets.length === 1 ? "" : "s"} revalidated and queued with the saved settings.`,
      );
      void startBatch(targets, preparation.pipeline);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  function applyExactDimensionTemplate(width: string, height: string) {
    setResizeEnabled(true);
    setResizeWidth(width);
    setResizeHeight(height);
    setResizeAspect("fill");
    announce(`Exact ${width} by ${height} center-crop dimensions applied.`);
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

  async function startBatch(
    explicitTargets?: QueueItem[],
    pipelineOverride?: ImagePipeline,
  ) {
    const targets =
      explicitTargets ??
      items.filter(
        (item) => item.state !== "completed" && item.state !== "skipped",
      );
    if (!targets.length || busy || batchLaunchActive.current) return;
    let pipeline: ImagePipeline;
    try {
      pipeline = pipelineOverride ?? createPipeline();
    } catch (error) {
      setNotice(messageFrom(error));
      return;
    }
    const pipelineRemoval = pipeline.operations.backgroundRemoval;
    const batchEngine = pipelineRemoval
      ? engineCatalog?.engines.find(
          (engine) => engine.id === pipelineRemoval.engineId,
        )
      : null;
    if (pipelineRemoval && !batchEngine) {
      setNotice(
        `The saved removal engine '${pipelineRemoval.engineId}' is not available in this release.`,
      );
      return;
    }
    batchLaunchActive.current = true;
    setNotice(null);
    setBatchResult(null);
    setBatchPhase((current) =>
      reduceBatchScheduler(current, { type: "start" }),
    );
    const targetIds = new Set(targets.map((item) => item.id));
    setItems((current) =>
      current.map((item) =>
        targetIds.has(item.id)
          ? {
              ...item,
              state: "queued",
              progress: 0,
              stage: undefined,
              elapsedMs: undefined,
              stageObservedAtMs: undefined,
              error: undefined,
              pendingEngineLabel: batchEngine?.displayName ?? "Conversion only",
              pendingStrength: pipelineRemoval?.strength,
            }
          : item,
      ),
    );
    try {
      if (batchEngine?.requiresDownload && batchEngine.state !== "ready") {
        await installEngine(batchEngine);
      }
      let finishedSummary: BatchSummary | null = null;
      const summary = await invoke<BatchSummary>("process_batch", {
        requests: targets.map((item) => ({
          id: item.id,
          inputPath: item.path,
        })),
        pipeline,
        recordHistory: historyEnabled,
      });
      finishedSummary = summary;
      setBatchResult(summary);
      if (summary.historyRecordedId) void refreshHistory();
      if (summary.paused) {
        setNotice(
          "Batch paused after the current image. Remaining queue items stay queued.",
        );
        announce("Batch paused.");
      } else if (summary.failed) {
        setNotice(
          `${summary.failed} image${summary.failed === 1 ? "" : "s"} could not be processed.${summary.historyWarning ? ` ${summary.historyWarning}` : ""}`,
        );
      } else if (summary.skipped) {
        setNotice(
          `${summary.skipped} image${summary.skipped === 1 ? " was" : "s were"} skipped because the planned output already exists.${summary.historyWarning ? ` ${summary.historyWarning}` : ""}`,
        );
      } else if (summary.historyWarning) {
        setNotice(summary.historyWarning);
      }
      setBatchPhase((current) =>
        reduceBatchScheduler(current, {
          type: "batch_finished",
          paused: finishedSummary.paused,
          cancelled: finishedSummary.cancelled,
        }),
      );
    } catch (error) {
      setNotice(messageFrom(error));
      setItems((current) =>
        current.map((item) =>
          targetIds.has(item.id)
            ? {
                ...item,
                pendingEngineLabel: undefined,
                pendingStrength: undefined,
              }
            : item,
        ),
      );
      setBatchPhase((current) =>
        reduceBatchScheduler(current, {
          type: "batch_finished",
          paused: false,
          cancelled: 0,
        }),
      );
    } finally {
      batchLaunchActive.current = false;
    }
  }
  startBatchRef.current = startBatch;

  async function toggleWatchPaused() {
    if (!watchDocument) return;
    try {
      const document = await invoke<WatchFoldersDocument>("set_watch_paused", {
        paused: !watchDocument.paused,
      });
      setWatchDocument(document);
      watchPausedRef.current = document.paused;
      announce(
        document.paused ? "Watch folders paused." : "Watch folders resumed.",
      );
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function toggleWatchAutoProcess() {
    if (!watchDocument) return;
    const document = {
      ...watchDocument,
      autoProcess: !watchDocument.autoProcess,
    };
    try {
      const saved = await invoke<WatchFoldersDocument>("save_watch_folders", {
        document,
      });
      setWatchDocument(saved);
      watchAutoProcessRef.current = saved.autoProcess;
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function addWatchFolderRoot() {
    try {
      const selected = await open({
        title: "Add watch folder",
        directory: true,
        multiple: false,
      });
      if (!selected) return;
      const path = Array.isArray(selected) ? selected[0] : selected;
      const document = await invoke<WatchFoldersDocument>(
        "add_watch_folder_root",
        {
          path,
          recursive: true,
        },
      );
      setWatchDocument(document);
      announce("Watch folder added.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function clearWatchQuarantine() {
    try {
      const document = await invoke<WatchFoldersDocument>(
        "clear_watch_quarantine",
      );
      setWatchDocument(document);
      announce("Watch folder quarantine cleared.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  function updateBatchPerformanceMode(mode: BatchPerformanceMode) {
    setBatchPerformanceMode(mode);
    const nextPreferences: DesktopPreferences = {
      ...preferences,
      batchPerformanceMode: mode,
    };
    if (preferencesLoaded && canPersistPreferences(nextPreferences)) {
      void invoke("save_preferences", { preferences: nextPreferences }).catch(
        (error) => setNotice(messageFrom(error)),
      );
    }
  }

  async function removeWatchFolderRoot(rootId: string) {
    try {
      const document = await invoke<WatchFoldersDocument>(
        "remove_watch_folder_root",
        { rootId },
      );
      setWatchDocument(document);
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function installContextActions() {
    try {
      const status = await invoke<ContextActionStatus>(
        "install_context_actions",
      );
      setContextActionStatus(status);
      announce("Open with integration installed.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function removeContextActions() {
    try {
      const status = await invoke<ContextActionStatus>(
        "remove_context_actions",
      );
      setContextActionStatus(status);
      announce("Open with integration removed.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function checkForUpdates() {
    if (updateChecking) {
      return;
    }
    setUpdateChecking(true);
    setUpdateCheck(null);
    try {
      const result = await invoke<UpdateCheckResult>("check_for_updates");
      setUpdateCheck(result);
      switch (result.status) {
        case "upToDate":
          announce("You already have the latest published release.");
          break;
        case "upgradeAvailable":
          announce("A newer signed release is available.");
          break;
        case "downgradeOffered":
          announce("The published manifest is older than this installation.");
          break;
        case "error":
          announce(result.error ?? "Update check failed.");
          break;
        default: {
          const unexpected: never = result.status;
          throw new Error(`Unexpected update status: ${unexpected}`);
        }
      }
    } catch (error) {
      setNotice(messageFrom(error));
    } finally {
      setUpdateChecking(false);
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
        removalEnabled &&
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

  async function pauseBatch() {
    try {
      setBatchPhase((current) =>
        reduceBatchScheduler(current, { type: "pause_requested" }),
      );
      await invoke("pause_batch");
      setNotice(
        "Pause requested — the current image will finish before the queue stops.",
      );
      announce("Pause requested.");
    } catch (error) {
      setNotice(messageFrom(error));
    }
  }

  async function cancel() {
    try {
      setBatchPhase((current) =>
        reduceBatchScheduler(current, { type: "stop_requested" }),
      );
      await invoke("cancel_batch");
      setNotice("Stop requested — cancelling active inference…");
      announce("Stop requested.");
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

  function clearCompletedItems() {
    const completedIds = new Set(
      items.filter((item) => item.state === "completed").map((item) => item.id),
    );
    if (!completedIds.size) return;
    thumbnailQueue.current = thumbnailQueue.current.filter(
      (item) => !completedIds.has(item.id),
    );
    setItems((current) => current.filter((item) => !completedIds.has(item.id)));
    announce(
      `Cleared ${completedIds.size} completed image${completedIds.size === 1 ? "" : "s"}.`,
    );
  }

  function retryNonCompletedItems() {
    const retryable = items.filter(
      (item) =>
        item.state === "failed" ||
        item.state === "cancelled" ||
        item.state === "skipped",
    );
    if (!retryable.length) return;
    const retryIds = new Set(retryable.map((item) => item.id));
    setItems((current) =>
      current.map((item) =>
        retryIds.has(item.id)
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
    announce(
      `${retryable.length} image${retryable.length === 1 ? "" : "s"} queued for retry.`,
    );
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
    if (item) {
      announce(
        item.state === "completed"
          ? `${item.name} queued for a new variant.`
          : `${item.name} queued for retry.`,
      );
    }
  }

  function runVariant(item: QueueItem) {
    if (
      busy ||
      (item.state !== "completed" &&
        !canInspectResult(item.state, item.outputPath))
    ) {
      return;
    }
    try {
      createPipeline();
    } catch (error) {
      setNotice(messageFrom(error));
      return;
    }
    const previousVariants = items.filter(
      (candidate) => candidate.path === item.path,
    );
    const variantNumber =
      Math.max(
        1,
        ...previousVariants.map((candidate) => candidate.variantNumber ?? 1),
      ) + 1;
    const variant: QueueItem = {
      id: crypto.randomUUID(),
      path: item.path,
      name: item.name,
      sizeBytes: item.sizeBytes,
      preview: item.preview,
      variantNumber,
      state: "queued",
      progress: 0,
    };
    setItems((current) => [...current, variant]);
    setSelectedQueueId(variant.id);
    announce(`${item.name}, variant ${variantNumber}, is running.`);
    void startBatch([variant]);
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
          if (item.state === "completed") runVariant(item);
          else resetItem(item.id);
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
    closeInspector();
    try {
      createPipeline();
    } catch (error) {
      setNotice(messageFrom(error));
      return;
    }
    runVariant(item);
    setNotice(
      `${item.name} is running as a distinct new variant with the current settings.`,
    );
  }

  function openWorkspacePanel(panel: WorkspacePanel) {
    setEnginePickerOpen(false);
    setActiveWorkspacePanel(panel);
  }

  function toggleWorkspacePanel(panel: WorkspacePanel) {
    setEnginePickerOpen(false);
    setHistoryClearArmed(false);
    setHistoryDeleteArmedId(null);
    if (panel === "history" && activeWorkspacePanel !== "history") {
      void refreshHistory();
    }
    setActiveWorkspacePanel((current) => (current === panel ? null : panel));
  }

  useEffect(() => {
    if (typeof globalThis.addEventListener !== "function") return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (inspectorOpenRef.current) return;
      const target = event.target;
      if (
        typeof HTMLElement !== "undefined" &&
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
        if (event.shiftKey) void pickFolderRef.current();
        else void pickImagesRef.current();
      }
      if (event.key === "Enter" && !busyRef.current) {
        event.preventDefault();
        void startBatchRef.current();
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
  const inspectedOutputMeta =
    inspectedItem?.outputFormat &&
    inspectedItem.outputWidth &&
    inspectedItem.outputHeight &&
    inspectedItem.outputSizeBytes !== undefined
      ? `${resultFormatLabel(inspectedItem.outputFormat)} · ${inspectedItem.outputWidth}×${inspectedItem.outputHeight} · ${formatBytes(inspectedItem.outputSizeBytes)}`
      : undefined;
  const activeWatchRoots =
    watchStatus?.activeRoots ??
    watchDocument?.roots.filter((root) => root.enabled).length ??
    0;
  const watchActive = Boolean(
    watchDocument && !watchDocument.paused && activeWatchRoots > 0,
  );
  const queueSubtitleParts = items.length
    ? [
        `${items.length} TARGET${items.length === 1 ? "" : "S"}`,
        completedCount > 0 ? `${completedCount} SAVED` : null,
        failedCount > 0 ? `${failedCount} FAILED` : null,
        skippedCount > 0 ? `${skippedCount} SKIPPED` : null,
      ].filter(Boolean)
    : ["READY FOR TARGETS"];
  const batchSummaryLabel = batchActive
    ? batchPhase === "pausing"
      ? "Pausing"
      : batchPhase === "stopping"
        ? "Stopping"
        : "Running"
    : batchPhase === "paused"
      ? "Paused"
      : completedCount === items.length && items.length > 0
        ? "Complete"
        : failedCount > 0
          ? "Needs review"
          : cancelledCount > 0 || skippedCount > 0
            ? "Finished"
            : "Ready";
  const canLaunchBatch =
    queued.length > 0 && !busy && (!removalEnabled || Boolean(selectedEngine));

  return (
    <>
      <div
        className={`app-shell ${workspacePanelOpen ? "workspace-panel-open" : ""} ${outputPanelOpen ? "output-open" : ""} ${historyPanelOpen ? "history-open" : ""} ${systemPanelOpen ? "system-open" : ""}`}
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
            className="history-command"
            aria-expanded={historyPanelOpen}
            aria-controls="history-controls"
            onClick={() => toggleWorkspacePanel("history")}
            data-tooltip="Local workflow history, export, and exact re-run"
          >
            <HistoryIcon size={14} aria-hidden="true" />
            <span>HISTORY</span>
            <strong>{historySnapshot?.runs.length ?? 0}</strong>
            <ChevronRight size={15} />
          </button>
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
          <button
            className={`system-command${watchActive ? " is-watching" : ""}`}
            aria-expanded={systemPanelOpen}
            aria-controls="system-controls"
            onClick={() => toggleWorkspacePanel("system")}
            data-tooltip="Watch folders, batch throughput, OS integration, and updates"
          >
            <Settings2 size={14} aria-hidden="true" />
            <span>SYSTEM</span>
            <strong>
              {watchActive
                ? `WATCH ${activeWatchRoots}`
                : batchPerformanceMode === "performance"
                  ? "PERF"
                  : appVersion
                    ? `v${appVersion.version}`
                    : "TOOLS"}
            </strong>
            <ChevronRight size={15} />
          </button>
          <span
            className="local-indicator"
            aria-label="All processing runs locally"
            data-tooltip="All processing runs locally"
          >
            <ShieldCheck size={17} />
          </span>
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
                  <p>{queueSubtitleParts.join(" · ")}</p>
                </div>
                {items.length > 0 && !busy && (
                  <div className="queue-header-actions">
                    {(failedCount > 0 ||
                      cancelledCount > 0 ||
                      skippedCount > 0) && (
                      <button
                        className="text-button"
                        onClick={retryNonCompletedItems}
                        data-tooltip="Queue failed, skipped, and cancelled items for retry"
                      >
                        <RotateCcw size={13} /> RETRY
                      </button>
                    )}
                    {completedCount > 0 && completedCount < items.length && (
                      <button
                        className="text-button"
                        onClick={clearCompletedItems}
                        data-tooltip="Remove completed items from the queue"
                      >
                        <Check size={13} /> CLEAR DONE
                      </button>
                    )}
                    <button
                      className="text-button danger"
                      onClick={clearItems}
                      data-tooltip="Clear every queued image"
                    >
                      <Trash2 size={15} /> CLEAR
                    </button>
                  </div>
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
                    Delete to remove the selected image, R to run a new variant
                    of a completed image or retry failed work, and Enter to
                    inspect a completed output.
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
                        aria-label={`${item.name}${item.variantNumber ? `, variant ${item.variantNumber}` : ""}, ${stateLabel(item.state)}`}
                        tabIndex={selected ? 0 : -1}
                        ref={(element) => {
                          if (element)
                            queueItemRefs.current.set(item.id, element);
                          else queueItemRefs.current.delete(item.id);
                        }}
                        onClick={() => setSelectedQueueId(item.id)}
                        onDoubleClick={() => {
                          if (canInspectResult(item.state, item.outputPath)) {
                            void openInspector(item);
                          }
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
                            {item.variantNumber && (
                              <span className="variant-badge">
                                V{item.variantNumber}
                              </span>
                            )}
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
                          {item.state === "completed" && (
                            <button
                              aria-label={`Run a new variant of ${item.name}`}
                              data-tooltip="Run a distinct new variant with current settings (R)"
                              disabled={busy}
                              onClick={() => runVariant(item)}
                            >
                              <RotateCcw size={16} />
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
              <div
                className="destroy-rail-heading"
                aria-label="Destroy controls"
              >
                <Crosshair size={21} aria-hidden="true" />
                <div>
                  <span>BG DESTROYER</span>
                  <strong>9000</strong>
                </div>
                <small>CONTROL RAIL</small>
              </div>
              <section className="settings-card model-card engine-card">
                <fieldset className="engine-type-fieldset">
                  <legend>TARGET TYPE</legend>
                  <div className="engine-type-choices">
                    <button
                      type="button"
                      aria-pressed={
                        removalEnabled && selectedEngine?.kind === "aiModel"
                      }
                      disabled={busy || !photoEngine}
                      onClick={() => {
                        setRemovalEnabled(true);
                        if (photoEngine) setEngineId(photoEngine.id);
                        setDownload(null);
                        setEnginePickerOpen(false);
                      }}
                    >
                      <strong>PHOTO / PRODUCT</strong>
                      <small>People, products, and real photos</small>
                    </button>
                    <button
                      type="button"
                      aria-pressed={
                        removalEnabled &&
                        selectedEngine?.kind === "graphicsMethod"
                      }
                      disabled={busy || !graphicsEngine}
                      onClick={() => {
                        setRemovalEnabled(true);
                        if (graphicsEngine) setEngineId(graphicsEngine.id);
                        setDownload(null);
                        setEnginePickerOpen(false);
                      }}
                    >
                      <strong>LOGO / TEXT</strong>
                      <small>Marks on smooth backgrounds</small>
                    </button>
                    <button
                      type="button"
                      aria-pressed={!removalEnabled}
                      disabled={busy}
                      onClick={() => {
                        setRemovalEnabled(false);
                        setDownload(null);
                        setEnginePickerOpen(false);
                      }}
                    >
                      <strong>FORMAT / RESIZE</strong>
                      <small>Convert, resize, or backdrop only</small>
                    </button>
                  </div>
                </fieldset>

                {removalEnabled ? (
                  <>
                    <div
                      className="engine-picker"
                      onBlur={(event) => {
                        if (
                          !event.currentTarget.contains(event.relatedTarget)
                        ) {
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
                        <span
                          className="engine-picker-reticle"
                          aria-hidden="true"
                        >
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

                    {selectedEngine?.kind === "graphicsMethod" && (
                      <fieldset className="graphics-policy-fieldset">
                        <legend>MATCHED COLOR</legend>
                        <div className="graphics-policy-choices">
                          <button
                            type="button"
                            aria-pressed={
                              graphicsBackgroundPolicy === "edgeConnected"
                            }
                            disabled={busy}
                            data-tooltip="Keep background-colored lettering and fills enclosed by contrasting artwork"
                            onClick={() =>
                              setGraphicsBackgroundPolicy("edgeConnected")
                            }
                          >
                            PROTECT ENCLOSED
                          </button>
                          <button
                            type="button"
                            aria-pressed={
                              graphicsBackgroundPolicy === "allMatching"
                            }
                            disabled={busy}
                            data-tooltip="Remove every pixel matching the estimated border background"
                            onClick={() =>
                              setGraphicsBackgroundPolicy("allMatching")
                            }
                          >
                            REMOVE ALL
                          </button>
                        </div>
                      </fieldset>
                    )}

                    <div className="strength-heading">
                      <label className="field-label" htmlFor="removal-strength">
                        STRENGTH
                      </label>
                      <div className="strength-readout">
                        {strength !== 50 && (
                          <button
                            type="button"
                            className="strength-reset-button"
                            disabled={busy}
                            onClick={() => setStrength(50)}
                          >
                            RESET 50%
                          </button>
                        )}
                        <output htmlFor="removal-strength">
                          {strength}% ·{" "}
                          {strength === 50
                            ? "standard"
                            : strength < 50
                              ? "gentler"
                              : "stronger"}
                        </output>
                      </div>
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
                      onChange={(event) =>
                        setStrength(Number(event.target.value))
                      }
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
                    ) : selectedEngine.requiresDownload &&
                      selectedEngine.state === "ready" ? (
                      <div className="model-ready">
                        <ShieldCheck size={14} aria-hidden="true" />
                        <span>
                          Checksum-verified locally · ready offline (
                          {formatBytes(selectedEngine.sizeBytes)})
                        </span>
                      </div>
                    ) : null}
                    {selectedEngine?.sourceUrl && (
                      <button
                        className="source-link"
                        onClick={() =>
                          void openUrl(selectedEngine.sourceUrl!).catch(
                            (error) => setNotice(messageFrom(error)),
                          )
                        }
                      >
                        {selectedEngine.license} model source{" "}
                        <ExternalLink size={12} />
                      </button>
                    )}
                  </>
                ) : (
                  <div className="pipeline-bypass-card">
                    <div className="pipeline-bypass-heading">
                      <Layers size={16} aria-hidden="true" />
                      <div>
                        <span>MODEL-FREE PIPELINE</span>
                        <strong>FORMAT · RESIZE · COMPOSITE</strong>
                      </div>
                    </div>
                    <p>
                      Runs EXIF-aware decode, optional scene-linear Lanczos-3
                      resize, optional saved backdrop, and atomic encoding with
                      no AI model or network access.
                    </p>
                  </div>
                )}
                {selectedCompletedItem && (
                  <section
                    className="variant-card"
                    aria-label="Variant workflow"
                  >
                    <span>VARIANT TARGET</span>
                    <strong title={selectedCompletedItem.path}>
                      {selectedCompletedItem.name}
                      {selectedCompletedItem.variantNumber
                        ? ` · V${selectedCompletedItem.variantNumber}`
                        : ""}
                    </strong>
                    <small>CURRENT SETTINGS → DISTINCT NEW OUTPUT</small>
                    <button
                      className="button variant-button"
                      disabled={busy}
                      onClick={() => runVariant(selectedCompletedItem)}
                    >
                      <RotateCcw size={15} /> RUN NEW VARIANT
                    </button>
                  </section>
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
                    {outputFormatLabel(outputFormat)}
                    {resizeEnabled
                      ? ` · ${resizeWidth}×${resizeHeight}`
                      : ""} ·{" "}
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

                  <fieldset className="settings-fieldset preset-fieldset">
                    <legend>Workflow presets</legend>
                    <label className="field-label" htmlFor="user-preset">
                      Saved preset
                    </label>
                    <select
                      id="user-preset"
                      className="select-input"
                      value={selectedPresetId ?? ""}
                      disabled={busy}
                      onChange={(event) => {
                        const preset = userPresets.find(
                          (candidate) => candidate.id === event.target.value,
                        );
                        if (preset) applyPreset(preset);
                        else {
                          setSelectedPresetId(null);
                          setPresetName("");
                        }
                      }}
                    >
                      <option value="">Choose saved preset…</option>
                      {userPresets.map((preset) => (
                        <option value={preset.id} key={preset.id}>
                          {preset.name}
                        </option>
                      ))}
                    </select>
                    <div className="preset-save-row">
                      <input
                        className="text-input"
                        aria-label="Preset name"
                        placeholder="Preset name"
                        value={presetName}
                        maxLength={48}
                        disabled={busy}
                        onChange={(event) => setPresetName(event.target.value)}
                      />
                      <button
                        className="button secondary"
                        type="button"
                        disabled={busy}
                        onClick={() => void saveCurrentPreset()}
                      >
                        {selectedPresetId ? "UPDATE" : "SAVE"}
                      </button>
                      {selectedPresetId && (
                        <button
                          className="icon-button danger"
                          type="button"
                          aria-label="Delete selected preset"
                          data-tooltip="Delete selected preset"
                          disabled={busy}
                          onClick={() => void deleteSelectedPreset()}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                    <div
                      className="preset-template-row"
                      aria-label="Exact size templates"
                    >
                      {EXACT_DIMENSION_TEMPLATES.map((template) => (
                        <button
                          className="text-button"
                          type="button"
                          key={template.label}
                          disabled={busy}
                          onClick={() =>
                            applyExactDimensionTemplate(
                              template.width,
                              template.height,
                            )
                          }
                        >
                          {template.label}
                        </button>
                      ))}
                    </div>
                    <p className="field-help">
                      Presets are explicit local, versioned bundles. They never
                      store folders, queued files, or custom background image
                      paths. Exact-size templates use center crop; no platform
                      branding is implied.
                    </p>
                  </fieldset>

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

                  <fieldset className="settings-fieldset saved-background-fieldset">
                    <legend>Saved background</legend>
                    <label className="check-row">
                      <input
                        type="radio"
                        name="saved-background"
                        checked={savedBackgroundMode === "none"}
                        disabled={busy}
                        onChange={() => setSavedBackgroundMode("none")}
                      />
                      <span>
                        <strong>Keep transparency</strong>
                        <small>Alpha-capable formats retain the cutout.</small>
                      </span>
                    </label>
                    <label className="check-row">
                      <input
                        type="radio"
                        name="saved-background"
                        checked={savedBackgroundMode === "solid"}
                        disabled={busy}
                        onChange={() => setSavedBackgroundMode("solid")}
                      />
                      <span>
                        <strong>Solid color</strong>
                        <small>
                          Linear-light composite saved as opaque pixels.
                        </small>
                      </span>
                    </label>
                    {savedBackgroundMode === "solid" && (
                      <div className="color-input-row">
                        <input
                          aria-label="Saved background color"
                          type="color"
                          value={savedBackgroundColor}
                          disabled={busy}
                          onChange={(event) =>
                            setSavedBackgroundColor(event.target.value)
                          }
                        />
                        <code>{savedBackgroundColor.toUpperCase()}</code>
                      </div>
                    )}
                    <label className="check-row">
                      <input
                        type="radio"
                        name="saved-background"
                        checked={savedBackgroundMode === "blurredSource"}
                        disabled={busy}
                        onChange={() => setSavedBackgroundMode("blurredSource")}
                      />
                      <span>
                        <strong>Blurred source</strong>
                        <small>
                          Uses the oriented original, behind the cutout.
                        </small>
                      </span>
                    </label>
                    {savedBackgroundMode === "blurredSource" && (
                      <div className="strength-heading">
                        <label className="field-label" htmlFor="blur-radius">
                          Blur strength
                        </label>
                        <output htmlFor="blur-radius">{blurRadius}</output>
                        <input
                          id="blur-radius"
                          className="strength-range"
                          type="range"
                          min="1"
                          max="64"
                          step="1"
                          value={blurRadius}
                          disabled={busy}
                          onChange={(event) =>
                            setBlurRadius(Number(event.target.value))
                          }
                        />
                      </div>
                    )}
                    <label className="check-row">
                      <input
                        type="radio"
                        name="saved-background"
                        checked={savedBackgroundMode === "image"}
                        disabled={busy}
                        onChange={() => setSavedBackgroundMode("image")}
                      />
                      <span>
                        <strong>Custom image</strong>
                        <small>
                          Second image stays local and is never overwritten.
                        </small>
                      </span>
                    </label>
                    {savedBackgroundMode === "image" && (
                      <>
                        <button
                          className="path-picker"
                          type="button"
                          onClick={() => void pickBackgroundImage()}
                          disabled={busy}
                          aria-label={`Choose custom background image. Current image: ${backgroundImagePath ?? "none"}`}
                        >
                          <ImagePlus size={17} />
                          <span>
                            {backgroundImagePath
                              ? compactPath(backgroundImagePath, 28)
                              : "Choose background image"}
                          </span>
                          <ChevronRight size={15} />
                        </button>
                        <label
                          className="field-label"
                          htmlFor="background-image-fit"
                        >
                          Image fit
                        </label>
                        <select
                          id="background-image-fit"
                          className="select-input"
                          value={backgroundImageFit}
                          disabled={busy}
                          onChange={(event) =>
                            setBackgroundImageFit(
                              event.target.value as CompositeImageFit,
                            )
                          }
                        >
                          <option value="cover">Cover · center crop</option>
                          <option value="stretch">Stretch · exact size</option>
                        </select>
                      </>
                    )}
                    <p className="field-help prominent">
                      A saved background makes every output opaque, including
                      PNG, WebP, BMP, and TIFF. The result inspector shows the
                      exact decoded saved file; checker and color buttons there
                      remain view-only.
                    </p>
                  </fieldset>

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
                        {savedBackgroundMode === "none"
                          ? "JPEG has no alpha. The saved pixels are explicitly composited over this color in linear light; quality 100 is still lossy."
                          : "The selected saved background is already opaque, so this JPEG matte has no visible effect. Quality 100 is still lossy."}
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

              <section
                id="history-controls"
                className="settings-card output-drawer history-drawer"
                hidden={!historyPanelOpen}
                role="region"
                aria-label="Workflow history"
              >
                <div className="output-drawer-heading history-drawer-heading">
                  <div>
                    <span>LOCAL WORKFLOW HISTORY</span>
                    <h2>
                      {historyEnabled ? "RECORDING ARMED" : "RECORDING OFF"}
                    </h2>
                  </div>
                  <button
                    className="icon-button"
                    aria-label="Close workflow history"
                    onClick={() => setActiveWorkspacePanel(null)}
                    data-tooltip="Close history (Escape)"
                  >
                    <X size={18} />
                  </button>
                </div>
                <div className="output-drawer-scroll history-drawer-scroll">
                  <section className="history-policy-card">
                    <label className="check-row history-opt-in">
                      <input
                        id="history-enabled"
                        type="checkbox"
                        checked={historyEnabled}
                        disabled={busy}
                        onChange={(event) => {
                          setHistoryEnabled(event.target.checked);
                          announce(
                            event.target.checked
                              ? "Workflow history enabled. Future runs will retain local paths and settings."
                              : "Workflow history paused. Existing records remain until cleared or expired.",
                          );
                        }}
                      />
                      <span>
                        <strong>KEEP WORKFLOW HISTORY</strong>
                        <small>
                          Exact paths, settings, results, and byte facts.
                        </small>
                      </span>
                    </label>
                    <p>
                      {historyEnabled
                        ? "Future terminal batches are retained locally. No image pixels or thumbnails are copied."
                        : historySnapshot?.runs.length
                          ? "New recording is paused. Existing path-bearing records remain below until deleted or expired."
                          : "No input paths are retained unless you enable this switch."}
                    </p>
                    <div className="history-retention-grid">
                      <span>
                        <small>RETENTION</small>
                        <strong>
                          {historySnapshot?.retentionDays ?? 30} DAYS
                        </strong>
                      </span>
                      <span>
                        <small>RUN LIMIT</small>
                        <strong>{historySnapshot?.maximumRuns ?? 100}</strong>
                      </span>
                      <span>
                        <small>LEDGER SIZE</small>
                        <strong>
                          {formatBytes(historySnapshot?.documentBytes ?? 0)}
                        </strong>
                      </span>
                    </div>
                    <div className="history-actions">
                      <button
                        className="button secondary"
                        type="button"
                        disabled={busy || !(historySnapshot?.runs.length ?? 0)}
                        onClick={() => void exportWorkflowHistory()}
                      >
                        <FileDown size={15} /> EXPORT JSON
                      </button>
                      <button
                        className={`button secondary ${historyClearArmed ? "danger-confirm" : ""}`}
                        type="button"
                        disabled={busy || !(historySnapshot?.runs.length ?? 0)}
                        onClick={() => void clearWorkflowHistory()}
                      >
                        <Trash2 size={15} />
                        {historyClearArmed ? "CONFIRM CLEAR" : "CLEAR ALL"}
                      </button>
                    </div>
                    {historyClearArmed && (
                      <button
                        className="text-button history-cancel-confirm"
                        type="button"
                        onClick={() => setHistoryClearArmed(false)}
                      >
                        CANCEL CLEAR
                      </button>
                    )}
                  </section>

                  {historyLoading && !historySnapshot ? (
                    <div className="history-empty">
                      <LoaderCircle size={20} className="spin" />
                      <strong>LOADING LOCAL LEDGER</strong>
                    </div>
                  ) : !historySnapshot?.runs.length ? (
                    <div className="history-empty">
                      <HistoryIcon size={24} />
                      <strong>NO RETAINED RUNS</strong>
                      <span>
                        Completed, failed, skipped, and cancelled files appear
                        here only after opt-in.
                      </span>
                    </div>
                  ) : (
                    <div className="history-list">
                      {historySnapshot.runs.map((run) => {
                        const removal =
                          run.pipeline.operations.backgroundRemoval;
                        const engineLabel = run.engine.displayName;
                        return (
                          <article className="history-run" key={run.id}>
                            <div className="history-run-heading">
                              <div>
                                <time
                                  dateTime={new Date(
                                    run.finishedAtUnixMs,
                                  ).toISOString()}
                                >
                                  {historyTime(run.finishedAtUnixMs)}
                                </time>
                                <strong>
                                  {engineLabel}
                                  {removal ? ` · ${removal.strength}%` : ""}
                                </strong>
                              </div>
                              <span>{run.results.length} FILES</span>
                            </div>
                            <p className="history-run-settings">
                              {describeSavedOutput(run.pipeline)}
                              {run.engine.kind === "aiModel" && (
                                <span
                                  title={`SHA-256 ${run.engine.modelSha256}`}
                                >
                                  MODEL {run.engine.modelVersion} · SHA{" "}
                                  {run.engine.modelSha256?.slice(0, 10)}…
                                </span>
                              )}
                            </p>
                            <div className="history-run-facts">
                              <span className="completed">
                                {run.completed} SAVED
                              </span>
                              {run.skipped > 0 && (
                                <span>{run.skipped} SKIPPED</span>
                              )}
                              {run.failed > 0 && (
                                <span className="failed">
                                  {run.failed} FAILED
                                </span>
                              )}
                              {run.cancelled > 0 && (
                                <span>{run.cancelled} CANCELLED</span>
                              )}
                            </div>
                            <div className="history-storage-facts">
                              <strong>
                                {formatBytes(run.generatedStorageBytes)} OUTPUTS
                              </strong>
                              <span>{historyDeltaLabel(run)}</span>
                            </div>
                            <details className="history-files">
                              <summary>PER-FILE RESULTS</summary>
                              <div>
                                {run.results.map((result) => (
                                  <div
                                    className={`history-file state-${result.state}`}
                                    key={result.requestId}
                                  >
                                    <div>
                                      <strong title={result.inputPath}>
                                        {result.inputName}
                                      </strong>
                                      <span title={result.inputPath}>
                                        {compactPath(result.inputPath, 42)}
                                      </span>
                                    </div>
                                    <span>{stateLabel(result.state)}</span>
                                    {result.output && (
                                      <small title={result.output.path}>
                                        {result.output.format.toUpperCase()} ·{" "}
                                        {result.output.width}×
                                        {result.output.height} ·{" "}
                                        {formatBytes(result.output.sizeBytes)}
                                      </small>
                                    )}
                                    {result.error && (
                                      <small className="history-file-error">
                                        {result.error}
                                      </small>
                                    )}
                                  </div>
                                ))}
                              </div>
                            </details>
                            <div className="history-run-actions">
                              <button
                                className="button history-rerun"
                                type="button"
                                disabled={busy}
                                onClick={() => void rerunHistory(run)}
                              >
                                <RotateCcw size={15} /> RE-RUN EXACT
                              </button>
                              <button
                                className={`button secondary ${historyDeleteArmedId === run.id ? "danger-confirm" : ""}`}
                                type="button"
                                disabled={busy}
                                onClick={() => void deleteHistoryRun(run.id)}
                              >
                                <Trash2 size={14} />
                                {historyDeleteArmedId === run.id
                                  ? "CONFIRM"
                                  : "DELETE"}
                              </button>
                              {historyDeleteArmedId === run.id && (
                                <button
                                  className="text-button"
                                  type="button"
                                  onClick={() => setHistoryDeleteArmedId(null)}
                                >
                                  CANCEL
                                </button>
                              )}
                            </div>
                          </article>
                        );
                      })}
                    </div>
                  )}
                </div>
              </section>

              <section
                id="system-controls"
                className="settings-card output-drawer system-drawer"
                hidden={!systemPanelOpen}
                role="region"
                aria-label="System tools and automation"
              >
                <div className="output-drawer-heading system-drawer-heading">
                  <div>
                    <span>SYSTEM &amp; AUTOMATION</span>
                    <h2>
                      {watchActive
                        ? `WATCHING ${activeWatchRoots} FOLDER${activeWatchRoots === 1 ? "" : "S"}`
                        : batchPerformanceMode === "performance"
                          ? "PERFORMANCE MODE"
                          : "LOCAL TOOLS"}
                    </h2>
                  </div>
                  <button
                    className="icon-button"
                    aria-label="Close system controls"
                    onClick={() => setActiveWorkspacePanel(null)}
                    data-tooltip="Close system panel (Escape)"
                  >
                    <X size={18} />
                  </button>
                </div>
                <div className="output-drawer-scroll system-drawer-scroll">
                  <fieldset className="settings-fieldset system-card batch-performance-fieldset">
                    <legend>Batch throughput</legend>
                    <p className="watch-help">
                      Standard processes one image at a time for the lowest
                      memory use. Performance overlaps decode and encode for
                      conversion-only and Graphics &amp; Text batches; AI
                      removal still runs one image at a time.
                    </p>
                    <div className="throughput-choices" role="radiogroup">
                      <label
                        className={`radio-card${batchPerformanceMode === "standard" ? " is-selected" : ""}`}
                      >
                        <input
                          type="radio"
                          name="batch-performance-mode"
                          value="standard"
                          checked={batchPerformanceMode === "standard"}
                          disabled={busy}
                          onChange={() =>
                            updateBatchPerformanceMode("standard")
                          }
                        />
                        <span>
                          <strong>Standard</strong>
                          <small>Sequential · lowest memory</small>
                        </span>
                      </label>
                      <label
                        className={`radio-card${batchPerformanceMode === "performance" ? " is-selected" : ""}`}
                      >
                        <input
                          type="radio"
                          name="batch-performance-mode"
                          value="performance"
                          checked={batchPerformanceMode === "performance"}
                          disabled={busy}
                          onChange={() =>
                            updateBatchPerformanceMode("performance")
                          }
                        />
                        <span>
                          <strong>Performance</strong>
                          <small>2× IO overlap for format &amp; graphics</small>
                        </span>
                      </label>
                    </div>
                  </fieldset>

                  <fieldset className="settings-fieldset system-card watch-fieldset">
                    <legend>Watch folders</legend>
                    <p className="watch-help">
                      Monitor folders while the app is open. Processing never
                      runs hidden in the background.
                    </p>
                    <div className="watch-controls">
                      <button
                        type="button"
                        className="button secondary system-action-button"
                        disabled={busy || !watchDocument}
                        aria-pressed={
                          watchDocument ? !watchDocument.paused : false
                        }
                        onClick={() => void toggleWatchPaused()}
                      >
                        {watchDocument?.paused ? (
                          <>
                            <Play size={14} /> Resume watching
                          </>
                        ) : (
                          <>
                            <CircleStop size={14} /> Pause watching
                          </>
                        )}
                      </button>
                      <button
                        type="button"
                        className="button secondary system-action-button"
                        disabled={busy}
                        onClick={() => void addWatchFolderRoot()}
                      >
                        <FolderOpen size={14} /> Add watch folder
                      </button>
                    </div>
                    <label className="check-row watch-toggle-row">
                      <input
                        type="checkbox"
                        checked={watchDocument?.autoProcess ?? false}
                        disabled={
                          busy || !watchDocument || watchDocument.paused
                        }
                        onChange={() => void toggleWatchAutoProcess()}
                      />
                      <span>
                        <strong>Auto-process stable files</strong>
                        <small>
                          Queues and runs newly settled images automatically.
                        </small>
                      </span>
                    </label>
                    <div className="watch-status" aria-live="polite">
                      <span>
                        {activeWatchRoots} active root
                        {activeWatchRoots === 1 ? "" : "s"}
                      </span>
                      {(watchStatus?.quarantinedCount ??
                        watchDocument?.quarantined.length ??
                        0) > 0 && (
                        <>
                          <span>
                            ·{" "}
                            {watchStatus?.quarantinedCount ??
                              watchDocument?.quarantined.length}{" "}
                            quarantined
                          </span>
                          <button
                            type="button"
                            className="text-button"
                            disabled={busy}
                            onClick={() => void clearWatchQuarantine()}
                          >
                            CLEAR QUARANTINE
                          </button>
                        </>
                      )}
                      {watchStatus?.lastError && (
                        <span className="watch-error">
                          · {watchStatus.lastError}
                        </span>
                      )}
                    </div>
                    {(watchDocument?.roots ?? []).length > 0 && (
                      <ul className="watch-root-list">
                        {(watchDocument?.roots ?? []).map((root) => (
                          <li key={root.id}>
                            <div>
                              <strong title={root.path}>
                                {compactPath(root.path, 34)}
                              </strong>
                              <small>
                                {root.recursive
                                  ? "Recursive"
                                  : "Top level only"}{" "}
                                ·{" "}
                                {root.startupScan === "existingOnly"
                                  ? "Scans existing files on start"
                                  : "New files only"}
                              </small>
                            </div>
                            <button
                              type="button"
                              className="icon-button"
                              aria-label={`Remove watch folder ${root.path}`}
                              disabled={busy}
                              onClick={() =>
                                void removeWatchFolderRoot(root.id)
                              }
                            >
                              <Trash2 size={15} />
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </fieldset>

                  <fieldset className="settings-fieldset system-card context-actions-fieldset">
                    <legend>Open with</legend>
                    <p className="watch-help">
                      Add a reversible OS Open with / Process with entry for
                      supported images. Nothing is registered until you install
                      it here.
                    </p>
                    <div className="watch-status" aria-live="polite">
                      <strong>
                        {contextActionStatus?.installed
                          ? "Installed"
                          : "Not installed"}
                      </strong>
                      {contextActionStatus?.detail && (
                        <span> · {contextActionStatus.detail}</span>
                      )}
                    </div>
                    <div className="watch-controls">
                      <button
                        type="button"
                        className="button secondary system-action-button"
                        disabled={busy || contextActionStatus?.installed}
                        onClick={() => void installContextActions()}
                      >
                        <ExternalLink size={14} /> Install integration
                      </button>
                      <button
                        type="button"
                        className="button secondary system-action-button"
                        disabled={busy || !contextActionStatus?.installed}
                        onClick={() => void removeContextActions()}
                      >
                        <Trash2 size={14} /> Remove integration
                      </button>
                    </div>
                  </fieldset>

                  {appVersion && (
                    <section className="system-card update-channel-block">
                      <span className="field-label">
                        VERSION &amp; MANUAL UPDATES
                      </span>
                      <p
                        className="app-version-line"
                        aria-label="Application version"
                      >
                        v{appVersion.version} · {appVersion.channel} · manual
                        updates only
                      </p>
                      <button
                        type="button"
                        className="button secondary system-action-button update-check-button"
                        disabled={busy || updateChecking}
                        onClick={() => void checkForUpdates()}
                        data-tooltip="Fetch the signed release manifest only when you click"
                      >
                        {updateChecking ? (
                          <>
                            <LoaderCircle size={14} className="spin" />{" "}
                            Checking…
                          </>
                        ) : (
                          <>
                            <Download size={14} /> Check for updates
                          </>
                        )}
                      </button>
                      {updateCheck && (
                        <div
                          className={`update-check-result update-check-result--${updateCheck.status}`}
                          role="status"
                          aria-live="polite"
                        >
                          {updateCheck.status === "upToDate" && (
                            <p>
                              You already have the latest published release.
                            </p>
                          )}
                          {updateCheck.status === "upgradeAvailable" && (
                            <>
                              <p>
                                Version {updateCheck.offeredVersion} is
                                available on the {updateCheck.channel} channel.
                              </p>
                              {updateCheck.releaseNotes && (
                                <p className="update-release-notes">
                                  {updateCheck.releaseNotes}
                                </p>
                              )}
                              {updateCheck.rollbackGuidance && (
                                <p className="update-rollback-guidance">
                                  {updateCheck.rollbackGuidance}
                                </p>
                              )}
                              {updateCheck.artifactUrl && (
                                <button
                                  type="button"
                                  className="button secondary system-action-button"
                                  onClick={() =>
                                    void openUrl(
                                      updateCheck.artifactUrl!,
                                    ).catch((error) =>
                                      setNotice(messageFrom(error)),
                                    )
                                  }
                                >
                                  <ExternalLink size={14} /> Open download page
                                </button>
                              )}
                            </>
                          )}
                          {updateCheck.status === "downgradeOffered" && (
                            <p>
                              {updateCheck.error ??
                                "The published manifest is older than this installation."}
                            </p>
                          )}
                          {updateCheck.status === "error" && (
                            <p>{updateCheck.error ?? "Update check failed."}</p>
                          )}
                        </div>
                      )}
                      <div className="about-attribution">
                        <span>
                          GNU AGPLv3 License (AGPL-3.0-only) · Privacy-first
                          local tool
                        </span>
                        <small>
                          Copyright (c) 2026 ALEKSANDR ORESHKIN &amp; CYBER
                          FRACTURE
                        </small>
                        <button
                          type="button"
                          className="source-link"
                          onClick={() =>
                            void openUrl("https://cyberfracture.com").catch(
                              (error) => setNotice(messageFrom(error)),
                            )
                          }
                        >
                          cyberfracture.com <ExternalLink size={11} />
                        </button>
                      </div>
                    </section>
                  )}
                </div>
              </section>

              {items.length > 0 && (
                <section className="batch-summary">
                  <div>
                    <span>{batchSummaryLabel}</span>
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
                  {batchActive && (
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

              {batchActive ? (
                <div className="batch-action-group">
                  <button
                    className="button secondary pause-button"
                    onClick={() => void pauseBatch()}
                    disabled={batchPhase !== "running"}
                    title="Pause after the current image finishes. Active AI inference is not paused."
                  >
                    <CircleStop size={18} /> PAUSE BATCH
                  </button>
                  <button
                    className="button stop-button"
                    onClick={() => void cancel()}
                    title="Cancel queued work and interrupt active AI inference. An image already encoding may finish."
                  >
                    <CircleStop size={18} /> STOP BATCH
                  </button>
                </div>
              ) : batchPhase === "paused" ? (
                <button
                  className="button launch-button"
                  disabled={!canLaunchBatch}
                  onClick={() => void startBatch()}
                  title="Resume processing the remaining queued images."
                >
                  <Play size={18} fill="currentColor" />
                  RESUME BATCH
                  {queued.length > 0 && <span>{queued.length}</span>}
                </button>
              ) : (
                <button
                  className="button launch-button"
                  disabled={!canLaunchBatch}
                  onClick={() => void startBatch()}
                >
                  <Play size={18} fill="currentColor" />
                  {removalEnabled ? "DESTROY BACKGROUNDS" : "PROCESS IMAGES"}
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
            outputMeta: inspectedOutputMeta,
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
