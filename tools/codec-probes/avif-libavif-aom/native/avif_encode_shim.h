#ifndef BG_AVIF_ENCODE_SHIM_H
#define BG_AVIF_ENCODE_SHIM_H

#include <stddef.h>
#include <stdint.h>

#define BG_AVIF_DIAGNOSTIC_BYTES 256
#define BG_AVIF_STATUS_OUTPUT_LIMIT (-1)
#define BG_AVIF_STATUS_CONTRACT (-2)
#define BG_AVIF_MAX_DIMENSION UINT32_C(16384)
#define BG_AVIF_MAX_PIXELS UINT64_C(64000000)
#define BG_AVIF_MAX_RGBA_BYTES UINT64_C(256000000)
#define BG_AVIF_MAX_OUTPUT_BYTES ((size_t)67108864)

typedef struct BgAvifEncoded BgAvifEncoded;

const char * bg_avif_encode_libavif_version(void);
const char * bg_avif_encode_aom_version(void);
void bg_avif_encode_codec_versions(char output[BG_AVIF_DIAGNOSTIC_BYTES]);
const char * bg_avif_encode_backend_name(void);
const char * bg_avif_encode_decoder_name(void);
const char * bg_avif_encode_result_string(int result);

// Scalar validation is shared by the encoder and Rust qualification tests so
// every fixed native limit can be exercised without allocating the limit size.
int bg_avif_encode_validate_limits(size_t rgba_size,
                                    uint32_t width,
                                    uint32_t height,
                                    int quality,
                                    size_t output_limit);
int bg_avif_encode_rgba8(const uint8_t * rgba,
                         size_t rgba_size,
                         uint32_t width,
                         uint32_t height,
                         int quality,
                         size_t output_limit,
                         BgAvifEncoded ** output,
                         char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES]);
const uint8_t * bg_avif_encoded_data(const BgAvifEncoded * output);
size_t bg_avif_encoded_size(const BgAvifEncoded * output);
void bg_avif_encoded_destroy(BgAvifEncoded * output);

// This batch conversion bridge is only for the separately gated exhaustive
// qualification harness. It does not parse AVIF, allocate caller-controlled
// dimensions, or provide a production image conversion API. Each plane is exactly
// BG_AVIF_COLOUR_PARITY_PIXELS packed YUV444 samples and output is packed RGB8.
#define BG_AVIF_COLOUR_PARITY_WIDTH UINT32_C(4096)
#define BG_AVIF_COLOUR_PARITY_HEIGHT UINT32_C(4096)
#define BG_AVIF_COLOUR_PARITY_PIXELS UINT32_C(16777216)
int bg_avif_yuv444_to_rgb8_for_colour_parity(const uint8_t * y,
                                             const uint8_t * u,
                                             const uint8_t * v,
                                             size_t plane_size,
                                             uint8_t * rgb,
                                             size_t rgb_size,
                                             char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES]);

// This narrow in-memory decoder exists only to test encoder output against the
// exact dav1d backend in the reviewed combined static stack. It is not a
// production decoder entry point.
int bg_avif_decode_rgba8_for_test(const uint8_t * encoded,
                                  size_t encoded_size,
                                  uint32_t width,
                                  uint32_t height,
                                  uint32_t pixel_limit,
                                  uint32_t dimension_limit,
                                  uint8_t * rgba,
                                  size_t rgba_size,
                                  char diagnostic[BG_AVIF_DIAGNOSTIC_BYTES]);

#endif
