use std::error::Error;
use std::ffi::c_int;
use std::fmt;

use crate::container::{CodedItemInput, ItemPropertyContract, LocatedExtent};
use crate::{MAX_DIMENSION, MAX_PIXELS};

const MAX_OBUS_PER_ITEM: u32 = 1_024;
const MAX_SEQUENCE_HEADER_OBU_BYTES: usize = 4_096;
const MAX_LEB128_BYTES: usize = 8;

const OBU_SEQUENCE_HEADER: u8 = 1;
const OBU_FRAME_HEADER: u8 = 3;
const OBU_METADATA: u8 = 5;
const OBU_FRAME: u8 = 6;
const OBU_REDUNDANT_FRAME_HEADER: u8 = 7;
const OBU_TILE_LIST: u8 = 8;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SequenceHeaderFacts {
    pub item_id: u32,
    pub is_primary: bool,
    pub logical_item_bytes: u64,
    pub obu_count: u32,
    pub sequence_header_offset: u64,
    pub sequence_header_bytes: u32,
    pub profile: u8,
    pub level: u8,
    pub tier: bool,
    pub max_width: u32,
    pub max_height: u32,
    pub bit_depth: u8,
    pub expected_yuv_format: u8,
    pub color_primaries: u8,
    pub transfer_characteristics: u8,
    pub matrix_coefficients: u8,
    pub full_range: bool,
    pub monochrome: bool,
    pub chroma_subsampling_x: bool,
    pub chroma_subsampling_y: bool,
    pub chroma_sample_position: u8,
    pub color_description_present: bool,
    pub operating_points: u8,
    pub still_picture: bool,
    pub reduced_still_picture_header: bool,
    pub timing_info_present: bool,
    pub film_grain_present: bool,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum SequenceHeaderError {
    InvalidExtent {
        item_id: u32,
        start: u64,
        end: u64,
        encoded: usize,
    },
    ExtentLengthOverflow(u32),
    EmptyItem(u32),
    TooManyObus {
        item_id: u32,
        actual: u32,
        maximum: u32,
    },
    InvalidObuHeader {
        item_id: u32,
        offset: u64,
        reason: &'static str,
    },
    UnsupportedObuType {
        item_id: u32,
        offset: u64,
        obu_type: u8,
    },
    TruncatedLeb128 {
        item_id: u32,
        offset: u64,
    },
    NonCanonicalLeb128 {
        item_id: u32,
        offset: u64,
    },
    ObuEscapesItem {
        item_id: u32,
        offset: u64,
        declared_payload: u64,
        remaining: u64,
    },
    SequenceHeaderCount {
        item_id: u32,
        actual: u32,
    },
    SequenceHeaderAfterFrame {
        item_id: u32,
        offset: u64,
    },
    SequenceHeaderTooLarge {
        item_id: u32,
        actual: usize,
        maximum: usize,
    },
    FrameHeaderCount {
        item_id: u32,
        actual: u32,
    },
    AllocationFailed {
        item_id: u32,
        bytes: usize,
    },
    Dav1dParse {
        item_id: u32,
        result: c_int,
    },
    InvalidDav1dFact {
        item_id: u32,
        field: &'static str,
        value: u32,
    },
    ContractMismatch {
        item_id: u32,
        field: &'static str,
        expected: u32,
        actual: u32,
    },
}

impl fmt::Display for SequenceHeaderError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidExtent {
                item_id,
                start,
                end,
                encoded,
            } => write!(
                formatter,
                "item {item_id} sequence preflight extent {start}..{end} escapes {encoded}-byte input"
            ),
            Self::ExtentLengthOverflow(item_id) => {
                write!(formatter, "item {item_id} logical extent length overflow")
            }
            Self::EmptyItem(item_id) => write!(formatter, "item {item_id} has no AV1 sample bytes"),
            Self::TooManyObus {
                item_id,
                actual,
                maximum,
            } => write!(
                formatter,
                "item {item_id} has at least {actual} OBUs; maximum is {maximum}"
            ),
            Self::InvalidObuHeader {
                item_id,
                offset,
                reason,
            } => write!(
                formatter,
                "item {item_id} has an invalid OBU header at logical byte {offset}: {reason}"
            ),
            Self::UnsupportedObuType {
                item_id,
                offset,
                obu_type,
            } => write!(
                formatter,
                "item {item_id} has unsupported OBU type {obu_type} at logical byte {offset}"
            ),
            Self::TruncatedLeb128 { item_id, offset } => write!(
                formatter,
                "item {item_id} has a truncated OBU leb128 at logical byte {offset}"
            ),
            Self::NonCanonicalLeb128 { item_id, offset } => write!(
                formatter,
                "item {item_id} has a non-canonical OBU leb128 at logical byte {offset}"
            ),
            Self::ObuEscapesItem {
                item_id,
                offset,
                declared_payload,
                remaining,
            } => write!(
                formatter,
                "item {item_id} OBU at logical byte {offset} declares {declared_payload} payload bytes with only {remaining} remaining"
            ),
            Self::SequenceHeaderCount { item_id, actual } => write!(
                formatter,
                "item {item_id} has {actual} Sequence Header OBUs; exactly one is required"
            ),
            Self::SequenceHeaderAfterFrame { item_id, offset } => write!(
                formatter,
                "item {item_id} Sequence Header OBU at logical byte {offset} follows a frame header"
            ),
            Self::SequenceHeaderTooLarge {
                item_id,
                actual,
                maximum,
            } => write!(
                formatter,
                "item {item_id} Sequence Header OBU is {actual} bytes; maximum is {maximum}"
            ),
            Self::FrameHeaderCount { item_id, actual } => write!(
                formatter,
                "item {item_id} has {actual} primary frame-header OBUs; exactly one is required"
            ),
            Self::AllocationFailed { item_id, bytes } => write!(
                formatter,
                "could not allocate {bytes} bytes for item {item_id} Sequence Header OBU"
            ),
            Self::Dav1dParse { item_id, result } => write!(
                formatter,
                "dav1d rejected item {item_id} Sequence Header OBU with result {result}"
            ),
            Self::InvalidDav1dFact {
                item_id,
                field,
                value,
            } => write!(
                formatter,
                "dav1d returned invalid {field} value {value} for item {item_id}"
            ),
            Self::ContractMismatch {
                item_id,
                field,
                expected,
                actual,
            } => write!(
                formatter,
                "item {item_id} Sequence Header {field} mismatch: expected {expected}, found {actual}"
            ),
        }
    }
}

impl Error for SequenceHeaderError {}

pub(crate) fn validate(
    bytes: &[u8],
    items: &[CodedItemInput],
) -> Result<Vec<SequenceHeaderFacts>, SequenceHeaderError> {
    let mut facts = Vec::new();
    facts
        .try_reserve_exact(items.len())
        .map_err(|_| SequenceHeaderError::AllocationFailed {
            item_id: 0,
            bytes: items
                .len()
                .saturating_mul(std::mem::size_of::<SequenceHeaderFacts>()),
        })?;
    for item in items {
        let scan = scan_item(bytes, item.item_id, &item.extents)?;
        let native = parse_with_dav1d(item.item_id, &scan.sequence_obu)?;
        facts.push(validate_contract(item, scan, native)?);
    }

    let primary_depth = facts
        .iter()
        .find(|facts| facts.is_primary)
        .map(|facts| facts.bit_depth)
        .ok_or(SequenceHeaderError::ContractMismatch {
            item_id: 0,
            field: "primary item count",
            expected: 1,
            actual: 0,
        })?;
    for auxiliary in facts.iter().filter(|facts| !facts.is_primary) {
        require_equal(
            auxiliary.item_id,
            "alpha bit depth versus primary",
            u32::from(primary_depth),
            u32::from(auxiliary.bit_depth),
        )?;
    }
    Ok(facts)
}

#[derive(Debug, Eq, PartialEq)]
struct ScannedItem {
    logical_item_bytes: usize,
    obu_count: u32,
    sequence_header_offset: usize,
    sequence_obu: Vec<u8>,
}

fn scan_item(
    bytes: &[u8],
    item_id: u32,
    extents: &[LocatedExtent],
) -> Result<ScannedItem, SequenceHeaderError> {
    let item = LogicalItem::new(bytes, item_id, extents)?;
    if item.len == 0 {
        return Err(SequenceHeaderError::EmptyItem(item_id));
    }

    let mut offset = 0usize;
    let mut obu_count = 0u32;
    let mut frame_header_count = 0u32;
    let mut sequence_header_offset = None;
    let mut sequence_obu = None;
    while offset < item.len {
        obu_count = obu_count
            .checked_add(1)
            .ok_or(SequenceHeaderError::TooManyObus {
                item_id,
                actual: u32::MAX,
                maximum: MAX_OBUS_PER_ITEM,
            })?;
        if obu_count > MAX_OBUS_PER_ITEM {
            return Err(SequenceHeaderError::TooManyObus {
                item_id,
                actual: obu_count,
                maximum: MAX_OBUS_PER_ITEM,
            });
        }

        let header = item.byte(offset)?;
        if header & 0x80 != 0 {
            return Err(invalid_header(item_id, offset, "forbidden bit is set"));
        }
        if header & 0x01 != 0 {
            return Err(invalid_header(item_id, offset, "reserved bit is set"));
        }
        let obu_type = (header >> 3) & 0x0f;
        if header & 0x04 != 0 {
            return Err(invalid_header(
                item_id,
                offset,
                "extension headers are outside the single-layer contract",
            ));
        }
        if obu_type == 0
            || obu_type == OBU_METADATA
            || obu_type == OBU_REDUNDANT_FRAME_HEADER
            || obu_type == OBU_TILE_LIST
            || (9..=14).contains(&obu_type)
        {
            return Err(SequenceHeaderError::UnsupportedObuType {
                item_id,
                offset: offset as u64,
                obu_type,
            });
        }

        let has_size_field = header & 0x02 != 0;
        let payload_offset = offset + 1;
        let (payload_offset, payload_length) = if has_size_field {
            let (length, encoded_bytes) = read_leb128(&item, payload_offset)?;
            let payload_offset = payload_offset + encoded_bytes;
            let remaining = item.len - payload_offset;
            if length > remaining as u64 {
                return Err(SequenceHeaderError::ObuEscapesItem {
                    item_id,
                    offset: offset as u64,
                    declared_payload: length,
                    remaining: remaining as u64,
                });
            }
            (payload_offset, length as usize)
        } else {
            // ISO-BMFF permits only the final OBU to omit its size. Treating the
            // complete logical remainder as its payload makes any following OBU
            // impossible by construction.
            (payload_offset, item.len - payload_offset)
        };
        let end = payload_offset + payload_length;

        if obu_type == OBU_SEQUENCE_HEADER {
            if sequence_header_offset.is_some() {
                return Err(SequenceHeaderError::SequenceHeaderCount { item_id, actual: 2 });
            }
            if frame_header_count != 0 {
                return Err(SequenceHeaderError::SequenceHeaderAfterFrame {
                    item_id,
                    offset: offset as u64,
                });
            }
            let sequence_bytes = end - offset;
            if sequence_bytes > MAX_SEQUENCE_HEADER_OBU_BYTES {
                return Err(SequenceHeaderError::SequenceHeaderTooLarge {
                    item_id,
                    actual: sequence_bytes,
                    maximum: MAX_SEQUENCE_HEADER_OBU_BYTES,
                });
            }
            sequence_header_offset = Some(offset);
            sequence_obu = Some(item.copy_range(offset, sequence_bytes)?);
        }
        if obu_type == OBU_FRAME_HEADER || obu_type == OBU_FRAME {
            frame_header_count += 1;
            if frame_header_count > 1 {
                return Err(SequenceHeaderError::FrameHeaderCount {
                    item_id,
                    actual: frame_header_count,
                });
            }
        }
        offset = end;
    }

    let sequence_header_offset = sequence_header_offset
        .ok_or(SequenceHeaderError::SequenceHeaderCount { item_id, actual: 0 })?;
    if frame_header_count != 1 {
        return Err(SequenceHeaderError::FrameHeaderCount {
            item_id,
            actual: frame_header_count,
        });
    }
    let sequence_obu =
        sequence_obu.ok_or(SequenceHeaderError::SequenceHeaderCount { item_id, actual: 0 })?;
    Ok(ScannedItem {
        logical_item_bytes: item.len,
        obu_count,
        sequence_header_offset,
        sequence_obu,
    })
}

fn invalid_header(item_id: u32, offset: usize, reason: &'static str) -> SequenceHeaderError {
    SequenceHeaderError::InvalidObuHeader {
        item_id,
        offset: offset as u64,
        reason,
    }
}

fn read_leb128(item: &LogicalItem<'_>, offset: usize) -> Result<(u64, usize), SequenceHeaderError> {
    let mut value = 0u64;
    for index in 0..MAX_LEB128_BYTES {
        let position = offset + index;
        if position >= item.len {
            return Err(SequenceHeaderError::TruncatedLeb128 {
                item_id: item.item_id,
                offset: offset as u64,
            });
        }
        let byte = item.byte(position)?;
        value |= u64::from(byte & 0x7f) << (index * 7);
        if byte & 0x80 == 0 {
            let encoded_bytes = index + 1;
            let canonical_bytes = if value == 0 {
                1
            } else {
                (u64::BITS as usize - value.leading_zeros() as usize).div_ceil(7)
            };
            if encoded_bytes != canonical_bytes {
                return Err(SequenceHeaderError::NonCanonicalLeb128 {
                    item_id: item.item_id,
                    offset: offset as u64,
                });
            }
            return Ok((value, encoded_bytes));
        }
    }
    Err(SequenceHeaderError::TruncatedLeb128 {
        item_id: item.item_id,
        offset: offset as u64,
    })
}

struct LogicalItem<'a> {
    bytes: &'a [u8],
    item_id: u32,
    extents: &'a [LocatedExtent],
    len: usize,
}

impl<'a> LogicalItem<'a> {
    fn new(
        bytes: &'a [u8],
        item_id: u32,
        extents: &'a [LocatedExtent],
    ) -> Result<Self, SequenceHeaderError> {
        let mut len = 0usize;
        for extent in extents {
            let (start, end) = match (usize::try_from(extent.start), usize::try_from(extent.end)) {
                (Ok(start), Ok(end))
                    if extent.item_id == item_id
                        && extent.start < extent.end
                        && end <= bytes.len() =>
                {
                    (start, end)
                }
                _ => {
                    return Err(SequenceHeaderError::InvalidExtent {
                        item_id,
                        start: extent.start,
                        end: extent.end,
                        encoded: bytes.len(),
                    });
                }
            };
            len = len
                .checked_add(end - start)
                .ok_or(SequenceHeaderError::ExtentLengthOverflow(item_id))?;
        }
        Ok(Self {
            bytes,
            item_id,
            extents,
            len,
        })
    }

    fn byte(&self, mut logical_offset: usize) -> Result<u8, SequenceHeaderError> {
        for extent in self.extents {
            let start =
                usize::try_from(extent.start).map_err(|_| SequenceHeaderError::InvalidExtent {
                    item_id: self.item_id,
                    start: extent.start,
                    end: extent.end,
                    encoded: self.bytes.len(),
                })?;
            let end =
                usize::try_from(extent.end).map_err(|_| SequenceHeaderError::InvalidExtent {
                    item_id: self.item_id,
                    start: extent.start,
                    end: extent.end,
                    encoded: self.bytes.len(),
                })?;
            let extent_len = end - start;
            if logical_offset < extent_len {
                return Ok(self.bytes[start + logical_offset]);
            }
            logical_offset -= extent_len;
        }
        Err(SequenceHeaderError::InvalidExtent {
            item_id: self.item_id,
            start: logical_offset as u64,
            end: logical_offset as u64,
            encoded: self.bytes.len(),
        })
    }

    fn copy_range(&self, offset: usize, length: usize) -> Result<Vec<u8>, SequenceHeaderError> {
        let mut output = Vec::new();
        output
            .try_reserve_exact(length)
            .map_err(|_| SequenceHeaderError::AllocationFailed {
                item_id: self.item_id,
                bytes: length,
            })?;
        for index in 0..length {
            output.push(self.byte(offset + index)?);
        }
        Ok(output)
    }
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
struct NativeSequenceHeader {
    profile: u32,
    max_width: u32,
    max_height: u32,
    pixel_layout: u32,
    color_primaries: u32,
    transfer_characteristics: u32,
    matrix_coefficients: u32,
    chroma_sample_position: u32,
    bit_depth: u32,
    full_range: u32,
    operating_points: u32,
    major_level: u32,
    minor_level: u32,
    tier: u32,
    still_picture: u32,
    reduced_still_picture_header: u32,
    timing_info_present: u32,
    chroma_subsampling_x: u32,
    chroma_subsampling_y: u32,
    monochrome: u32,
    color_description_present: u32,
    film_grain_present: u32,
}

const _: () = {
    assert!(std::mem::size_of::<NativeSequenceHeader>() == 88);
    assert!(std::mem::align_of::<NativeSequenceHeader>() == std::mem::align_of::<u32>());
};

unsafe extern "C" {
    fn bg_dav1d_parse_sequence_header(
        bytes: *const u8,
        length: usize,
        output: *mut NativeSequenceHeader,
    ) -> c_int;
}

fn parse_with_dav1d(
    item_id: u32,
    sequence_obu: &[u8],
) -> Result<NativeSequenceHeader, SequenceHeaderError> {
    let mut output = NativeSequenceHeader::default();
    let result = unsafe {
        // SAFETY: the scanner supplies one nonempty, bounded OBU allocation and
        // output points to the exact C-compatible shim structure.
        bg_dav1d_parse_sequence_header(sequence_obu.as_ptr(), sequence_obu.len(), &mut output)
    };
    if result != 0 {
        return Err(SequenceHeaderError::Dav1dParse { item_id, result });
    }
    Ok(output)
}

fn validate_contract(
    item: &CodedItemInput,
    scan: ScannedItem,
    native: NativeSequenceHeader,
) -> Result<SequenceHeaderFacts, SequenceHeaderError> {
    let item_id = item.item_id;
    let profile = u8_fact(item_id, "profile", native.profile)?;
    let bit_depth = u8_fact(item_id, "bit depth", native.bit_depth)?;
    let expected_yuv_format = match native.pixel_layout {
        0 => 4,
        1 => 3,
        2 => 2,
        3 => 1,
        value => {
            return Err(SequenceHeaderError::InvalidDav1dFact {
                item_id,
                field: "pixel layout",
                value,
            });
        }
    };
    let operating_points = u8_fact(item_id, "operating-point count", native.operating_points)?;
    require_equal(item_id, "operating-point count", 1, native.operating_points)?;
    let reduced_still_picture_header = bool_fact(
        item_id,
        "reduced-still-picture-header flag",
        native.reduced_still_picture_header,
    )?;
    let still_picture = bool_fact(item_id, "still-picture flag", native.still_picture)?;
    let timing_info_present = bool_fact(
        item_id,
        "timing-info-present flag",
        native.timing_info_present,
    )?;
    let film_grain_present = bool_fact(
        item_id,
        "film-grain-present flag",
        native.film_grain_present,
    )?;
    for (field, expected, actual) in [
        ("still-picture flag", 1, native.still_picture),
        (
            "reduced-still-picture-header flag",
            1,
            native.reduced_still_picture_header,
        ),
        ("timing-info-present flag", 0, native.timing_info_present),
        ("film-grain-present flag", 0, native.film_grain_present),
    ] {
        require_equal(item_id, field, expected, actual)?;
    }
    let level = if reduced_still_picture_header {
        native
            .major_level
            .checked_mul(4)
            .and_then(|major| major.checked_add(native.minor_level))
    } else {
        native
            .major_level
            .checked_sub(2)
            .and_then(|major| major.checked_mul(4))
            .and_then(|major| major.checked_add(native.minor_level))
    }
    .filter(|level| *level <= u32::from(u8::MAX))
    .ok_or(SequenceHeaderError::InvalidDav1dFact {
        item_id,
        field: "level",
        value: native.major_level.saturating_mul(4) + native.minor_level,
    })? as u8;

    validate_av1c(
        item_id,
        &item.properties,
        profile,
        level,
        native,
        expected_yuv_format,
    )?;
    validate_dimensions(
        item_id,
        &item.properties,
        native.max_width,
        native.max_height,
    )?;

    let color_primaries = u8_fact(item_id, "colour primaries", native.color_primaries)?;
    let transfer_characteristics = u8_fact(
        item_id,
        "transfer characteristics",
        native.transfer_characteristics,
    )?;
    let matrix_coefficients = u8_fact(item_id, "matrix coefficients", native.matrix_coefficients)?;
    let full_range = bool_fact(item_id, "range", native.full_range)?;
    if item.is_primary {
        let color = item
            .properties
            .color
            .ok_or(SequenceHeaderError::ContractMismatch {
                item_id,
                field: "primary colour property count",
                expected: 1,
                actual: 0,
            })?;
        validate_cicp(
            item_id,
            "colour primaries",
            color.color_primaries,
            color_primaries,
        )?;
        validate_cicp(
            item_id,
            "transfer characteristics",
            color.transfer_characteristics,
            transfer_characteristics,
        )?;
        validate_cicp(
            item_id,
            "matrix coefficients",
            color.matrix_coefficients,
            matrix_coefficients,
        )?;
        require_equal(
            item_id,
            "range versus colr",
            u32::from(color.full_range),
            u32::from(full_range),
        )?;
    } else {
        require_equal(item_id, "alpha monochrome flag", 1, native.monochrome)?;
        require_equal(item_id, "alpha full-range flag", 1, native.full_range)?;
    }

    Ok(SequenceHeaderFacts {
        item_id,
        is_primary: item.is_primary,
        logical_item_bytes: scan.logical_item_bytes as u64,
        obu_count: scan.obu_count,
        sequence_header_offset: scan.sequence_header_offset as u64,
        sequence_header_bytes: scan.sequence_obu.len() as u32,
        profile,
        level,
        tier: bool_fact(item_id, "tier", native.tier)?,
        max_width: native.max_width,
        max_height: native.max_height,
        bit_depth,
        expected_yuv_format,
        color_primaries,
        transfer_characteristics,
        matrix_coefficients,
        full_range,
        monochrome: bool_fact(item_id, "monochrome", native.monochrome)?,
        chroma_subsampling_x: bool_fact(
            item_id,
            "horizontal chroma subsampling",
            native.chroma_subsampling_x,
        )?,
        chroma_subsampling_y: bool_fact(
            item_id,
            "vertical chroma subsampling",
            native.chroma_subsampling_y,
        )?,
        chroma_sample_position: u8_fact(
            item_id,
            "chroma sample position",
            native.chroma_sample_position,
        )?,
        color_description_present: bool_fact(
            item_id,
            "colour-description-present flag",
            native.color_description_present,
        )?,
        operating_points,
        still_picture,
        reduced_still_picture_header,
        timing_info_present,
        film_grain_present,
    })
}

fn validate_av1c(
    item_id: u32,
    properties: &ItemPropertyContract,
    profile: u8,
    level: u8,
    native: NativeSequenceHeader,
    expected_yuv_format: u8,
) -> Result<(), SequenceHeaderError> {
    let av1c = properties.av1c;
    for (field, expected, actual) in [
        (
            "profile versus av1C",
            u32::from(av1c.sequence_profile),
            u32::from(profile),
        ),
        (
            "level versus av1C",
            u32::from(av1c.sequence_level),
            u32::from(level),
        ),
        (
            "tier versus av1C",
            u32::from(av1c.sequence_tier),
            native.tier,
        ),
        (
            "bit depth versus av1C",
            u32::from(av1c.depth),
            native.bit_depth,
        ),
        (
            "monochrome flag versus av1C",
            u32::from(av1c.monochrome),
            native.monochrome,
        ),
        (
            "horizontal chroma subsampling versus av1C",
            u32::from(av1c.chroma_subsampling_x),
            native.chroma_subsampling_x,
        ),
        (
            "vertical chroma subsampling versus av1C",
            u32::from(av1c.chroma_subsampling_y),
            native.chroma_subsampling_y,
        ),
        (
            "chroma sample position versus av1C",
            u32::from(av1c.chroma_sample_position),
            native.chroma_sample_position,
        ),
        (
            "pixel layout versus av1C",
            u32::from(av1c.expected_yuv_format()),
            u32::from(expected_yuv_format),
        ),
        (
            "bit depth versus pixi",
            u32::from(properties.depth),
            native.bit_depth,
        ),
    ] {
        require_equal(item_id, field, expected, actual)?;
    }
    Ok(())
}

fn validate_dimensions(
    item_id: u32,
    properties: &ItemPropertyContract,
    max_width: u32,
    max_height: u32,
) -> Result<(), SequenceHeaderError> {
    if max_width < properties.width {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field: "maximum width lower bound",
            expected: properties.width,
            actual: max_width,
        });
    }
    if max_height < properties.height {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field: "maximum height lower bound",
            expected: properties.height,
            actual: max_height,
        });
    }
    if max_width > MAX_DIMENSION {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field: "maximum width limit",
            expected: MAX_DIMENSION,
            actual: max_width,
        });
    }
    if max_height > MAX_DIMENSION {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field: "maximum height limit",
            expected: MAX_DIMENSION,
            actual: max_height,
        });
    }
    let pixels = u64::from(max_width) * u64::from(max_height);
    if pixels > u64::from(MAX_PIXELS) {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field: "maximum pixel count",
            expected: MAX_PIXELS,
            actual: u32::try_from(pixels).unwrap_or(u32::MAX),
        });
    }
    Ok(())
}

fn validate_cicp(
    item_id: u32,
    field: &'static str,
    colr: u16,
    sequence: u8,
) -> Result<(), SequenceHeaderError> {
    // ISO/IEC 23000-22 gives a non-unspecified Sequence Header value
    // precedence and permits an nclx property to override only value 2.
    if sequence != 2 {
        require_equal(item_id, field, u32::from(colr), u32::from(sequence))?;
    }
    Ok(())
}

fn require_equal(
    item_id: u32,
    field: &'static str,
    expected: u32,
    actual: u32,
) -> Result<(), SequenceHeaderError> {
    if expected != actual {
        return Err(SequenceHeaderError::ContractMismatch {
            item_id,
            field,
            expected,
            actual,
        });
    }
    Ok(())
}

fn u8_fact(item_id: u32, field: &'static str, value: u32) -> Result<u8, SequenceHeaderError> {
    u8::try_from(value).map_err(|_| SequenceHeaderError::InvalidDav1dFact {
        item_id,
        field,
        value,
    })
}

fn bool_fact(item_id: u32, field: &'static str, value: u32) -> Result<bool, SequenceHeaderError> {
    match value {
        0 => Ok(false),
        1 => Ok(true),
        _ => Err(SequenceHeaderError::InvalidDav1dFact {
            item_id,
            field,
            value,
        }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const COLOR_SEQUENCE_OBU: &[u8] = &[0x0a, 0x08, 0x38, 0x11, 0x3f, 0xf6, 0x10, 0x10, 0xd0, 0x02];

    #[test]
    fn scanner_finds_one_real_sequence_header_across_split_extents() {
        let sample = valid_sample();
        let mut bytes = vec![0xaa, 0xbb];
        let mut extents = Vec::new();
        for chunk in sample.chunks(3) {
            let start = bytes.len();
            bytes.extend_from_slice(chunk);
            let end = bytes.len();
            extents.push(LocatedExtent {
                item_id: 7,
                start: start as u64,
                end: end as u64,
            });
            bytes.push(0xee);
        }
        let scanned = scan_item(&bytes, 7, &extents).expect("split logical item");
        assert_eq!(scanned.logical_item_bytes, sample.len());
        assert_eq!(scanned.obu_count, 3);
        assert_eq!(scanned.sequence_header_offset, 2);
        assert_eq!(scanned.sequence_obu, COLOR_SEQUENCE_OBU);
    }

    #[test]
    fn scanner_rejects_missing_duplicate_and_late_sequence_headers() {
        assert!(matches!(
            scan_flat(&obu(OBU_FRAME, &[])),
            Err(SequenceHeaderError::SequenceHeaderCount { actual: 0, .. })
        ));

        let mut duplicate = COLOR_SEQUENCE_OBU.to_vec();
        duplicate.extend_from_slice(COLOR_SEQUENCE_OBU);
        duplicate.extend_from_slice(&obu(OBU_FRAME, &[]));
        assert!(matches!(
            scan_flat(&duplicate),
            Err(SequenceHeaderError::SequenceHeaderCount { actual: 2, .. })
        ));

        let mut late = obu(OBU_FRAME, &[]);
        late.extend_from_slice(COLOR_SEQUENCE_OBU);
        assert!(matches!(
            scan_flat(&late),
            Err(SequenceHeaderError::SequenceHeaderAfterFrame { .. })
        ));
    }

    #[test]
    fn scanner_rejects_header_and_obu_type_ambiguity() {
        for header in [0x80 | 0x12, 0x12 | 0x01, 0x12 | 0x04] {
            assert!(matches!(
                scan_flat(&[header, 0]),
                Err(SequenceHeaderError::InvalidObuHeader { .. })
            ));
        }
        for obu_type in [
            0,
            OBU_METADATA,
            OBU_REDUNDANT_FRAME_HEADER,
            OBU_TILE_LIST,
            9,
            14,
        ] {
            assert!(matches!(
                scan_flat(&obu(obu_type, &[])),
                Err(SequenceHeaderError::UnsupportedObuType {
                    obu_type: actual,
                    ..
                }) if actual == obu_type
            ));
        }
    }

    #[test]
    fn scanner_rejects_malformed_leb128_and_escaping_payloads() {
        assert!(matches!(
            scan_flat(&[0x0a, 0x80]),
            Err(SequenceHeaderError::TruncatedLeb128 { .. })
        ));
        assert!(matches!(
            scan_flat(&[0x0a, 0x80, 0x00]),
            Err(SequenceHeaderError::NonCanonicalLeb128 { .. })
        ));
        let mut overlong = vec![0x0a];
        overlong.extend_from_slice(&[0x80; MAX_LEB128_BYTES]);
        assert!(matches!(
            scan_flat(&overlong),
            Err(SequenceHeaderError::TruncatedLeb128 { .. })
        ));
        assert!(matches!(
            scan_flat(&[0x0a, 0x02, 0x00]),
            Err(SequenceHeaderError::ObuEscapesItem {
                declared_payload: 2,
                remaining: 1,
                ..
            })
        ));
    }

    #[test]
    fn scanner_bounds_sequence_size_obu_count_and_frame_count() {
        let oversized = obu(OBU_SEQUENCE_HEADER, &vec![0; MAX_SEQUENCE_HEADER_OBU_BYTES]);
        assert!(matches!(
            scan_flat(&oversized),
            Err(SequenceHeaderError::SequenceHeaderTooLarge { .. })
        ));

        let mut too_many = Vec::new();
        for _ in 0..=MAX_OBUS_PER_ITEM {
            too_many.extend_from_slice(&obu(2, &[]));
        }
        assert!(matches!(
            scan_flat(&too_many),
            Err(SequenceHeaderError::TooManyObus { .. })
        ));

        let mut two_frames = COLOR_SEQUENCE_OBU.to_vec();
        two_frames.extend_from_slice(&obu(OBU_FRAME, &[]));
        two_frames.extend_from_slice(&obu(OBU_FRAME_HEADER, &[]));
        assert!(matches!(
            scan_flat(&two_frames),
            Err(SequenceHeaderError::FrameHeaderCount { actual: 2, .. })
        ));
    }

    #[test]
    fn pinned_dav1d_parses_the_real_sequence_header_deterministically() {
        let parsed = parse_with_dav1d(1, COLOR_SEQUENCE_OBU).expect("real av1enc sequence header");
        assert_eq!(parsed.profile, 1);
        assert_eq!((parsed.max_width, parsed.max_height), (32, 32));
        assert_eq!(parsed.pixel_layout, 3);
        assert_eq!(parsed.bit_depth, 8);
        assert_eq!(parsed.operating_points, 1);
        assert_eq!((parsed.major_level, parsed.minor_level), (0, 0));
        assert_eq!(parsed.reduced_still_picture_header, 1);
        assert_eq!(parsed.full_range, 1);

        let invalid = parse_with_dav1d(1, &[0x0a, 0x01, 0xff]);
        assert!(matches!(
            invalid,
            Err(SequenceHeaderError::Dav1dParse { .. })
        ));
    }

    #[test]
    fn pinned_dav1d_strictly_rejects_invalid_sequence_trailing_bits() {
        for invalid_tail in [0x00, 0x03] {
            let mut invalid = COLOR_SEQUENCE_OBU.to_vec();
            *invalid.last_mut().expect("nonempty Sequence Header OBU") = invalid_tail;
            assert!(
                matches!(
                    parse_with_dav1d(1, &invalid),
                    Err(SequenceHeaderError::Dav1dParse { .. })
                ),
                "invalid trailing byte 0x{invalid_tail:02x} must fail strict parsing"
            );
        }
    }

    #[test]
    fn every_av1c_parity_field_fails_closed() {
        let properties = color_properties();
        let base = valid_native_sequence_header();
        for mutate in [
            (|value: &mut NativeSequenceHeader| value.profile = 0) as fn(&mut NativeSequenceHeader),
            |value| value.minor_level = 1,
            |value| value.tier = 1,
            |value| value.bit_depth = 10,
            |value| value.monochrome = 1,
            |value| value.chroma_subsampling_x = 1,
            |value| value.chroma_subsampling_y = 1,
            |value| value.chroma_sample_position = 1,
            |value| value.pixel_layout = 1,
        ] {
            let mut mismatch = base;
            mutate(&mut mismatch);
            assert!(
                validate_av1c(
                    1,
                    &properties,
                    mismatch.profile as u8,
                    if mismatch.minor_level == 0 { 0 } else { 1 },
                    mismatch,
                    match mismatch.pixel_layout {
                        0 => 4,
                        1 => 3,
                        2 => 2,
                        _ => 1,
                    }
                )
                .is_err()
            );
        }
    }

    #[test]
    fn nonreduced_timed_and_film_grain_sequences_fail_the_narrow_still_contract() {
        let item = CodedItemInput {
            item_id: 1,
            is_primary: true,
            extents: Vec::new(),
            properties: color_properties(),
        };
        for (field, mutate) in [
            (
                "still-picture flag",
                (|header: &mut NativeSequenceHeader| header.still_picture = 0)
                    as fn(&mut NativeSequenceHeader),
            ),
            ("reduced-still-picture-header flag", |header| {
                header.reduced_still_picture_header = 0;
            }),
            ("timing-info-present flag", |header| {
                header.timing_info_present = 1;
            }),
            ("film-grain-present flag", |header| {
                header.film_grain_present = 1;
            }),
        ] {
            let mut native = valid_native_sequence_header();
            mutate(&mut native);
            let scan = ScannedItem {
                logical_item_bytes: 16,
                obu_count: 3,
                sequence_header_offset: 2,
                sequence_obu: COLOR_SEQUENCE_OBU.to_vec(),
            };
            assert!(matches!(
                validate_contract(&item, scan, native),
                Err(SequenceHeaderError::ContractMismatch {
                    field: actual,
                    ..
                }) if actual == field
            ));
        }
    }

    #[test]
    fn dimensions_cicp_and_alpha_contract_fail_closed() {
        let properties = color_properties();
        assert!(validate_dimensions(1, &properties, 31, 32).is_err());
        assert!(validate_dimensions(1, &properties, 32, 31).is_err());
        assert!(validate_dimensions(1, &properties, MAX_DIMENSION + 1, 32).is_err());
        assert!(validate_cicp(1, "primaries", 1, 9).is_err());
        assert!(validate_cicp(1, "primaries", 1, 2).is_ok());

        let item = CodedItemInput {
            item_id: 2,
            is_primary: false,
            extents: Vec::new(),
            properties: alpha_properties(),
        };
        let mut native = valid_native_sequence_header();
        native.profile = 0;
        native.pixel_layout = 0;
        native.color_primaries = 2;
        native.transfer_characteristics = 2;
        native.matrix_coefficients = 2;
        native.monochrome = 1;
        native.chroma_subsampling_x = 1;
        native.chroma_subsampling_y = 1;
        native.color_description_present = 0;
        assert!(validate_contract(&item, scanned_item(), native).is_ok());

        let mut limited = native;
        limited.full_range = 0;
        assert!(matches!(
            validate_contract(&item, scanned_item(), limited),
            Err(SequenceHeaderError::ContractMismatch {
                field: "alpha full-range flag",
                ..
            })
        ));
        let mut color_alpha = native;
        color_alpha.monochrome = 0;
        color_alpha.pixel_layout = 3;
        color_alpha.chroma_subsampling_x = 0;
        color_alpha.chroma_subsampling_y = 0;
        assert!(matches!(
            validate_contract(&item, scanned_item(), color_alpha),
            Err(SequenceHeaderError::ContractMismatch {
                field: "monochrome flag versus av1C",
                ..
            })
        ));
    }

    fn scan_flat(bytes: &[u8]) -> Result<ScannedItem, SequenceHeaderError> {
        let extents = [LocatedExtent {
            item_id: 1,
            start: 0,
            end: bytes.len() as u64,
        }];
        scan_item(bytes, 1, &extents)
    }

    fn valid_sample() -> Vec<u8> {
        let mut sample = obu(2, &[]);
        sample.extend_from_slice(COLOR_SEQUENCE_OBU);
        sample.extend_from_slice(&obu(OBU_FRAME, &[]));
        sample
    }

    fn obu(obu_type: u8, payload: &[u8]) -> Vec<u8> {
        let mut output = vec![(obu_type << 3) | 0x02];
        let mut remaining = payload.len() as u64;
        loop {
            let mut byte = (remaining & 0x7f) as u8;
            remaining >>= 7;
            if remaining != 0 {
                byte |= 0x80;
            }
            output.push(byte);
            if remaining == 0 {
                break;
            }
        }
        output.extend_from_slice(payload);
        output
    }

    fn color_properties() -> ItemPropertyContract {
        ItemPropertyContract {
            width: 32,
            height: 32,
            channels: 3,
            depth: 8,
            av1c: crate::container::Av1Configuration {
                depth: 8,
                sequence_profile: 1,
                sequence_level: 0,
                sequence_tier: false,
                monochrome: false,
                chroma_subsampling_x: false,
                chroma_subsampling_y: false,
                chroma_sample_position: 0,
            },
            color: Some(crate::container::ColorInformation {
                color_primaries: 1,
                transfer_characteristics: 13,
                matrix_coefficients: 0,
                full_range: true,
            }),
            rotation: None,
            mirror_axis: None,
        }
    }

    fn alpha_properties() -> ItemPropertyContract {
        ItemPropertyContract {
            width: 32,
            height: 32,
            channels: 1,
            depth: 8,
            av1c: crate::container::Av1Configuration {
                depth: 8,
                sequence_profile: 0,
                sequence_level: 0,
                sequence_tier: false,
                monochrome: true,
                chroma_subsampling_x: true,
                chroma_subsampling_y: true,
                chroma_sample_position: 0,
            },
            color: None,
            rotation: None,
            mirror_axis: None,
        }
    }

    fn scanned_item() -> ScannedItem {
        ScannedItem {
            logical_item_bytes: 16,
            obu_count: 3,
            sequence_header_offset: 2,
            sequence_obu: COLOR_SEQUENCE_OBU.to_vec(),
        }
    }

    fn valid_native_sequence_header() -> NativeSequenceHeader {
        NativeSequenceHeader {
            profile: 1,
            max_width: 32,
            max_height: 32,
            pixel_layout: 3,
            color_primaries: 1,
            transfer_characteristics: 13,
            matrix_coefficients: 0,
            chroma_sample_position: 0,
            bit_depth: 8,
            full_range: 1,
            operating_points: 1,
            major_level: 0,
            minor_level: 0,
            tier: 0,
            still_picture: 1,
            reduced_still_picture_header: 1,
            timing_info_present: 0,
            chroma_subsampling_x: 0,
            chroma_subsampling_y: 0,
            monochrome: 0,
            color_description_present: 1,
            film_grain_present: 0,
        }
    }
}
