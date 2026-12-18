import type {
  EncodeStageV2,
  ImagePipeline,
  PngCompression,
  RgbColor,
} from "./types";

export type OutputFormat = EncodeStageV2["format"];

export function hexToRgb(
  value: string,
  label = "JPEG background color",
): RgbColor {
  if (!/^#[0-9a-f]{6}$/i.test(value)) {
    throw new Error(`Choose a valid six-digit ${label}.`);
  }
  return {
    red: Number.parseInt(value.slice(1, 3), 16),
    green: Number.parseInt(value.slice(3, 5), 16),
    blue: Number.parseInt(value.slice(5, 7), 16),
  };
}

export function rgbToHex(color: RgbColor): string {
  return `#${[color.red, color.green, color.blue]
    .map((channel) => channel.toString(16).padStart(2, "0"))
    .join("")}`;
}

export function buildEncodeStage(
  format: OutputFormat,
  jpegQuality: number,
  jpegBackground: string,
  pngCompression: PngCompression,
): EncodeStageV2 {
  switch (format) {
    case "png":
      return { format, compression: pngCompression, metadata: "strip" };
    case "jpeg":
      return {
        format,
        quality: jpegQuality,
        background: hexToRgb(jpegBackground),
        metadata: "strip",
      };
    case "webp":
    case "bmp":
    case "tiff":
      return { format, metadata: "strip" };
  }
}

export function outputFormatLabel(format: OutputFormat | "transparentPng") {
  switch (format) {
    case "png":
    case "transparentPng":
      return "PNG";
    case "jpeg":
      return "JPEG";
    case "webp":
      return "WebP (lossless)";
    case "bmp":
      return "BMP";
    case "tiff":
      return "TIFF";
  }
}

export function describeSavedOutput(pipeline: ImagePipeline): string {
  const composite =
    "composite" in pipeline.operations ? pipeline.operations.composite : null;
  if (composite) {
    const description =
      composite.kind === "solid"
        ? `solid ${rgbToHex(composite.options.color)}`
        : composite.kind === "blurredSource"
          ? `blurred source (strength ${composite.options.radius})`
          : `custom image (${composite.options.fit})`;
    return `Saved output uses an opaque ${description} background before ${outputFormatLabel(pipeline.encode.format)} encoding. Inspector backgrounds are view-only.`;
  }
  const encode = pipeline.encode;
  if (encode.format === "jpeg") {
    return `Saved JPEG is explicitly flattened over ${rgbToHex(encode.background)} at quality ${encode.quality}. Preview background buttons do not change it.`;
  }
  const format = outputFormatLabel(encode.format);
  return `${format} preserves straight alpha. Preview background buttons do not change the saved file.`;
}
