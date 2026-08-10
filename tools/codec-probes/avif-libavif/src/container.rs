use std::error::Error;
use std::fmt;

use crate::{MAX_DIMENSION, MAX_PIXELS};

const MAX_TOP_LEVEL_BOXES: usize = 128;
const MAX_META_CHILD_BOXES: usize = 256;
const MAX_DECLARED_ITEMS: u32 = 8;
const MAX_CODED_IMAGE_ITEMS: u32 = 2;
const MAX_AGGREGATE_EXTENTS: u32 = 64;
const MAX_ITEM_REFERENCE_BOXES: usize = 8;
const MAX_ITEM_PROPERTY_BOXES: usize = 32;
const MAX_PROPERTY_ASSOCIATIONS_PER_ITEM: u8 = 16;
const MAX_AGGREGATE_PROPERTY_ASSOCIATIONS: u32 = 32;
const ACCEPTED_COMPATIBLE_BRANDS: [[u8; 4]; 4] = [*b"avif", *b"mif1", *b"miaf", *b"MA1A"];
const ALPHA_AUXILIARY_URN: &[u8] = b"urn:mpeg:mpegB:cicp:systems:auxiliary:alpha\0";

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ContainerFacts {
    pub declared_items: u32,
    pub coded_image_items: u32,
    pub extent_count: u32,
    pub located_bytes: u64,
    /// An exact `auxl` edge exists from the sole non-primary `av01` item to
    /// the primary item. This field alone is reference-shape evidence; the
    /// separately reported property facts prove the accepted `auxC` topology.
    pub auxiliary_reference_present: bool,
    pub properties: PropertyFacts,
    pub metadata_bytes: usize,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PropertyFacts {
    pub property_count: u32,
    pub association_count: u32,
    pub width: u32,
    pub height: u32,
    pub color_channels: u8,
    pub color_bit_depth: u8,
    pub alpha_channels: Option<u8>,
    pub alpha_bit_depth: Option<u8>,
    pub color_primaries: u16,
    pub transfer_characteristics: u16,
    pub matrix_coefficients: u16,
    pub full_range: bool,
    pub expected_yuv_format: u8,
    pub sequence_profile: u8,
    pub sequence_level: u8,
    pub sequence_tier: bool,
    pub monochrome: bool,
    pub chroma_subsampling_x: bool,
    pub chroma_subsampling_y: bool,
    pub chroma_sample_position: u8,
    pub rotation: Option<u8>,
    pub mirror_axis: Option<u8>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct ContainerInspection {
    pub(crate) facts: ContainerFacts,
    pub(crate) coded_items: Vec<CodedItemInput>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CodedItemInput {
    pub(crate) item_id: u32,
    pub(crate) is_primary: bool,
    pub(crate) extents: Vec<LocatedExtent>,
    pub(crate) properties: ItemPropertyContract,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum ContainerError {
    Truncated {
        context: &'static str,
        offset: usize,
    },
    InvalidBoxSize {
        offset: usize,
    },
    TooManyBoxes {
        context: &'static str,
        maximum: usize,
    },
    MissingFileType,
    DuplicateFileType,
    UnsupportedMajorBrand([u8; 4]),
    UnsupportedCompatibleBrand([u8; 4]),
    SequenceBrand,
    SequenceTrack,
    MissingMetadata,
    DuplicateMetadata,
    MissingMediaData,
    InlineItemData,
    UnsupportedMetaBox([u8; 4]),
    DuplicateMetaBox([u8; 4]),
    MissingPrimaryItem,
    DuplicatePrimaryItem,
    MissingItemInfo,
    DuplicateItemInfo,
    MissingItemLocation,
    DuplicateItemLocation,
    MissingItemReference,
    DuplicateItemReference,
    MissingItemProperties,
    MissingPropertyContainer,
    MissingPropertyAssociation,
    UnexpectedPropertyBox([u8; 4]),
    UnsupportedProperty([u8; 4]),
    RejectedProperty([u8; 4]),
    InvalidPropertyValue {
        kind: [u8; 4],
        reason: &'static str,
    },
    IccProperty([u8; 4]),
    UnsupportedColorType([u8; 4]),
    PropertyEntryCountMismatch {
        declared: u32,
        items: u32,
    },
    UnorderedPropertyItemId(u32),
    UndeclaredPropertyItem(u32),
    MissingPropertyAssociationFor(u32),
    MissingPropertyAssociations(u32),
    TooManyPropertyAssociations {
        item_id: u32,
        actual: u32,
        maximum: u32,
    },
    InvalidPropertyIndex {
        item_id: u32,
        index: u32,
        property_count: u32,
    },
    DuplicatePropertyIndex {
        item_id: u32,
        index: u32,
    },
    UnusedProperty(u32),
    MissingRequiredProperty {
        item_id: u32,
        kind: [u8; 4],
    },
    DuplicateAssociatedProperty {
        item_id: u32,
        kind: [u8; 4],
    },
    InvalidPropertyEssentiality {
        item_id: u32,
        kind: [u8; 4],
        expected: bool,
    },
    UnexpectedAssociatedProperty {
        item_id: u32,
        kind: [u8; 4],
    },
    PropertyDimensionMismatch {
        primary_width: u32,
        primary_height: u32,
        auxiliary_width: u32,
        auxiliary_height: u32,
    },
    PropertyTransformMismatch([u8; 4]),
    PropertyDepthMismatch {
        item_id: u32,
        pixi: u8,
        av1c: u8,
    },
    PropertyChannelMismatch {
        item_id: u32,
        actual: u8,
        expected: u8,
    },
    UnsupportedItemInfoVersion(u8),
    UnsupportedBoxVersion {
        kind: [u8; 4],
        version: u8,
    },
    NonzeroFullBoxFlags {
        kind: [u8; 4],
        flags: u32,
    },
    InvalidItemId,
    TooManyItems {
        declared: u32,
        maximum: u32,
    },
    ItemCountMismatch {
        declared: u32,
        parsed: u32,
    },
    DuplicateItemId(u32),
    ExifItemDeclared(u32),
    UnsupportedItemType {
        item_id: u32,
        kind: [u8; 4],
    },
    ProtectedItem {
        item_id: u32,
        protection_index: u16,
    },
    PrimaryItemNotDeclared(u32),
    UnsupportedPrimaryItemType([u8; 4]),
    TooManyCodedImages {
        declared: u32,
        maximum: u32,
    },
    UnsupportedFieldWidth {
        field: &'static str,
        bytes: u8,
    },
    InvalidReservedField {
        field: &'static str,
        value: u16,
    },
    ItemLocationCountMismatch {
        declared: u32,
        item_info: u32,
    },
    DuplicateItemLocationId(u32),
    UndeclaredItemLocation(u32),
    MissingItemLocationFor(u32),
    UnsupportedConstructionMethod {
        item_id: u32,
        method: u16,
    },
    ExternalDataReference {
        item_id: u32,
        index: u16,
    },
    NonzeroExtentIndex {
        item_id: u32,
        extent_index: u64,
    },
    MissingItemExtents(u32),
    TooManyExtents {
        actual: u32,
        maximum: u32,
    },
    ZeroLengthExtent {
        item_id: u32,
        extent_index: u16,
    },
    ExtentArithmeticOverflow {
        item_id: u32,
        extent_index: u16,
    },
    ExtentOutsideMediaData {
        item_id: u32,
        extent_index: u16,
        offset: u64,
        length: u64,
    },
    OverlappingExtents {
        first_item_id: u32,
        second_item_id: u32,
    },
    TrailingData {
        context: &'static str,
        bytes: usize,
    },
    UnexpectedItemReference,
    UnsupportedReferenceType([u8; 4]),
    InvalidReferenceCount {
        kind: [u8; 4],
        count: u16,
    },
    UndeclaredReferenceItem(u32),
    SelfReference(u32),
    InvalidAuxiliaryReference {
        from_item_id: u32,
        to_item_id: u32,
        expected_from_item_id: u32,
        expected_to_item_id: u32,
    },
    MetadataTooLarge {
        actual: usize,
        maximum: usize,
    },
}

impl fmt::Display for ContainerError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Truncated { context, offset } => {
                write!(formatter, "truncated {context} at byte {offset}")
            }
            Self::InvalidBoxSize { offset } => {
                write!(formatter, "invalid box size at byte {offset}")
            }
            Self::TooManyBoxes { context, maximum } => {
                write!(formatter, "{context} exceeds {maximum} boxes")
            }
            Self::MissingFileType => formatter.write_str("missing leading ftyp box"),
            Self::DuplicateFileType => formatter.write_str("duplicate ftyp box"),
            Self::UnsupportedMajorBrand(brand) => write!(
                formatter,
                "unsupported major brand {}",
                String::from_utf8_lossy(brand)
            ),
            Self::UnsupportedCompatibleBrand(brand) => write!(
                formatter,
                "unsupported compatible brand {}",
                String::from_utf8_lossy(brand)
            ),
            Self::SequenceBrand => formatter.write_str("AVIF sequence brand is unsupported"),
            Self::SequenceTrack => formatter.write_str("track-based media is unsupported"),
            Self::MissingMetadata => formatter.write_str("missing meta box"),
            Self::DuplicateMetadata => formatter.write_str("duplicate meta box"),
            Self::MissingMediaData => formatter.write_str("missing external mdat box"),
            Self::InlineItemData => formatter.write_str("inline idat item storage is unsupported"),
            Self::UnsupportedMetaBox(kind) => write!(
                formatter,
                "unsupported meta child box {}",
                String::from_utf8_lossy(kind)
            ),
            Self::DuplicateMetaBox(kind) => write!(
                formatter,
                "duplicate meta child box {}",
                String::from_utf8_lossy(kind)
            ),
            Self::MissingPrimaryItem => formatter.write_str("missing pitm primary item"),
            Self::DuplicatePrimaryItem => formatter.write_str("duplicate pitm box"),
            Self::MissingItemInfo => formatter.write_str("missing iinf item table"),
            Self::DuplicateItemInfo => formatter.write_str("duplicate iinf box"),
            Self::MissingItemLocation => formatter.write_str("missing iloc item-location table"),
            Self::DuplicateItemLocation => formatter.write_str("duplicate iloc box"),
            Self::MissingItemReference => formatter
                .write_str("two coded image items require one auxiliary item-reference table"),
            Self::DuplicateItemReference => formatter.write_str("duplicate iref box"),
            Self::MissingItemProperties => formatter.write_str("missing iprp item-property table"),
            Self::MissingPropertyContainer => {
                formatter.write_str("iprp must begin with exactly one ipco property container")
            }
            Self::MissingPropertyAssociation => {
                formatter.write_str("iprp must contain exactly one ipma association table")
            }
            Self::UnexpectedPropertyBox(kind) => write!(
                formatter,
                "unexpected {} box in iprp",
                String::from_utf8_lossy(kind)
            ),
            Self::UnsupportedProperty(kind) => write!(
                formatter,
                "unsupported item property {}",
                String::from_utf8_lossy(kind)
            ),
            Self::RejectedProperty(kind) => write!(
                formatter,
                "item property {} is rejected by the narrow decode contract",
                String::from_utf8_lossy(kind)
            ),
            Self::InvalidPropertyValue { kind, reason } => write!(
                formatter,
                "item property {} has invalid {reason}",
                String::from_utf8_lossy(kind)
            ),
            Self::IccProperty(kind) => write!(
                formatter,
                "ICC colour property {} is rejected before native parsing",
                String::from_utf8_lossy(kind)
            ),
            Self::UnsupportedColorType(kind) => write!(
                formatter,
                "unsupported colr colour type {}",
                String::from_utf8_lossy(kind)
            ),
            Self::PropertyEntryCountMismatch { declared, items } => write!(
                formatter,
                "ipma declares {declared} item entries but the accepted graph has {items} items"
            ),
            Self::UnorderedPropertyItemId(id) => {
                write!(formatter, "ipma item id {id} is duplicated or out of order")
            }
            Self::UndeclaredPropertyItem(id) => {
                write!(formatter, "ipma associates undeclared item id {id}")
            }
            Self::MissingPropertyAssociationFor(id) => {
                write!(formatter, "item {id} has no ipma entry")
            }
            Self::MissingPropertyAssociations(id) => {
                write!(formatter, "item {id} has no associated properties")
            }
            Self::TooManyPropertyAssociations {
                item_id,
                actual,
                maximum,
            } => write!(
                formatter,
                "item {item_id} has {actual} property associations; maximum is {maximum}"
            ),
            Self::InvalidPropertyIndex {
                item_id,
                index,
                property_count,
            } => write!(
                formatter,
                "item {item_id} references invalid property index {index} of {property_count}"
            ),
            Self::DuplicatePropertyIndex { item_id, index } => {
                write!(formatter, "item {item_id} repeats property index {index}")
            }
            Self::UnusedProperty(index) => {
                write!(formatter, "ipco property index {index} is never associated")
            }
            Self::MissingRequiredProperty { item_id, kind } => write!(
                formatter,
                "item {item_id} is missing required property {}",
                String::from_utf8_lossy(kind)
            ),
            Self::DuplicateAssociatedProperty { item_id, kind } => write!(
                formatter,
                "item {item_id} has duplicate associated property {}",
                String::from_utf8_lossy(kind)
            ),
            Self::InvalidPropertyEssentiality {
                item_id,
                kind,
                expected,
            } => write!(
                formatter,
                "item {item_id} property {} essential flag must be {expected}",
                String::from_utf8_lossy(kind)
            ),
            Self::UnexpectedAssociatedProperty { item_id, kind } => write!(
                formatter,
                "item {item_id} must not associate property {}",
                String::from_utf8_lossy(kind)
            ),
            Self::PropertyDimensionMismatch {
                primary_width,
                primary_height,
                auxiliary_width,
                auxiliary_height,
            } => write!(
                formatter,
                "primary dimensions {primary_width}x{primary_height} differ from auxiliary dimensions {auxiliary_width}x{auxiliary_height}"
            ),
            Self::PropertyTransformMismatch(kind) => write!(
                formatter,
                "primary and auxiliary {} properties differ",
                String::from_utf8_lossy(kind)
            ),
            Self::PropertyDepthMismatch {
                item_id,
                pixi,
                av1c,
            } => write!(
                formatter,
                "item {item_id} pixi depth {pixi} differs from av1C depth {av1c}"
            ),
            Self::PropertyChannelMismatch {
                item_id,
                actual,
                expected,
            } => write!(
                formatter,
                "item {item_id} pixi channel count {actual} must be {expected}"
            ),
            Self::UnsupportedItemInfoVersion(version) => {
                write!(formatter, "unsupported item-info version {version}")
            }
            Self::UnsupportedBoxVersion { kind, version } => write!(
                formatter,
                "unsupported {} box version {version}",
                String::from_utf8_lossy(kind)
            ),
            Self::NonzeroFullBoxFlags { kind, flags } => write!(
                formatter,
                "{} box has unsupported full-box flags 0x{flags:06x}",
                String::from_utf8_lossy(kind)
            ),
            Self::InvalidItemId => formatter.write_str("item id zero is invalid"),
            Self::TooManyItems { declared, maximum } => {
                write!(
                    formatter,
                    "declared item count {declared} exceeds {maximum}"
                )
            }
            Self::ItemCountMismatch { declared, parsed } => write!(
                formatter,
                "iinf declares {declared} entries but contains {parsed} infe boxes"
            ),
            Self::DuplicateItemId(id) => write!(formatter, "duplicate item id {id}"),
            Self::ExifItemDeclared(id) => write!(
                formatter,
                "Exif item {id} is unsupported and rejected before native parsing"
            ),
            Self::UnsupportedItemType { item_id, kind } => write!(
                formatter,
                "item {item_id} has unsupported type {}",
                String::from_utf8_lossy(kind)
            ),
            Self::ProtectedItem {
                item_id,
                protection_index,
            } => write!(
                formatter,
                "item {item_id} uses unsupported protection index {protection_index}"
            ),
            Self::PrimaryItemNotDeclared(id) => {
                write!(formatter, "primary item id {id} is absent from iinf")
            }
            Self::UnsupportedPrimaryItemType(kind) => write!(
                formatter,
                "unsupported primary item type {}",
                String::from_utf8_lossy(kind)
            ),
            Self::TooManyCodedImages { declared, maximum } => write!(
                formatter,
                "coded image item count {declared} exceeds {maximum}"
            ),
            Self::UnsupportedFieldWidth { field, bytes } => {
                write!(
                    formatter,
                    "{field} uses unsupported {bytes}-byte integer width"
                )
            }
            Self::InvalidReservedField { field, value } => {
                write!(formatter, "{field} has nonzero reserved bits 0x{value:x}")
            }
            Self::ItemLocationCountMismatch {
                declared,
                item_info,
            } => write!(
                formatter,
                "iloc declares {declared} items but iinf declares {item_info}"
            ),
            Self::DuplicateItemLocationId(id) => {
                write!(formatter, "iloc contains duplicate item id {id}")
            }
            Self::UndeclaredItemLocation(id) => {
                write!(formatter, "iloc locates undeclared item id {id}")
            }
            Self::MissingItemLocationFor(id) => {
                write!(formatter, "iinf item {id} has no iloc entry")
            }
            Self::UnsupportedConstructionMethod { item_id, method } => write!(
                formatter,
                "item {item_id} uses unsupported iloc construction method {method}"
            ),
            Self::ExternalDataReference { item_id, index } => write!(
                formatter,
                "item {item_id} uses unsupported external data-reference index {index}"
            ),
            Self::NonzeroExtentIndex {
                item_id,
                extent_index,
            } => write!(
                formatter,
                "item {item_id} uses unsupported nonzero extent index {extent_index}"
            ),
            Self::MissingItemExtents(id) => {
                write!(formatter, "iloc item {id} declares no extents")
            }
            Self::TooManyExtents { actual, maximum } => write!(
                formatter,
                "aggregate iloc extent count {actual} exceeds {maximum}"
            ),
            Self::ZeroLengthExtent {
                item_id,
                extent_index,
            } => write!(
                formatter,
                "item {item_id} extent {extent_index} has zero length"
            ),
            Self::ExtentArithmeticOverflow {
                item_id,
                extent_index,
            } => write!(
                formatter,
                "item {item_id} extent {extent_index} overflows its checked offset arithmetic"
            ),
            Self::ExtentOutsideMediaData {
                item_id,
                extent_index,
                offset,
                length,
            } => write!(
                formatter,
                "item {item_id} extent {extent_index} at {offset}+{length} is not wholly inside one external mdat payload"
            ),
            Self::OverlappingExtents {
                first_item_id,
                second_item_id,
            } => write!(
                formatter,
                "iloc extents for items {first_item_id} and {second_item_id} overlap"
            ),
            Self::TrailingData { context, bytes } => {
                write!(formatter, "{context} has {bytes} trailing bytes")
            }
            Self::UnexpectedItemReference => formatter
                .write_str("item-reference graph is unsupported for a single coded image item"),
            Self::UnsupportedReferenceType(kind) => write!(
                formatter,
                "unsupported item-reference type {}",
                String::from_utf8_lossy(kind)
            ),
            Self::InvalidReferenceCount { kind, count } => write!(
                formatter,
                "{} item reference has {count} targets; exactly one is required",
                String::from_utf8_lossy(kind)
            ),
            Self::UndeclaredReferenceItem(id) => {
                write!(formatter, "item reference names undeclared item id {id}")
            }
            Self::SelfReference(id) => write!(formatter, "item {id} references itself"),
            Self::InvalidAuxiliaryReference {
                from_item_id,
                to_item_id,
                expected_from_item_id,
                expected_to_item_id,
            } => write!(
                formatter,
                "auxl edge {from_item_id}->{to_item_id} must be {expected_from_item_id}->{expected_to_item_id}"
            ),
            Self::MetadataTooLarge { actual, maximum } => {
                write!(
                    formatter,
                    "container metadata is {actual} bytes; maximum is {maximum}"
                )
            }
        }
    }
}

impl Error for ContainerError {}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct MediaDataRange {
    start: u64,
    end: u64,
}

#[cfg(test)]
pub fn inspect(bytes: &[u8], metadata_limit: usize) -> Result<ContainerFacts, ContainerError> {
    inspect_for_decode(bytes, metadata_limit).map(|inspection| inspection.facts)
}

pub(crate) fn inspect_for_decode(
    bytes: &[u8],
    metadata_limit: usize,
) -> Result<ContainerInspection, ContainerError> {
    let boxes = parse_boxes(bytes, "top-level file", MAX_TOP_LEVEL_BOXES)?;
    let mut ftyp = None;
    let mut meta = None;
    let mut media_data = Vec::new();
    let mut metadata_bytes = 0usize;

    for (index, entry) in boxes.iter().enumerate() {
        match &entry.kind {
            b"ftyp" => {
                if ftyp.replace(entry).is_some() {
                    return Err(ContainerError::DuplicateFileType);
                }
                if index != 0 {
                    return Err(ContainerError::MissingFileType);
                }
            }
            b"meta" => {
                if meta.replace(entry).is_some() {
                    return Err(ContainerError::DuplicateMetadata);
                }
            }
            b"mdat" => media_data.push(MediaDataRange {
                start: entry.payload_offset as u64,
                end: (entry.offset + entry.size) as u64,
            }),
            b"moov" => return Err(ContainerError::SequenceTrack),
            _ => {}
        }
        if entry.kind != *b"mdat" {
            metadata_bytes =
                metadata_bytes
                    .checked_add(entry.size)
                    .ok_or(ContainerError::MetadataTooLarge {
                        actual: usize::MAX,
                        maximum: metadata_limit,
                    })?;
            if metadata_bytes > metadata_limit {
                return Err(ContainerError::MetadataTooLarge {
                    actual: metadata_bytes,
                    maximum: metadata_limit,
                });
            }
        }
    }

    let ftyp = ftyp.ok_or(ContainerError::MissingFileType)?;
    validate_ftyp(ftyp.payload)?;
    let meta = meta.ok_or(ContainerError::MissingMetadata)?;
    if media_data.is_empty() {
        return Err(ContainerError::MissingMediaData);
    }
    let item_facts = inspect_meta(meta.payload, &media_data)?;

    let facts = ContainerFacts {
        declared_items: item_facts.declared_items,
        coded_image_items: item_facts.coded_image_items,
        extent_count: item_facts.extent_count,
        located_bytes: item_facts.located_bytes,
        auxiliary_reference_present: item_facts.auxiliary_reference_present,
        properties: item_facts.properties,
        metadata_bytes,
    };
    Ok(ContainerInspection {
        facts,
        coded_items: item_facts.coded_items,
    })
}

fn validate_ftyp(payload: &[u8]) -> Result<(), ContainerError> {
    let major: [u8; 4] = payload
        .get(0..4)
        .ok_or(ContainerError::Truncated {
            context: "ftyp major brand",
            offset: 8,
        })?
        .try_into()
        .map_err(|_| ContainerError::Truncated {
            context: "ftyp major brand",
            offset: 8,
        })?;
    if major == *b"avis" {
        return Err(ContainerError::SequenceBrand);
    }
    if major != *b"avif" {
        return Err(ContainerError::UnsupportedMajorBrand(major));
    }
    let compatible = payload.get(8..).ok_or(ContainerError::Truncated {
        context: "ftyp compatible brands",
        offset: 16,
    })?;
    if compatible.len() % 4 != 0 {
        return Err(ContainerError::Truncated {
            context: "ftyp compatible brand",
            offset: 16 + compatible.len() - compatible.len() % 4,
        });
    }
    for brand in compatible.chunks_exact(4) {
        let brand: [u8; 4] = brand.try_into().map_err(|_| ContainerError::Truncated {
            context: "ftyp compatible brand",
            offset: 16,
        })?;
        if brand == *b"avis" {
            return Err(ContainerError::SequenceBrand);
        }
        if !ACCEPTED_COMPATIBLE_BRANDS.contains(&brand) {
            return Err(ContainerError::UnsupportedCompatibleBrand(brand));
        }
    }
    Ok(())
}

struct ItemFacts {
    declared_items: u32,
    coded_image_items: u32,
    extent_count: u32,
    located_bytes: u64,
    auxiliary_reference_present: bool,
    properties: PropertyFacts,
    coded_items: Vec<CodedItemInput>,
}

fn inspect_meta(
    payload: &[u8],
    media_data: &[MediaDataRange],
) -> Result<ItemFacts, ContainerError> {
    let (_, children) = parse_full_box(payload, *b"meta", &[0])?;
    let boxes = parse_boxes(children, "meta", MAX_META_CHILD_BOXES)?;
    let mut primary_id = None;
    let mut items = None;
    let mut locations = None;
    let mut references = None;
    let mut properties = None;
    let mut seen_handler = false;

    for entry in boxes {
        match &entry.kind {
            b"pitm" => {
                if primary_id.is_some() {
                    return Err(ContainerError::DuplicatePrimaryItem);
                }
                primary_id = Some(parse_pitm(entry.payload)?);
            }
            b"iinf" => {
                if items.is_some() {
                    return Err(ContainerError::DuplicateItemInfo);
                }
                items = Some(parse_iinf(entry.payload)?);
            }
            b"iloc" => {
                if locations.replace(entry.payload).is_some() {
                    return Err(ContainerError::DuplicateItemLocation);
                }
            }
            b"iref" => {
                if references.replace(entry.payload).is_some() {
                    return Err(ContainerError::DuplicateItemReference);
                }
            }
            b"idat" => return Err(ContainerError::InlineItemData),
            b"hdlr" => {
                if seen_handler {
                    return Err(ContainerError::DuplicateMetaBox(*b"hdlr"));
                }
                seen_handler = true;
            }
            b"iprp" => {
                if properties.replace(entry.payload).is_some() {
                    return Err(ContainerError::DuplicateMetaBox(*b"iprp"));
                }
            }
            kind => return Err(ContainerError::UnsupportedMetaBox(*kind)),
        }
    }

    let primary_id = primary_id.ok_or(ContainerError::MissingPrimaryItem)?;
    let items = items.ok_or(ContainerError::MissingItemInfo)?;
    let locations = locations.ok_or(ContainerError::MissingItemLocation)?;
    if let Some(exif) = items.iter().find(|entry| entry.kind == *b"Exif") {
        return Err(ContainerError::ExifItemDeclared(exif.id));
    }
    let primary = items
        .iter()
        .find(|entry| entry.id == primary_id)
        .ok_or(ContainerError::PrimaryItemNotDeclared(primary_id))?;
    if primary.kind != *b"av01" {
        return Err(ContainerError::UnsupportedPrimaryItemType(primary.kind));
    }
    if let Some(unsupported) = items.iter().find(|entry| entry.kind != *b"av01") {
        return Err(ContainerError::UnsupportedItemType {
            item_id: unsupported.id,
            kind: unsupported.kind,
        });
    }
    let coded_image_items = items.iter().filter(|entry| entry.kind == *b"av01").count() as u32;
    if coded_image_items > MAX_CODED_IMAGE_ITEMS {
        return Err(ContainerError::TooManyCodedImages {
            declared: coded_image_items,
            maximum: MAX_CODED_IMAGE_ITEMS,
        });
    }
    let location_facts = parse_iloc(locations, &items, media_data)?;
    let auxiliary_reference_present = validate_item_references(references, &items, primary_id)?;
    let properties = properties.ok_or(ContainerError::MissingItemProperties)?;
    let parsed_properties = parse_item_properties_with_contracts(properties, &items, primary_id)?;
    let mut coded_items = Vec::with_capacity(items.len());
    for item in &items {
        let properties = parsed_properties
            .contracts
            .iter()
            .find(|(item_id, _)| *item_id == item.id)
            .map(|(_, contract)| *contract)
            .ok_or(ContainerError::MissingPropertyAssociationFor(item.id))?;
        let extents = location_facts
            .extents
            .iter()
            .filter(|extent| extent.item_id == item.id)
            .copied()
            .collect();
        coded_items.push(CodedItemInput {
            item_id: item.id,
            is_primary: item.id == primary_id,
            extents,
            properties,
        });
    }
    Ok(ItemFacts {
        declared_items: items.len() as u32,
        coded_image_items,
        extent_count: location_facts.extent_count,
        located_bytes: location_facts.located_bytes,
        auxiliary_reference_present,
        properties: parsed_properties.facts,
        coded_items,
    })
}

fn parse_pitm(payload: &[u8]) -> Result<u32, ContainerError> {
    let (version, fields) = parse_full_box(payload, *b"pitm", &[0, 1])?;
    let mut cursor = ByteCursor::new(fields, "pitm");
    let id = match version {
        0 => u32::from(cursor.read_u16()?),
        1 => cursor.read_u32()?,
        _ => return Err(ContainerError::UnsupportedItemInfoVersion(version)),
    };
    cursor.finish()?;
    if id == 0 {
        return Err(ContainerError::InvalidItemId);
    }
    Ok(id)
}

#[derive(Clone, Copy)]
struct ItemInfo {
    id: u32,
    kind: [u8; 4],
}

fn parse_iinf(payload: &[u8]) -> Result<Vec<ItemInfo>, ContainerError> {
    let (version, fields) = parse_full_box(payload, *b"iinf", &[0, 1])?;
    let (declared, entries_offset) = if version == 0 {
        (u32::from(read_u16(fields, 0, "iinf item count")?), 2)
    } else {
        (read_u32(fields, 0, "iinf item count")?, 4)
    };
    if declared > MAX_DECLARED_ITEMS {
        return Err(ContainerError::TooManyItems {
            declared,
            maximum: MAX_DECLARED_ITEMS,
        });
    }
    let children = fields
        .get(entries_offset..)
        .ok_or(ContainerError::Truncated {
            context: "iinf entries",
            offset: entries_offset,
        })?;
    let boxes = parse_boxes(children, "iinf", MAX_DECLARED_ITEMS as usize)?;
    let mut items = Vec::with_capacity(boxes.len());
    for entry in boxes {
        if entry.kind != *b"infe" {
            return Err(ContainerError::ItemCountMismatch {
                declared,
                parsed: items.len() as u32,
            });
        }
        let item = parse_infe(entry.payload)?;
        if items
            .iter()
            .any(|existing: &ItemInfo| existing.id == item.id)
        {
            return Err(ContainerError::DuplicateItemId(item.id));
        }
        items.push(item);
    }
    if items.len() as u32 != declared {
        return Err(ContainerError::ItemCountMismatch {
            declared,
            parsed: items.len() as u32,
        });
    }
    Ok(items)
}

fn parse_infe(payload: &[u8]) -> Result<ItemInfo, ContainerError> {
    let (version, fields) = parse_full_box(payload, *b"infe", &[2, 3])?;
    let (id, protection_offset, kind_offset) = match version {
        2 => (u32::from(read_u16(fields, 0, "infe item id")?), 2, 4),
        3 => (read_u32(fields, 0, "infe item id")?, 4, 6),
        _ => return Err(ContainerError::UnsupportedItemInfoVersion(version)),
    };
    if id == 0 {
        return Err(ContainerError::InvalidItemId);
    }
    let protection_index = read_u16(fields, protection_offset, "infe protection index")?;
    if protection_index != 0 {
        return Err(ContainerError::ProtectedItem {
            item_id: id,
            protection_index,
        });
    }
    let kind = fields
        .get(kind_offset..kind_offset + 4)
        .ok_or(ContainerError::Truncated {
            context: "infe item type",
            offset: kind_offset,
        })?
        .try_into()
        .map_err(|_| ContainerError::Truncated {
            context: "infe item type",
            offset: kind_offset,
        })?;
    Ok(ItemInfo { id, kind })
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct LocationFacts {
    extent_count: u32,
    located_bytes: u64,
    extents: Vec<LocatedExtent>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct LocatedExtent {
    pub(crate) item_id: u32,
    pub(crate) start: u64,
    pub(crate) end: u64,
}

fn parse_iloc(
    payload: &[u8],
    items: &[ItemInfo],
    media_data: &[MediaDataRange],
) -> Result<LocationFacts, ContainerError> {
    let (version, fields) = parse_full_box(payload, *b"iloc", &[0, 1, 2])?;
    let mut cursor = ByteCursor::new(fields, "iloc");
    let offset_and_length = cursor.read_u8()?;
    let base_and_index = cursor.read_u8()?;
    let offset_size = offset_and_length >> 4;
    let length_size = offset_and_length & 0x0f;
    let base_offset_size = base_and_index >> 4;
    let index_size = base_and_index & 0x0f;
    validate_uint_width("iloc offset_size", offset_size, true)?;
    validate_uint_width("iloc length_size", length_size, false)?;
    validate_uint_width("iloc base_offset_size", base_offset_size, true)?;
    if version == 0 {
        if index_size != 0 {
            return Err(ContainerError::InvalidReservedField {
                field: "iloc v0 index_size",
                value: u16::from(index_size),
            });
        }
    } else {
        validate_uint_width("iloc index_size", index_size, true)?;
    }

    let item_count = if version < 2 {
        u32::from(cursor.read_u16()?)
    } else {
        cursor.read_u32()?
    };
    if item_count > MAX_DECLARED_ITEMS {
        return Err(ContainerError::TooManyItems {
            declared: item_count,
            maximum: MAX_DECLARED_ITEMS,
        });
    }
    if item_count != items.len() as u32 {
        return Err(ContainerError::ItemLocationCountMismatch {
            declared: item_count,
            item_info: items.len() as u32,
        });
    }

    let mut located_item_ids = Vec::with_capacity(items.len());
    let mut extents = Vec::new();
    let mut aggregate_extent_count = 0u32;
    let mut located_bytes = 0u64;
    for _ in 0..item_count {
        let item_id = if version < 2 {
            u32::from(cursor.read_u16()?)
        } else {
            cursor.read_u32()?
        };
        if item_id == 0 {
            return Err(ContainerError::InvalidItemId);
        }
        if located_item_ids.contains(&item_id) {
            return Err(ContainerError::DuplicateItemLocationId(item_id));
        }
        if !items.iter().any(|item| item.id == item_id) {
            return Err(ContainerError::UndeclaredItemLocation(item_id));
        }
        located_item_ids.push(item_id);

        if version >= 1 {
            let construction_field = cursor.read_u16()?;
            if construction_field & 0xfff0 != 0 {
                return Err(ContainerError::InvalidReservedField {
                    field: "iloc construction_method",
                    value: construction_field & 0xfff0,
                });
            }
            let method = construction_field & 0x000f;
            if method != 0 {
                return Err(ContainerError::UnsupportedConstructionMethod { item_id, method });
            }
        }
        let data_reference_index = cursor.read_u16()?;
        if data_reference_index != 0 {
            return Err(ContainerError::ExternalDataReference {
                item_id,
                index: data_reference_index,
            });
        }
        let base_offset = cursor.read_uint(base_offset_size)?;
        let item_extent_count = cursor.read_u16()?;
        if item_extent_count == 0 {
            return Err(ContainerError::MissingItemExtents(item_id));
        }
        aggregate_extent_count = aggregate_extent_count
            .checked_add(u32::from(item_extent_count))
            .ok_or(ContainerError::TooManyExtents {
                actual: u32::MAX,
                maximum: MAX_AGGREGATE_EXTENTS,
            })?;
        if aggregate_extent_count > MAX_AGGREGATE_EXTENTS {
            return Err(ContainerError::TooManyExtents {
                actual: aggregate_extent_count,
                maximum: MAX_AGGREGATE_EXTENTS,
            });
        }

        for extent_index in 0..item_extent_count {
            if version >= 1 && index_size != 0 {
                let parsed_index = cursor.read_uint(index_size)?;
                if parsed_index != 0 {
                    return Err(ContainerError::NonzeroExtentIndex {
                        item_id,
                        extent_index: parsed_index,
                    });
                }
            }
            let relative_offset = cursor.read_uint(offset_size)?;
            let length = cursor.read_uint(length_size)?;
            if length == 0 {
                return Err(ContainerError::ZeroLengthExtent {
                    item_id,
                    extent_index,
                });
            }
            let start = base_offset.checked_add(relative_offset).ok_or(
                ContainerError::ExtentArithmeticOverflow {
                    item_id,
                    extent_index,
                },
            )?;
            let end =
                start
                    .checked_add(length)
                    .ok_or(ContainerError::ExtentArithmeticOverflow {
                        item_id,
                        extent_index,
                    })?;
            if !media_data
                .iter()
                .any(|range| start >= range.start && end <= range.end)
            {
                return Err(ContainerError::ExtentOutsideMediaData {
                    item_id,
                    extent_index,
                    offset: start,
                    length,
                });
            }
            if let Some(overlap) = extents
                .iter()
                .find(|existing: &&LocatedExtent| start < existing.end && existing.start < end)
            {
                return Err(ContainerError::OverlappingExtents {
                    first_item_id: overlap.item_id,
                    second_item_id: item_id,
                });
            }
            located_bytes = located_bytes.checked_add(length).ok_or(
                ContainerError::ExtentArithmeticOverflow {
                    item_id,
                    extent_index,
                },
            )?;
            extents.push(LocatedExtent {
                item_id,
                start,
                end,
            });
        }
    }
    cursor.finish()?;
    for item in items {
        if !located_item_ids.contains(&item.id) {
            return Err(ContainerError::MissingItemLocationFor(item.id));
        }
    }
    Ok(LocationFacts {
        extent_count: aggregate_extent_count,
        located_bytes,
        extents,
    })
}

fn validate_item_references(
    payload: Option<&[u8]>,
    items: &[ItemInfo],
    primary_id: u32,
) -> Result<bool, ContainerError> {
    if items.len() == 1 {
        if let Some(payload) = payload {
            let _ = parse_full_box(payload, *b"iref", &[0, 1])?;
            return Err(ContainerError::UnexpectedItemReference);
        }
        return Ok(false);
    }
    let payload = payload.ok_or(ContainerError::MissingItemReference)?;
    let (version, children) = parse_full_box(payload, *b"iref", &[0, 1])?;
    let references = parse_boxes(children, "iref", MAX_ITEM_REFERENCE_BOXES)?;
    if references.len() != 1 {
        return Err(ContainerError::UnexpectedItemReference);
    }
    let reference = &references[0];
    if reference.kind != *b"auxl" {
        return Err(ContainerError::UnsupportedReferenceType(reference.kind));
    }
    let mut cursor = ByteCursor::new(reference.payload, "auxl item reference");
    let from_item_id = if version == 0 {
        u32::from(cursor.read_u16()?)
    } else {
        cursor.read_u32()?
    };
    let count = cursor.read_u16()?;
    if count != 1 {
        return Err(ContainerError::InvalidReferenceCount {
            kind: *b"auxl",
            count,
        });
    }
    let to_item_id = if version == 0 {
        u32::from(cursor.read_u16()?)
    } else {
        cursor.read_u32()?
    };
    cursor.finish()?;
    for id in [from_item_id, to_item_id] {
        if id == 0 || !items.iter().any(|item| item.id == id) {
            return Err(ContainerError::UndeclaredReferenceItem(id));
        }
    }
    if from_item_id == to_item_id {
        return Err(ContainerError::SelfReference(from_item_id));
    }
    let auxiliary_item_id = items
        .iter()
        .find(|item| item.id != primary_id)
        .map(|item| item.id)
        .ok_or(ContainerError::MissingItemReference)?;
    if from_item_id != auxiliary_item_id || to_item_id != primary_id {
        return Err(ContainerError::InvalidAuxiliaryReference {
            from_item_id,
            to_item_id,
            expected_from_item_id: auxiliary_item_id,
            expected_to_item_id: primary_id,
        });
    }
    Ok(true)
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct Av1Configuration {
    pub(crate) depth: u8,
    pub(crate) sequence_profile: u8,
    pub(crate) sequence_level: u8,
    pub(crate) sequence_tier: bool,
    pub(crate) monochrome: bool,
    pub(crate) chroma_subsampling_x: bool,
    pub(crate) chroma_subsampling_y: bool,
    pub(crate) chroma_sample_position: u8,
}

impl Av1Configuration {
    pub(crate) fn expected_yuv_format(self) -> u8 {
        if self.monochrome {
            4
        } else if self.chroma_subsampling_y {
            3
        } else if self.chroma_subsampling_x {
            2
        } else {
            1
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct ColorInformation {
    pub(crate) color_primaries: u16,
    pub(crate) transfer_characteristics: u16,
    pub(crate) matrix_coefficients: u16,
    pub(crate) full_range: bool,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum ParsedProperty {
    SpatialExtents { width: u32, height: u32 },
    PixelInformation { channels: u8, depth: u8 },
    Av1Configuration(Av1Configuration),
    ColorInformation(ColorInformation),
    AlphaAuxiliary,
    Rotation(u8),
    Mirror(u8),
}

impl ParsedProperty {
    fn kind(self) -> [u8; 4] {
        match self {
            Self::SpatialExtents { .. } => *b"ispe",
            Self::PixelInformation { .. } => *b"pixi",
            Self::Av1Configuration(_) => *b"av1C",
            Self::ColorInformation(_) => *b"colr",
            Self::AlphaAuxiliary => *b"auxC",
            Self::Rotation(_) => *b"irot",
            Self::Mirror(_) => *b"imir",
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct PropertyAssociation {
    index: usize,
    essential: bool,
}

#[derive(Debug, Eq, PartialEq)]
struct ItemPropertyAssociations {
    item_id: u32,
    associations: Vec<PropertyAssociation>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct ItemPropertyContract {
    pub(crate) width: u32,
    pub(crate) height: u32,
    pub(crate) channels: u8,
    pub(crate) depth: u8,
    pub(crate) av1c: Av1Configuration,
    pub(crate) color: Option<ColorInformation>,
    pub(crate) rotation: Option<u8>,
    pub(crate) mirror_axis: Option<u8>,
}

struct ParsedItemProperties {
    facts: PropertyFacts,
    contracts: Vec<(u32, ItemPropertyContract)>,
}

#[cfg(test)]
fn parse_item_properties(
    payload: &[u8],
    items: &[ItemInfo],
    primary_id: u32,
) -> Result<PropertyFacts, ContainerError> {
    parse_item_properties_with_contracts(payload, items, primary_id).map(|parsed| parsed.facts)
}

fn parse_item_properties_with_contracts(
    payload: &[u8],
    items: &[ItemInfo],
    primary_id: u32,
) -> Result<ParsedItemProperties, ContainerError> {
    let boxes = parse_boxes(payload, "iprp", 3)?;
    let container = boxes
        .first()
        .filter(|entry| entry.kind == *b"ipco")
        .ok_or(ContainerError::MissingPropertyContainer)?;
    let association = boxes
        .get(1)
        .ok_or(ContainerError::MissingPropertyAssociation)?;
    if association.kind != *b"ipma" {
        return Err(ContainerError::UnexpectedPropertyBox(association.kind));
    }
    if let Some(extra) = boxes.get(2) {
        return Err(ContainerError::UnexpectedPropertyBox(extra.kind));
    }

    let properties = parse_property_container(container.payload)?;
    let item_associations =
        parse_property_associations(association.payload, items, properties.len())?;
    let mut used = vec![false; properties.len()];
    let mut primary = None;
    let mut auxiliary = None;
    let mut contracts = Vec::with_capacity(item_associations.len());
    for entry in &item_associations {
        for association in &entry.associations {
            used[association.index] = true;
        }
        let is_primary = entry.item_id == primary_id;
        let contract = validate_item_property_contract(
            entry.item_id,
            &entry.associations,
            &properties,
            is_primary,
        )?;
        if is_primary {
            primary = Some(contract);
        } else {
            auxiliary = Some(contract);
        }
        contracts.push((entry.item_id, contract));
    }
    if let Some((index, _)) = used.iter().enumerate().find(|(_, used)| !**used) {
        return Err(ContainerError::UnusedProperty(
            u32::try_from(index + 1).unwrap_or(u32::MAX),
        ));
    }

    let primary = primary.ok_or(ContainerError::MissingPropertyAssociationFor(primary_id))?;
    if let Some(auxiliary) = auxiliary {
        if (primary.width, primary.height) != (auxiliary.width, auxiliary.height) {
            return Err(ContainerError::PropertyDimensionMismatch {
                primary_width: primary.width,
                primary_height: primary.height,
                auxiliary_width: auxiliary.width,
                auxiliary_height: auxiliary.height,
            });
        }
        if primary.rotation != auxiliary.rotation {
            return Err(ContainerError::PropertyTransformMismatch(*b"irot"));
        }
        if primary.mirror_axis != auxiliary.mirror_axis {
            return Err(ContainerError::PropertyTransformMismatch(*b"imir"));
        }
    }

    let color = primary
        .color
        .ok_or(ContainerError::MissingRequiredProperty {
            item_id: primary_id,
            kind: *b"colr",
        })?;
    let facts = PropertyFacts {
        property_count: properties.len() as u32,
        association_count: item_associations
            .iter()
            .map(|entry| entry.associations.len() as u32)
            .sum(),
        width: primary.width,
        height: primary.height,
        color_channels: primary.channels,
        color_bit_depth: primary.depth,
        alpha_channels: auxiliary.map(|contract| contract.channels),
        alpha_bit_depth: auxiliary.map(|contract| contract.depth),
        color_primaries: color.color_primaries,
        transfer_characteristics: color.transfer_characteristics,
        matrix_coefficients: color.matrix_coefficients,
        full_range: color.full_range,
        expected_yuv_format: primary.av1c.expected_yuv_format(),
        sequence_profile: primary.av1c.sequence_profile,
        sequence_level: primary.av1c.sequence_level,
        sequence_tier: primary.av1c.sequence_tier,
        monochrome: primary.av1c.monochrome,
        chroma_subsampling_x: primary.av1c.chroma_subsampling_x,
        chroma_subsampling_y: primary.av1c.chroma_subsampling_y,
        chroma_sample_position: primary.av1c.chroma_sample_position,
        rotation: primary.rotation,
        mirror_axis: primary.mirror_axis,
    };
    Ok(ParsedItemProperties { facts, contracts })
}

fn parse_property_container(payload: &[u8]) -> Result<Vec<ParsedProperty>, ContainerError> {
    let boxes = parse_boxes(payload, "ipco", MAX_ITEM_PROPERTY_BOXES)?;
    if boxes.is_empty() {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"ipco",
            reason: "empty property list",
        });
    }
    boxes
        .iter()
        .map(|entry| parse_property(entry.kind, entry.payload))
        .collect()
}

fn parse_property(kind: [u8; 4], payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    match &kind {
        b"ispe" => parse_spatial_extents(payload),
        b"pixi" => parse_pixel_information(payload),
        b"av1C" => parse_av1_configuration(payload),
        b"colr" => parse_color_information(payload),
        b"auxC" => parse_alpha_auxiliary(payload),
        b"irot" => parse_rotation(payload),
        b"imir" => parse_mirror(payload),
        b"clap" | b"pasp" => Err(ContainerError::RejectedProperty(kind)),
        _ => Err(ContainerError::UnsupportedProperty(kind)),
    }
}

fn parse_spatial_extents(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    let (_, fields) = parse_full_box(payload, *b"ispe", &[0])?;
    let mut cursor = ByteCursor::new(fields, "ispe");
    let width = cursor.read_u32()?;
    let height = cursor.read_u32()?;
    cursor.finish()?;
    if width == 0 || height == 0 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"ispe",
            reason: "zero dimensions",
        });
    }
    if width > MAX_DIMENSION || height > MAX_DIMENSION {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"ispe",
            reason: "dimension limit",
        });
    }
    if u64::from(width) * u64::from(height) > u64::from(MAX_PIXELS) {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"ispe",
            reason: "pixel limit",
        });
    }
    Ok(ParsedProperty::SpatialExtents { width, height })
}

fn parse_pixel_information(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    let (_, fields) = parse_full_box(payload, *b"pixi", &[0])?;
    let mut cursor = ByteCursor::new(fields, "pixi");
    let channels = cursor.read_u8()?;
    if !(1..=4).contains(&channels) {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"pixi",
            reason: "channel count",
        });
    }
    let mut depth = None;
    for _ in 0..channels {
        let channel_depth = cursor.read_u8()?;
        if channel_depth != 8 {
            return Err(ContainerError::InvalidPropertyValue {
                kind: *b"pixi",
                reason: "non-8-bit or mismatched channel depth",
            });
        }
        if depth
            .replace(channel_depth)
            .is_some_and(|depth| depth != channel_depth)
        {
            return Err(ContainerError::InvalidPropertyValue {
                kind: *b"pixi",
                reason: "mismatched channel depths",
            });
        }
    }
    cursor.finish()?;
    Ok(ParsedProperty::PixelInformation {
        channels,
        depth: depth.unwrap_or(0),
    })
}

fn parse_av1_configuration(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    if payload.len() != 4 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "length or config OBU payload",
        });
    }
    if payload[0] & 0x80 == 0 || payload[0] & 0x7f != 1 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "marker or version",
        });
    }
    let sequence_profile = payload[1] >> 5;
    if sequence_profile > 2 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "sequence profile",
        });
    }
    let high_bitdepth = payload[2] & 0x40 != 0;
    let twelve_bit = payload[2] & 0x20 != 0;
    let depth = if twelve_bit {
        12
    } else if high_bitdepth {
        10
    } else {
        8
    };
    if depth != 8 || (twelve_bit && !high_bitdepth) {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "non-8-bit configuration",
        });
    }
    let monochrome = payload[2] & 0x10 != 0;
    let chroma_subsampling_x = payload[2] & 0x08 != 0;
    let chroma_subsampling_y = payload[2] & 0x04 != 0;
    let chroma_sample_position = payload[2] & 0x03;
    if chroma_sample_position == 3 || (chroma_subsampling_y && !chroma_subsampling_x) {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "chroma subsampling",
        });
    }
    if monochrome && (!chroma_subsampling_x || !chroma_subsampling_y) {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "monochrome subsampling",
        });
    }
    if payload[3] != 0 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"av1C",
            reason: "initial-presentation-delay or reserved bits",
        });
    }
    Ok(ParsedProperty::Av1Configuration(Av1Configuration {
        depth,
        sequence_profile,
        sequence_level: payload[1] & 0x1f,
        sequence_tier: payload[2] & 0x80 != 0,
        monochrome,
        chroma_subsampling_x,
        chroma_subsampling_y,
        chroma_sample_position,
    }))
}

fn parse_color_information(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    let color_type: [u8; 4] = payload
        .get(0..4)
        .ok_or(ContainerError::Truncated {
            context: "colr colour type",
            offset: 0,
        })?
        .try_into()
        .map_err(|_| ContainerError::Truncated {
            context: "colr colour type",
            offset: 0,
        })?;
    if color_type == *b"rICC" || color_type == *b"prof" {
        return Err(ContainerError::IccProperty(color_type));
    }
    if color_type != *b"nclx" {
        return Err(ContainerError::UnsupportedColorType(color_type));
    }
    if payload.len() != 11 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"colr",
            reason: "nclx length",
        });
    }
    let color_primaries = read_u16(payload, 4, "nclx colour primaries")?;
    let transfer_characteristics = read_u16(payload, 6, "nclx transfer characteristics")?;
    let matrix_coefficients = read_u16(payload, 8, "nclx matrix coefficients")?;
    if (
        color_primaries,
        transfer_characteristics,
        matrix_coefficients,
    ) != (1, 13, 0)
        && (
            color_primaries,
            transfer_characteristics,
            matrix_coefficients,
        ) != (1, 13, 6)
    {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"colr",
            reason: "unsupported nclx CICP",
        });
    }
    if payload[10] & 0x7f != 0 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"colr",
            reason: "nonzero nclx reserved bits",
        });
    }
    Ok(ParsedProperty::ColorInformation(ColorInformation {
        color_primaries,
        transfer_characteristics,
        matrix_coefficients,
        full_range: payload[10] & 0x80 != 0,
    }))
}

fn parse_alpha_auxiliary(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    let (_, fields) = parse_full_box(payload, *b"auxC", &[0])?;
    if fields != ALPHA_AUXILIARY_URN {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"auxC",
            reason: "auxiliary type or subtype",
        });
    }
    Ok(ParsedProperty::AlphaAuxiliary)
}

fn parse_rotation(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    if payload.len() != 1 || payload[0] & 0xfc != 0 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"irot",
            reason: "length or reserved bits",
        });
    }
    Ok(ParsedProperty::Rotation(payload[0] & 0x03))
}

fn parse_mirror(payload: &[u8]) -> Result<ParsedProperty, ContainerError> {
    if payload.len() != 1 || payload[0] & 0xfe != 0 {
        return Err(ContainerError::InvalidPropertyValue {
            kind: *b"imir",
            reason: "length or reserved bits",
        });
    }
    Ok(ParsedProperty::Mirror(payload[0] & 0x01))
}

fn parse_property_associations(
    payload: &[u8],
    items: &[ItemInfo],
    property_count: usize,
) -> Result<Vec<ItemPropertyAssociations>, ContainerError> {
    let (version, flags, fields) = parse_full_box_header(payload, *b"ipma", &[0, 1])?;
    if flags > 1 {
        return Err(ContainerError::NonzeroFullBoxFlags {
            kind: *b"ipma",
            flags,
        });
    }
    let wide_index = flags == 1;
    let mut cursor = ByteCursor::new(fields, "ipma");
    let entry_count = cursor.read_u32()?;
    if entry_count != items.len() as u32 {
        return Err(ContainerError::PropertyEntryCountMismatch {
            declared: entry_count,
            items: items.len() as u32,
        });
    }
    let mut entries = Vec::with_capacity(items.len());
    let mut previous_item_id = 0u32;
    let mut aggregate_count = 0u32;
    for _ in 0..entry_count {
        let item_id = if version == 0 {
            u32::from(cursor.read_u16()?)
        } else {
            cursor.read_u32()?
        };
        if item_id == 0 || item_id <= previous_item_id {
            return Err(ContainerError::UnorderedPropertyItemId(item_id));
        }
        previous_item_id = item_id;
        if !items.iter().any(|item| item.id == item_id) {
            return Err(ContainerError::UndeclaredPropertyItem(item_id));
        }
        let association_count = cursor.read_u8()?;
        if association_count == 0 {
            return Err(ContainerError::MissingPropertyAssociations(item_id));
        }
        if association_count > MAX_PROPERTY_ASSOCIATIONS_PER_ITEM {
            return Err(ContainerError::TooManyPropertyAssociations {
                item_id,
                actual: u32::from(association_count),
                maximum: u32::from(MAX_PROPERTY_ASSOCIATIONS_PER_ITEM),
            });
        }
        aggregate_count = aggregate_count
            .checked_add(u32::from(association_count))
            .ok_or(ContainerError::TooManyPropertyAssociations {
                item_id,
                actual: u32::MAX,
                maximum: MAX_AGGREGATE_PROPERTY_ASSOCIATIONS,
            })?;
        if aggregate_count > MAX_AGGREGATE_PROPERTY_ASSOCIATIONS {
            return Err(ContainerError::TooManyPropertyAssociations {
                item_id,
                actual: aggregate_count,
                maximum: MAX_AGGREGATE_PROPERTY_ASSOCIATIONS,
            });
        }
        let mut associations = Vec::with_capacity(usize::from(association_count));
        for _ in 0..association_count {
            let encoded = if wide_index {
                u32::from(cursor.read_u16()?)
            } else {
                u32::from(cursor.read_u8()?)
            };
            let essential_mask = if wide_index { 0x8000 } else { 0x80 };
            let index_mask = if wide_index { 0x7fff } else { 0x7f };
            let index = encoded & index_mask;
            if index == 0 || index as usize > property_count {
                return Err(ContainerError::InvalidPropertyIndex {
                    item_id,
                    index,
                    property_count: property_count as u32,
                });
            }
            if associations
                .iter()
                .any(|association: &PropertyAssociation| association.index == index as usize - 1)
            {
                return Err(ContainerError::DuplicatePropertyIndex { item_id, index });
            }
            associations.push(PropertyAssociation {
                index: index as usize - 1,
                essential: encoded & essential_mask != 0,
            });
        }
        entries.push(ItemPropertyAssociations {
            item_id,
            associations,
        });
    }
    cursor.finish()?;
    for item in items {
        if !entries.iter().any(|entry| entry.item_id == item.id) {
            return Err(ContainerError::MissingPropertyAssociationFor(item.id));
        }
    }
    Ok(entries)
}

fn validate_item_property_contract(
    item_id: u32,
    associations: &[PropertyAssociation],
    properties: &[ParsedProperty],
    is_primary: bool,
) -> Result<ItemPropertyContract, ContainerError> {
    let mut spatial_extents = None;
    let mut pixel_information = None;
    let mut av1c = None;
    let mut color = None;
    let mut alpha_auxiliary = false;
    let mut rotation = None;
    let mut mirror_axis = None;

    for association in associations {
        let property = properties[association.index];
        let kind = property.kind();
        let expected_essential = matches!(
            property,
            ParsedProperty::Av1Configuration(_)
                | ParsedProperty::Rotation(_)
                | ParsedProperty::Mirror(_)
        );
        if association.essential != expected_essential {
            return Err(ContainerError::InvalidPropertyEssentiality {
                item_id,
                kind,
                expected: expected_essential,
            });
        }
        match property {
            ParsedProperty::SpatialExtents { width, height } => {
                set_unique_property(&mut spatial_extents, (width, height), item_id, kind)?;
            }
            ParsedProperty::PixelInformation { channels, depth } => {
                set_unique_property(&mut pixel_information, (channels, depth), item_id, kind)?;
            }
            ParsedProperty::Av1Configuration(configuration) => {
                set_unique_property(&mut av1c, configuration, item_id, kind)?;
            }
            ParsedProperty::ColorInformation(information) => {
                if !is_primary {
                    return Err(ContainerError::UnexpectedAssociatedProperty { item_id, kind });
                }
                set_unique_property(&mut color, information, item_id, kind)?;
            }
            ParsedProperty::AlphaAuxiliary => {
                if is_primary || alpha_auxiliary {
                    return Err(if alpha_auxiliary {
                        ContainerError::DuplicateAssociatedProperty { item_id, kind }
                    } else {
                        ContainerError::UnexpectedAssociatedProperty { item_id, kind }
                    });
                }
                alpha_auxiliary = true;
            }
            ParsedProperty::Rotation(angle) => {
                set_unique_property(&mut rotation, angle, item_id, kind)?;
            }
            ParsedProperty::Mirror(axis) => {
                set_unique_property(&mut mirror_axis, axis, item_id, kind)?;
            }
        }
    }

    let (width, height) = spatial_extents.ok_or(ContainerError::MissingRequiredProperty {
        item_id,
        kind: *b"ispe",
    })?;
    let (channels, depth) = pixel_information.ok_or(ContainerError::MissingRequiredProperty {
        item_id,
        kind: *b"pixi",
    })?;
    let av1c = av1c.ok_or(ContainerError::MissingRequiredProperty {
        item_id,
        kind: *b"av1C",
    })?;
    if depth != av1c.depth {
        return Err(ContainerError::PropertyDepthMismatch {
            item_id,
            pixi: depth,
            av1c: av1c.depth,
        });
    }
    let expected_channels = if is_primary {
        if av1c.monochrome { 1 } else { 3 }
    } else {
        if !av1c.monochrome {
            return Err(ContainerError::InvalidPropertyValue {
                kind: *b"av1C",
                reason: "non-monochrome alpha configuration",
            });
        }
        1
    };
    if channels != expected_channels {
        return Err(ContainerError::PropertyChannelMismatch {
            item_id,
            actual: channels,
            expected: expected_channels,
        });
    }
    if is_primary {
        if color.is_none() {
            return Err(ContainerError::MissingRequiredProperty {
                item_id,
                kind: *b"colr",
            });
        }
    } else if !alpha_auxiliary {
        return Err(ContainerError::MissingRequiredProperty {
            item_id,
            kind: *b"auxC",
        });
    }
    Ok(ItemPropertyContract {
        width,
        height,
        channels,
        depth,
        av1c,
        color,
        rotation,
        mirror_axis,
    })
}

fn set_unique_property<T: Copy>(
    slot: &mut Option<T>,
    value: T,
    item_id: u32,
    kind: [u8; 4],
) -> Result<(), ContainerError> {
    if slot.replace(value).is_some() {
        return Err(ContainerError::DuplicateAssociatedProperty { item_id, kind });
    }
    Ok(())
}

fn validate_uint_width(
    field: &'static str,
    bytes: u8,
    zero_allowed: bool,
) -> Result<(), ContainerError> {
    if bytes > 8 || (!zero_allowed && bytes == 0) {
        return Err(ContainerError::UnsupportedFieldWidth { field, bytes });
    }
    Ok(())
}

fn parse_full_box<'a>(
    payload: &'a [u8],
    kind: [u8; 4],
    accepted_versions: &[u8],
) -> Result<(u8, &'a [u8]), ContainerError> {
    let (version, flags, fields) = parse_full_box_header(payload, kind, accepted_versions)?;
    if flags != 0 {
        return Err(ContainerError::NonzeroFullBoxFlags { kind, flags });
    }
    Ok((version, fields))
}

fn parse_full_box_header<'a>(
    payload: &'a [u8],
    kind: [u8; 4],
    accepted_versions: &[u8],
) -> Result<(u8, u32, &'a [u8]), ContainerError> {
    let header = payload.get(0..4).ok_or(ContainerError::Truncated {
        context: "full-box header",
        offset: 0,
    })?;
    let version = header[0];
    if !accepted_versions.contains(&version) {
        return Err(ContainerError::UnsupportedBoxVersion { kind, version });
    }
    let flags = u32::from_be_bytes([0, header[1], header[2], header[3]]);
    Ok((version, flags, &payload[4..]))
}

struct ByteCursor<'a> {
    bytes: &'a [u8],
    offset: usize,
    context: &'static str,
}

impl<'a> ByteCursor<'a> {
    fn new(bytes: &'a [u8], context: &'static str) -> Self {
        Self {
            bytes,
            offset: 0,
            context,
        }
    }

    fn take(&mut self, count: usize) -> Result<&'a [u8], ContainerError> {
        let end = self
            .offset
            .checked_add(count)
            .ok_or(ContainerError::Truncated {
                context: self.context,
                offset: self.offset,
            })?;
        let value = self
            .bytes
            .get(self.offset..end)
            .ok_or(ContainerError::Truncated {
                context: self.context,
                offset: self.offset,
            })?;
        self.offset = end;
        Ok(value)
    }

    fn read_u8(&mut self) -> Result<u8, ContainerError> {
        Ok(self.take(1)?[0])
    }

    fn read_u16(&mut self) -> Result<u16, ContainerError> {
        let bytes = self.take(2)?;
        Ok(u16::from_be_bytes(bytes.try_into().map_err(|_| {
            ContainerError::Truncated {
                context: self.context,
                offset: self.offset.saturating_sub(2),
            }
        })?))
    }

    fn read_u32(&mut self) -> Result<u32, ContainerError> {
        let bytes = self.take(4)?;
        Ok(u32::from_be_bytes(bytes.try_into().map_err(|_| {
            ContainerError::Truncated {
                context: self.context,
                offset: self.offset.saturating_sub(4),
            }
        })?))
    }

    fn read_uint(&mut self, byte_count: u8) -> Result<u64, ContainerError> {
        let bytes = self.take(usize::from(byte_count))?;
        Ok(bytes
            .iter()
            .fold(0u64, |value, byte| (value << 8) | u64::from(*byte)))
    }

    fn finish(self) -> Result<(), ContainerError> {
        let remaining = self.bytes.len().saturating_sub(self.offset);
        if remaining != 0 {
            return Err(ContainerError::TrailingData {
                context: self.context,
                bytes: remaining,
            });
        }
        Ok(())
    }
}

struct BoxView<'a> {
    kind: [u8; 4],
    payload: &'a [u8],
    offset: usize,
    payload_offset: usize,
    size: usize,
}

fn parse_boxes<'a>(
    bytes: &'a [u8],
    context: &'static str,
    maximum: usize,
) -> Result<Vec<BoxView<'a>>, ContainerError> {
    let mut boxes = Vec::new();
    let mut offset = 0usize;
    while offset < bytes.len() {
        if boxes.len() == maximum {
            return Err(ContainerError::TooManyBoxes { context, maximum });
        }
        let header = bytes
            .get(offset..offset + 8)
            .ok_or(ContainerError::Truncated { context, offset })?;
        let size32 = u32::from_be_bytes(
            header[0..4]
                .try_into()
                .map_err(|_| ContainerError::Truncated { context, offset })?,
        );
        let kind = header[4..8]
            .try_into()
            .map_err(|_| ContainerError::Truncated { context, offset })?;
        let (size, header_size) = match size32 {
            0 => return Err(ContainerError::InvalidBoxSize { offset }),
            1 => {
                let extended = bytes
                    .get(offset + 8..offset + 16)
                    .ok_or(ContainerError::Truncated { context, offset })?;
                let size64 = u64::from_be_bytes(
                    extended
                        .try_into()
                        .map_err(|_| ContainerError::Truncated { context, offset })?,
                );
                let size = usize::try_from(size64)
                    .map_err(|_| ContainerError::InvalidBoxSize { offset })?;
                (size, 16usize)
            }
            value => (value as usize, 8usize),
        };
        if size < header_size {
            return Err(ContainerError::InvalidBoxSize { offset });
        }
        let end = offset
            .checked_add(size)
            .filter(|end| *end <= bytes.len())
            .ok_or(ContainerError::InvalidBoxSize { offset })?;
        boxes.push(BoxView {
            kind,
            payload: &bytes[offset + header_size..end],
            offset,
            payload_offset: offset + header_size,
            size,
        });
        offset = end;
    }
    Ok(boxes)
}

fn read_u16(bytes: &[u8], offset: usize, context: &'static str) -> Result<u16, ContainerError> {
    let value = bytes
        .get(offset..offset + 2)
        .ok_or(ContainerError::Truncated { context, offset })?;
    Ok(u16::from_be_bytes(value.try_into().map_err(|_| {
        ContainerError::Truncated { context, offset }
    })?))
}

fn read_u32(bytes: &[u8], offset: usize, context: &'static str) -> Result<u32, ContainerError> {
    let value = bytes
        .get(offset..offset + 4)
        .ok_or(ContainerError::Truncated { context, offset })?;
    Ok(u32::from_be_bytes(value.try_into().map_err(|_| {
        ContainerError::Truncated { context, offset }
    })?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plain_single_av01_item_passes_preflight() {
        let bytes = fixture(*b"avif", *b"av01", false);
        let facts = inspect(&bytes, 4096).expect("valid narrow AVIF container");
        assert_eq!(facts.declared_items, 1);
        assert_eq!(facts.coded_image_items, 1);
        assert_eq!(facts.extent_count, 1);
        assert_eq!(facts.located_bytes, 1);
        assert!(!facts.auxiliary_reference_present);
    }

    #[test]
    fn derived_grid_primary_is_typed_unsupported() {
        let bytes = fixture(*b"avif", *b"grid", false);
        assert_eq!(
            inspect(&bytes, 4096),
            Err(ContainerError::UnsupportedPrimaryItemType(*b"grid"))
        );
    }

    #[test]
    fn sequence_brand_and_track_are_rejected() {
        let sequence = fixture(*b"avis", *b"av01", false);
        assert_eq!(inspect(&sequence, 4096), Err(ContainerError::SequenceBrand));
        let track = fixture(*b"avif", *b"av01", true);
        assert_eq!(inspect(&track, 4096), Err(ContainerError::SequenceTrack));
    }

    #[test]
    fn compatible_brands_are_an_explicit_narrow_allowlist() {
        let mut accepted = Vec::new();
        accepted.extend_from_slice(b"avif");
        accepted.extend_from_slice(&0u32.to_be_bytes());
        for brand in ACCEPTED_COMPATIBLE_BRANDS {
            accepted.extend_from_slice(&brand);
        }
        assert_eq!(validate_ftyp(&accepted), Ok(()));

        let mut unknown = Vec::new();
        unknown.extend_from_slice(b"avif");
        unknown.extend_from_slice(&0u32.to_be_bytes());
        unknown.extend_from_slice(b"avif");
        unknown.extend_from_slice(b"MA1B");
        assert_eq!(
            validate_ftyp(&unknown),
            Err(ContainerError::UnsupportedCompatibleBrand(*b"MA1B"))
        );

        let mut sequence = Vec::new();
        sequence.extend_from_slice(b"avif");
        sequence.extend_from_slice(&0u32.to_be_bytes());
        sequence.extend_from_slice(b"avis");
        assert_eq!(validate_ftyp(&sequence), Err(ContainerError::SequenceBrand));
    }

    #[test]
    fn box_size_cannot_escape_the_input() {
        let mut bytes = fixture(*b"avif", *b"av01", false);
        bytes[0..4].copy_from_slice(&u32::MAX.to_be_bytes());
        assert_eq!(
            inspect(&bytes, 4096),
            Err(ContainerError::InvalidBoxSize { offset: 0 })
        );
    }

    #[test]
    fn external_mdat_backed_exif_is_rejected_from_its_declaration() {
        let bytes = fixture_with_exif_in_mdat();
        assert_eq!(
            inspect(&bytes, 4096),
            Err(ContainerError::ExifItemDeclared(2))
        );
    }

    #[test]
    fn iloc_versions_zero_one_and_two_parse_with_checked_widths() {
        for (encoding, item_id) in [
            (IlocEncoding::v0(), 1),
            (IlocEncoding::v1(), 1),
            (IlocEncoding::v2(), 70_000),
        ] {
            let items = vec![ItemInfo {
                id: item_id,
                kind: *b"av01",
            }];
            let payload = encode_iloc(&encoding, &[TestLocation::single(item_id, 105, 10)]);
            assert_eq!(
                parse_iloc(&payload, &items, &test_media_data()),
                Ok(LocationFacts {
                    extent_count: 1,
                    located_bytes: 10,
                    extents: vec![LocatedExtent {
                        item_id,
                        start: 105,
                        end: 115,
                    }],
                })
            );
        }
    }

    #[test]
    fn iloc_rejects_invalid_width_version_flags_and_trailing_data() {
        let items = one_item();
        let media = test_media_data();

        let invalid_width = vec![0, 0, 0, 0, 0x49, 0, 0, 0];
        assert_eq!(
            parse_iloc(&invalid_width, &items, &media),
            Err(ContainerError::UnsupportedFieldWidth {
                field: "iloc length_size",
                bytes: 9,
            })
        );

        let mut unsupported_version =
            encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 1)]);
        unsupported_version[0] = 3;
        assert_eq!(
            parse_iloc(&unsupported_version, &items, &media),
            Err(ContainerError::UnsupportedBoxVersion {
                kind: *b"iloc",
                version: 3,
            })
        );

        let mut nonzero_flags =
            encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 1)]);
        nonzero_flags[3] = 1;
        assert_eq!(
            parse_iloc(&nonzero_flags, &items, &media),
            Err(ContainerError::NonzeroFullBoxFlags {
                kind: *b"iloc",
                flags: 1,
            })
        );

        let mut trailing = encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 1)]);
        trailing.push(0);
        assert_eq!(
            parse_iloc(&trailing, &items, &media),
            Err(ContainerError::TrailingData {
                context: "iloc",
                bytes: 1,
            })
        );
    }

    #[test]
    fn iloc_rejects_inline_construction_external_references_and_extent_indexes() {
        let items = one_item();
        let media = test_media_data();

        let mut inline = TestLocation::single(1, 105, 1);
        inline.construction_method = 1;
        assert_eq!(
            parse_iloc(&encode_iloc(&IlocEncoding::v1(), &[inline]), &items, &media),
            Err(ContainerError::UnsupportedConstructionMethod {
                item_id: 1,
                method: 1,
            })
        );

        let mut external = TestLocation::single(1, 105, 1);
        external.data_reference_index = 1;
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[external]),
                &items,
                &media,
            ),
            Err(ContainerError::ExternalDataReference {
                item_id: 1,
                index: 1,
            })
        );

        let mut indexed = TestLocation::single(1, 105, 1);
        indexed.extents[0].index = 9;
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v1(), &[indexed]),
                &items,
                &media,
            ),
            Err(ContainerError::NonzeroExtentIndex {
                item_id: 1,
                extent_index: 9,
            })
        );
    }

    #[test]
    fn iloc_enforces_the_aggregate_extent_boundary() {
        let items = one_item();
        let media = test_media_data();
        let mut at_limit = TestLocation::single(1, 100, 1);
        at_limit.extents = (0..64)
            .map(|offset| TestExtent {
                index: 0,
                offset: 100 + offset,
                length: 1,
            })
            .collect();
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[at_limit.clone()]),
                &items,
                &media,
            )
            .expect("64 extents are the accepted boundary")
            .extent_count,
            64
        );
        at_limit.extents.push(TestExtent {
            index: 0,
            offset: 164,
            length: 1,
        });
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[at_limit]),
                &items,
                &media,
            ),
            Err(ContainerError::TooManyExtents {
                actual: 65,
                maximum: MAX_AGGREGATE_EXTENTS,
            })
        );
    }

    #[test]
    fn iloc_rejects_zero_overflowing_and_non_mdat_extents() {
        let items = one_item();
        let media = test_media_data();

        let zero = TestLocation::single(1, 105, 0);
        assert_eq!(
            parse_iloc(&encode_iloc(&IlocEncoding::v0(), &[zero]), &items, &media),
            Err(ContainerError::ZeroLengthExtent {
                item_id: 1,
                extent_index: 0,
            })
        );

        let mut overflow = TestLocation::single(1, 1, 1);
        overflow.base_offset = u64::MAX;
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v2(), &[overflow]),
                &items,
                &media,
            ),
            Err(ContainerError::ExtentArithmeticOverflow {
                item_id: 1,
                extent_index: 0,
            })
        );

        let outside = TestLocation::single(1, 99, 2);
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[outside]),
                &items,
                &media,
            ),
            Err(ContainerError::ExtentOutsideMediaData {
                item_id: 1,
                extent_index: 0,
                offset: 99,
                length: 2,
            })
        );
    }

    #[test]
    fn iloc_rejects_duplicate_undeclared_and_overlapping_locations() {
        let items = two_items();
        let media = test_media_data();

        assert_eq!(
            parse_iloc(
                &encode_iloc(
                    &IlocEncoding::v0(),
                    &[
                        TestLocation::single(1, 105, 5),
                        TestLocation::single(1, 110, 5),
                    ],
                ),
                &items,
                &media,
            ),
            Err(ContainerError::DuplicateItemLocationId(1))
        );

        assert_eq!(
            parse_iloc(
                &encode_iloc(
                    &IlocEncoding::v0(),
                    &[
                        TestLocation::single(1, 105, 5),
                        TestLocation::single(3, 110, 5),
                    ],
                ),
                &items,
                &media,
            ),
            Err(ContainerError::UndeclaredItemLocation(3))
        );

        assert_eq!(
            parse_iloc(
                &encode_iloc(
                    &IlocEncoding::v0(),
                    &[
                        TestLocation::single(1, 105, 10),
                        TestLocation::single(2, 110, 10),
                    ],
                ),
                &items,
                &media,
            ),
            Err(ContainerError::OverlappingExtents {
                first_item_id: 1,
                second_item_id: 2,
            })
        );

        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 5)],),
                &items,
                &media,
            ),
            Err(ContainerError::ItemLocationCountMismatch {
                declared: 1,
                item_info: 2,
            })
        );
    }

    #[test]
    fn iloc_rejects_reserved_bits_missing_extents_and_cross_mdat_spans() {
        let items = one_item();
        let media = test_media_data();

        let mut reserved_v0 = IlocEncoding::v0();
        reserved_v0.index_size = 1;
        assert_eq!(
            parse_iloc(
                &encode_iloc(&reserved_v0, &[TestLocation::single(1, 105, 1)]),
                &items,
                &media,
            ),
            Err(ContainerError::InvalidReservedField {
                field: "iloc v0 index_size",
                value: 1,
            })
        );

        let mut reserved_construction = TestLocation::single(1, 105, 1);
        reserved_construction.construction_method = 0x10;
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v1(), &[reserved_construction]),
                &items,
                &media,
            ),
            Err(ContainerError::InvalidReservedField {
                field: "iloc construction_method",
                value: 0x10,
            })
        );

        let mut missing = TestLocation::single(1, 105, 1);
        missing.extents.clear();
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[missing]),
                &items,
                &media,
            ),
            Err(ContainerError::MissingItemExtents(1))
        );

        let adjacent_media = vec![
            MediaDataRange {
                start: 100,
                end: 110,
            },
            MediaDataRange {
                start: 110,
                end: 120,
            },
        ];
        assert_eq!(
            parse_iloc(
                &encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 10)],),
                &items,
                &adjacent_media,
            ),
            Err(ContainerError::ExtentOutsideMediaData {
                item_id: 1,
                extent_index: 0,
                offset: 105,
                length: 10,
            })
        );
    }

    #[test]
    fn exact_auxiliary_reference_shape_accepts_v0_and_v1() {
        let items = two_items();
        let references_v0 = encode_iref(0, *b"auxl", 2, &[1]);
        assert_eq!(
            validate_item_references(Some(&references_v0), &items, 1),
            Ok(true)
        );

        let large_items = vec![
            ItemInfo {
                id: 70_000,
                kind: *b"av01",
            },
            ItemInfo {
                id: 70_001,
                kind: *b"av01",
            },
        ];
        let references_v1 = encode_iref(1, *b"auxl", 70_001, &[70_000]);
        assert_eq!(
            validate_item_references(Some(&references_v1), &large_items, 70_000),
            Ok(true)
        );
        assert_eq!(validate_item_references(None, &one_item(), 1), Ok(false));
    }

    #[test]
    fn auxiliary_graph_rejects_missing_unknown_cyclic_and_wrong_direction_edges() {
        let items = two_items();
        assert_eq!(
            validate_item_references(None, &items, 1),
            Err(ContainerError::MissingItemReference)
        );

        let unknown = encode_iref(0, *b"dimg", 2, &[1]);
        assert_eq!(
            validate_item_references(Some(&unknown), &items, 1),
            Err(ContainerError::UnsupportedReferenceType(*b"dimg"))
        );

        let self_reference = encode_iref(0, *b"auxl", 1, &[1]);
        assert_eq!(
            validate_item_references(Some(&self_reference), &items, 1),
            Err(ContainerError::SelfReference(1))
        );

        let wrong_direction = encode_iref(0, *b"auxl", 1, &[2]);
        assert_eq!(
            validate_item_references(Some(&wrong_direction), &items, 1),
            Err(ContainerError::InvalidAuxiliaryReference {
                from_item_id: 1,
                to_item_id: 2,
                expected_from_item_id: 2,
                expected_to_item_id: 1,
            })
        );

        let undeclared = encode_iref(0, *b"auxl", 3, &[1]);
        assert_eq!(
            validate_item_references(Some(&undeclared), &items, 1),
            Err(ContainerError::UndeclaredReferenceItem(3))
        );
    }

    #[test]
    fn auxiliary_graph_rejects_extra_targets_edges_and_single_item_references() {
        let items = two_items();
        let extra_target = encode_iref(0, *b"auxl", 2, &[1, 2]);
        assert_eq!(
            validate_item_references(Some(&extra_target), &items, 1),
            Err(ContainerError::InvalidReferenceCount {
                kind: *b"auxl",
                count: 2,
            })
        );

        let mut two_edges = vec![0, 0, 0, 0];
        two_edges.extend_from_slice(&reference_box(0, *b"auxl", 2, &[1]));
        two_edges.extend_from_slice(&reference_box(0, *b"auxl", 2, &[1]));
        assert_eq!(
            validate_item_references(Some(&two_edges), &items, 1),
            Err(ContainerError::UnexpectedItemReference)
        );

        let single_reference = encode_iref(0, *b"auxl", 1, &[1]);
        assert_eq!(
            validate_item_references(Some(&single_reference), &one_item(), 1),
            Err(ContainerError::UnexpectedItemReference)
        );
    }

    #[test]
    fn metadata_requires_one_location_table_and_rejects_inline_storage() {
        let valid_children = single_item_meta_children();
        let mut missing = vec![0, 0, 0, 0];
        for child in &valid_children {
            if child.get(4..8) != Some(b"iloc") {
                missing.extend_from_slice(child);
            }
        }
        assert!(matches!(
            inspect_meta(&missing, &test_media_data()),
            Err(ContainerError::MissingItemLocation)
        ));

        let mut duplicate = vec![0, 0, 0, 0];
        for child in &valid_children {
            duplicate.extend_from_slice(child);
        }
        let iloc = valid_children
            .iter()
            .find(|child| child.get(4..8) == Some(b"iloc"))
            .expect("test iloc");
        duplicate.extend_from_slice(iloc);
        assert!(matches!(
            inspect_meta(&duplicate, &test_media_data()),
            Err(ContainerError::DuplicateItemLocation)
        ));

        let mut inline = vec![0, 0, 0, 0];
        for child in &valid_children {
            inline.extend_from_slice(child);
        }
        inline.extend_from_slice(&boxed(*b"idat", &[0]));
        assert!(matches!(
            inspect_meta(&inline, &test_media_data()),
            Err(ContainerError::InlineItemData)
        ));
    }

    #[test]
    fn metadata_requires_exactly_one_item_property_table() {
        let children = single_item_meta_children();
        let mut missing = vec![0, 0, 0, 0];
        for child in &children {
            missing.extend_from_slice(child);
        }
        assert!(matches!(
            inspect_meta(&missing, &test_media_data()),
            Err(ContainerError::MissingItemProperties)
        ));

        let iprp = boxed(*b"iprp", &valid_single_item_iprp(1, 1, 1));
        let mut duplicate = missing;
        duplicate.extend_from_slice(&iprp);
        duplicate.extend_from_slice(&iprp);
        assert!(matches!(
            inspect_meta(&duplicate, &test_media_data()),
            Err(ContainerError::DuplicateMetaBox([b'i', b'p', b'r', b'p']))
        ));
    }

    #[test]
    fn metadata_rejects_nonprimary_derived_items_and_duplicate_reference_tables() {
        let derived_items = vec![
            ItemInfo {
                id: 1,
                kind: *b"av01",
            },
            ItemInfo {
                id: 2,
                kind: *b"grid",
            },
        ];
        let derived = meta_payload(
            1,
            &derived_items,
            &[
                TestLocation::single(1, 105, 5),
                TestLocation::single(2, 110, 5),
            ],
            None,
        );
        assert!(matches!(
            inspect_meta(&derived, &test_media_data()),
            Err(ContainerError::UnsupportedItemType {
                item_id: 2,
                kind: [b'g', b'r', b'i', b'd'],
            })
        ));

        let items = two_items();
        let references = encode_iref(0, *b"auxl", 2, &[1]);
        let mut duplicate = meta_payload(
            1,
            &items,
            &[
                TestLocation::single(1, 105, 5),
                TestLocation::single(2, 110, 5),
            ],
            Some(&references),
        );
        duplicate.extend_from_slice(&boxed(*b"iref", &references));
        assert!(matches!(
            inspect_meta(&duplicate, &test_media_data()),
            Err(ContainerError::DuplicateItemReference)
        ));
    }

    #[test]
    fn property_topology_accepts_exact_color_and_alpha_graphs() {
        let facts = parse_item_properties(&valid_two_item_iprp(1, 2, 0, 0, 3, 2), &two_items(), 1)
            .expect("valid v0/7-bit property graph");
        assert_eq!(facts.property_count, 9);
        assert_eq!(facts.association_count, 12);
        assert_eq!((facts.width, facts.height), (3, 2));
        assert_eq!((facts.color_channels, facts.color_bit_depth), (3, 8));
        assert_eq!(
            (facts.alpha_channels, facts.alpha_bit_depth),
            (Some(1), Some(8))
        );
        assert_eq!(
            (
                facts.color_primaries,
                facts.transfer_characteristics,
                facts.matrix_coefficients,
                facts.full_range,
            ),
            (1, 13, 0, true)
        );
        assert_eq!(facts.expected_yuv_format, 1);
        assert_eq!(facts.rotation, Some(1));
        assert_eq!(facts.mirror_axis, Some(1));

        let large_items = vec![
            ItemInfo {
                id: 70_000,
                kind: *b"av01",
            },
            ItemInfo {
                id: 70_001,
                kind: *b"av01",
            },
        ];
        assert!(
            parse_item_properties(
                &valid_two_item_iprp(70_000, 70_001, 1, 1, 3, 2),
                &large_items,
                70_000,
            )
            .is_ok()
        );

        let (mut yuv_properties, entries) = valid_two_item_property_parts(1, 2, 3, 2);
        yuv_properties[3] = color_information_property(1, 13, 6, false);
        let yuv_facts = parse_item_properties(
            &encode_iprp(&yuv_properties, 0, 0, &entries),
            &two_items(),
            1,
        )
        .expect("reviewed BT.709 YUV CICP graph");
        assert_eq!(yuv_facts.matrix_coefficients, 6);
        assert!(!yuv_facts.full_range);
    }

    #[test]
    fn iprp_requires_one_container_followed_by_one_association_table() {
        let valid = valid_single_item_iprp(1, 1, 1);
        let boxes = parse_boxes(&valid, "test iprp", 3).expect("test boxes");
        let ipco = boxed(*b"ipco", boxes[0].payload);
        let ipma = boxed(*b"ipma", boxes[1].payload);

        assert_eq!(
            parse_item_properties(&ipco, &one_item(), 1),
            Err(ContainerError::MissingPropertyAssociation)
        );
        assert_eq!(
            parse_item_properties(&ipma, &one_item(), 1),
            Err(ContainerError::MissingPropertyContainer)
        );

        let mut wrong_second = ipco.clone();
        wrong_second.extend_from_slice(&boxed(*b"free", &[]));
        assert_eq!(
            parse_item_properties(&wrong_second, &one_item(), 1),
            Err(ContainerError::UnexpectedPropertyBox(*b"free"))
        );

        let mut extra = valid;
        extra.extend_from_slice(&ipma);
        assert_eq!(
            parse_item_properties(&extra, &one_item(), 1),
            Err(ContainerError::UnexpectedPropertyBox(*b"ipma"))
        );

        let oversized_container = (0..=MAX_ITEM_PROPERTY_BOXES)
            .flat_map(|_| spatial_extents_property(1, 1))
            .collect::<Vec<_>>();
        assert_eq!(
            parse_property_container(&oversized_container),
            Err(ContainerError::TooManyBoxes {
                context: "ipco",
                maximum: MAX_ITEM_PROPERTY_BOXES,
            })
        );
    }

    #[test]
    fn property_payloads_enforce_dimensions_pixels_depth_and_configuration() {
        let zero_ispe = spatial_extents_property(0, 1);
        assert!(matches!(
            parse_property(*b"ispe", test_box_payload(&zero_ispe)),
            Err(ContainerError::InvalidPropertyValue {
                kind: [b'i', b's', b'p', b'e'],
                reason: "zero dimensions",
            })
        ));
        let wide_ispe = spatial_extents_property(MAX_DIMENSION + 1, 1);
        assert!(matches!(
            parse_property(*b"ispe", test_box_payload(&wide_ispe)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "dimension limit",
                ..
            })
        ));
        let pixel_ispe = spatial_extents_property(10_000, 10_000);
        assert!(matches!(
            parse_property(*b"ispe", test_box_payload(&pixel_ispe)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "pixel limit",
                ..
            })
        ));

        let zero_channels = pixel_information_property(&[]);
        assert!(matches!(
            parse_property(*b"pixi", test_box_payload(&zero_channels)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "channel count",
                ..
            })
        ));
        let ten_bit = pixel_information_property(&[10, 10, 10]);
        assert!(matches!(
            parse_property(*b"pixi", test_box_payload(&ten_bit)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "non-8-bit or mismatched channel depth",
                ..
            })
        ));

        assert!(matches!(
            parse_property(*b"av1C", &[0x81, 0x20, 0x00, 0x00, 0]),
            Err(ContainerError::InvalidPropertyValue {
                reason: "length or config OBU payload",
                ..
            })
        ));
        assert!(matches!(
            parse_property(*b"av1C", &[0x01, 0x20, 0x00, 0x00]),
            Err(ContainerError::InvalidPropertyValue {
                reason: "marker or version",
                ..
            })
        ));
        assert!(matches!(
            parse_property(*b"av1C", &[0x81, 0x00, 0x40, 0x00]),
            Err(ContainerError::InvalidPropertyValue {
                reason: "non-8-bit configuration",
                ..
            })
        ));
        assert!(matches!(
            parse_property(*b"av1C", &[0x81, 0x20, 0x00, 0x01]),
            Err(ContainerError::InvalidPropertyValue {
                reason: "initial-presentation-delay or reserved bits",
                ..
            })
        ));
    }

    #[test]
    fn color_auxiliary_transform_and_unsupported_properties_fail_closed() {
        let mut icc = b"prof".to_vec();
        icc.push(1);
        assert_eq!(
            parse_property(*b"colr", &icc),
            Err(ContainerError::IccProperty(*b"prof"))
        );
        let unsupported_cicp = color_information_property(9, 16, 9, true);
        assert!(matches!(
            parse_property(*b"colr", test_box_payload(&unsupported_cicp)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "unsupported nclx CICP",
                ..
            })
        ));
        let mut reserved_nclx = color_information_property(1, 13, 0, true);
        *reserved_nclx.last_mut().expect("nclx byte") = 0x81;
        assert!(matches!(
            parse_property(*b"colr", test_box_payload(&reserved_nclx)),
            Err(ContainerError::InvalidPropertyValue {
                reason: "nonzero nclx reserved bits",
                ..
            })
        ));

        let mut wrong_aux = vec![0, 0, 0, 0];
        wrong_aux.extend_from_slice(b"urn:not-alpha\0");
        assert!(matches!(
            parse_property(*b"auxC", &wrong_aux),
            Err(ContainerError::InvalidPropertyValue {
                reason: "auxiliary type or subtype",
                ..
            })
        ));
        let mut subtype_aux = vec![0, 0, 0, 0];
        subtype_aux.extend_from_slice(ALPHA_AUXILIARY_URN);
        subtype_aux.push(1);
        assert!(matches!(
            parse_property(*b"auxC", &subtype_aux),
            Err(ContainerError::InvalidPropertyValue {
                reason: "auxiliary type or subtype",
                ..
            })
        ));

        assert!(matches!(
            parse_property(*b"irot", &[0x04]),
            Err(ContainerError::InvalidPropertyValue { kind, .. }) if kind == *b"irot"
        ));
        assert!(matches!(
            parse_property(*b"imir", &[0x02]),
            Err(ContainerError::InvalidPropertyValue { kind, .. }) if kind == *b"imir"
        ));
        assert_eq!(
            parse_property(*b"clap", &[]),
            Err(ContainerError::RejectedProperty(*b"clap"))
        );
        assert_eq!(
            parse_property(*b"pasp", &[]),
            Err(ContainerError::RejectedProperty(*b"pasp"))
        );
        assert_eq!(
            parse_property(*b"uuid", &[]),
            Err(ContainerError::UnsupportedProperty(*b"uuid"))
        );
    }

    #[test]
    fn ipma_rejects_invalid_versions_flags_items_counts_and_indexes() {
        let items = two_items();
        let one = TestPropertyAssociation::new(1, false);

        assert!(matches!(
            parse_property_associations(&encode_ipma(2, 0, &[]), &items, 1),
            Err(ContainerError::UnsupportedBoxVersion {
                kind: [b'i', b'p', b'm', b'a'],
                version: 2,
            })
        ));
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 2, &[]), &items, 1),
            Err(ContainerError::NonzeroFullBoxFlags {
                kind: *b"ipma",
                flags: 2,
            })
        );
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &[]), &items, 1),
            Err(ContainerError::PropertyEntryCountMismatch {
                declared: 0,
                items: 2,
            })
        );

        let unordered = vec![
            TestPropertyEntry {
                item_id: 2,
                associations: vec![one],
            },
            TestPropertyEntry {
                item_id: 1,
                associations: vec![one],
            },
        ];
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &unordered), &items, 1),
            Err(ContainerError::UnorderedPropertyItemId(1))
        );
        let undeclared = vec![
            TestPropertyEntry {
                item_id: 1,
                associations: vec![one],
            },
            TestPropertyEntry {
                item_id: 3,
                associations: vec![one],
            },
        ];
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &undeclared), &items, 1),
            Err(ContainerError::UndeclaredPropertyItem(3))
        );

        for (index, expected) in [
            (
                0,
                ContainerError::InvalidPropertyIndex {
                    item_id: 1,
                    index: 0,
                    property_count: 1,
                },
            ),
            (
                2,
                ContainerError::InvalidPropertyIndex {
                    item_id: 1,
                    index: 2,
                    property_count: 1,
                },
            ),
        ] {
            let entries = vec![
                TestPropertyEntry {
                    item_id: 1,
                    associations: vec![TestPropertyAssociation::new(index, false)],
                },
                TestPropertyEntry {
                    item_id: 2,
                    associations: vec![one],
                },
            ];
            assert_eq!(
                parse_property_associations(&encode_ipma(0, 0, &entries), &items, 1),
                Err(expected)
            );
        }
        let duplicate = vec![
            TestPropertyEntry {
                item_id: 1,
                associations: vec![one, one],
            },
            TestPropertyEntry {
                item_id: 2,
                associations: vec![one],
            },
        ];
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &duplicate), &items, 1),
            Err(ContainerError::DuplicatePropertyIndex {
                item_id: 1,
                index: 1,
            })
        );

        let missing = vec![
            TestPropertyEntry {
                item_id: 1,
                associations: Vec::new(),
            },
            TestPropertyEntry {
                item_id: 2,
                associations: vec![one],
            },
        ];
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &missing), &items, 1),
            Err(ContainerError::MissingPropertyAssociations(1))
        );

        let excessive = vec![
            TestPropertyEntry {
                item_id: 1,
                associations: (1..=17)
                    .map(|index| TestPropertyAssociation::new(index, false))
                    .collect(),
            },
            TestPropertyEntry {
                item_id: 2,
                associations: vec![one],
            },
        ];
        assert_eq!(
            parse_property_associations(&encode_ipma(0, 0, &excessive), &items, 17),
            Err(ContainerError::TooManyPropertyAssociations {
                item_id: 1,
                actual: 17,
                maximum: u32::from(MAX_PROPERTY_ASSOCIATIONS_PER_ITEM),
            })
        );

        let valid_entries = vec![
            TestPropertyEntry {
                item_id: 1,
                associations: vec![one],
            },
            TestPropertyEntry {
                item_id: 2,
                associations: vec![one],
            },
        ];
        let mut trailing = encode_ipma(0, 0, &valid_entries);
        trailing.push(0);
        assert_eq!(
            parse_property_associations(&trailing, &items, 1),
            Err(ContainerError::TrailingData {
                context: "ipma",
                bytes: 1,
            })
        );
    }

    #[test]
    fn property_roles_reject_wrong_essentiality_duplicates_and_ambiguous_ownership() {
        let (properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        entries[0].associations[2].essential = false;
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::InvalidPropertyEssentiality {
                item_id: 1,
                kind: *b"av1C",
                expected: true,
            })
        );

        let (mut properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties.push(color_information_property(1, 13, 0, true));
        entries[0]
            .associations
            .push(TestPropertyAssociation::new(10, false));
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::DuplicateAssociatedProperty {
                item_id: 1,
                kind: *b"colr",
            })
        );

        let (properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        entries[1]
            .associations
            .push(TestPropertyAssociation::new(4, false));
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::UnexpectedAssociatedProperty {
                item_id: 2,
                kind: *b"colr",
            })
        );

        let (mut properties, entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties.push(rotation_property(2));
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::UnusedProperty(10))
        );
    }

    #[test]
    fn property_roles_require_matching_dimensions_transforms_and_alpha_shape() {
        let (mut properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties.push(spatial_extents_property(4, 2));
        entries[1].associations[0] = TestPropertyAssociation::new(10, false);
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::PropertyDimensionMismatch {
                primary_width: 3,
                primary_height: 2,
                auxiliary_width: 4,
                auxiliary_height: 2,
            })
        );

        let (mut properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties.push(rotation_property(2));
        entries[1].associations[4] = TestPropertyAssociation::new(10, true);
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::PropertyTransformMismatch(*b"irot"))
        );

        let (mut properties, entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties[7] = boxed(*b"av1C", &[0x81, 0x20, 0x00, 0x00]);
        assert!(matches!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::InvalidPropertyValue {
                kind: [b'a', b'v', b'1', b'C'],
                reason: "non-monochrome alpha configuration",
            })
        ));

        let (mut properties, mut entries) = valid_two_item_property_parts(1, 2, 3, 2);
        properties.pop();
        entries[1]
            .associations
            .retain(|association| association.index != 9);
        assert_eq!(
            parse_item_properties(&encode_iprp(&properties, 0, 0, &entries), &two_items(), 1),
            Err(ContainerError::MissingRequiredProperty {
                item_id: 2,
                kind: *b"auxC",
            })
        );
    }

    #[derive(Clone, Copy)]
    struct IlocEncoding {
        version: u8,
        offset_size: u8,
        length_size: u8,
        base_offset_size: u8,
        index_size: u8,
    }

    impl IlocEncoding {
        fn v0() -> Self {
            Self {
                version: 0,
                offset_size: 4,
                length_size: 4,
                base_offset_size: 0,
                index_size: 0,
            }
        }

        fn v1() -> Self {
            Self {
                version: 1,
                offset_size: 4,
                length_size: 4,
                base_offset_size: 8,
                index_size: 4,
            }
        }

        fn v2() -> Self {
            Self {
                version: 2,
                offset_size: 8,
                length_size: 8,
                base_offset_size: 8,
                index_size: 8,
            }
        }
    }

    #[derive(Clone)]
    struct TestLocation {
        item_id: u32,
        construction_method: u16,
        data_reference_index: u16,
        base_offset: u64,
        extents: Vec<TestExtent>,
    }

    impl TestLocation {
        fn single(item_id: u32, offset: u64, length: u64) -> Self {
            Self {
                item_id,
                construction_method: 0,
                data_reference_index: 0,
                base_offset: 0,
                extents: vec![TestExtent {
                    index: 0,
                    offset,
                    length,
                }],
            }
        }
    }

    #[derive(Clone)]
    struct TestExtent {
        index: u64,
        offset: u64,
        length: u64,
    }

    fn encode_iloc(encoding: &IlocEncoding, locations: &[TestLocation]) -> Vec<u8> {
        let mut payload = vec![encoding.version, 0, 0, 0];
        payload.push((encoding.offset_size << 4) | encoding.length_size);
        payload.push((encoding.base_offset_size << 4) | encoding.index_size);
        if encoding.version < 2 {
            payload.extend_from_slice(
                &u16::try_from(locations.len())
                    .expect("test iloc item count")
                    .to_be_bytes(),
            );
        } else {
            payload.extend_from_slice(
                &u32::try_from(locations.len())
                    .expect("test iloc item count")
                    .to_be_bytes(),
            );
        }
        for location in locations {
            if encoding.version < 2 {
                payload.extend_from_slice(
                    &u16::try_from(location.item_id)
                        .expect("test v0/v1 item id")
                        .to_be_bytes(),
                );
            } else {
                payload.extend_from_slice(&location.item_id.to_be_bytes());
            }
            if encoding.version >= 1 {
                payload.extend_from_slice(&location.construction_method.to_be_bytes());
            }
            payload.extend_from_slice(&location.data_reference_index.to_be_bytes());
            write_uint(
                &mut payload,
                location.base_offset,
                encoding.base_offset_size,
            );
            payload.extend_from_slice(
                &u16::try_from(location.extents.len())
                    .expect("test iloc extent count")
                    .to_be_bytes(),
            );
            for extent in &location.extents {
                if encoding.version >= 1 && encoding.index_size != 0 {
                    write_uint(&mut payload, extent.index, encoding.index_size);
                }
                write_uint(&mut payload, extent.offset, encoding.offset_size);
                write_uint(&mut payload, extent.length, encoding.length_size);
            }
        }
        payload
    }

    fn write_uint(output: &mut Vec<u8>, value: u64, width: u8) {
        assert!(width <= 8, "test integer width");
        if width == 0 {
            assert_eq!(value, 0, "zero-width test integer must be zero");
            return;
        }
        if width < 8 {
            assert!(value < (1u64 << (u32::from(width) * 8)), "test integer fit");
        }
        let encoded = value.to_be_bytes();
        output.extend_from_slice(&encoded[8 - usize::from(width)..]);
    }

    fn one_item() -> Vec<ItemInfo> {
        vec![ItemInfo {
            id: 1,
            kind: *b"av01",
        }]
    }

    fn two_items() -> Vec<ItemInfo> {
        vec![
            ItemInfo {
                id: 1,
                kind: *b"av01",
            },
            ItemInfo {
                id: 2,
                kind: *b"av01",
            },
        ]
    }

    fn test_media_data() -> Vec<MediaDataRange> {
        vec![MediaDataRange {
            start: 100,
            end: 1000,
        }]
    }

    fn encode_iref(version: u8, kind: [u8; 4], from: u32, targets: &[u32]) -> Vec<u8> {
        let mut payload = vec![version, 0, 0, 0];
        payload.extend_from_slice(&reference_box(version, kind, from, targets));
        payload
    }

    fn reference_box(version: u8, kind: [u8; 4], from: u32, targets: &[u32]) -> Vec<u8> {
        let mut payload = Vec::new();
        if version == 0 {
            payload.extend_from_slice(
                &u16::try_from(from)
                    .expect("test iref v0 from-item id")
                    .to_be_bytes(),
            );
        } else {
            payload.extend_from_slice(&from.to_be_bytes());
        }
        payload.extend_from_slice(
            &u16::try_from(targets.len())
                .expect("test reference target count")
                .to_be_bytes(),
        );
        for target in targets {
            if version == 0 {
                payload.extend_from_slice(
                    &u16::try_from(*target)
                        .expect("test iref v0 to-item id")
                        .to_be_bytes(),
                );
            } else {
                payload.extend_from_slice(&target.to_be_bytes());
            }
        }
        boxed(kind, &payload)
    }

    fn single_item_meta_children() -> Vec<Vec<u8>> {
        let items = one_item();
        vec![
            boxed(*b"pitm", &pitm_payload(1)),
            boxed(
                *b"iloc",
                &encode_iloc(&IlocEncoding::v0(), &[TestLocation::single(1, 105, 5)]),
            ),
            boxed(*b"iinf", &iinf_payload(&items)),
        ]
    }

    fn meta_payload(
        primary_id: u32,
        items: &[ItemInfo],
        locations: &[TestLocation],
        references: Option<&[u8]>,
    ) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(&boxed(*b"pitm", &pitm_payload(primary_id)));
        payload.extend_from_slice(&boxed(
            *b"iloc",
            &encode_iloc(&IlocEncoding::v0(), locations),
        ));
        payload.extend_from_slice(&boxed(*b"iinf", &iinf_payload(items)));
        if let Some(references) = references {
            payload.extend_from_slice(&boxed(*b"iref", references));
        }
        payload
    }

    fn pitm_payload(primary_id: u32) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(
            &u16::try_from(primary_id)
                .expect("test pitm v0 item id")
                .to_be_bytes(),
        );
        payload
    }

    fn iinf_payload(items: &[ItemInfo]) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(
            &u16::try_from(items.len())
                .expect("test iinf item count")
                .to_be_bytes(),
        );
        for item in items {
            payload.extend_from_slice(&infe(
                u16::try_from(item.id).expect("test infe v2 item id"),
                item.kind,
            ));
        }
        payload
    }

    fn simple_meta(
        pitm_payload: &[u8],
        iinf_payload: &[u8],
        encoding: &IlocEncoding,
        locations: &[TestLocation],
    ) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(&boxed(*b"pitm", pitm_payload));
        payload.extend_from_slice(&boxed(*b"iloc", &encode_iloc(encoding, locations)));
        payload.extend_from_slice(&boxed(*b"iinf", iinf_payload));
        payload.extend_from_slice(&boxed(*b"iprp", &valid_single_item_iprp(1, 1, 1)));
        boxed(*b"meta", &payload)
    }

    fn valid_single_item_iprp(item_id: u32, width: u32, height: u32) -> Vec<u8> {
        let properties = vec![
            spatial_extents_property(width, height),
            pixel_information_property(&[8, 8, 8]),
            boxed(*b"av1C", &[0x81, 0x20, 0x00, 0x00]),
            color_information_property(1, 13, 0, true),
        ];
        let associations = vec![TestPropertyEntry {
            item_id,
            associations: vec![
                TestPropertyAssociation::new(1, false),
                TestPropertyAssociation::new(2, false),
                TestPropertyAssociation::new(3, true),
                TestPropertyAssociation::new(4, false),
            ],
        }];
        encode_iprp(&properties, 0, 0, &associations)
    }

    fn valid_two_item_iprp(
        primary_id: u32,
        auxiliary_id: u32,
        ipma_version: u8,
        ipma_flags: u32,
        width: u32,
        height: u32,
    ) -> Vec<u8> {
        let (properties, entries) =
            valid_two_item_property_parts(primary_id, auxiliary_id, width, height);
        encode_iprp(&properties, ipma_version, ipma_flags, &entries)
    }

    fn valid_two_item_property_parts(
        primary_id: u32,
        auxiliary_id: u32,
        width: u32,
        height: u32,
    ) -> (Vec<Vec<u8>>, Vec<TestPropertyEntry>) {
        let properties = vec![
            spatial_extents_property(width, height),
            pixel_information_property(&[8, 8, 8]),
            boxed(*b"av1C", &[0x81, 0x20, 0x00, 0x00]),
            color_information_property(1, 13, 0, true),
            rotation_property(1),
            mirror_property(1),
            pixel_information_property(&[8]),
            boxed(*b"av1C", &[0x81, 0x00, 0x1c, 0x00]),
            alpha_auxiliary_property(),
        ];
        let entries = vec![
            TestPropertyEntry {
                item_id: primary_id,
                associations: vec![
                    TestPropertyAssociation::new(1, false),
                    TestPropertyAssociation::new(2, false),
                    TestPropertyAssociation::new(3, true),
                    TestPropertyAssociation::new(4, false),
                    TestPropertyAssociation::new(5, true),
                    TestPropertyAssociation::new(6, true),
                ],
            },
            TestPropertyEntry {
                item_id: auxiliary_id,
                associations: vec![
                    TestPropertyAssociation::new(1, false),
                    TestPropertyAssociation::new(7, false),
                    TestPropertyAssociation::new(8, true),
                    TestPropertyAssociation::new(9, false),
                    TestPropertyAssociation::new(5, true),
                    TestPropertyAssociation::new(6, true),
                ],
            },
        ];
        (properties, entries)
    }

    #[derive(Clone)]
    struct TestPropertyEntry {
        item_id: u32,
        associations: Vec<TestPropertyAssociation>,
    }

    #[derive(Clone, Copy)]
    struct TestPropertyAssociation {
        index: u16,
        essential: bool,
    }

    impl TestPropertyAssociation {
        fn new(index: u16, essential: bool) -> Self {
            Self { index, essential }
        }
    }

    fn encode_iprp(
        properties: &[Vec<u8>],
        ipma_version: u8,
        ipma_flags: u32,
        entries: &[TestPropertyEntry],
    ) -> Vec<u8> {
        let mut ipco_payload = Vec::new();
        for property in properties {
            ipco_payload.extend_from_slice(property);
        }
        let ipma_payload = encode_ipma(ipma_version, ipma_flags, entries);
        let mut iprp = boxed(*b"ipco", &ipco_payload);
        iprp.extend_from_slice(&boxed(*b"ipma", &ipma_payload));
        iprp
    }

    fn encode_ipma(ipma_version: u8, ipma_flags: u32, entries: &[TestPropertyEntry]) -> Vec<u8> {
        let mut ipma_payload = vec![
            ipma_version,
            ((ipma_flags >> 16) & 0xff) as u8,
            ((ipma_flags >> 8) & 0xff) as u8,
            (ipma_flags & 0xff) as u8,
        ];
        ipma_payload.extend_from_slice(
            &u32::try_from(entries.len())
                .expect("test ipma entry count")
                .to_be_bytes(),
        );
        for entry in entries {
            if ipma_version == 0 {
                ipma_payload.extend_from_slice(
                    &u16::try_from(entry.item_id)
                        .expect("test ipma v0 item id")
                        .to_be_bytes(),
                );
            } else {
                ipma_payload.extend_from_slice(&entry.item_id.to_be_bytes());
            }
            ipma_payload
                .push(u8::try_from(entry.associations.len()).expect("test association count"));
            for association in &entry.associations {
                if ipma_flags & 1 == 0 {
                    let index = u8::try_from(association.index).expect("test 7-bit index");
                    assert!(index <= 0x7f, "test 7-bit property index");
                    ipma_payload.push(index | if association.essential { 0x80 } else { 0 });
                } else {
                    assert!(association.index <= 0x7fff, "test 15-bit property index");
                    ipma_payload.extend_from_slice(
                        &(association.index | if association.essential { 0x8000 } else { 0 })
                            .to_be_bytes(),
                    );
                }
            }
        }
        ipma_payload
    }

    fn spatial_extents_property(width: u32, height: u32) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(&width.to_be_bytes());
        payload.extend_from_slice(&height.to_be_bytes());
        boxed(*b"ispe", &payload)
    }

    fn pixel_information_property(depths: &[u8]) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.push(u8::try_from(depths.len()).expect("test pixi channel count"));
        payload.extend_from_slice(depths);
        boxed(*b"pixi", &payload)
    }

    fn color_information_property(
        primaries: u16,
        transfer: u16,
        matrix: u16,
        full_range: bool,
    ) -> Vec<u8> {
        let mut payload = Vec::new();
        payload.extend_from_slice(b"nclx");
        payload.extend_from_slice(&primaries.to_be_bytes());
        payload.extend_from_slice(&transfer.to_be_bytes());
        payload.extend_from_slice(&matrix.to_be_bytes());
        payload.push(if full_range { 0x80 } else { 0 });
        boxed(*b"colr", &payload)
    }

    fn alpha_auxiliary_property() -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(ALPHA_AUXILIARY_URN);
        boxed(*b"auxC", &payload)
    }

    fn rotation_property(angle: u8) -> Vec<u8> {
        boxed(*b"irot", &[angle & 0x03])
    }

    fn mirror_property(axis: u8) -> Vec<u8> {
        boxed(*b"imir", &[axis & 0x01])
    }

    fn test_box_payload(test_box: &[u8]) -> &[u8] {
        test_box.get(8..).expect("test box payload")
    }

    fn fixture(major: [u8; 4], primary_kind: [u8; 4], with_moov: bool) -> Vec<u8> {
        let mut ftyp_payload = Vec::new();
        ftyp_payload.extend_from_slice(&major);
        ftyp_payload.extend_from_slice(&0u32.to_be_bytes());
        ftyp_payload.extend_from_slice(b"avif");

        let mut infe_payload = vec![2, 0, 0, 0];
        infe_payload.extend_from_slice(&1u16.to_be_bytes());
        infe_payload.extend_from_slice(&0u16.to_be_bytes());
        infe_payload.extend_from_slice(&primary_kind);
        infe_payload.push(0);
        let infe = boxed(*b"infe", &infe_payload);

        let mut iinf_payload = vec![0, 0, 0, 0];
        iinf_payload.extend_from_slice(&1u16.to_be_bytes());
        iinf_payload.extend_from_slice(&infe);

        let mut pitm_payload = vec![0, 0, 0, 0];
        pitm_payload.extend_from_slice(&1u16.to_be_bytes());

        let encoding = IlocEncoding::v0();
        let mut locations = vec![TestLocation::single(1, 0, 1)];
        let ftyp = boxed(*b"ftyp", &ftyp_payload);
        let provisional_meta = simple_meta(&pitm_payload, &iinf_payload, &encoding, &locations);
        let moov_bytes = if with_moov { 8 } else { 0 };
        let mdat_payload_offset =
            u64::try_from(ftyp.len() + provisional_meta.len() + moov_bytes + 8)
                .expect("fixture offset");
        locations[0].extents[0].offset = mdat_payload_offset;
        let meta = simple_meta(&pitm_payload, &iinf_payload, &encoding, &locations);
        assert_eq!(meta.len(), provisional_meta.len());

        let mut file = ftyp;
        file.extend_from_slice(&meta);
        if with_moov {
            file.extend_from_slice(&boxed(*b"moov", &[]));
        }
        file.extend_from_slice(&boxed(*b"mdat", &[0]));
        file
    }

    fn fixture_with_exif_in_mdat() -> Vec<u8> {
        let mut ftyp_payload = Vec::new();
        ftyp_payload.extend_from_slice(b"avif");
        ftyp_payload.extend_from_slice(&0u32.to_be_bytes());
        ftyp_payload.extend_from_slice(b"avif");

        let av01 = infe(1, *b"av01");
        let exif = infe(2, *b"Exif");
        let mut iinf_payload = vec![0, 0, 0, 0];
        iinf_payload.extend_from_slice(&2u16.to_be_bytes());
        iinf_payload.extend_from_slice(&av01);
        iinf_payload.extend_from_slice(&exif);

        let mut pitm_payload = vec![0, 0, 0, 0];
        pitm_payload.extend_from_slice(&1u16.to_be_bytes());

        // Version-zero iloc with 32-bit offsets/lengths declares both item
        // payloads in the external mdat. The Exif declaration is intentionally
        // rejected before libavif can parse or allocate that external payload.
        let mut iloc_payload = vec![0, 0, 0, 0, 0x44, 0x00];
        iloc_payload.extend_from_slice(&2u16.to_be_bytes());
        for (id, length) in [(1u16, 1u32), (2, 8192)] {
            iloc_payload.extend_from_slice(&id.to_be_bytes());
            iloc_payload.extend_from_slice(&0u16.to_be_bytes());
            iloc_payload.extend_from_slice(&1u16.to_be_bytes());
            iloc_payload.extend_from_slice(&0u32.to_be_bytes());
            iloc_payload.extend_from_slice(&length.to_be_bytes());
        }

        let ftyp = boxed(*b"ftyp", &ftyp_payload);
        let provisional_meta = exif_meta(&pitm_payload, &iinf_payload, &iloc_payload);
        let mdat_payload_offset =
            u32::try_from(ftyp.len() + provisional_meta.len() + 8).expect("fixture offset");
        iloc_payload[14..18].copy_from_slice(&mdat_payload_offset.to_be_bytes());
        iloc_payload[28..32].copy_from_slice(&(mdat_payload_offset + 1).to_be_bytes());
        let meta = exif_meta(&pitm_payload, &iinf_payload, &iloc_payload);
        assert_eq!(meta.len(), provisional_meta.len());

        let mut file = ftyp;
        file.extend_from_slice(&meta);
        let mdat = vec![0u8; 8193];
        file.extend_from_slice(&boxed(*b"mdat", &mdat));
        file
    }

    fn exif_meta(pitm_payload: &[u8], iinf_payload: &[u8], iloc_payload: &[u8]) -> Vec<u8> {
        let mut payload = vec![0, 0, 0, 0];
        payload.extend_from_slice(&boxed(*b"pitm", pitm_payload));
        payload.extend_from_slice(&boxed(*b"iinf", iinf_payload));
        payload.extend_from_slice(&boxed(*b"iloc", iloc_payload));
        boxed(*b"meta", &payload)
    }

    fn infe(id: u16, kind: [u8; 4]) -> Vec<u8> {
        let mut payload = vec![2, 0, 0, 0];
        payload.extend_from_slice(&id.to_be_bytes());
        payload.extend_from_slice(&0u16.to_be_bytes());
        payload.extend_from_slice(&kind);
        payload.push(0);
        boxed(*b"infe", &payload)
    }

    fn boxed(kind: [u8; 4], payload: &[u8]) -> Vec<u8> {
        let size = u32::try_from(payload.len() + 8).expect("test box size");
        let mut result = Vec::new();
        result.extend_from_slice(&size.to_be_bytes());
        result.extend_from_slice(&kind);
        result.extend_from_slice(payload);
        result
    }
}
