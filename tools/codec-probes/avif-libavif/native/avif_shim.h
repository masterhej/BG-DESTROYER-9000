#ifndef BG_DESTROYER_AVIF_SHIM_H
#define BG_DESTROYER_AVIF_SHIM_H

#include <stddef.h>
#include <stdint.h>

#define BG_DAV1D_MAX_SEQUENCE_HEADER_OBU_BYTES 4096u
#define BG_DAV1D_FRAME_SIZE_LIMIT 64000000u

typedef struct BgAvifDecoder BgAvifDecoder;

typedef struct BgAvifInfo {
    uint32_t width;
    uint32_t height;
    uint32_t depth;
    uint32_t image_count;
    uint32_t progressive_state;
    uint32_t transform_flags;
    uint32_t yuv_format;
    uint32_t yuv_range;
    uint32_t alpha_present;
    uint32_t alpha_premultiplied;
    uint32_t sequence_track_present;
    uint32_t gain_map_present;
    uint32_t irot_angle;
    uint32_t imir_axis;
    uint32_t color_primaries;
    uint32_t transfer_characteristics;
    uint32_t matrix_coefficients;
    uint32_t clli_max_cll;
    uint32_t clli_max_pall;
    uint64_t icc_size;
    uint64_t exif_size;
    uint64_t color_obu_size;
    uint64_t alpha_obu_size;
    uint64_t extent_offset;
    uint64_t extent_size;
} BgAvifInfo;

typedef struct BgAv1SequenceHeader {
    uint32_t profile;
    uint32_t max_width;
    uint32_t max_height;
    uint32_t pixel_layout;
    uint32_t color_primaries;
    uint32_t transfer_characteristics;
    uint32_t matrix_coefficients;
    uint32_t chroma_sample_position;
    uint32_t bit_depth;
    uint32_t full_range;
    uint32_t operating_points;
    uint32_t major_level;
    uint32_t minor_level;
    uint32_t tier;
    uint32_t still_picture;
    uint32_t reduced_still_picture_header;
    uint32_t timing_info_present;
    uint32_t chroma_subsampling_x;
    uint32_t chroma_subsampling_y;
    uint32_t monochrome;
    uint32_t color_description_present;
    uint32_t film_grain_present;
} BgAv1SequenceHeader;

const char * bg_avif_version(void);
void bg_avif_codec_versions(char output[256]);
const char * bg_avif_result_string(int result);
int bg_dav1d_parse_sequence_header(
    const uint8_t * bytes,
    size_t length,
    BgAv1SequenceHeader * output);

BgAvifDecoder * bg_avif_decoder_create(uint32_t pixel_limit, uint32_t dimension_limit);
void bg_avif_decoder_destroy(BgAvifDecoder * decoder);
int bg_avif_decoder_set_memory(BgAvifDecoder * decoder, const uint8_t * bytes, size_t length);
int bg_avif_decoder_parse(BgAvifDecoder * decoder);
int bg_avif_decoder_info(BgAvifDecoder * decoder, BgAvifInfo * output);
int bg_avif_decoder_next_image(BgAvifDecoder * decoder);
int bg_avif_decoder_to_rgba8(BgAvifDecoder * decoder, uint8_t * output, size_t output_size);
const char * bg_avif_decoder_diagnostic(const BgAvifDecoder * decoder);

#endif
