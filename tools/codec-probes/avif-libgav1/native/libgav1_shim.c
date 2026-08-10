#include "libgav1_shim.h"

#include <gav1/decoder.h>
#include <gav1/decoder_settings.h>
#include <gav1/frame_buffer.h>

#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if BG_LIBGAV1_EXPECTED_MAX_BITDEPTH != 8
#error "This qualification shim requires the reviewed 8-bit libgav1 build"
#endif

typedef struct BgLibgav1Allocation {
    uint8_t *plane[3];
    size_t bytes[3];
    size_t total_bytes;
    struct BgLibgav1Allocation *next;
} BgLibgav1Allocation;

typedef struct BgLibgav1CallbackState {
    BgLibgav1DecodeExpectation expectation;
    int sequence_changes;
    int allocation_count;
    int failure;
    int native_status;
    size_t live_native_bytes;
    BgLibgav1Allocation *allocations;
} BgLibgav1CallbackState;

struct BgLibgav1Decoder {
    Libgav1Decoder *inner;
    BgLibgav1CallbackState callbacks;
    int output_returned;
    int eos_signaled;
    int failure;
    int native_status;
};

static int bg_checked_u64_add(uint64_t left, uint64_t right, uint64_t *output) {
    if (left > UINT64_MAX - right) return 0;
    *output = left + right;
    return 1;
}

static int bg_checked_u64_multiply(uint64_t left, uint64_t right, uint64_t *output) {
    if (left != 0 && right > UINT64_MAX / left) return 0;
    *output = left * right;
    return 1;
}

static int bg_valid_alignment(int alignment) {
    return alignment > 0 && alignment <= 4096 && (alignment & (alignment - 1)) == 0;
}

static int bg_valid_expectation(const BgLibgav1DecodeExpectation *expectation) {
    uint64_t pixels = 0;
    if (expectation == NULL || expectation->width == 0 || expectation->height == 0 ||
        expectation->width > BG_LIBGAV1_MAX_DIMENSION || expectation->height > BG_LIBGAV1_MAX_DIMENSION ||
        expectation->bitdepth != 8 || expectation->maximum_native_bytes == 0 ||
        !bg_checked_u64_multiply(expectation->width, expectation->height, &pixels) ||
        pixels > BG_LIBGAV1_MAX_PIXELS) return 0;
    return expectation->image_format == kLibgav1ImageFormatYuv444 ||
           expectation->image_format == kLibgav1ImageFormatMonochrome400;
}

static void bg_free_allocation(BgLibgav1Allocation *allocation) {
    if (allocation == NULL) return;
    free(allocation->plane[0]);
    free(allocation->plane[1]);
    free(allocation->plane[2]);
    free(allocation);
}

static void bg_free_all_allocations(BgLibgav1CallbackState *state) {
    BgLibgav1Allocation *current = state->allocations;
    while (current != NULL) {
        BgLibgav1Allocation *next = current->next;
        bg_free_allocation(current);
        current = next;
    }
    state->allocations = NULL;
    state->live_native_bytes = 0;
    state->allocation_count = 0;
}

static void bg_record_callback_failure(BgLibgav1CallbackState *state, int status) {
    if (state->failure == BG_LIBGAV1_OK) state->failure = status;
}

static int bg_callback_parameters_match(
    const BgLibgav1CallbackState *state, int bitdepth, Libgav1ImageFormat image_format,
    int width, int height, int left_border, int right_border, int top_border,
    int bottom_border, int stride_alignment) {
    return bitdepth == 8 && (uint32_t)image_format == state->expectation.image_format &&
           width > 0 && height > 0 && (uint32_t)width == state->expectation.width &&
           (uint32_t)height == state->expectation.height && left_border >= 0 &&
           right_border >= 0 && top_border >= 0 && bottom_border >= 0 &&
           bg_valid_alignment(stride_alignment);
}

static Libgav1StatusCode bg_on_size_changed(
    void *callback_private_data, int bitdepth, Libgav1ImageFormat image_format,
    int width, int height, int left_border, int right_border, int top_border,
    int bottom_border, int stride_alignment) {
    BgLibgav1CallbackState *state = (BgLibgav1CallbackState *)callback_private_data;
    if (state == NULL || state->sequence_changes != 0 ||
        !bg_callback_parameters_match(state, bitdepth, image_format, width, height,
                                      left_border, right_border, top_border,
                                      bottom_border, stride_alignment)) {
        if (state != NULL) bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        return kLibgav1StatusResourceExhausted;
    }
    state->sequence_changes = 1;
    return kLibgav1StatusOk;
}

static Libgav1StatusCode bg_get_frame_buffer(
    void *callback_private_data, int bitdepth, Libgav1ImageFormat image_format,
    int width, int height, int left_border, int right_border, int top_border,
    int bottom_border, int stride_alignment, Libgav1FrameBuffer *frame_buffer) {
    BgLibgav1CallbackState *state = (BgLibgav1CallbackState *)callback_private_data;
    Libgav1FrameBufferInfo info;
    BgLibgav1Allocation *allocation = NULL;
    uint64_t total = 0;
    uint64_t new_live = 0;
    int plane_count;
    int index;
    if (state == NULL || frame_buffer == NULL || state->sequence_changes != 1 ||
        !bg_callback_parameters_match(state, bitdepth, image_format, width, height,
                                      left_border, right_border, top_border,
                                      bottom_border, stride_alignment)) {
        if (state != NULL) bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        return kLibgav1StatusResourceExhausted;
    }
    memset(&info, 0, sizeof(info));
    const Libgav1StatusCode info_status = Libgav1ComputeFrameBufferInfo(
        bitdepth, image_format, width, height, left_border, right_border,
        top_border, bottom_border, stride_alignment, &info);
    if (info_status != kLibgav1StatusOk || info.y_buffer_size == 0 ||
        (image_format != kLibgav1ImageFormatMonochrome400 && info.uv_buffer_size == 0) ||
        info.y_stride < width ||
        (image_format != kLibgav1ImageFormatMonochrome400 && info.uv_stride < width)) {
        bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        state->native_status = (int)info_status;
        return kLibgav1StatusResourceExhausted;
    }
    plane_count = image_format == kLibgav1ImageFormatMonochrome400 ? 1 : 3;
    total = info.y_buffer_size;
    if (plane_count == 3 && (!bg_checked_u64_add(total, info.uv_buffer_size, &total) ||
                             !bg_checked_u64_add(total, info.uv_buffer_size, &total))) {
        bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        return kLibgav1StatusResourceExhausted;
    }
    if (!bg_checked_u64_add(state->live_native_bytes, total, &new_live) ||
        new_live > state->expectation.maximum_native_bytes || total > SIZE_MAX) {
        bg_record_callback_failure(state, BG_LIBGAV1_ALLOCATION);
        return kLibgav1StatusResourceExhausted;
    }
    allocation = (BgLibgav1Allocation *)calloc(1, sizeof(*allocation));
    if (allocation == NULL) {
        bg_record_callback_failure(state, BG_LIBGAV1_ALLOCATION);
        return kLibgav1StatusOutOfMemory;
    }
    allocation->bytes[0] = info.y_buffer_size;
    allocation->bytes[1] = plane_count == 3 ? info.uv_buffer_size : 0;
    allocation->bytes[2] = plane_count == 3 ? info.uv_buffer_size : 0;
    allocation->total_bytes = (size_t)total;
    for (index = 0; index < plane_count; ++index) {
        allocation->plane[index] = (uint8_t *)malloc(allocation->bytes[index]);
        if (allocation->plane[index] == NULL) {
            bg_free_allocation(allocation);
            bg_record_callback_failure(state, BG_LIBGAV1_ALLOCATION);
            return kLibgav1StatusOutOfMemory;
        }
    }
    memset(frame_buffer, 0, sizeof(*frame_buffer));
    const Libgav1StatusCode set_status = Libgav1SetFrameBuffer(
        &info, allocation->plane[0], allocation->plane[1], allocation->plane[2], allocation, frame_buffer);
    if (set_status != kLibgav1StatusOk) {
        bg_free_allocation(allocation);
        bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        state->native_status = (int)set_status;
        return kLibgav1StatusResourceExhausted;
    }
    allocation->next = state->allocations;
    state->allocations = allocation;
    state->live_native_bytes = (size_t)new_live;
    ++state->allocation_count;
    return kLibgav1StatusOk;
}

static void bg_release_frame_buffer(void *callback_private_data, void *buffer_private_data) {
    BgLibgav1CallbackState *state = (BgLibgav1CallbackState *)callback_private_data;
    BgLibgav1Allocation **cursor;
    if (state == NULL || buffer_private_data == NULL) {
        if (state != NULL) bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        return;
    }
    cursor = &state->allocations;
    while (*cursor != NULL && *cursor != buffer_private_data) cursor = &(*cursor)->next;
    if (*cursor == NULL) {
        bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
        return;
    }
    BgLibgav1Allocation *allocation = *cursor;
    *cursor = allocation->next;
    if (allocation->total_bytes > state->live_native_bytes || state->allocation_count <= 0) {
        bg_record_callback_failure(state, BG_LIBGAV1_CALLBACK_CONTRACT);
    } else {
        state->live_native_bytes -= allocation->total_bytes;
        --state->allocation_count;
    }
    bg_free_allocation(allocation);
}

static BgLibgav1Allocation *bg_find_allocation(BgLibgav1CallbackState *state, void *private_data) {
    BgLibgav1Allocation *current = state->allocations;
    while (current != NULL) {
        if (current == private_data) return current;
        current = current->next;
    }
    return NULL;
}

static int bg_plane_is_valid(const uint8_t *plane, int stride, uint32_t width, uint32_t height,
                             const uint8_t *base, size_t bytes) {
    uint64_t row_tail = 0;
    uintptr_t plane_address;
    uintptr_t base_address;
    uint64_t offset;
    if (plane == NULL || base == NULL || stride < 0 || (uint32_t)stride < width || width == 0 || height == 0 ||
        !bg_checked_u64_multiply((uint64_t)(height - 1), (uint64_t)(uint32_t)stride, &row_tail) ||
        !bg_checked_u64_add(row_tail, width, &row_tail)) return 0;
    plane_address = (uintptr_t)plane;
    base_address = (uintptr_t)base;
    if (plane_address < base_address) return 0;
    offset = (uint64_t)(plane_address - base_address);
    return offset <= bytes && row_tail <= bytes - offset;
}

static int bg_validate_output_frame(BgLibgav1Decoder *decoder, const Libgav1DecoderBuffer *decoded,
                                    BgLibgav1Frame *out) {
    BgLibgav1CallbackState *state = &decoder->callbacks;
    BgLibgav1Allocation *allocation;
    const int monochrome = state->expectation.image_format == kLibgav1ImageFormatMonochrome400;
    if (decoded == NULL || state->failure != BG_LIBGAV1_OK || state->sequence_changes != 1 ||
        decoded->bitdepth != 8 || (uint32_t)decoded->image_format != state->expectation.image_format ||
        (uint32_t)decoded->color_range != state->expectation.color_range ||
        (uint32_t)decoded->color_primary != state->expectation.color_primary ||
        (uint32_t)decoded->transfer_characteristics != state->expectation.transfer_characteristics ||
        (uint32_t)decoded->matrix_coefficients != state->expectation.matrix_coefficients ||
        decoded->displayed_width[0] <= 0 || decoded->displayed_height[0] <= 0 ||
        (uint32_t)decoded->displayed_width[0] != state->expectation.width ||
        (uint32_t)decoded->displayed_height[0] != state->expectation.height ||
        decoded->spatial_id != 0 || decoded->temporal_id != 0) return BG_LIBGAV1_FRAME_CONTRACT;
    allocation = bg_find_allocation(state, decoded->buffer_private_data);
    if (allocation == NULL || !bg_plane_is_valid(decoded->plane[0], decoded->stride[0], state->expectation.width,
                                                   state->expectation.height, allocation->plane[0], allocation->bytes[0])) return BG_LIBGAV1_FRAME_CONTRACT;
    if (monochrome) {
        if (decoded->plane[1] != NULL || decoded->plane[2] != NULL || decoded->stride[1] != 0 || decoded->stride[2] != 0) return BG_LIBGAV1_FRAME_CONTRACT;
    } else if (decoded->displayed_width[1] != (int)state->expectation.width ||
               decoded->displayed_height[1] != (int)state->expectation.height ||
               decoded->displayed_width[2] != (int)state->expectation.width ||
               decoded->displayed_height[2] != (int)state->expectation.height ||
               !bg_plane_is_valid(decoded->plane[1], decoded->stride[1], state->expectation.width,
                                  state->expectation.height, allocation->plane[1], allocation->bytes[1]) ||
               !bg_plane_is_valid(decoded->plane[2], decoded->stride[2], state->expectation.width,
                                  state->expectation.height, allocation->plane[2], allocation->bytes[2])) return BG_LIBGAV1_FRAME_CONTRACT;
    memset(out, 0, sizeof(*out));
    out->width = state->expectation.width;
    out->height = state->expectation.height;
    out->bitdepth = 8;
    out->image_format = (uint32_t)decoded->image_format;
    out->color_range = (uint32_t)decoded->color_range;
    out->color_primary = (uint32_t)decoded->color_primary;
    out->transfer_characteristics = (uint32_t)decoded->transfer_characteristics;
    out->matrix_coefficients = (uint32_t)decoded->matrix_coefficients;
    memcpy(out->stride, decoded->stride, sizeof(out->stride));
    memcpy(out->plane, decoded->plane, sizeof(out->plane));
    return BG_LIBGAV1_OK;
}

int bg_libgav1_max_bitdepth(void) { return Libgav1DecoderGetMaxBitdepth(); }

int bg_libgav1_decode_one(const uint8_t *sample, size_t sample_length,
                          const BgLibgav1DecodeExpectation *expectation,
                          BgLibgav1Decoder **decoder_out, BgLibgav1Frame *frame_out) {
    BgLibgav1Decoder *decoder;
    Libgav1DecoderSettings settings;
    const Libgav1DecoderBuffer *native_frame = NULL;
    Libgav1StatusCode status;
    int result;
    if (sample == NULL || sample_length == 0 || sample_length > BG_LIBGAV1_MAX_SAMPLE_BYTES || decoder_out == NULL ||
        frame_out == NULL || !bg_valid_expectation(expectation) || Libgav1DecoderGetMaxBitdepth() != BG_LIBGAV1_EXPECTED_MAX_BITDEPTH) return BG_LIBGAV1_INVALID_ARGUMENT;
    *decoder_out = NULL;
    memset(frame_out, 0, sizeof(*frame_out));
    decoder = (BgLibgav1Decoder *)calloc(1, sizeof(*decoder));
    if (decoder == NULL) return BG_LIBGAV1_ALLOCATION;
    decoder->callbacks.expectation = *expectation;
    Libgav1DecoderSettingsInitDefault(&settings);
    settings.threads = 1;
    settings.frame_parallel = 0;
    settings.blocking_dequeue = 0;
    settings.output_all_layers = 0;
    settings.operating_point = 0;
    settings.parse_only = 0;
    settings.on_frame_buffer_size_changed = bg_on_size_changed;
    settings.get_frame_buffer = bg_get_frame_buffer;
    settings.release_frame_buffer = bg_release_frame_buffer;
    settings.release_input_buffer = NULL;
    settings.callback_private_data = &decoder->callbacks;
    status = Libgav1DecoderCreate(&settings, &decoder->inner);
    if (status != kLibgav1StatusOk || decoder->inner == NULL) {
        decoder->native_status = (int)status;
        bg_libgav1_destroy(decoder);
        return BG_LIBGAV1_NATIVE_STATUS;
    }
    status = Libgav1DecoderEnqueueFrame(decoder->inner, sample, sample_length, 0, NULL);
    if (status != kLibgav1StatusOk) {
        decoder->native_status = (int)status;
        bg_libgav1_destroy(decoder);
        return BG_LIBGAV1_NATIVE_STATUS;
    }
    status = Libgav1DecoderDequeueFrame(decoder->inner, &native_frame);
    if (status != kLibgav1StatusOk) {
        decoder->native_status = (int)status;
        result = decoder->callbacks.failure != BG_LIBGAV1_OK ? decoder->callbacks.failure : BG_LIBGAV1_NATIVE_STATUS;
        bg_libgav1_destroy(decoder);
        return result;
    }
    result = bg_validate_output_frame(decoder, native_frame, frame_out);
    if (result != BG_LIBGAV1_OK) {
        decoder->failure = result;
        bg_libgav1_destroy(decoder);
        return result;
    }
    decoder->output_returned = 1;
    *decoder_out = decoder;
    return BG_LIBGAV1_OK;
}

int bg_libgav1_finish(BgLibgav1Decoder *decoder) {
    const Libgav1DecoderBuffer *extra = NULL;
    Libgav1StatusCode status;
    if (decoder == NULL || decoder->inner == NULL || !decoder->output_returned || decoder->eos_signaled) return BG_LIBGAV1_INVALID_ARGUMENT;
    status = Libgav1DecoderDequeueFrame(decoder->inner, &extra);
    if (status != kLibgav1StatusNothingToDequeue || extra != NULL || decoder->callbacks.failure != BG_LIBGAV1_OK) {
        decoder->native_status = (int)status;
        decoder->failure = BG_LIBGAV1_EOS_CONTRACT;
        return BG_LIBGAV1_EOS_CONTRACT;
    }
    status = Libgav1DecoderSignalEOS(decoder->inner);
    if (status != kLibgav1StatusOk || decoder->callbacks.failure != BG_LIBGAV1_OK) {
        decoder->native_status = (int)status;
        decoder->failure = BG_LIBGAV1_EOS_CONTRACT;
        return BG_LIBGAV1_EOS_CONTRACT;
    }
    decoder->eos_signaled = 1;
    return BG_LIBGAV1_OK;
}

void bg_libgav1_destroy(BgLibgav1Decoder *decoder) {
    if (decoder == NULL) return;
    if (decoder->inner != NULL) {
        if (!decoder->eos_signaled) (void)Libgav1DecoderSignalEOS(decoder->inner);
        Libgav1DecoderDestroy(decoder->inner);
    }
    bg_free_all_allocations(&decoder->callbacks);
    free(decoder);
}

const char *bg_libgav1_diagnostic(const BgLibgav1Decoder *decoder) {
    if (decoder == NULL) return "decoder unavailable";
    if (decoder->failure != BG_LIBGAV1_OK) return "decoded frame or EOS contract rejected";
    if (decoder->callbacks.failure != BG_LIBGAV1_OK) return "frame-buffer callback contract rejected";
    if (decoder->native_status != 0) return Libgav1GetErrorString((Libgav1StatusCode)decoder->native_status);
    return "no diagnostic";
}

int bg_libgav1_test_callback_contract(const BgLibgav1DecodeExpectation *expectation,
                                      uint32_t supplied_bitdepth, uint32_t supplied_image_format,
                                      uint32_t supplied_width, uint32_t supplied_height,
                                      uint32_t invoke_size_changed_twice) {
    BgLibgav1CallbackState state;
    Libgav1FrameBuffer frame_buffer;
    Libgav1StatusCode status;
    if (!bg_valid_expectation(expectation)) return BG_LIBGAV1_INVALID_ARGUMENT;
    memset(&state, 0, sizeof(state));
    memset(&frame_buffer, 0, sizeof(frame_buffer));
    state.expectation = *expectation;
    status = bg_on_size_changed(&state, (int)supplied_bitdepth, (Libgav1ImageFormat)supplied_image_format,
                                (int)supplied_width, (int)supplied_height, 0, 0, 0, 0, 1);
    if (status == kLibgav1StatusOk && invoke_size_changed_twice != 0) {
        status = bg_on_size_changed(&state, (int)supplied_bitdepth, (Libgav1ImageFormat)supplied_image_format,
                                    (int)supplied_width, (int)supplied_height, 0, 0, 0, 0, 1);
    }
    if (status == kLibgav1StatusOk) {
        status = bg_get_frame_buffer(&state, (int)supplied_bitdepth, (Libgav1ImageFormat)supplied_image_format,
                                     (int)supplied_width, (int)supplied_height, 0, 0, 0, 0, 1, &frame_buffer);
    }
    bg_free_all_allocations(&state);
    return status == kLibgav1StatusOk ? state.failure :
           (state.failure == BG_LIBGAV1_OK ? BG_LIBGAV1_CALLBACK_CONTRACT : state.failure);
}

int bg_libgav1_test_create_destroy(void) {
    Libgav1DecoderSettings settings;
    Libgav1Decoder *decoder = NULL;
    Libgav1StatusCode status;
    if (Libgav1DecoderGetMaxBitdepth() != BG_LIBGAV1_EXPECTED_MAX_BITDEPTH) return BG_LIBGAV1_INVALID_ARGUMENT;
    Libgav1DecoderSettingsInitDefault(&settings);
    settings.threads = 1;
    settings.frame_parallel = 0;
    settings.output_all_layers = 0;
    settings.parse_only = 0;
    status = Libgav1DecoderCreate(&settings, &decoder);
    if (status != kLibgav1StatusOk || decoder == NULL) return BG_LIBGAV1_NATIVE_STATUS;
    status = Libgav1DecoderSignalEOS(decoder);
    Libgav1DecoderDestroy(decoder);
    return status == kLibgav1StatusOk ? BG_LIBGAV1_OK : BG_LIBGAV1_NATIVE_STATUS;
}
