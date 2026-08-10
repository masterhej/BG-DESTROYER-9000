#ifndef BG_LIBGAV1_SHIM_H
#define BG_LIBGAV1_SHIM_H

#include <stddef.h>
#include <stdint.h>

#define BG_LIBGAV1_MAX_SAMPLE_BYTES 67108864u
#define BG_LIBGAV1_MAX_DIMENSION 16384u
#define BG_LIBGAV1_MAX_PIXELS 64000000u

typedef struct BgLibgav1Decoder BgLibgav1Decoder;

/* Public libgav1 enum discriminants are carried as fixed-width integers so
 * Rust does not reproduce a libgav1 ABI struct. */
typedef struct BgLibgav1DecodeExpectation {
    uint32_t width;
    uint32_t height;
    uint32_t bitdepth;
    uint32_t image_format;
    uint32_t color_range;
    uint32_t color_primary;
    uint32_t transfer_characteristics;
    uint32_t matrix_coefficients;
    uint64_t maximum_native_bytes;
} BgLibgav1DecodeExpectation;

typedef struct BgLibgav1Frame {
    uint32_t width;
    uint32_t height;
    uint32_t bitdepth;
    uint32_t image_format;
    uint32_t color_range;
    uint32_t color_primary;
    uint32_t transfer_characteristics;
    uint32_t matrix_coefficients;
    int32_t stride[3];
    uint8_t *plane[3];
} BgLibgav1Frame;

enum {
    BG_LIBGAV1_OK = 0,
    BG_LIBGAV1_INVALID_ARGUMENT = -1,
    BG_LIBGAV1_NATIVE_STATUS = -2,
    BG_LIBGAV1_CALLBACK_CONTRACT = -3,
    BG_LIBGAV1_ALLOCATION = -4,
    BG_LIBGAV1_FRAME_CONTRACT = -5,
    BG_LIBGAV1_EOS_CONTRACT = -6,
};

int bg_libgav1_max_bitdepth(void);

int bg_libgav1_decode_one(
    const uint8_t *sample,
    size_t sample_length,
    const BgLibgav1DecodeExpectation *expectation,
    BgLibgav1Decoder **decoder_out,
    BgLibgav1Frame *frame_out);

/* Checks that there is no queued second display frame, then signals EOS. The
 * frame pointers become invalid as soon as this function is called. */
int bg_libgav1_finish(BgLibgav1Decoder *decoder);
void bg_libgav1_destroy(BgLibgav1Decoder *decoder);
const char *bg_libgav1_diagnostic(const BgLibgav1Decoder *decoder);

/* Native-only regression hook. It calls the exact callback implementation
 * directly and never invokes a decoder or accepts a bitstream. */
int bg_libgav1_test_callback_contract(
    const BgLibgav1DecodeExpectation *expectation,
    uint32_t supplied_bitdepth,
    uint32_t supplied_image_format,
    uint32_t supplied_width,
    uint32_t supplied_height,
    uint32_t invoke_size_changed_twice);
int bg_libgav1_test_create_destroy(void);

#endif
