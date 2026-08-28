//! Strict, allocation-bounded DDS decoder core.
//!
//! This module intentionally has no path-based API and is not wired into image
//! discovery. It accepts only one 2D base-level surface: legacy BC1/BC2/BC3,
//! BC4U/BC5U, or direct packed RGB/RGBA, plus the equivalent DX10 BC/RGBA
//! declarations. Arrays, mip chains, cubemaps, volumes, signed BC formats,
//! palettes, luminance layouts, and unknown flags fail closed before any pixel
//! allocation. BC4 maps to grayscale RGBA and BC5 maps to R/G/zero/opaque
//! RGBA; those channel-preserving diagnostic mappings are not color-managed.

use image::RgbaImage;
use thiserror::Error;

const DDS_MAGIC: &[u8; 4] = b"DDS ";
const DDS_HEADER_BYTES: usize = 128;
const DDS_DX10_HEADER_BYTES: usize = 20;
const DDS_HEADER_SIZE: u32 = 124;
const DDS_PIXEL_FORMAT_SIZE: u32 = 32;
const DDS_HEADER_FLAGS_OFFSET: usize = 8;
const DDS_PIXEL_FORMAT_OFFSET: usize = 80;
const DDS_CAPS2_OFFSET: usize = 112;
const DDS_MIP_COUNT_OFFSET: usize = 28;
const DDS_DEPTH_OFFSET: usize = 24;
const DDS_PIXEL_FORMAT_FOUR_CC: u32 = 0x0000_0004;
const DDS_PIXEL_FORMAT_RGB: u32 = 0x0000_0040;
const DDS_PIXEL_FORMAT_ALPHA_PIXELS: u32 = 0x0000_0001;
const DDSD_CAPS: u32 = 0x0000_0001;
const DDSD_HEIGHT: u32 = 0x0000_0002;
const DDSD_WIDTH: u32 = 0x0000_0004;
const DDSD_PIXEL_FORMAT: u32 = 0x0000_1000;
const DDS_CAPS2_CUBEMAP: u32 = 0x0000_0200;
const DDS_CAPS2_VOLUME: u32 = 0x0020_0000;
const MAX_DDS_SIDE: u32 = 65_535;
const MAX_DDS_PIXELS: u64 = 150_000_000;

const FOUR_CC_DXT1: u32 = u32::from_le_bytes(*b"DXT1");
const FOUR_CC_DXT3: u32 = u32::from_le_bytes(*b"DXT3");
const FOUR_CC_DXT5: u32 = u32::from_le_bytes(*b"DXT5");
const FOUR_CC_ATI1: u32 = u32::from_le_bytes(*b"ATI1");
const FOUR_CC_ATI2: u32 = u32::from_le_bytes(*b"ATI2");
const FOUR_CC_BC4U: u32 = u32::from_le_bytes(*b"BC4U");
const FOUR_CC_BC5U: u32 = u32::from_le_bytes(*b"BC5U");
const FOUR_CC_DX10: u32 = u32::from_le_bytes(*b"DX10");

const DXGI_FORMAT_R8G8B8A8_UNORM: u32 = 28;
const DXGI_FORMAT_R8G8B8A8_UNORM_SRGB: u32 = 29;
const DXGI_FORMAT_B8G8R8A8_UNORM: u32 = 87;
const DXGI_FORMAT_B8G8R8A8_UNORM_SRGB: u32 = 91;
const DXGI_FORMAT_BC1_UNORM: u32 = 71;
const DXGI_FORMAT_BC1_UNORM_SRGB: u32 = 72;
const DXGI_FORMAT_BC2_UNORM: u32 = 74;
const DXGI_FORMAT_BC2_UNORM_SRGB: u32 = 75;
const DXGI_FORMAT_BC3_UNORM: u32 = 77;
const DXGI_FORMAT_BC3_UNORM_SRGB: u32 = 78;
const DXGI_FORMAT_BC4_UNORM: u32 = 80;
const DXGI_FORMAT_BC5_UNORM: u32 = 83;
const D3D10_RESOURCE_DIMENSION_TEXTURE2D: u32 = 3;
const D3D10_RESOURCE_MISC_TEXTURECUBE: u32 = 0x4;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DdsFormat {
    Bc1,
    Bc2,
    Bc3,
    Bc4Unorm,
    Bc5Unorm,
    Rgba8,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DdsInfo {
    pub width: u32,
    pub height: u32,
    pub format: DdsFormat,
}

#[derive(Debug, Error, Eq, PartialEq)]
pub enum DdsError {
    #[error("DDS input is shorter than the required header")]
    TruncatedHeader,
    #[error("DDS magic is missing")]
    InvalidMagic,
    #[error("DDS header size {actual} is unsupported")]
    InvalidHeaderSize { actual: u32 },
    #[error("DDS pixel-format size {actual} is unsupported")]
    InvalidPixelFormatSize { actual: u32 },
    #[error("DDS header flags omit a required 2D base-level field")]
    InvalidHeaderFlags,
    #[error("DDS dimensions {width} by {height} exceed supported bounds")]
    Dimensions { width: u32, height: u32 },
    #[error("DDS depth {depth} is unsupported; only 2D surfaces are accepted")]
    Depth { depth: u32 },
    #[error("DDS mip chains are unsupported; got {mip_count} levels")]
    MipChain { mip_count: u32 },
    #[error("DDS cubemaps and volume textures are unsupported")]
    Non2dCaps,
    #[error("DDS DX10 resource dimension {actual} is unsupported")]
    Dx10Dimension { actual: u32 },
    #[error("DDS DX10 arrays and cubemaps are unsupported")]
    Dx10Non2d,
    #[error("DDS pixel format is unsupported: {reason}")]
    UnsupportedFormat { reason: String },
    #[error("DDS declared payload is {expected} bytes but input has {actual} bytes")]
    PayloadLength { expected: usize, actual: usize },
    #[error("DDS packed-channel masks are invalid: {reason}")]
    InvalidMasks { reason: String },
    #[error("DDS arithmetic overflow while computing {what}")]
    Overflow { what: &'static str },
    #[error("DDS decoded image allocation failed")]
    Allocation,
}

#[derive(Clone, Copy, Debug)]
enum DecodeLayout {
    Bc1,
    Bc2,
    Bc3,
    Bc4,
    Bc5,
    Packed(PackedLayout),
}

#[derive(Clone, Copy, Debug)]
struct PackedLayout {
    bytes_per_pixel: usize,
    red_mask: u32,
    green_mask: u32,
    blue_mask: u32,
    alpha_mask: u32,
}

impl DecodeLayout {
    fn format(self) -> DdsFormat {
        match self {
            Self::Bc1 => DdsFormat::Bc1,
            Self::Bc2 => DdsFormat::Bc2,
            Self::Bc3 => DdsFormat::Bc3,
            Self::Bc4 => DdsFormat::Bc4Unorm,
            Self::Bc5 => DdsFormat::Bc5Unorm,
            Self::Packed(_) => DdsFormat::Rgba8,
        }
    }

    fn expected_payload(self, width: u32, height: u32) -> Result<usize, DdsError> {
        match self {
            Self::Bc1 | Self::Bc4 => block_payload_len(width, height, 8),
            Self::Bc2 | Self::Bc3 | Self::Bc5 => block_payload_len(width, height, 16),
            Self::Packed(layout) => usize::try_from(width)
                .ok()
                .and_then(|width| {
                    usize::try_from(height)
                        .ok()
                        .and_then(|height| width.checked_mul(height))
                })
                .and_then(|pixels| pixels.checked_mul(layout.bytes_per_pixel))
                .ok_or(DdsError::Overflow {
                    what: "packed payload length",
                }),
        }
    }
}

/// Decodes exactly one bounded DDS base level into straight RGBA8 pixels.
///
/// The caller owns the bytes, and this function never reads paths, follows
/// links, performs network work, or accepts decoder-selected resource limits.
pub fn decode_dds(bytes: &[u8]) -> Result<(DdsInfo, RgbaImage), DdsError> {
    let parsed = parse_header(bytes)?;
    let expected = parsed
        .layout
        .expected_payload(parsed.width, parsed.height)?;
    let actual = bytes.len().saturating_sub(parsed.payload_offset);
    if actual != expected {
        return Err(DdsError::PayloadLength { expected, actual });
    }
    let rgba_len = pixel_count(parsed.width, parsed.height)?
        .checked_mul(4)
        .ok_or(DdsError::Overflow {
            what: "RGBA output length",
        })?;
    let mut rgba = Vec::new();
    rgba.try_reserve_exact(rgba_len)
        .map_err(|_| DdsError::Allocation)?;
    rgba.resize(rgba_len, 0);
    let payload = &bytes[parsed.payload_offset..];
    match parsed.layout {
        DecodeLayout::Bc1 => {
            decode_bc_color(payload, parsed.width, parsed.height, &mut rgba, None, true)
        }
        DecodeLayout::Bc2 => decode_bc2(payload, parsed.width, parsed.height, &mut rgba),
        DecodeLayout::Bc3 => decode_bc3(payload, parsed.width, parsed.height, &mut rgba),
        DecodeLayout::Bc4 => decode_bc4(payload, parsed.width, parsed.height, &mut rgba),
        DecodeLayout::Bc5 => decode_bc5(payload, parsed.width, parsed.height, &mut rgba),
        DecodeLayout::Packed(layout) => {
            decode_packed(payload, parsed.width, parsed.height, layout, &mut rgba)?
        }
    }
    let image =
        RgbaImage::from_vec(parsed.width, parsed.height, rgba).ok_or(DdsError::Allocation)?;
    Ok((
        DdsInfo {
            width: parsed.width,
            height: parsed.height,
            format: parsed.layout.format(),
        },
        image,
    ))
}

#[derive(Clone, Copy, Debug)]
struct ParsedHeader {
    width: u32,
    height: u32,
    layout: DecodeLayout,
    payload_offset: usize,
}

fn parse_header(bytes: &[u8]) -> Result<ParsedHeader, DdsError> {
    if bytes.len() < DDS_HEADER_BYTES {
        return Err(DdsError::TruncatedHeader);
    }
    if &bytes[..4] != DDS_MAGIC {
        return Err(DdsError::InvalidMagic);
    }
    if le_u32(bytes, 4)? != DDS_HEADER_SIZE {
        return Err(DdsError::InvalidHeaderSize {
            actual: le_u32(bytes, 4)?,
        });
    }
    let header_flags = le_u32(bytes, DDS_HEADER_FLAGS_OFFSET)?;
    let required_header_flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXEL_FORMAT;
    if header_flags & required_header_flags != required_header_flags {
        return Err(DdsError::InvalidHeaderFlags);
    }
    let height = le_u32(bytes, 12)?;
    let width = le_u32(bytes, 16)?;
    validate_dimensions(width, height)?;
    let depth = le_u32(bytes, DDS_DEPTH_OFFSET)?;
    if depth > 1 {
        return Err(DdsError::Depth { depth });
    }
    let mip_count = le_u32(bytes, DDS_MIP_COUNT_OFFSET)?;
    if mip_count > 1 {
        return Err(DdsError::MipChain { mip_count });
    }
    if le_u32(bytes, DDS_CAPS2_OFFSET)? & (DDS_CAPS2_CUBEMAP | DDS_CAPS2_VOLUME) != 0 {
        return Err(DdsError::Non2dCaps);
    }
    let pixel_format = DDS_PIXEL_FORMAT_OFFSET;
    let pixel_format_size = le_u32(bytes, pixel_format)?;
    if pixel_format_size != DDS_PIXEL_FORMAT_SIZE {
        return Err(DdsError::InvalidPixelFormatSize {
            actual: pixel_format_size,
        });
    }
    let flags = le_u32(bytes, pixel_format + 4)?;
    let four_cc = le_u32(bytes, pixel_format + 8)?;
    let rgb_bits = le_u32(bytes, pixel_format + 12)?;
    let red_mask = le_u32(bytes, pixel_format + 16)?;
    let green_mask = le_u32(bytes, pixel_format + 20)?;
    let blue_mask = le_u32(bytes, pixel_format + 24)?;
    let alpha_mask = le_u32(bytes, pixel_format + 28)?;
    let (layout, payload_offset) = if flags & DDS_PIXEL_FORMAT_FOUR_CC != 0 {
        if four_cc == FOUR_CC_DX10 {
            if bytes.len() < DDS_HEADER_BYTES + DDS_DX10_HEADER_BYTES {
                return Err(DdsError::TruncatedHeader);
            }
            let dxgi = le_u32(bytes, DDS_HEADER_BYTES)?;
            let dimension = le_u32(bytes, DDS_HEADER_BYTES + 4)?;
            if dimension != D3D10_RESOURCE_DIMENSION_TEXTURE2D {
                return Err(DdsError::Dx10Dimension { actual: dimension });
            }
            let misc = le_u32(bytes, DDS_HEADER_BYTES + 8)?;
            let array_size = le_u32(bytes, DDS_HEADER_BYTES + 12)?;
            if array_size != 1 || misc & D3D10_RESOURCE_MISC_TEXTURECUBE != 0 {
                return Err(DdsError::Dx10Non2d);
            }
            (
                layout_from_dxgi(dxgi)?,
                DDS_HEADER_BYTES + DDS_DX10_HEADER_BYTES,
            )
        } else {
            (layout_from_four_cc(four_cc)?, DDS_HEADER_BYTES)
        }
    } else if flags & DDS_PIXEL_FORMAT_RGB != 0 {
        (
            DecodeLayout::Packed(validate_packed_layout(
                rgb_bits, red_mask, green_mask, blue_mask, alpha_mask, flags,
            )?),
            DDS_HEADER_BYTES,
        )
    } else {
        return Err(DdsError::UnsupportedFormat {
            reason: "only FOURCC BC formats and packed RGB/RGBA are accepted".to_owned(),
        });
    };
    Ok(ParsedHeader {
        width,
        height,
        layout,
        payload_offset,
    })
}

fn layout_from_four_cc(four_cc: u32) -> Result<DecodeLayout, DdsError> {
    match four_cc {
        FOUR_CC_DXT1 => Ok(DecodeLayout::Bc1),
        FOUR_CC_DXT3 => Ok(DecodeLayout::Bc2),
        FOUR_CC_DXT5 => Ok(DecodeLayout::Bc3),
        FOUR_CC_ATI1 | FOUR_CC_BC4U => Ok(DecodeLayout::Bc4),
        FOUR_CC_ATI2 | FOUR_CC_BC5U => Ok(DecodeLayout::Bc5),
        _ => Err(DdsError::UnsupportedFormat {
            reason: format!("FOURCC 0x{four_cc:08x}"),
        }),
    }
}

fn layout_from_dxgi(dxgi: u32) -> Result<DecodeLayout, DdsError> {
    match dxgi {
        DXGI_FORMAT_BC1_UNORM | DXGI_FORMAT_BC1_UNORM_SRGB => Ok(DecodeLayout::Bc1),
        DXGI_FORMAT_BC2_UNORM | DXGI_FORMAT_BC2_UNORM_SRGB => Ok(DecodeLayout::Bc2),
        DXGI_FORMAT_BC3_UNORM | DXGI_FORMAT_BC3_UNORM_SRGB => Ok(DecodeLayout::Bc3),
        DXGI_FORMAT_BC4_UNORM => Ok(DecodeLayout::Bc4),
        DXGI_FORMAT_BC5_UNORM => Ok(DecodeLayout::Bc5),
        DXGI_FORMAT_R8G8B8A8_UNORM | DXGI_FORMAT_R8G8B8A8_UNORM_SRGB => {
            Ok(DecodeLayout::Packed(PackedLayout {
                bytes_per_pixel: 4,
                red_mask: 0x0000_00ff,
                green_mask: 0x0000_ff00,
                blue_mask: 0x00ff_0000,
                alpha_mask: 0xff00_0000,
            }))
        }
        DXGI_FORMAT_B8G8R8A8_UNORM | DXGI_FORMAT_B8G8R8A8_UNORM_SRGB => {
            Ok(DecodeLayout::Packed(PackedLayout {
                bytes_per_pixel: 4,
                red_mask: 0x00ff_0000,
                green_mask: 0x0000_ff00,
                blue_mask: 0x0000_00ff,
                alpha_mask: 0xff00_0000,
            }))
        }
        _ => Err(DdsError::UnsupportedFormat {
            reason: format!("DXGI format {dxgi}"),
        }),
    }
}

fn validate_dimensions(width: u32, height: u32) -> Result<(), DdsError> {
    if width == 0
        || height == 0
        || width > MAX_DDS_SIDE
        || height > MAX_DDS_SIDE
        || u64::from(width) * u64::from(height) > MAX_DDS_PIXELS
    {
        return Err(DdsError::Dimensions { width, height });
    }
    Ok(())
}

fn validate_packed_layout(
    bits: u32,
    red_mask: u32,
    green_mask: u32,
    blue_mask: u32,
    alpha_mask: u32,
    flags: u32,
) -> Result<PackedLayout, DdsError> {
    if !matches!(bits, 16 | 24 | 32) {
        return Err(DdsError::UnsupportedFormat {
            reason: format!("packed RGB with {bits} bits"),
        });
    }
    let allowed = if bits == 32 {
        u32::MAX
    } else {
        (1_u32 << bits) - 1
    };
    if red_mask == 0
        || green_mask == 0
        || blue_mask == 0
        || (red_mask | green_mask | blue_mask | alpha_mask) & !allowed != 0
    {
        return Err(DdsError::InvalidMasks {
            reason: "RGB masks must be nonzero and fit the declared bit width".to_owned(),
        });
    }
    if (red_mask & green_mask) != 0
        || (red_mask & blue_mask) != 0
        || (green_mask & blue_mask) != 0
        || (alpha_mask & (red_mask | green_mask | blue_mask)) != 0
    {
        return Err(DdsError::InvalidMasks {
            reason: "channel masks overlap".to_owned(),
        });
    }
    for mask in [red_mask, green_mask, blue_mask, alpha_mask] {
        if mask != 0 && !is_contiguous_mask(mask) {
            return Err(DdsError::InvalidMasks {
                reason: "channel masks must be contiguous".to_owned(),
            });
        }
    }
    if flags & DDS_PIXEL_FORMAT_ALPHA_PIXELS == 0 && alpha_mask != 0 {
        return Err(DdsError::InvalidMasks {
            reason: "alpha mask is set without the alpha-pixels flag".to_owned(),
        });
    }
    if flags & DDS_PIXEL_FORMAT_ALPHA_PIXELS != 0 && alpha_mask == 0 {
        return Err(DdsError::InvalidMasks {
            reason: "alpha-pixels flag is set without an alpha mask".to_owned(),
        });
    }
    Ok(PackedLayout {
        bytes_per_pixel: usize::try_from(bits / 8).map_err(|_| DdsError::Overflow {
            what: "packed pixel width",
        })?,
        red_mask,
        green_mask,
        blue_mask,
        alpha_mask,
    })
}

fn is_contiguous_mask(mask: u32) -> bool {
    let shifted = mask >> mask.trailing_zeros();
    shifted & shifted.wrapping_add(1) == 0
}

fn pixel_count(width: u32, height: u32) -> Result<usize, DdsError> {
    usize::try_from(width)
        .ok()
        .and_then(|width| {
            usize::try_from(height)
                .ok()
                .and_then(|height| width.checked_mul(height))
        })
        .ok_or(DdsError::Overflow {
            what: "pixel count",
        })
}

fn block_payload_len(width: u32, height: u32, bytes_per_block: usize) -> Result<usize, DdsError> {
    let blocks_wide = usize::try_from(width.div_ceil(4)).map_err(|_| DdsError::Overflow {
        what: "block width",
    })?;
    let blocks_high = usize::try_from(height.div_ceil(4)).map_err(|_| DdsError::Overflow {
        what: "block height",
    })?;
    blocks_wide
        .checked_mul(blocks_high)
        .and_then(|blocks| blocks.checked_mul(bytes_per_block))
        .ok_or(DdsError::Overflow {
            what: "block payload length",
        })
}

fn le_u32(bytes: &[u8], offset: usize) -> Result<u32, DdsError> {
    let range = bytes
        .get(offset..offset + 4)
        .ok_or(DdsError::TruncatedHeader)?;
    let array: [u8; 4] = range.try_into().map_err(|_| DdsError::TruncatedHeader)?;
    Ok(u32::from_le_bytes(array))
}

fn decode_bc_color(
    payload: &[u8],
    width: u32,
    height: u32,
    rgba: &mut [u8],
    alpha: Option<&[u8]>,
    transparent_mode: bool,
) {
    let blocks_wide = width.div_ceil(4) as usize;
    for (block_index, block) in payload.chunks_exact(8).enumerate() {
        let colors = bc1_colors(
            u16::from_le_bytes([block[0], block[1]]),
            u16::from_le_bytes([block[2], block[3]]),
            transparent_mode,
        );
        let selectors = u32::from_le_bytes([block[4], block[5], block[6], block[7]]);
        let mut target = ColorBlockTarget {
            width,
            height,
            rgba,
            block_index,
            blocks_wide,
        };
        write_color_block(&mut target, &colors, selectors, alpha);
    }
}

fn decode_bc2(payload: &[u8], width: u32, height: u32, rgba: &mut [u8]) {
    let blocks_wide = width.div_ceil(4) as usize;
    for (block_index, block) in payload.chunks_exact(16).enumerate() {
        let mut alpha = [0_u8; 16];
        for (pixel, target) in alpha.iter_mut().enumerate() {
            let nibble = (block[pixel / 2] >> ((pixel % 2) * 4)) & 0x0f;
            *target = nibble * 17;
        }
        let colors = bc1_colors(
            u16::from_le_bytes([block[8], block[9]]),
            u16::from_le_bytes([block[10], block[11]]),
            false,
        );
        let selectors = u32::from_le_bytes([block[12], block[13], block[14], block[15]]);
        let mut target = ColorBlockTarget {
            width,
            height,
            rgba,
            block_index,
            blocks_wide,
        };
        write_color_block(&mut target, &colors, selectors, Some(&alpha));
    }
}

fn decode_bc3(payload: &[u8], width: u32, height: u32, rgba: &mut [u8]) {
    let blocks_wide = width.div_ceil(4) as usize;
    for (block_index, block) in payload.chunks_exact(16).enumerate() {
        let alpha = bc_alpha_values(&block[..8]);
        let colors = bc1_colors(
            u16::from_le_bytes([block[8], block[9]]),
            u16::from_le_bytes([block[10], block[11]]),
            false,
        );
        let selectors = u32::from_le_bytes([block[12], block[13], block[14], block[15]]);
        let mut target = ColorBlockTarget {
            width,
            height,
            rgba,
            block_index,
            blocks_wide,
        };
        write_color_block(&mut target, &colors, selectors, Some(&alpha));
    }
}

fn decode_bc4(payload: &[u8], width: u32, height: u32, rgba: &mut [u8]) {
    write_channel_blocks(payload, width, height, rgba, 0, None);
    for pixel in rgba.chunks_exact_mut(4) {
        pixel[1] = pixel[0];
        pixel[2] = pixel[0];
        pixel[3] = 255;
    }
}

fn decode_bc5(payload: &[u8], width: u32, height: u32, rgba: &mut [u8]) {
    write_channel_blocks(payload, width, height, rgba, 0, Some(8));
    for pixel in rgba.chunks_exact_mut(4) {
        pixel[2] = 0;
        pixel[3] = 255;
    }
}

fn write_channel_blocks(
    payload: &[u8],
    width: u32,
    height: u32,
    rgba: &mut [u8],
    channel: usize,
    secondary_offset: Option<usize>,
) {
    let blocks_wide = width.div_ceil(4) as usize;
    let block_size = secondary_offset.map_or(8, |offset| offset + 8);
    for (block_index, block) in payload.chunks_exact(block_size).enumerate() {
        write_channel_block(
            width,
            height,
            rgba,
            block_index,
            blocks_wide,
            channel,
            &bc_alpha_values(&block[..8]),
        );
        if let Some(offset) = secondary_offset {
            write_channel_block(
                width,
                height,
                rgba,
                block_index,
                blocks_wide,
                channel + 1,
                &bc_alpha_values(&block[offset..offset + 8]),
            );
        }
    }
}

fn write_channel_block(
    width: u32,
    height: u32,
    rgba: &mut [u8],
    block_index: usize,
    blocks_wide: usize,
    channel: usize,
    values: &[u8; 16],
) {
    let x_base = (block_index % blocks_wide) * 4;
    let y_base = (block_index / blocks_wide) * 4;
    for y in 0..4 {
        for x in 0..4 {
            let px = x_base + x;
            let py = y_base + y;
            if px < width as usize && py < height as usize {
                rgba[(py * width as usize + px) * 4 + channel] = values[y * 4 + x];
            }
        }
    }
}

fn bc_alpha_values(block: &[u8]) -> [u8; 16] {
    let mut table = [0_u8; 8];
    table[0] = block[0];
    table[1] = block[1];
    if table[0] > table[1] {
        for index in 1..=6 {
            table[index + 1] =
                (((7 - index) as u16 * table[0] as u16 + index as u16 * table[1] as u16) / 7) as u8;
        }
    } else {
        for index in 1..=4 {
            table[index + 1] =
                (((5 - index) as u16 * table[0] as u16 + index as u16 * table[1] as u16) / 5) as u8;
        }
        table[6] = 0;
        table[7] = 255;
    }
    let selector_bits = u64::from_le_bytes([
        block[2], block[3], block[4], block[5], block[6], block[7], 0, 0,
    ]);
    let mut output = [0_u8; 16];
    for (index, target) in output.iter_mut().enumerate() {
        *target = table[((selector_bits >> (index * 3)) & 7) as usize];
    }
    output
}

fn bc1_colors(first: u16, second: u16, transparent_mode: bool) -> [[u8; 4]; 4] {
    let mut colors = [
        rgb565(first),
        rgb565(second),
        [0, 0, 0, 255],
        [0, 0, 0, 255],
    ];
    if first > second || !transparent_mode {
        colors[2] = mix_color(colors[0], colors[1], 2, 1, 3);
        colors[3] = mix_color(colors[0], colors[1], 1, 2, 3);
    } else {
        colors[2] = mix_color(colors[0], colors[1], 1, 1, 2);
        colors[3] = [0, 0, 0, 0];
    }
    colors
}

fn rgb565(value: u16) -> [u8; 4] {
    [
        (((value >> 11) * 255) / 31) as u8,
        ((((value >> 5) & 0x3f) * 255) / 63) as u8,
        (((value & 0x1f) * 255) / 31) as u8,
        255,
    ]
}
fn mix_color(a: [u8; 4], b: [u8; 4], a_weight: u16, b_weight: u16, divisor: u16) -> [u8; 4] {
    [
        ((u16::from(a[0]) * a_weight + u16::from(b[0]) * b_weight) / divisor) as u8,
        ((u16::from(a[1]) * a_weight + u16::from(b[1]) * b_weight) / divisor) as u8,
        ((u16::from(a[2]) * a_weight + u16::from(b[2]) * b_weight) / divisor) as u8,
        255,
    ]
}

struct ColorBlockTarget<'a> {
    width: u32,
    height: u32,
    rgba: &'a mut [u8],
    block_index: usize,
    blocks_wide: usize,
}

fn write_color_block(
    target: &mut ColorBlockTarget<'_>,
    colors: &[[u8; 4]; 4],
    selectors: u32,
    alpha: Option<&[u8]>,
) {
    let x_base = (target.block_index % target.blocks_wide) * 4;
    let y_base = (target.block_index / target.blocks_wide) * 4;
    for y in 0..4 {
        for x in 0..4 {
            let px = x_base + x;
            let py = y_base + y;
            if px < target.width as usize && py < target.height as usize {
                let selector = ((selectors >> ((y * 4 + x) * 2)) & 3) as usize;
                let index = (py * target.width as usize + px) * 4;
                target.rgba[index..index + 4].copy_from_slice(&colors[selector]);
                if let Some(alpha) = alpha {
                    target.rgba[index + 3] = alpha[y * 4 + x];
                }
            }
        }
    }
}

fn decode_packed(
    payload: &[u8],
    width: u32,
    height: u32,
    layout: PackedLayout,
    rgba: &mut [u8],
) -> Result<(), DdsError> {
    for (index, pixel) in payload.chunks_exact(layout.bytes_per_pixel).enumerate() {
        let mut raw = 0_u32;
        for (shift, byte) in pixel.iter().enumerate() {
            raw |= u32::from(*byte) << (shift * 8);
        }
        let output = &mut rgba[index * 4..index * 4 + 4];
        output[0] = unpack_channel(raw, layout.red_mask);
        output[1] = unpack_channel(raw, layout.green_mask);
        output[2] = unpack_channel(raw, layout.blue_mask);
        output[3] = if layout.alpha_mask == 0 {
            255
        } else {
            unpack_channel(raw, layout.alpha_mask)
        };
    }
    let _ = (width, height);
    Ok(())
}

fn unpack_channel(raw: u32, mask: u32) -> u8 {
    let shift = mask.trailing_zeros();
    let max = mask >> shift;
    (((raw & mask) >> shift) * 255 / max) as u8
}

#[cfg(test)]
mod tests {
    use super::*;

    fn legacy_header(
        width: u32,
        height: u32,
        flags: u32,
        four_cc: u32,
        bits: u32,
        masks: [u32; 4],
        payload: &[u8],
    ) -> Vec<u8> {
        let mut bytes = vec![0_u8; DDS_HEADER_BYTES];
        bytes[..4].copy_from_slice(DDS_MAGIC);
        bytes[4..8].copy_from_slice(&DDS_HEADER_SIZE.to_le_bytes());
        bytes[DDS_HEADER_FLAGS_OFFSET..DDS_HEADER_FLAGS_OFFSET + 4].copy_from_slice(
            &(DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXEL_FORMAT).to_le_bytes(),
        );
        bytes[12..16].copy_from_slice(&height.to_le_bytes());
        bytes[16..20].copy_from_slice(&width.to_le_bytes());
        bytes[DDS_PIXEL_FORMAT_OFFSET..DDS_PIXEL_FORMAT_OFFSET + 4]
            .copy_from_slice(&DDS_PIXEL_FORMAT_SIZE.to_le_bytes());
        let start = DDS_PIXEL_FORMAT_OFFSET;
        bytes[start + 4..start + 8].copy_from_slice(&flags.to_le_bytes());
        bytes[start + 8..start + 12].copy_from_slice(&four_cc.to_le_bytes());
        bytes[start + 12..start + 16].copy_from_slice(&bits.to_le_bytes());
        for (index, mask) in masks.into_iter().enumerate() {
            let offset = start + 16 + index * 4;
            bytes[offset..offset + 4].copy_from_slice(&mask.to_le_bytes());
        }
        bytes.extend_from_slice(payload);
        bytes
    }

    #[test]
    fn bc1_decodes_transparent_and_clipped_edge_pixels() {
        let mut block = [0_u8; 8];
        block[..2].copy_from_slice(&0x001f_u16.to_le_bytes());
        block[2..4].copy_from_slice(&0xf800_u16.to_le_bytes());
        block[4..8].copy_from_slice(&0xffff_ffff_u32.to_le_bytes());
        let bytes = legacy_header(
            3,
            2,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT1,
            0,
            [0; 4],
            &block,
        );
        let (info, image) = decode_dds(&bytes).expect("valid BC1");
        assert_eq!(info.format, DdsFormat::Bc1);
        assert_eq!(image.dimensions(), (3, 2));
        assert_eq!(image.get_pixel(2, 1).0, [0, 0, 0, 0]);
    }

    #[test]
    fn bc2_and_bc3_apply_explicit_alpha() {
        let mut bc2 = [0_u8; 16];
        bc2[..8].fill(0x0f);
        bc2[8..10].copy_from_slice(&0xf800_u16.to_le_bytes());
        bc2[10..12].copy_from_slice(&0x07e0_u16.to_le_bytes());
        let bc2 = legacy_header(
            4,
            4,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT3,
            0,
            [0; 4],
            &bc2,
        );
        assert_eq!(decode_dds(&bc2).expect("BC2").1.get_pixel(0, 0).0[3], 255);
        let mut bc3 = [0_u8; 16];
        bc3[0] = 0;
        bc3[1] = 255;
        bc3[8..10].copy_from_slice(&0xf800_u16.to_le_bytes());
        bc3[10..12].copy_from_slice(&0x07e0_u16.to_le_bytes());
        let bc3 = legacy_header(
            4,
            4,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT5,
            0,
            [0; 4],
            &bc3,
        );
        assert_eq!(decode_dds(&bc3).expect("BC3").1.get_pixel(0, 0).0[3], 0);
    }

    #[test]
    fn bc4_and_bc5_have_documented_channel_mappings() {
        let bc4 = legacy_header(
            4,
            4,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_BC4U,
            0,
            [0; 4],
            &[73, 11, 0, 0, 0, 0, 0, 0],
        );
        let image = decode_dds(&bc4).expect("BC4").1;
        assert_eq!(image.get_pixel(0, 0).0, [73, 73, 73, 255]);
        let bc5 = legacy_header(
            4,
            4,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_BC5U,
            0,
            [0; 4],
            &[73, 11, 0, 0, 0, 0, 0, 0, 19, 4, 0, 0, 0, 0, 0, 0],
        );
        let image = decode_dds(&bc5).expect("BC5").1;
        assert_eq!(image.get_pixel(0, 0).0, [73, 19, 0, 255]);
    }

    #[test]
    fn packed_bgra_and_dx10_rgba_are_decoded() {
        let packed = legacy_header(
            1,
            1,
            DDS_PIXEL_FORMAT_RGB | DDS_PIXEL_FORMAT_ALPHA_PIXELS,
            0,
            32,
            [0x00ff_0000, 0x0000_ff00, 0x0000_00ff, 0xff00_0000],
            &[3, 2, 1, 4],
        );
        assert_eq!(
            decode_dds(&packed).expect("BGRA").1.get_pixel(0, 0).0,
            [1, 2, 3, 4]
        );
        let mut dx10 = legacy_header(1, 1, DDS_PIXEL_FORMAT_FOUR_CC, FOUR_CC_DX10, 0, [0; 4], &[]);
        dx10.extend_from_slice(&DXGI_FORMAT_R8G8B8A8_UNORM.to_le_bytes());
        dx10.extend_from_slice(&D3D10_RESOURCE_DIMENSION_TEXTURE2D.to_le_bytes());
        dx10.extend_from_slice(&0_u32.to_le_bytes());
        dx10.extend_from_slice(&1_u32.to_le_bytes());
        dx10.extend_from_slice(&0_u32.to_le_bytes());
        dx10.extend_from_slice(&[1, 2, 3, 4]);
        assert_eq!(
            decode_dds(&dx10).expect("DX10 RGBA").1.get_pixel(0, 0).0,
            [1, 2, 3, 4]
        );
    }

    #[test]
    fn invalid_headers_and_unsupported_surface_shapes_fail_before_decode() {
        assert_eq!(decode_dds(b"DDS ").unwrap_err(), DdsError::TruncatedHeader);
        let mut omitted_required_flag = legacy_header(
            1,
            1,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT1,
            0,
            [0; 4],
            &[0; 8],
        );
        omitted_required_flag[DDS_HEADER_FLAGS_OFFSET..DDS_HEADER_FLAGS_OFFSET + 4]
            .copy_from_slice(&DDSD_CAPS.to_le_bytes());
        assert_eq!(
            decode_dds(&omitted_required_flag).unwrap_err(),
            DdsError::InvalidHeaderFlags
        );
        let mut mip = legacy_header(
            1,
            1,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT1,
            0,
            [0; 4],
            &[0; 8],
        );
        mip[DDS_MIP_COUNT_OFFSET..DDS_MIP_COUNT_OFFSET + 4].copy_from_slice(&2_u32.to_le_bytes());
        assert_eq!(
            decode_dds(&mip).unwrap_err(),
            DdsError::MipChain { mip_count: 2 }
        );
        let mut cube = legacy_header(
            1,
            1,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT1,
            0,
            [0; 4],
            &[0; 8],
        );
        cube[DDS_CAPS2_OFFSET..DDS_CAPS2_OFFSET + 4]
            .copy_from_slice(&DDS_CAPS2_CUBEMAP.to_le_bytes());
        assert_eq!(decode_dds(&cube).unwrap_err(), DdsError::Non2dCaps);
        let mut dx10_array =
            legacy_header(1, 1, DDS_PIXEL_FORMAT_FOUR_CC, FOUR_CC_DX10, 0, [0; 4], &[]);
        dx10_array.extend_from_slice(&DXGI_FORMAT_BC1_UNORM.to_le_bytes());
        dx10_array.extend_from_slice(&D3D10_RESOURCE_DIMENSION_TEXTURE2D.to_le_bytes());
        dx10_array.extend_from_slice(&0_u32.to_le_bytes());
        dx10_array.extend_from_slice(&2_u32.to_le_bytes());
        dx10_array.extend_from_slice(&0_u32.to_le_bytes());
        dx10_array.extend_from_slice(&[0; 8]);
        assert_eq!(decode_dds(&dx10_array).unwrap_err(), DdsError::Dx10Non2d);
        let truncated = legacy_header(
            4,
            4,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT5,
            0,
            [0; 4],
            &[0; 8],
        );
        assert_eq!(
            decode_dds(&truncated).unwrap_err(),
            DdsError::PayloadLength {
                expected: 16,
                actual: 8
            }
        );
    }

    #[test]
    fn packed_alpha_and_dimension_contracts_fail_closed() {
        let invalid_alpha = legacy_header(
            1,
            1,
            DDS_PIXEL_FORMAT_RGB | DDS_PIXEL_FORMAT_ALPHA_PIXELS,
            0,
            32,
            [0x00ff_0000, 0x0000_ff00, 0x0000_00ff, 0],
            &[3, 2, 1, 4],
        );
        assert!(matches!(
            decode_dds(&invalid_alpha),
            Err(DdsError::InvalidMasks { .. })
        ));
        let too_wide = legacy_header(
            MAX_DDS_SIDE + 1,
            1,
            DDS_PIXEL_FORMAT_FOUR_CC,
            FOUR_CC_DXT1,
            0,
            [0; 4],
            &[],
        );
        assert_eq!(
            decode_dds(&too_wide).unwrap_err(),
            DdsError::Dimensions {
                width: MAX_DDS_SIDE + 1,
                height: 1,
            }
        );
    }
}
