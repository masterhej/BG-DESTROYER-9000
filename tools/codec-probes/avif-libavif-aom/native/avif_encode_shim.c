#include "avif_encode_shim.h"

#include <aom/aom_codec.h>
#include <avif/avif.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if AVIF_VERSION != BG_EXPECTED_AVIF_VERSION
#error "This qualification shim requires the exact reviewed libavif headers"
#endif

struct BgAvifEncoded {
    avifRWData data;
};

static void bg_copy_diagnostic(char output[BG_AVIF_DIAGNOSTIC_BYTES], const char * message)
{
    if (output == NULL) {
        return;
    }
    if (message == NULL) {
        output[0] = '\0';
        return;
    }
    (void)snprintf(output, BG_AVIF_DIAGNOSTIC_BYTES, "%s", message);
}

static int bg_checked_rgba_size(uint32_t width, uint32_t height, size_t * size)
{
    if (width == 0 || height == 0 || size == NULL || width > UINT32_MAX / 4u) {
        return 0;
    }
    const size_t row_bytes = (size_t)width * 4u;
    if ((size_t)height > SIZE_MAX / row_bytes) {
        return 0;
    }
    *size = row_bytes * (size_t)height;
    return 1;
}

static int bg_checked_rgb_size(uint32_t width, uint32_t height, size_t * size)
{
    if (width == 0 || height == 0 || size == NULL || width > UINT32_MAX / 3u) {
        return 0;
    }
    const size_t row_bytes = (size_t)width * 3u;
    if ((size_t)height > SIZE_MAX / row_bytes) {
        return 0;
    }
    *size = row_bytes * (size_t)height;
    return 1;
}

const char * bg_avif_encode_libavif_version(void) { return avifVersion(); }

const char * bg_avif_encode_aom_version(void) { return aom_codec_version_str(); }

void bg_avif_encode_codec_versions(char output[BG_AVIF_DIAGNOSTIC_BYTES])
{
    avifCodecVersions(output);
}

const char * bg_avif_encode_backend_name(void)
{
    return avifCodecName(AVIF_CODEC_CHOICE_AOM, AVIF_CODEC_FLAG_CAN_ENCODE);
}

const char * bg_avif_encode_decoder_name(void)
{
    return avifCodecName(AVIF_CODEC_CHOICE_DAV1D, AVIF_CODEC_FLAG_CAN_DECODE);
}

const char * bg_avif_encode_result_string(int result)
{
    if (result == BG_AVIF_STATUS_OUTPUT_LIMIT) {
        return "qualification output limit exceeded";
    }
    if (result == BG_AVIF_STATUS_CONTRACT) {
        return "qualification native contract mismatch";
    }
    return avifResultToString((avifResult)result);
}

int bg_avif_encode_validate_limits(size_t rgba_size,
                                    uint32_t width,
                                    uint32_t height,
                                    int quality,
                                    size_t output_limit)
{
    size_t expected_rgba_size = 0;
    if (output_limit == 0 || output_limit > BG_AVIF_MAX_OUTPUT_BYTES ||
        quality < 1 || quality > AVIF_QUALITY_BEST ||
        !bg_checked_rgba_size(width, height, &expected_rgba_size) ||
        width > BG_AVIF_MAX_DIMENSION || height > BG_AVIF_MAX_DIMENSION ||
        ((uint64_t)width * (uint64_t)height) > BG_AVIF_MAX_PIXELS ||
        (uint64_t)expected_rgba_size > BG_AVIF_MAX_RGBA_BYTES ||
        rgba_size != expected_rgba_size) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    return AVIF_RESULT_OK;
}

int bg_avif_encode_rgba8(const uint8_t * rgba,
                         size_t rgba_size,
                         uint32_t width,
                         uint32_t height,
                         int quality,
                         size_t output_limit,
                         BgAvifEncoded ** output,
                         char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES])
{
    if (output != NULL) {
        *output = NULL;
    }
    bg_copy_diagnostic(diagnostic, NULL);
    if (rgba == NULL || output == NULL ||
        bg_avif_encode_validate_limits(rgba_size, width, height, quality, output_limit) != AVIF_RESULT_OK) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    const char * backend = bg_avif_encode_backend_name();
    if (backend == NULL || strcmp(backend, "aom") != 0) {
        bg_copy_diagnostic(diagnostic, "explicit aom encoder backend is unavailable");
        return BG_AVIF_STATUS_CONTRACT;
    }

    avifImage * image = avifImageCreate(width, height, 8, AVIF_PIXEL_FORMAT_YUV444);
    if (image == NULL) {
        return AVIF_RESULT_OUT_OF_MEMORY;
    }
    image->yuvRange = AVIF_RANGE_FULL;
    image->colorPrimaries = AVIF_COLOR_PRIMARIES_BT709;
    image->transferCharacteristics = AVIF_TRANSFER_CHARACTERISTICS_SRGB;
    image->matrixCoefficients = AVIF_MATRIX_COEFFICIENTS_BT601;
    image->alphaPremultiplied = AVIF_FALSE;
    image->transformFlags = AVIF_TRANSFORM_NONE;

    avifRGBImage rgb;
    avifRGBImageSetDefaults(&rgb, image);
    rgb.depth = 8;
    rgb.format = AVIF_RGB_FORMAT_RGBA;
    rgb.chromaDownsampling = AVIF_CHROMA_DOWNSAMPLING_BEST_QUALITY;
    rgb.avoidLibYUV = AVIF_TRUE;
    rgb.ignoreAlpha = AVIF_FALSE;
    rgb.alphaPremultiplied = AVIF_FALSE;
    rgb.maxThreads = 1;
    rgb.pixels = (uint8_t *)rgba;
    rgb.rowBytes = width * 4u;

    avifResult result = avifImageRGBToYUV(image, &rgb);
    if (result != AVIF_RESULT_OK) {
        avifImageDestroy(image);
        return result;
    }
    if (image->icc.size != 0 || image->exif.size != 0 || image->xmp.size != 0 ||
        image->numProperties != 0 || image->gainMap != NULL ||
        image->transformFlags != AVIF_TRANSFORM_NONE || image->alphaPremultiplied) {
        avifImageDestroy(image);
        bg_copy_diagnostic(diagnostic, "fresh encode image unexpectedly contains metadata or transforms");
        return BG_AVIF_STATUS_CONTRACT;
    }

    avifEncoder * encoder = avifEncoderCreate();
    if (encoder == NULL) {
        avifImageDestroy(image);
        return AVIF_RESULT_OUT_OF_MEMORY;
    }
    encoder->codecChoice = AVIF_CODEC_CHOICE_AOM;
    encoder->maxThreads = 1;
    encoder->speed = AVIF_SPEED_FASTEST;
    encoder->extraLayerCount = 0;
    encoder->quality = quality;
    encoder->qualityAlpha = AVIF_QUALITY_BEST;
    encoder->tileRowsLog2 = 0;
    encoder->tileColsLog2 = 0;
    encoder->autoTiling = AVIF_FALSE;
    encoder->scalingMode.horizontal.n = 1;
    encoder->scalingMode.horizontal.d = 1;
    encoder->scalingMode.vertical.n = 1;
    encoder->scalingMode.vertical.d = 1;
    encoder->headerFormat = AVIF_HEADER_DEFAULT;
    encoder->sampleTransformRecipe = AVIF_SAMPLE_TRANSFORM_NONE;

    avifRWData encoded = AVIF_DATA_EMPTY;
    result = avifEncoderWrite(encoder, image, &encoded);
    if (result != AVIF_RESULT_OK) {
        bg_copy_diagnostic(diagnostic, encoder->diag.error);
        avifRWDataFree(&encoded);
        avifEncoderDestroy(encoder);
        avifImageDestroy(image);
        return result;
    }
    avifEncoderDestroy(encoder);
    avifImageDestroy(image);

    if (encoded.data == NULL || encoded.size == 0) {
        avifRWDataFree(&encoded);
        bg_copy_diagnostic(diagnostic, "libavif returned an empty successful encode");
        return BG_AVIF_STATUS_CONTRACT;
    }
    if (encoded.size > output_limit) {
        avifRWDataFree(&encoded);
        bg_copy_diagnostic(diagnostic, "encoded AVIF exceeded the qualification output limit");
        return BG_AVIF_STATUS_OUTPUT_LIMIT;
    }

    BgAvifEncoded * wrapper = (BgAvifEncoded *)calloc(1, sizeof(BgAvifEncoded));
    if (wrapper == NULL) {
        avifRWDataFree(&encoded);
        return AVIF_RESULT_OUT_OF_MEMORY;
    }
    wrapper->data = encoded;
    *output = wrapper;
    return AVIF_RESULT_OK;
}

const uint8_t * bg_avif_encoded_data(const BgAvifEncoded * output)
{
    return (output == NULL) ? NULL : output->data.data;
}

size_t bg_avif_encoded_size(const BgAvifEncoded * output)
{
    return (output == NULL) ? 0 : output->data.size;
}

void bg_avif_encoded_destroy(BgAvifEncoded * output)
{
    if (output != NULL) {
        avifRWDataFree(&output->data);
        free(output);
    }
}

int bg_avif_yuv444_to_rgb8_for_colour_parity(const uint8_t * y,
                                             const uint8_t * u,
                                             const uint8_t * v,
                                             size_t plane_size,
                                             uint8_t * rgb,
                                             size_t rgb_size,
                                             char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES])
{
    const size_t expected_plane = (size_t)BG_AVIF_COLOUR_PARITY_PIXELS;
    size_t expected_rgb = 0;
    bg_copy_diagnostic(diagnostic, NULL);
    if (y == NULL || u == NULL || v == NULL || rgb == NULL ||
        plane_size != expected_plane ||
        !bg_checked_rgb_size(BG_AVIF_COLOUR_PARITY_WIDTH, BG_AVIF_COLOUR_PARITY_HEIGHT, &expected_rgb) ||
        rgb_size != expected_rgb) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    avifImage * image = avifImageCreate(BG_AVIF_COLOUR_PARITY_WIDTH,
                                        BG_AVIF_COLOUR_PARITY_HEIGHT,
                                        8,
                                        AVIF_PIXEL_FORMAT_YUV444);
    if (image == NULL) {
        return AVIF_RESULT_OUT_OF_MEMORY;
    }
    image->yuvRange = AVIF_RANGE_FULL;
    image->colorPrimaries = AVIF_COLOR_PRIMARIES_BT709;
    image->transferCharacteristics = AVIF_TRANSFER_CHARACTERISTICS_SRGB;
    image->matrixCoefficients = AVIF_MATRIX_COEFFICIENTS_BT601;
    image->alphaPremultiplied = AVIF_FALSE;
    avifResult result = avifImageAllocatePlanes(image, AVIF_PLANES_YUV);
    if (result == AVIF_RESULT_OK &&
        (image->yuvPlanes[AVIF_CHAN_Y] == NULL || image->yuvPlanes[AVIF_CHAN_U] == NULL ||
         image->yuvPlanes[AVIF_CHAN_V] == NULL ||
         image->yuvRowBytes[AVIF_CHAN_Y] != BG_AVIF_COLOUR_PARITY_WIDTH ||
         image->yuvRowBytes[AVIF_CHAN_U] != BG_AVIF_COLOUR_PARITY_WIDTH ||
         image->yuvRowBytes[AVIF_CHAN_V] != BG_AVIF_COLOUR_PARITY_WIDTH)) {
        result = BG_AVIF_STATUS_CONTRACT;
        bg_copy_diagnostic(diagnostic, "unexpected libavif YUV444 plane allocation");
    }
    if (result == AVIF_RESULT_OK) {
        memcpy(image->yuvPlanes[AVIF_CHAN_Y], y, expected_plane);
        memcpy(image->yuvPlanes[AVIF_CHAN_U], u, expected_plane);
        memcpy(image->yuvPlanes[AVIF_CHAN_V], v, expected_plane);
        avifRGBImage output;
        avifRGBImageSetDefaults(&output, image);
        output.depth = 8;
        output.format = AVIF_RGB_FORMAT_RGB;
        output.chromaUpsampling = AVIF_CHROMA_UPSAMPLING_BEST_QUALITY;
        output.avoidLibYUV = AVIF_TRUE;
        output.ignoreAlpha = AVIF_TRUE;
        output.alphaPremultiplied = AVIF_FALSE;
        output.maxThreads = 1;
        output.pixels = rgb;
        output.rowBytes = BG_AVIF_COLOUR_PARITY_WIDTH * 3u;
        result = avifImageYUVToRGB(image, &output);
    }
    if (result != AVIF_RESULT_OK && diagnostic != NULL && diagnostic[0] == '\0') {
        bg_copy_diagnostic(diagnostic, avifResultToString(result));
    }
    avifImageDestroy(image);
    return result;
}

static int bg_validate_decoded_image(const avifDecoder * decoder,
                                     uint32_t width,
                                     uint32_t height,
                                     char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES])
{
    const avifImage * image = decoder->image;
    if (image == NULL || image->width != width || image->height != height ||
        image->depth != 8 || image->yuvFormat != AVIF_PIXEL_FORMAT_YUV444 ||
        image->yuvRange != AVIF_RANGE_FULL ||
        image->colorPrimaries != AVIF_COLOR_PRIMARIES_BT709 ||
        image->transferCharacteristics != AVIF_TRANSFER_CHARACTERISTICS_SRGB ||
        image->matrixCoefficients != AVIF_MATRIX_COEFFICIENTS_BT601 ||
        image->alphaPremultiplied || !decoder->alphaPresent ||
        image->transformFlags != AVIF_TRANSFORM_NONE || image->icc.size != 0 ||
        image->exif.size != 0 || image->xmp.size != 0 || image->numProperties != 0 ||
        image->gainMap != NULL || decoder->imageCount != 1 ||
        decoder->imageSequenceTrackPresent || decoder->progressiveState != AVIF_PROGRESSIVE_STATE_UNAVAILABLE) {
        bg_copy_diagnostic(diagnostic, "encoded output violates the narrow test-decoder contract");
        return BG_AVIF_STATUS_CONTRACT;
    }
    return AVIF_RESULT_OK;
}

int bg_avif_decode_rgba8_for_test(const uint8_t * encoded,
                                  size_t encoded_size,
                                  uint32_t width,
                                  uint32_t height,
                                  uint32_t pixel_limit,
                                  uint32_t dimension_limit,
                                  uint8_t * rgba,
                                  size_t rgba_size,
                                  char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES])
{
    size_t expected_rgba_size = 0;
    bg_copy_diagnostic(diagnostic, NULL);
    if (encoded == NULL || encoded_size == 0 || rgba == NULL ||
        pixel_limit == 0 || dimension_limit == 0 ||
        !bg_checked_rgba_size(width, height, &expected_rgba_size) ||
        rgba_size != expected_rgba_size) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    const char * backend = bg_avif_encode_decoder_name();
    if (backend == NULL || strcmp(backend, "dav1d") != 0) {
        bg_copy_diagnostic(diagnostic, "explicit dav1d decoder backend is unavailable");
        return BG_AVIF_STATUS_CONTRACT;
    }

    avifDecoder * decoder = avifDecoderCreate();
    if (decoder == NULL) {
        return AVIF_RESULT_OUT_OF_MEMORY;
    }
    decoder->codecChoice = AVIF_CODEC_CHOICE_DAV1D;
    decoder->maxThreads = 1;
    decoder->allowProgressive = AVIF_FALSE;
    decoder->allowIncremental = AVIF_FALSE;
    decoder->ignoreExif = AVIF_FALSE;
    decoder->ignoreXMP = AVIF_FALSE;
    decoder->imageSizeLimit = pixel_limit;
    decoder->imageDimensionLimit = dimension_limit;
    decoder->imageCountLimit = 1;
    decoder->strictFlags = AVIF_STRICT_ENABLED;
    decoder->imageContentToDecode = AVIF_IMAGE_CONTENT_COLOR_AND_ALPHA;

    avifResult result = avifDecoderSetSource(decoder, AVIF_DECODER_SOURCE_PRIMARY_ITEM);
    if (result == AVIF_RESULT_OK) {
        result = avifDecoderSetIOMemory(decoder, encoded, encoded_size);
    }
    if (result == AVIF_RESULT_OK) {
        result = avifDecoderParse(decoder);
    }
    if (result == AVIF_RESULT_OK) {
        result = (avifResult)bg_validate_decoded_image(decoder, width, height, diagnostic);
    }
    if (result == AVIF_RESULT_OK) {
        result = avifDecoderNextImage(decoder);
    }
    if (result == AVIF_RESULT_OK) {
        result = (avifResult)bg_validate_decoded_image(decoder, width, height, diagnostic);
    }
    if (result == AVIF_RESULT_OK) {
        avifRGBImage rgb;
        avifRGBImageSetDefaults(&rgb, decoder->image);
        rgb.depth = 8;
        rgb.format = AVIF_RGB_FORMAT_RGBA;
        rgb.chromaUpsampling = AVIF_CHROMA_UPSAMPLING_BEST_QUALITY;
        rgb.avoidLibYUV = AVIF_TRUE;
        rgb.ignoreAlpha = AVIF_FALSE;
        rgb.alphaPremultiplied = AVIF_FALSE;
        rgb.maxThreads = 1;
        rgb.pixels = rgba;
        rgb.rowBytes = width * 4u;
        result = avifImageYUVToRGB(decoder->image, &rgb);
    }
    if (result != AVIF_RESULT_OK && diagnostic != NULL && diagnostic[0] == '\0') {
        bg_copy_diagnostic(diagnostic, decoder->diag.error);
    }
    avifDecoderDestroy(decoder);
    return result;
}
