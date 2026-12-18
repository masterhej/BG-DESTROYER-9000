import type {
  BackgroundRemovalStage,
  CollisionPolicy,
  CompositeStage,
  EncodeStageV2,
  ImagePipelineV2,
  OutputSequence,
  ResizeOptions,
  RgbColor,
} from "./types";

export const MAX_PIPELINE_OUTPUT_SIDE = 65_535;
export const MAX_PIPELINE_OUTPUT_PIXELS = 150_000_000;
export const MAX_OUTPUT_AFFIX_BYTES = 64;
export const MAX_OUTPUT_SEQUENCE_START = 4_294_967_295;
export const MIN_OUTPUT_SEQUENCE_PADDING = 1;
export const MAX_OUTPUT_SEQUENCE_PADDING = 9;

export interface ImagePipelineInput {
  backgroundRemoval: BackgroundRemovalStage | null;
  resize: ResizeOptions | null;
  composite?: CompositeStage | null;
  encode: EncodeStageV2;
  outputDirectory: string | null;
  prefix: string;
  suffix: string;
  sequence: OutputSequence | null;
  collision: CollisionPolicy;
}

interface RemovalPipelineInput {
  engineId: string;
  strength: number;
  outputDirectory: string | null;
  suffix: string;
  overwrite: boolean;
}

const ENGINE_ID_PATTERN = /^[a-z0-9-]{1,64}$/;
const RESIZE_ASPECT_POLICIES = new Set(["fit", "fill", "stretch"]);
const PNG_COMPRESSION_LEVELS = new Set(["fast", "balanced", "smallest"]);
const GRAPHICS_BACKGROUND_POLICIES = new Set(["allMatching", "edgeConnected"]);
const GRAPHICS_MATTE_MODES = new Set([
  "legacyDistance",
  "backgroundUnmixV1",
  "backgroundUnmixV2",
  "backgroundUnmixV3",
]);
const COMPOSITE_IMAGE_FITS = new Set(["cover", "stretch"]);
const OUTPUT_AFFIX_FORBIDDEN = /[<>:"|?*/\\]|\p{Cc}/u;
const UTF8_ENCODER = new TextEncoder();

function assertExactKeys(
  value: object,
  expected: readonly string[],
  label: string,
) {
  const expectedKeys = new Set(expected);
  const unexpected = Object.keys(value).filter((key) => !expectedKeys.has(key));
  if (unexpected.length > 0) {
    throw new Error(`${label} contains unsupported options.`);
  }
}

function normalizeBackgroundRemoval(
  removal: BackgroundRemovalStage | null,
): BackgroundRemovalStage | null {
  if (removal === null) return null;
  if (typeof removal !== "object") {
    throw new Error("Background removal options are invalid.");
  }
  assertExactKeys(
    removal,
    ["engineId", "strength", "graphicsBackgroundPolicy", "graphicsMatteMode"],
    "Background removal",
  );
  if (
    typeof removal.engineId !== "string" ||
    !ENGINE_ID_PATTERN.test(removal.engineId)
  ) {
    throw new Error("The removal engine ID is invalid.");
  }
  if (
    !Number.isInteger(removal.strength) ||
    removal.strength < 0 ||
    removal.strength > 100
  ) {
    throw new Error("Removal strength must be an integer from 0 through 100.");
  }
  const graphicsBackgroundPolicy =
    removal.graphicsBackgroundPolicy ?? "allMatching";
  if (!GRAPHICS_BACKGROUND_POLICIES.has(graphicsBackgroundPolicy)) {
    throw new Error("The graphics background policy is invalid.");
  }
  const graphicsMatteMode = removal.graphicsMatteMode ?? "legacyDistance";
  if (!GRAPHICS_MATTE_MODES.has(graphicsMatteMode)) {
    throw new Error("The graphics matte mode is invalid.");
  }
  if (
    removal.engineId !== "graphics-text" &&
    graphicsMatteMode !== "legacyDistance"
  ) {
    throw new Error("The clean graphics matte requires Graphics & Text.");
  }
  return {
    engineId: removal.engineId,
    strength: removal.strength,
    graphicsBackgroundPolicy,
    graphicsMatteMode,
  };
}

function normalizeResize(resize: ResizeOptions | null): ResizeOptions | null {
  if (resize === null) return null;
  if (typeof resize !== "object") {
    throw new Error("Resize options are invalid.");
  }
  assertExactKeys(resize, ["width", "height", "aspectPolicy"], "Resize");
  const pixels = resize.width * resize.height;
  if (
    !Number.isInteger(resize.width) ||
    !Number.isInteger(resize.height) ||
    resize.width <= 0 ||
    resize.height <= 0 ||
    resize.width > MAX_PIPELINE_OUTPUT_SIDE ||
    resize.height > MAX_PIPELINE_OUTPUT_SIDE ||
    pixels > MAX_PIPELINE_OUTPUT_PIXELS
  ) {
    throw new Error(
      `Resize dimensions must be whole positive pixels, no larger than ${MAX_PIPELINE_OUTPUT_SIDE.toLocaleString()} per side or ${MAX_PIPELINE_OUTPUT_PIXELS.toLocaleString()} total pixels.`,
    );
  }
  if (!RESIZE_ASPECT_POLICIES.has(resize.aspectPolicy)) {
    throw new Error("The resize aspect policy is invalid.");
  }
  return {
    width: resize.width,
    height: resize.height,
    aspectPolicy: resize.aspectPolicy,
  };
}

function normalizeComposite(
  composite: CompositeStage | null,
): CompositeStage | null {
  if (composite === null) return null;
  if (!composite || typeof composite !== "object") {
    throw new Error("Saved background options are invalid.");
  }
  assertExactKeys(composite, ["kind", "options"], "Saved background");
  if (!composite.options || typeof composite.options !== "object") {
    throw new Error("Saved background options are invalid.");
  }
  switch (composite.kind) {
    case "solid":
      assertExactKeys(composite.options, ["color"], "Solid background");
      return {
        kind: "solid",
        options: {
          color: normalizeRgbColor(
            composite.options.color,
            "Saved background color",
          ),
        },
      };
    case "blurredSource":
      assertExactKeys(composite.options, ["radius"], "Blurred background");
      if (
        !Number.isInteger(composite.options.radius) ||
        composite.options.radius < 1 ||
        composite.options.radius > 64
      ) {
        throw new Error("Blur strength must be an integer from 1 through 64.");
      }
      return {
        kind: "blurredSource",
        options: { radius: composite.options.radius },
      };
    case "image": {
      assertExactKeys(composite.options, ["path", "fit"], "Image background");
      const path = composite.options.path;
      const isAbsolute = /^(?:\/|[A-Za-z]:[\\/]|\\\\)/.test(path);
      if (
        typeof path !== "string" ||
        !path ||
        !isAbsolute ||
        path.split(/[\\/]+/).includes("..")
      ) {
        throw new Error(
          "Choose a local background image with an absolute path.",
        );
      }
      if (!COMPOSITE_IMAGE_FITS.has(composite.options.fit)) {
        throw new Error("The background image fit mode is invalid.");
      }
      return {
        kind: "image",
        options: { path, fit: composite.options.fit },
      };
    }
    default:
      throw new Error("The saved background mode is invalid.");
  }
}

function normalizeRgbColor(
  color: RgbColor,
  label = "JPEG background color",
): RgbColor {
  if (!color || typeof color !== "object") {
    throw new Error(`The ${label} is invalid.`);
  }
  assertExactKeys(color, ["red", "green", "blue"], label);
  for (const channel of [color.red, color.green, color.blue]) {
    if (!Number.isInteger(channel) || channel < 0 || channel > 255) {
      throw new Error(`${label} channels must be integers from 0 through 255.`);
    }
  }
  return { red: color.red, green: color.green, blue: color.blue };
}

function normalizeEncode(encode: EncodeStageV2): EncodeStageV2 {
  if (!encode || typeof encode !== "object") {
    throw new Error("Output encoding options are invalid.");
  }
  switch (encode.format) {
    case "png":
      assertExactKeys(
        encode,
        ["format", "compression", "metadata"],
        "PNG encoding",
      );
      if (!PNG_COMPRESSION_LEVELS.has(encode.compression)) {
        throw new Error("The PNG compression effort is invalid.");
      }
      if (encode.metadata !== "strip") {
        throw new Error("The metadata policy is invalid.");
      }
      return {
        format: "png",
        compression: encode.compression,
        metadata: "strip",
      };
    case "jpeg":
      assertExactKeys(
        encode,
        ["format", "quality", "background", "metadata"],
        "JPEG encoding",
      );
      if (
        !Number.isInteger(encode.quality) ||
        encode.quality < 1 ||
        encode.quality > 100
      ) {
        throw new Error("JPEG quality must be an integer from 1 through 100.");
      }
      if (encode.metadata !== "strip") {
        throw new Error("The metadata policy is invalid.");
      }
      return {
        format: "jpeg",
        quality: encode.quality,
        background: normalizeRgbColor(encode.background),
        metadata: "strip",
      };
    case "webp":
    case "bmp":
    case "tiff":
      assertExactKeys(
        encode,
        ["format", "metadata"],
        `${encode.format.toUpperCase()} encoding`,
      );
      if (encode.metadata !== "strip") {
        throw new Error("The metadata policy is invalid.");
      }
      return { format: encode.format, metadata: "strip" };
    default:
      throw new Error("The output format is invalid.");
  }
}

function normalizeAffix(value: string, label: "prefix" | "suffix"): string {
  if (
    typeof value !== "string" ||
    OUTPUT_AFFIX_FORBIDDEN.test(value) ||
    UTF8_ENCODER.encode(value).length > MAX_OUTPUT_AFFIX_BYTES
  ) {
    throw new Error(
      `The output ${label} must be at most ${MAX_OUTPUT_AFFIX_BYTES} UTF-8 bytes and contain no path separators, control characters, or Windows-illegal filename characters.`,
    );
  }
  return value;
}

function normalizeSequence(
  sequence: OutputSequence | null,
): OutputSequence | null {
  if (sequence === null) return null;
  if (!sequence || typeof sequence !== "object") {
    throw new Error("Output numbering options are invalid.");
  }
  assertExactKeys(sequence, ["start", "padding"], "Output numbering");
  if (
    !Number.isSafeInteger(sequence.start) ||
    sequence.start < 0 ||
    sequence.start > MAX_OUTPUT_SEQUENCE_START
  ) {
    throw new Error(
      `The numbering start must be an integer from 0 through ${MAX_OUTPUT_SEQUENCE_START}.`,
    );
  }
  if (
    !Number.isSafeInteger(sequence.padding) ||
    sequence.padding < MIN_OUTPUT_SEQUENCE_PADDING ||
    sequence.padding > MAX_OUTPUT_SEQUENCE_PADDING
  ) {
    throw new Error(
      `Number padding must be an integer from ${MIN_OUTPUT_SEQUENCE_PADDING} through ${MAX_OUTPUT_SEQUENCE_PADDING}.`,
    );
  }
  return { start: sequence.start, padding: sequence.padding };
}

/** Builds and validates the current schema-v2 ordered Rust pipeline. */
export function buildImagePipeline({
  backgroundRemoval,
  resize,
  composite = null,
  encode,
  outputDirectory,
  prefix,
  suffix,
  sequence,
  collision,
}: ImagePipelineInput): ImagePipelineV2 {
  const normalizedPrefix = normalizeAffix(prefix, "prefix");
  const normalizedSuffix = normalizeAffix(suffix, "suffix");
  const normalizedSequence = normalizeSequence(sequence);
  if (!normalizedPrefix && !normalizedSuffix && normalizedSequence === null) {
    throw new Error(
      "Output naming needs a prefix, suffix, or deterministic number.",
    );
  }
  if (
    outputDirectory !== null &&
    (typeof outputDirectory !== "string" || !outputDirectory.trim())
  ) {
    throw new Error("The output directory must not be empty.");
  }
  if (
    collision !== "rename" &&
    collision !== "skip" &&
    collision !== "replaceExistingOutput"
  ) {
    throw new Error("The output collision policy is invalid.");
  }

  const normalizedRemoval = normalizeBackgroundRemoval(backgroundRemoval);
  const normalizedResize = normalizeResize(resize);
  const normalizedComposite = normalizeComposite(composite);
  const normalizedEncode = normalizeEncode(encode);

  return {
    schemaVersion: 2,
    operations: {
      backgroundRemoval: normalizedRemoval,
      size: normalizedResize
        ? { kind: "resize", options: normalizedResize }
        : null,
      composite: normalizedComposite,
    },
    encode: normalizedEncode,
    persistence: {
      location:
        outputDirectory === null
          ? { kind: "alongsideInput" }
          : { kind: "directory", path: outputDirectory },
      naming: {
        kind: "sourceStemTemplate",
        prefix: normalizedPrefix,
        suffix: normalizedSuffix,
        sequence: normalizedSequence,
      },
      collision,
    },
  };
}

/** Maps the original removal controls to their schema-v2 equivalent. */
export function buildRemovalPipeline({
  engineId,
  strength,
  outputDirectory,
  suffix,
  overwrite,
}: RemovalPipelineInput): ImagePipelineV2 {
  if (typeof overwrite !== "boolean") {
    throw new Error("The overwrite option is invalid.");
  }
  return buildImagePipeline({
    backgroundRemoval: {
      engineId,
      strength,
      graphicsBackgroundPolicy: "allMatching",
    },
    resize: null,
    composite: null,
    encode: {
      format: "png",
      compression: "balanced",
      metadata: "strip",
    },
    outputDirectory,
    prefix: "",
    suffix,
    sequence: null,
    collision: overwrite ? "replaceExistingOutput" : "rename",
  });
}
