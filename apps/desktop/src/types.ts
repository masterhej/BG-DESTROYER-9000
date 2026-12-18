export type JobState =
  | "queued"
  | "loading"
  | "processing"
  | "saving"
  | "completed"
  | "skipped"
  | "failed"
  | "cancelled";

export type JobStage =
  | "decoding"
  | "preprocessing"
  | "inference"
  | "postprocessing"
  | "resizing"
  | "compositing"
  | "encoding"
  | "persisting";

export interface ImageCandidate {
  path: string;
  name: string;
  sizeBytes: number;
}

export interface QueueItem extends ImageCandidate {
  id: string;
  /**
   * A frontend-only run number for deliberate repeat processing of one source.
   * It never crosses IPC or becomes a filename contract.
   */
  variantNumber?: number;
  state: JobState;
  progress: number;
  stage?: JobStage;
  elapsedMs?: number;
  stageObservedAtMs?: number;
  outputPath?: string;
  outputSizeBytes?: number;
  outputWidth?: number;
  outputHeight?: number;
  outputFormat?: string;
  error?: string;
  preview?: string;
  engineLabelUsed?: string;
  strengthUsed?: number;
  pendingEngineLabel?: string;
  pendingStrength?: number;
  lastAttemptPipeline?: ImagePipeline;
  pipelineUsed?: ImagePipeline;
}

export interface JobProgress {
  id: string;
  state: JobState;
  progress: number;
  stage?: JobStage | null;
  elapsedMs?: number | null;
  outputPath?: string | null;
  outputSizeBytes?: number | null;
  outputWidth?: number | null;
  outputHeight?: number | null;
  outputFormat?: string | null;
  error?: string | null;
  pipeline?: ImagePipeline | null;
}

export type ImagePipeline = LegacyImagePipeline | ImagePipelineV2;

/** Read-only compatibility shape for snapshots produced by the baseline app. */
export interface LegacyImagePipeline {
  schemaVersion: 1;
  operations: {
    backgroundRemoval: BackgroundRemovalStage;
    size: null;
  };
  encode: TransparentPngEncodeStage;
  persistence: LegacyPersistenceStage;
}

/** Current pipeline shape emitted by the desktop UI. */
export interface ImagePipelineV2 {
  schemaVersion: 2;
  operations: OrderedImageOperations;
  encode: EncodeStageV2;
  persistence: PersistenceStage;
}

export interface OrderedImageOperations {
  backgroundRemoval: BackgroundRemovalStage | null;
  size: SizeStage | null;
  composite: CompositeStage | null;
}

export interface BackgroundRemovalStage {
  engineId: string;
  strength: number;
  /** Missing only on historical snapshots; those use the legacy all-matching behavior. */
  graphicsBackgroundPolicy?: GraphicsBackgroundPolicy;
  /** Missing historical snapshots retain the source-RGB distance matte. */
  graphicsMatteMode?: GraphicsMatteMode;
}

export type GraphicsBackgroundPolicy = "allMatching" | "edgeConnected";
export type GraphicsMatteMode =
  | "legacyDistance"
  | "backgroundUnmixV1"
  | "backgroundUnmixV2"
  | "backgroundUnmixV3";

export type SizeStage =
  | {
      kind: "resize";
      options: ResizeOptions;
    }
  | {
      kind: "upscale";
      options: {
        engineId: string;
        factor: "2x" | "4x" | "8x";
      };
    };

export interface ResizeOptions {
  width: number;
  height: number;
  aspectPolicy: ResizeAspectPolicy;
}

export type ResizeAspectPolicy = "fit" | "fill" | "stretch";

/** An explicit saved opaque backdrop applied after removal/resize. */
export type CompositeStage =
  | {
      kind: "solid";
      options: { color: RgbColor };
    }
  | {
      kind: "blurredSource";
      options: { radius: number };
    }
  | {
      kind: "image";
      options: { path: string; fit: CompositeImageFit };
    };

export type CompositeImageFit = "cover" | "stretch";

export interface TransparentPngEncodeStage {
  format: "transparentPng";
}

export type EncodeStageV2 =
  | PngEncodeStage
  | JpegEncodeStage
  | WebpEncodeStage
  | BmpEncodeStage
  | TiffEncodeStage;

export type MetadataPolicy = "strip";
export type PngCompression = "fast" | "balanced" | "smallest";

export interface PngEncodeStage {
  format: "png";
  compression: PngCompression;
  metadata: MetadataPolicy;
}

export interface JpegEncodeStage {
  format: "jpeg";
  quality: number;
  background: RgbColor;
  metadata: MetadataPolicy;
}

export interface WebpEncodeStage {
  format: "webp";
  metadata: MetadataPolicy;
}

export interface BmpEncodeStage {
  format: "bmp";
  metadata: MetadataPolicy;
}

export interface TiffEncodeStage {
  format: "tiff";
  metadata: MetadataPolicy;
}

export interface RgbColor {
  red: number;
  green: number;
  blue: number;
}

export type CollisionPolicy = "rename" | "skip" | "replaceExistingOutput";

export type BatchPerformanceMode = "standard" | "performance";

/** Local processing defaults only. It intentionally contains no file paths. */
export interface DesktopPreferences {
  version: 2;
  historyEnabled: boolean;
  batchPerformanceMode: BatchPerformanceMode;
  removalEnabled?: boolean;
  engineId: string;
  strength: number;
  graphicsBackgroundPolicy: GraphicsBackgroundPolicy;
  prefix: string;
  suffix: string;
  numberingEnabled: boolean;
  sequenceStart: string;
  sequencePadding: string;
  collisionPolicy: CollisionPolicy;
  resizeEnabled: boolean;
  resizeWidth: string;
  resizeHeight: string;
  resizeAspect: ResizeAspectPolicy;
  outputFormat: EncodeStageV2["format"];
  pngCompression: PngCompression;
  jpegQuality: number;
  jpegBackground: string;
  savedBackgroundMode?: "none" | "solid" | "blurredSource";
  savedBackgroundColor?: string;
  blurRadius?: number;
}

/** Explicitly saved, path-free user workflow bundle. */
export interface UserPreset {
  version: 1;
  id: string;
  name: string;
  settings: UserPresetSettings;
}

export interface UserPresetSettings {
  removalEnabled?: boolean;
  engineId: string;
  strength: number;
  graphicsBackgroundPolicy: GraphicsBackgroundPolicy;
  prefix: string;
  suffix: string;
  numberingEnabled: boolean;
  sequenceStart: string;
  sequencePadding: string;
  collisionPolicy: CollisionPolicy;
  resizeEnabled: boolean;
  resizeWidth: string;
  resizeHeight: string;
  resizeAspect: ResizeAspectPolicy;
  outputFormat: EncodeStageV2["format"];
  pngCompression: PngCompression;
  jpegQuality: number;
  jpegBackground: string;
  savedBackgroundMode: "none" | "solid" | "blurredSource";
  savedBackgroundColor: string;
  blurRadius: number;
}

export interface PersistenceStage {
  location: { kind: "alongsideInput" } | { kind: "directory"; path: string };
  naming: OutputNaming;
  collision: CollisionPolicy;
}

export interface LegacyPersistenceStage {
  location: PersistenceStage["location"];
  naming: { kind: "sourceStemWithSuffix"; suffix: string };
  collision: CollisionPolicy;
}

export type OutputNaming =
  | { kind: "sourceStemWithSuffix"; suffix: string }
  | {
      kind: "sourceStemTemplate";
      prefix: string;
      suffix: string;
      sequence: OutputSequence | null;
    };

export interface OutputSequence {
  start: number;
  padding: number;
}

export interface RemovalEngineStatus {
  id: string;
  displayName: string;
  description: string;
  bestFor: string;
  kind: "aiModel" | "graphicsMethod";
  state: "missing" | "ready" | "corrupt";
  requiresDownload: boolean;
  sizeBytes: number;
  license: string;
  sourceUrl?: string | null;
}

export interface RemovalEngineCatalog {
  defaultEngine: string;
  engines: RemovalEngineStatus[];
}

export interface DownloadProgress {
  downloadedBytes: number;
  totalBytes: number;
  percent: number;
}

export interface AppVersionInfo {
  version: string;
  channel: string;
  updatePolicy: string;
  manifestUrl: string;
}

export type UpdateCheckStatus =
  "upToDate" | "upgradeAvailable" | "downgradeOffered" | "error";

export interface UpdateCheckResult {
  status: UpdateCheckStatus;
  installedVersion: string;
  offeredVersion?: string | null;
  channel?: string | null;
  releaseNotes?: string | null;
  rollbackGuidance?: string | null;
  artifactUrl?: string | null;
  artifactSha256?: string | null;
  artifactSizeBytes?: number | null;
  manifestUrl: string;
  error?: string | null;
}

export interface BatchSummary {
  completed: number;
  skipped: number;
  failed: number;
  cancelled: number;
  paused: boolean;
  completedInputBytes: number;
  completedOutputBytes: number;
  outputsByFormat: Record<string, number>;
  historyRecordedId?: string | null;
  historyWarning?: string | null;
}

export interface ByteDelta {
  kind: "smaller" | "larger" | "unchanged";
  bytes: number;
}

export interface WorkflowHistoryOutput {
  path: string;
  sizeBytes: number;
  width: number;
  height: number;
  format: string;
}

export interface WorkflowHistoryFileResult {
  requestId: string;
  inputPath: string;
  inputName: string;
  inputSizeBytes?: number | null;
  state: Extract<JobState, "completed" | "skipped" | "failed" | "cancelled">;
  output?: WorkflowHistoryOutput | null;
  outputSizeDelta?: ByteDelta | null;
  elapsedMs?: number | null;
  error?: string | null;
}

export interface WorkflowHistoryRun {
  id: string;
  startedAtUnixMs: number;
  finishedAtUnixMs: number;
  engine: WorkflowHistoryEngineSnapshot;
  pipeline: ImagePipeline;
  results: WorkflowHistoryFileResult[];
  completed: number;
  skipped: number;
  failed: number;
  cancelled: number;
  completedInputBytes: number;
  completedOutputBytes: number;
  generatedStorageBytes: number;
  outputSizeDelta: ByteDelta;
}

export interface WorkflowHistoryEngineSnapshot {
  kind: "conversionOnly" | "graphicsMethod" | "aiModel";
  id?: string | null;
  displayName: string;
  modelVersion?: string | null;
  modelSha256?: string | null;
  modelSizeBytes?: number | null;
}

export interface WorkflowHistorySnapshot {
  version: 1;
  retentionDays: number;
  maximumRuns: number;
  maximumResults: number;
  documentBytes: number;
  runs: WorkflowHistoryRun[];
}

export type HistoryRerunBlockerKind =
  | "missingInput"
  | "unsupportedInput"
  | "missingModel"
  | "corruptModel"
  | "changedModel"
  | "unavailableEngine"
  | "missingBackground"
  | "missingOutputDirectory"
  | "unsupportedSettings";

export interface HistoryRerunBlocker {
  kind: HistoryRerunBlockerKind;
  path?: string | null;
  message: string;
}

export interface HistoryRerunPreparation {
  runId: string;
  ready: boolean;
  pipeline: ImagePipeline;
  candidates: ImageCandidate[];
  blockers: HistoryRerunBlocker[];
}

export interface OutputNamePreview {
  requestId: string;
  inputPath: string;
  outputPath: string;
  disposition: "available" | "renamed" | "skipped" | "replaceExisting";
}

export interface OutputSizeEstimate {
  inputBytes: number;
  outputBytes: number;
  width: number;
  height: number;
  format: string;
}

export type WatchStartupScan = "none" | "existingOnly";

export interface WatchFolderRoot {
  id: string;
  path: string;
  enabled: boolean;
  recursive: boolean;
  startupScan: WatchStartupScan;
}

export interface QuarantinedWatchPath {
  path: string;
  reason: string;
  failureCount: number;
}

export interface WatchFoldersDocument {
  version: 1;
  paused: boolean;
  autoProcess: boolean;
  stabilityMs: number;
  roots: WatchFolderRoot[];
  quarantined: QuarantinedWatchPath[];
}

export interface WatchCandidateReady {
  rootId: string;
  path: string;
  name: string;
  sizeBytes: number;
}

export interface WatchFolderStatus {
  paused: boolean;
  autoProcess: boolean;
  activeRoots: number;
  quarantinedCount: number;
  lastError?: string | null;
}

export interface ContextActionStatus {
  platform: string;
  installed: boolean;
  reversible: boolean;
  executablePath: string;
  detail?: string | null;
}
