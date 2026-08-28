import { describe, expect, it } from "vitest";
import {
  MAX_OUTPUT_AFFIX_BYTES,
  MAX_OUTPUT_SEQUENCE_PADDING,
  MAX_OUTPUT_SEQUENCE_START,
  MAX_PIPELINE_OUTPUT_PIXELS,
  MAX_PIPELINE_OUTPUT_SIDE,
  buildImagePipeline,
  buildRemovalPipeline,
  type ImagePipelineInput,
} from "./pipeline";
import type {
  CollisionPolicy,
  EncodeStageV2,
  ResizeAspectPolicy,
  ResizeOptions,
} from "./types";

function validPipelineInput(): ImagePipelineInput {
  return {
    backgroundRemoval: { engineId: "u2netp", strength: 50 },
    resize: null,
    encode: {
      format: "png",
      compression: "balanced",
      metadata: "strip",
    },
    outputDirectory: null,
    prefix: "",
    suffix: "_no_bg",
    sequence: null,
    collision: "rename",
  };
}

describe("schema-v2 image pipeline", () => {
  it("maps the existing removal defaults into explicit balanced PNG", () => {
    expect(
      buildRemovalPipeline({
        engineId: "u2netp",
        strength: 50,
        outputDirectory: null,
        suffix: "_no_bg",
        overwrite: false,
      }),
    ).toEqual({
      schemaVersion: 2,
      operations: {
        backgroundRemoval: {
          engineId: "u2netp",
          strength: 50,
          graphicsBackgroundPolicy: "allMatching",
          graphicsMatteMode: "legacyDistance",
        },
        size: null,
        composite: null,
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
    });
  });

  it("versions both graphics clean mattes without relabeling old inputs", () => {
    const pipeline = buildImagePipeline({
      ...validPipelineInput(),
      backgroundRemoval: {
        engineId: "graphics-text",
        strength: 50,
        graphicsBackgroundPolicy: "edgeConnected",
        graphicsMatteMode: "backgroundUnmixV3",
      },
    });
    expect(
      pipeline.operations.backgroundRemoval?.graphicsBackgroundPolicy,
    ).toBe("edgeConnected");
    expect(pipeline.operations.backgroundRemoval?.graphicsMatteMode).toBe(
      "backgroundUnmixV3",
    );

    const v2 = buildImagePipeline({
      ...validPipelineInput(),
      backgroundRemoval: {
        engineId: "graphics-text",
        strength: 50,
        graphicsBackgroundPolicy: "edgeConnected",
        graphicsMatteMode: "backgroundUnmixV2",
      },
    });
    expect(v2.operations.backgroundRemoval?.graphicsMatteMode).toBe(
      "backgroundUnmixV2",
    );

    const v1 = buildImagePipeline({
      ...validPipelineInput(),
      backgroundRemoval: {
        engineId: "graphics-text",
        strength: 50,
        graphicsBackgroundPolicy: "edgeConnected",
        graphicsMatteMode: "backgroundUnmixV1",
      },
    });
    expect(v1.operations.backgroundRemoval?.graphicsMatteMode).toBe(
      "backgroundUnmixV1",
    );

    const historical = buildImagePipeline({
      ...validPipelineInput(),
      backgroundRemoval: {
        engineId: "graphics-text",
        strength: 50,
      },
    });
    expect(historical.operations.backgroundRemoval?.graphicsMatteMode).toBe(
      "legacyDistance",
    );

    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: {
          engineId: "graphics-text",
          strength: 50,
          graphicsBackgroundPolicy: "automatic" as "edgeConnected",
        },
      }),
    ).toThrow(/graphics background policy/i);

    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: {
          engineId: "graphics-text",
          strength: 50,
          graphicsMatteMode: "futureGuess" as "backgroundUnmixV2",
        },
      }),
    ).toThrow(/graphics matte mode/i);

    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: {
          engineId: "u2netp",
          strength: 50,
          graphicsMatteMode: "backgroundUnmixV2",
        },
      }),
    ).toThrow(/requires Graphics & Text/i);
  });

  it("supports a model-free conversion with resize and explicit persistence", () => {
    expect(
      buildImagePipeline({
        backgroundRemoval: null,
        resize: { width: 1_920, height: 1_080, aspectPolicy: "fit" },
        encode: { format: "webp", metadata: "strip" },
        outputDirectory: "/renders",
        prefix: "export_",
        suffix: "_converted",
        sequence: { start: 7, padding: 4 },
        collision: "replaceExistingOutput",
      }),
    ).toEqual({
      schemaVersion: 2,
      operations: {
        backgroundRemoval: null,
        size: {
          kind: "resize",
          options: { width: 1_920, height: 1_080, aspectPolicy: "fit" },
        },
        composite: null,
      },
      encode: { format: "webp", metadata: "strip" },
      persistence: {
        location: { kind: "directory", path: "/renders" },
        naming: {
          kind: "sourceStemTemplate",
          prefix: "export_",
          suffix: "_converted",
          sequence: { start: 7, padding: 4 },
        },
        collision: "replaceExistingOutput",
      },
    });
  });

  it.each<ResizeAspectPolicy>(["fit", "fill", "stretch"])(
    "serializes the %s resize aspect policy without rearranging stages",
    (aspectPolicy) => {
      const pipeline = buildImagePipeline({
        ...validPipelineInput(),
        resize: { width: 800, height: 600, aspectPolicy },
      });

      expect(pipeline.operations.size).toEqual({
        kind: "resize",
        options: { width: 800, height: 600, aspectPolicy },
      });
    },
  );

  it("serializes explicit opaque saved backgrounds after the resize slot", () => {
    const pipeline = buildImagePipeline({
      ...validPipelineInput(),
      composite: {
        kind: "solid",
        options: { color: { red: 7, green: 8, blue: 9 } },
      },
    });
    expect(pipeline.operations.composite).toEqual({
      kind: "solid",
      options: { color: { red: 7, green: 8, blue: 9 } },
    });
  });

  it("rejects unsafe custom background paths and invalid blur strengths", () => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        composite: {
          kind: "image",
          options: { path: "relative.png", fit: "cover" },
        },
      }),
    ).toThrow(/absolute path/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        composite: { kind: "blurredSource", options: { radius: 65 } },
      }),
    ).toThrow(/1 through 64/i);
  });

  it.each<[string, EncodeStageV2]>([
    ["PNG fast", { format: "png", compression: "fast", metadata: "strip" }],
    [
      "PNG smallest",
      { format: "png", compression: "smallest", metadata: "strip" },
    ],
    [
      "JPEG",
      {
        format: "jpeg",
        quality: 90,
        background: { red: 250, green: 251, blue: 252 },
        metadata: "strip",
      },
    ],
    ["lossless WebP", { format: "webp", metadata: "strip" }],
    ["BMP", { format: "bmp", metadata: "strip" }],
    ["TIFF", { format: "tiff", metadata: "strip" }],
  ])("emits only the %s format-specific fields", (_label, encode) => {
    const pipeline = buildImagePipeline({ ...validPipelineInput(), encode });

    expect(pipeline.encode).toEqual(encode);
  });

  it.each([1, 100])("accepts JPEG quality endpoint %i", (quality) => {
    const pipeline = buildImagePipeline({
      ...validPipelineInput(),
      encode: {
        format: "jpeg",
        quality,
        background: { red: 0, green: 128, blue: 255 },
        metadata: "strip",
      },
    });

    expect(pipeline.encode).toMatchObject({ format: "jpeg", quality });
  });

  it("accepts the exact resize safety boundaries", () => {
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        resize: {
          width: MAX_PIPELINE_OUTPUT_SIDE,
          height: 1,
          aspectPolicy: "stretch",
        },
      }).operations.size,
    ).not.toBeNull();
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        resize: {
          width: 15_000,
          height: 10_000,
          aspectPolicy: "fill",
        },
      }).operations.size,
    ).not.toBeNull();
    expect(MAX_PIPELINE_OUTPUT_PIXELS).toBe(150_000_000);
  });

  it.each<[string, ResizeOptions]>([
    ["zero width", { width: 0, height: 100, aspectPolicy: "fit" }],
    ["zero height", { width: 100, height: 0, aspectPolicy: "fit" }],
    ["fractional width", { width: 1.5, height: 100, aspectPolicy: "fit" }],
    [
      "oversized side",
      { width: MAX_PIPELINE_OUTPUT_SIDE + 1, height: 1, aspectPolicy: "fit" },
    ],
    ["oversized area", { width: 15_001, height: 10_000, aspectPolicy: "fit" }],
  ])("rejects resize dimensions with %s", (_label, resize) => {
    expect(() =>
      buildImagePipeline({ ...validPipelineInput(), resize }),
    ).toThrow(/resize dimensions/i);
  });

  it("rejects unknown resize policies and options", () => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        resize: {
          width: 100,
          height: 100,
          aspectPolicy: "crop" as ResizeAspectPolicy,
        },
      }),
    ).toThrow(/aspect policy/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        resize: {
          width: 100,
          height: 100,
          aspectPolicy: "fit",
          callerFilter: "nearest",
        } as ResizeOptions,
      }),
    ).toThrow(/unsupported options/i);
  });

  it.each([0, 101, 50.5])("rejects JPEG quality %s", (quality) => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "jpeg",
          quality,
          background: { red: 255, green: 255, blue: 255 },
          metadata: "strip",
        },
      }),
    ).toThrow(/JPEG quality/i);
  });

  it.each([
    { red: -1, green: 0, blue: 0 },
    { red: 0, green: 256, blue: 0 },
    { red: 0, green: 0, blue: 2.5 },
  ])("rejects invalid JPEG background channel %#", (background) => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "jpeg",
          quality: 90,
          background,
          metadata: "strip",
        },
      }),
    ).toThrow(/color channels/i);
  });

  it("rejects format-inapplicable, unknown, and non-strip encode options", () => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "webp",
          quality: 80,
          metadata: "strip",
        } as unknown as EncodeStageV2,
      }),
    ).toThrow(/unsupported options/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "png",
          compression: "maximum",
          metadata: "strip",
        } as unknown as EncodeStageV2,
      }),
    ).toThrow(/PNG compression/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "avif",
          metadata: "strip",
        } as unknown as EncodeStageV2,
      }),
    ).toThrow(/output format/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        encode: {
          format: "bmp",
          metadata: "preserve",
        } as unknown as EncodeStageV2,
      }),
    ).toThrow(/metadata policy/i);
  });
});

describe("pipeline input validation", () => {
  it("rejects invalid untrusted removal values only when removal is enabled", () => {
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: { engineId: "../model", strength: 50 },
      }),
    ).toThrow(/engine ID/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: { engineId: "u2netp", strength: 50.5 },
      }),
    ).toThrow(/integer/i);
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        backgroundRemoval: null,
      }).operations.backgroundRemoval,
    ).toBeNull();
  });

  it("rejects invalid affixes, output directories, and collision policies", () => {
    expect(() =>
      buildImagePipeline({ ...validPipelineInput(), suffix: "bad/name" }),
    ).toThrow(/suffix/i);
    expect(() =>
      buildImagePipeline({ ...validPipelineInput(), outputDirectory: " " }),
    ).toThrow(/directory/i);
    expect(
      buildImagePipeline({ ...validPipelineInput(), collision: "skip" })
        .persistence.collision,
    ).toBe("skip");
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        collision: "merge" as CollisionPolicy,
      }),
    ).toThrow(/collision policy/i);
  });

  it.each(["bad/name", "bad\\name", "bad<name", "bad:name", "bad\nname"])(
    "rejects unsafe literal affix %j",
    (prefix) => {
      expect(() =>
        buildImagePipeline({ ...validPipelineInput(), prefix }),
      ).toThrow(/prefix/i);
    },
  );

  it("measures affix limits in UTF-8 bytes and requires a meaningful template", () => {
    const exactlyBounded = "é".repeat(MAX_OUTPUT_AFFIX_BYTES / 2);
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        prefix: exactlyBounded,
        suffix: "",
      }).persistence.naming,
    ).toMatchObject({ prefix: exactlyBounded });
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        prefix: `${exactlyBounded}é`,
      }),
    ).toThrow(/64 UTF-8 bytes/i);
    expect(() =>
      buildImagePipeline({
        ...validPipelineInput(),
        prefix: "",
        suffix: "",
        sequence: null,
      }),
    ).toThrow(/prefix, suffix, or deterministic number/i);
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        prefix: "",
        suffix: "",
        sequence: { start: 0, padding: 1 },
      }).persistence.naming,
    ).toMatchObject({ sequence: { start: 0, padding: 1 } });
  });

  it("accepts exact numbering bounds and rejects unsafe numeric values", () => {
    expect(
      buildImagePipeline({
        ...validPipelineInput(),
        sequence: {
          start: MAX_OUTPUT_SEQUENCE_START,
          padding: MAX_OUTPUT_SEQUENCE_PADDING,
        },
      }).persistence.naming,
    ).toMatchObject({
      sequence: {
        start: MAX_OUTPUT_SEQUENCE_START,
        padding: MAX_OUTPUT_SEQUENCE_PADDING,
      },
    });

    for (const start of [-1, 1.5, MAX_OUTPUT_SEQUENCE_START + 1]) {
      expect(() =>
        buildImagePipeline({
          ...validPipelineInput(),
          sequence: { start, padding: 1 },
        }),
      ).toThrow(/numbering start/i);
    }
    for (const padding of [0, 1.5, MAX_OUTPUT_SEQUENCE_PADDING + 1]) {
      expect(() =>
        buildImagePipeline({
          ...validPipelineInput(),
          sequence: { start: 1, padding },
        }),
      ).toThrow(/number padding/i);
    }
  });

  it("keeps the compatibility helper's selected destination and overwrite mapping", () => {
    const pipeline = buildRemovalPipeline({
      engineId: "graphics-text",
      strength: 100,
      outputDirectory: "/renders",
      suffix: "_cutout",
      overwrite: true,
    });

    expect(pipeline.persistence).toEqual({
      location: { kind: "directory", path: "/renders" },
      naming: {
        kind: "sourceStemTemplate",
        prefix: "",
        suffix: "_cutout",
        sequence: null,
      },
      collision: "replaceExistingOutput",
    });
  });
});
