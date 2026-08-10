#include <avif/avif.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define PROBE_WIDTH 2u
#define PROBE_HEIGHT 2u
#define PROBE_RGBA_BYTES (PROBE_WIDTH * PROBE_HEIGHT * 4u)
#define PROBE_MAX_ENCODED_BYTES (64u * 1024u)

static int run_fixed_memory_roundtrip(void) {
  static const uint8_t source_rgba[PROBE_RGBA_BYTES] = {
      12, 34,  56,  0,   200, 40, 90,  85,
      0,  128, 255, 170, 240, 230, 220, 255,
  };
  uint8_t decoded_rgba[PROBE_RGBA_BYTES] = {0};
  avifImage *source = NULL;
  avifImage *decoded = NULL;
  avifEncoder *encoder = NULL;
  avifDecoder *decoder = NULL;
  avifRWData encoded = AVIF_DATA_EMPTY;
  int status = 1;

  source = avifImageCreate(PROBE_WIDTH, PROBE_HEIGHT, 8,
                           AVIF_PIXEL_FORMAT_YUV444);
  if (source == NULL) {
    fprintf(stderr, "cannot allocate the fixed AVIF source image\n");
    goto cleanup;
  }
  source->yuvRange = AVIF_RANGE_FULL;
  source->colorPrimaries = AVIF_COLOR_PRIMARIES_BT709;
  source->transferCharacteristics = AVIF_TRANSFER_CHARACTERISTICS_SRGB;
  source->matrixCoefficients = AVIF_MATRIX_COEFFICIENTS_BT601;
  source->alphaPremultiplied = AVIF_FALSE;
  source->transformFlags = AVIF_TRANSFORM_NONE;

  avifRGBImage source_rgb;
  avifRGBImageSetDefaults(&source_rgb, source);
  source_rgb.depth = 8;
  source_rgb.format = AVIF_RGB_FORMAT_RGBA;
  source_rgb.chromaDownsampling = AVIF_CHROMA_DOWNSAMPLING_BEST_QUALITY;
  source_rgb.avoidLibYUV = AVIF_TRUE;
  source_rgb.ignoreAlpha = AVIF_FALSE;
  source_rgb.alphaPremultiplied = AVIF_FALSE;
  source_rgb.maxThreads = 1;
  source_rgb.pixels = (uint8_t *)source_rgba;
  source_rgb.rowBytes = PROBE_WIDTH * 4u;
  avifResult result = avifImageRGBToYUV(source, &source_rgb);
  if (result != AVIF_RESULT_OK) {
    fprintf(stderr, "fixed AVIF RGB-to-YUV conversion failed: %s\n",
            avifResultToString(result));
    goto cleanup;
  }

  encoder = avifEncoderCreate();
  if (encoder == NULL) {
    fprintf(stderr, "cannot allocate the fixed AVIF encoder\n");
    goto cleanup;
  }
  encoder->codecChoice = AVIF_CODEC_CHOICE_AOM;
  encoder->maxThreads = 1;
  encoder->speed = AVIF_SPEED_FASTEST;
  encoder->quality = AVIF_QUALITY_BEST;
  encoder->qualityAlpha = AVIF_QUALITY_BEST;
  encoder->tileRowsLog2 = 0;
  encoder->tileColsLog2 = 0;
  encoder->autoTiling = AVIF_FALSE;
  result = avifEncoderWrite(encoder, source, &encoded);
  if (result != AVIF_RESULT_OK) {
    fprintf(stderr, "fixed in-memory AOM encode failed: %s\n",
            avifResultToString(result));
    goto cleanup;
  }
  if (encoded.data == NULL || encoded.size == 0 ||
      encoded.size > PROBE_MAX_ENCODED_BYTES) {
    fprintf(stderr, "fixed in-memory AOM encode violated its byte bound\n");
    goto cleanup;
  }

  decoder = avifDecoderCreate();
  decoded = avifImageCreateEmpty();
  if (decoder == NULL || decoded == NULL) {
    fprintf(stderr, "cannot allocate the fixed AVIF decoder state\n");
    goto cleanup;
  }
  decoder->codecChoice = AVIF_CODEC_CHOICE_DAV1D;
  decoder->maxThreads = 1;
  decoder->allowProgressive = AVIF_FALSE;
  decoder->allowIncremental = AVIF_FALSE;
  decoder->ignoreExif = AVIF_TRUE;
  decoder->ignoreXMP = AVIF_TRUE;
  decoder->imageSizeLimit = PROBE_WIDTH * PROBE_HEIGHT;
  decoder->imageDimensionLimit = PROBE_WIDTH;
  decoder->imageCountLimit = 1;
  decoder->strictFlags = AVIF_STRICT_ENABLED;
  decoder->imageContentToDecode = AVIF_IMAGE_CONTENT_COLOR_AND_ALPHA;
  result = avifDecoderReadMemory(decoder, decoded, encoded.data, encoded.size);
  if (result != AVIF_RESULT_OK) {
    fprintf(stderr, "fixed in-memory dav1d decode failed: %s\n",
            avifResultToString(result));
    goto cleanup;
  }
  if (decoded->width != PROBE_WIDTH || decoded->height != PROBE_HEIGHT ||
      decoded->depth != 8 || decoded->yuvFormat != AVIF_PIXEL_FORMAT_YUV444 ||
      decoded->alphaPlane == NULL) {
    fprintf(stderr, "fixed in-memory dav1d decode contract drifted\n");
    goto cleanup;
  }

  avifRGBImage decoded_rgb;
  avifRGBImageSetDefaults(&decoded_rgb, decoded);
  decoded_rgb.depth = 8;
  decoded_rgb.format = AVIF_RGB_FORMAT_RGBA;
  decoded_rgb.chromaUpsampling = AVIF_CHROMA_UPSAMPLING_BEST_QUALITY;
  decoded_rgb.avoidLibYUV = AVIF_TRUE;
  decoded_rgb.ignoreAlpha = AVIF_FALSE;
  decoded_rgb.alphaPremultiplied = AVIF_FALSE;
  decoded_rgb.maxThreads = 1;
  decoded_rgb.pixels = decoded_rgba;
  decoded_rgb.rowBytes = PROBE_WIDTH * 4u;
  result = avifImageYUVToRGB(decoded, &decoded_rgb);
  if (result != AVIF_RESULT_OK) {
    fprintf(stderr, "fixed AVIF YUV-to-RGB conversion failed: %s\n",
            avifResultToString(result));
    goto cleanup;
  }
  for (size_t index = 3; index < PROBE_RGBA_BYTES; index += 4) {
    if (decoded_rgba[index] != source_rgba[index]) {
      fprintf(stderr, "fixed AVIF alpha round-trip changed a sample\n");
      goto cleanup;
    }
  }
  status = 0;

cleanup:
  if (decoded != NULL) {
    avifImageDestroy(decoded);
  }
  if (decoder != NULL) {
    avifDecoderDestroy(decoder);
  }
  avifRWDataFree(&encoded);
  if (encoder != NULL) {
    avifEncoderDestroy(encoder);
  }
  if (source != NULL) {
    avifImageDestroy(source);
  }
  return status;
}

int main(void) {
  char versions[256];
  const char *decoder_name =
      avifCodecName(AVIF_CODEC_CHOICE_AUTO, AVIF_CODEC_FLAG_CAN_DECODE);
  const char *encoder_name =
      avifCodecName(AVIF_CODEC_CHOICE_AUTO, AVIF_CODEC_FLAG_CAN_ENCODE);
  if (decoder_name == NULL || strcmp(decoder_name, "dav1d") != 0 ||
      encoder_name == NULL || strcmp(encoder_name, "aom") != 0) {
    fprintf(stderr, "combined-stack AVIF backend selection drifted\n");
    return 1;
  }
  if (run_fixed_memory_roundtrip() != 0) {
    return 1;
  }
  avifCodecVersions(versions);
  printf("versions=%s\n", versions);
  printf("decoder=%s\n", decoder_name);
  printf("encoder=%s\n", encoder_name);
  printf("roundtrip=fixed-rgba8-2x2-aom-encode-dav1d-decode-ok\n");
  return 0;
}
