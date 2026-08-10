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
  | "encoding"
  | "persisting";

export interface ImageCandidate {
  path: string;
  name: string;
  sizeBytes: number;
}

export interface QueueItem extends ImageCandidate {
  id: string;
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
}

export interface BackgroundRemovalStage {
  engineId: string;
  strength: number;
}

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

/** Local processing defaults only. It intentionally contains no file paths. */
export interface DesktopPreferences {
  version: 1;
  engineId: string;
  strength: number;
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

export interface BatchSummary {
  completed: number;
  skipped: number;
  failed: number;
  cancelled: number;
  completedInputBytes: number;
  completedOutputBytes: number;
  outputsByFormat: Record<string, number>;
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
