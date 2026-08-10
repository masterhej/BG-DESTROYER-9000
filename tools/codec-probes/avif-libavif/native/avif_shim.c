#include "avif_shim.h"

#include <avif/avif.h>
#include <dav1d/dav1d.h>
#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>

#if AVIF_VERSION != BG_EXPECTED_AVIF_VERSION
#error "This qualification shim requires the exact reviewed libavif headers"
#endif

#if DAV1D_API_VERSION_MAJOR != 7 || DAV1D_API_VERSION_MINOR != 0 || DAV1D_API_VERSION_PATCH != 0
#error "This qualification shim requires the exact reviewed dav1d headers"
#endif

struct BgAvifDecoder {
    avifDecoder * inner;
};

_Static_assert(sizeof(BgAv1SequenceHeader) == 88u, "unexpected BgAv1SequenceHeader size");
_Static_assert(_Alignof(BgAv1SequenceHeader) == _Alignof(uint32_t), "unexpected BgAv1SequenceHeader alignment");
_Static_assert(offsetof(BgAv1SequenceHeader, film_grain_present) == 84u, "unexpected BgAv1SequenceHeader field layout");

const char * bg_avif_version(void) { return avifVersion(); }

void bg_avif_codec_versions(char output[256]) { avifCodecVersions(output); }

const char * bg_avif_result_string(int result) { return avifResultToString((avifResult)result); }

static int bg_dav1d_validate_sequence_header_strict(const uint8_t * bytes, size_t length)
{
    if (bytes == NULL || length == 0 || length > BG_DAV1D_MAX_SEQUENCE_HEADER_OBU_BYTES) {
        return -EINVAL;
    }

    Dav1dSettings settings;
    dav1d_default_settings(&settings);
    settings.n_threads = 1;
    settings.max_frame_delay = 1;
    settings.apply_grain = 0;
    settings.all_layers = 0;
    settings.frame_size_limit = BG_DAV1D_FRAME_SIZE_LIMIT;
    settings.strict_std_compliance = 1;
    settings.output_invisible_frames = 0;
    settings.logger.cookie = NULL;
    settings.logger.callback = NULL;

    Dav1dContext * context = NULL;
    int result = dav1d_open(&context, &settings);
    if (result != 0) {
        return result;
    }

    Dav1dData data;
    memset(&data, 0, sizeof(data));
    uint8_t * owned_bytes = dav1d_data_create(&data, length);
    if (owned_bytes == NULL) {
        result = -ENOMEM;
    } else {
        memcpy(owned_bytes, bytes, length);
        result = dav1d_send_data(context, &data);
    }

    /* On success dav1d_send_data() clears the caller's reference. On failure
     * it drops the context's reference but leaves the caller's reference live.
     * Unref is therefore required and safe on every path. */
    dav1d_data_unref(&data);
    dav1d_close(&context);
    return result;
}

int bg_dav1d_parse_sequence_header(
    const uint8_t * bytes,
    size_t length,
    BgAv1SequenceHeader * output)
{
    if (bytes == NULL || length == 0 ||
        length > BG_DAV1D_MAX_SEQUENCE_HEADER_OBU_BYTES || output == NULL) {
        return -EINVAL;
    }
    Dav1dSequenceHeader parsed;
    memset(&parsed, 0, sizeof(parsed));
    memset(output, 0, sizeof(*output));
    const int result = dav1d_parse_sequence_header(&parsed, bytes, length);
    if (result != 0) {
        return result;
    }
    const int strict_result = bg_dav1d_validate_sequence_header_strict(bytes, length);
    if (strict_result != 0) {
        return strict_result;
    }
    if (parsed.max_width <= 0 || parsed.max_height <= 0 || parsed.hbd > 2) {
        return -EINVAL;
    }

    output->profile = parsed.profile;
    output->max_width = (uint32_t)parsed.max_width;
    output->max_height = (uint32_t)parsed.max_height;
    output->pixel_layout = (uint32_t)parsed.layout;
    output->color_primaries = (uint32_t)parsed.pri;
    output->transfer_characteristics = (uint32_t)parsed.trc;
    output->matrix_coefficients = (uint32_t)parsed.mtrx;
    output->chroma_sample_position = (uint32_t)parsed.chr;
    output->bit_depth = 8u + 2u * parsed.hbd;
    output->full_range = parsed.color_range;
    output->operating_points = parsed.num_operating_points;
    if (parsed.num_operating_points > 0) {
        output->major_level = parsed.operating_points[0].major_level;
        output->minor_level = parsed.operating_points[0].minor_level;
        output->tier = parsed.operating_points[0].tier;
    }
    output->still_picture = parsed.still_picture;
    output->reduced_still_picture_header = parsed.reduced_still_picture_header;
    output->timing_info_present = parsed.timing_info_present;
    output->chroma_subsampling_x = parsed.ss_hor;
    output->chroma_subsampling_y = parsed.ss_ver;
    output->monochrome = parsed.monochrome;
    output->color_description_present = parsed.color_description_present;
    output->film_grain_present = parsed.film_grain_present;
    return 0;
}

BgAvifDecoder * bg_avif_decoder_create(uint32_t pixel_limit, uint32_t dimension_limit)
{
    if (pixel_limit == 0 || dimension_limit == 0) {
        return NULL;
    }
    BgAvifDecoder * wrapper = (BgAvifDecoder *)calloc(1, sizeof(BgAvifDecoder));
    if (wrapper == NULL) {
        return NULL;
    }
    wrapper->inner = avifDecoderCreate();
    if (wrapper->inner == NULL) {
        free(wrapper);
        return NULL;
    }
    wrapper->inner->codecChoice = AVIF_CODEC_CHOICE_DAV1D;
    wrapper->inner->maxThreads = 1;
    wrapper->inner->allowProgressive = AVIF_FALSE;
    wrapper->inner->allowIncremental = AVIF_FALSE;
    /* Rust rejects every declared Exif item before this constructor is called.
     * Keep libavif from materializing an external Exif payload even if its
     * parser sees a representation the conservative preflight did not expect. */
    wrapper->inner->ignoreExif = AVIF_TRUE;
    wrapper->inner->ignoreXMP = AVIF_TRUE;
    wrapper->inner->imageSizeLimit = pixel_limit;
    wrapper->inner->imageDimensionLimit = dimension_limit;
    wrapper->inner->imageCountLimit = 1;
    wrapper->inner->strictFlags = AVIF_STRICT_ENABLED;
    wrapper->inner->imageContentToDecode = AVIF_IMAGE_CONTENT_COLOR_AND_ALPHA;
    if (avifDecoderSetSource(wrapper->inner, AVIF_DECODER_SOURCE_PRIMARY_ITEM) != AVIF_RESULT_OK) {
        avifDecoderDestroy(wrapper->inner);
        free(wrapper);
        return NULL;
    }
    return wrapper;
}

void bg_avif_decoder_destroy(BgAvifDecoder * decoder)
{
    if (decoder != NULL) {
        avifDecoderDestroy(decoder->inner);
        free(decoder);
    }
}

int bg_avif_decoder_set_memory(BgAvifDecoder * decoder, const uint8_t * bytes, size_t length)
{
    if (decoder == NULL || bytes == NULL || length == 0) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    return avifDecoderSetIOMemory(decoder->inner, bytes, length);
}

int bg_avif_decoder_parse(BgAvifDecoder * decoder)
{
    if (decoder == NULL) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    return avifDecoderParse(decoder->inner);
}

int bg_avif_decoder_info(BgAvifDecoder * decoder, BgAvifInfo * output)
{
    if (decoder == NULL || output == NULL || decoder->inner->image == NULL) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    const avifImage * image = decoder->inner->image;
    avifExtent extent;
    const avifResult extent_result = avifDecoderNthImageMaxExtent(decoder->inner, 0, &extent);
    if (extent_result != AVIF_RESULT_OK) {
        return extent_result;
    }
    memset(output, 0, sizeof(*output));
    output->width = image->width;
    output->height = image->height;
    output->depth = image->depth;
    output->image_count = (decoder->inner->imageCount < 0) ? 0u : (uint32_t)decoder->inner->imageCount;
    output->progressive_state = (uint32_t)decoder->inner->progressiveState;
    output->transform_flags = image->transformFlags;
    output->yuv_format = (uint32_t)image->yuvFormat;
    output->yuv_range = (uint32_t)image->yuvRange;
    output->alpha_present = decoder->inner->alphaPresent ? 1u : 0u;
    output->alpha_premultiplied = image->alphaPremultiplied ? 1u : 0u;
    output->sequence_track_present = decoder->inner->imageSequenceTrackPresent ? 1u : 0u;
    output->gain_map_present = (image->gainMap != NULL) ? 1u : 0u;
    output->irot_angle = image->irot.angle;
    output->imir_axis = image->imir.axis;
    output->color_primaries = image->colorPrimaries;
    output->transfer_characteristics = image->transferCharacteristics;
    output->matrix_coefficients = image->matrixCoefficients;
    output->clli_max_cll = image->clli.maxCLL;
    output->clli_max_pall = image->clli.maxPALL;
    output->icc_size = (uint64_t)image->icc.size;
    output->exif_size = (uint64_t)image->exif.size;
    output->color_obu_size = (uint64_t)decoder->inner->ioStats.colorOBUSize;
    output->alpha_obu_size = (uint64_t)decoder->inner->ioStats.alphaOBUSize;
    output->extent_offset = extent.offset;
    output->extent_size = (uint64_t)extent.size;
    return AVIF_RESULT_OK;
}

int bg_avif_decoder_next_image(BgAvifDecoder * decoder)
{
    if (decoder == NULL) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    return avifDecoderNextImage(decoder->inner);
}

int bg_avif_decoder_to_rgba8(BgAvifDecoder * decoder, uint8_t * output, size_t output_size)
{
    if (decoder == NULL || output == NULL || decoder->inner->image == NULL) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    const avifImage * image = decoder->inner->image;
    if (image->width > UINT32_MAX / 4u) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }
    const uint32_t row_bytes = image->width * 4u;
    if ((size_t)image->height > SIZE_MAX / (size_t)row_bytes ||
        output_size < (size_t)row_bytes * (size_t)image->height) {
        return AVIF_RESULT_INVALID_ARGUMENT;
    }

    avifRGBImage rgb;
    avifRGBImageSetDefaults(&rgb, image);
    rgb.depth = 8;
    rgb.format = AVIF_RGB_FORMAT_RGBA;
    rgb.chromaUpsampling = AVIF_CHROMA_UPSAMPLING_BEST_QUALITY;
    rgb.avoidLibYUV = AVIF_TRUE;
    rgb.ignoreAlpha = AVIF_FALSE;
    rgb.alphaPremultiplied = AVIF_FALSE;
    rgb.maxThreads = 1;
    rgb.pixels = output;
    rgb.rowBytes = row_bytes;
    return avifImageYUVToRGB(image, &rgb);
}

const char * bg_avif_decoder_diagnostic(const BgAvifDecoder * decoder)
{
    if (decoder == NULL) {
        return "decoder unavailable";
    }
    return decoder->inner->diag.error;
}
