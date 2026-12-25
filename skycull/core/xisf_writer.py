"""Pure-Python XISF 1.0 monolithic writer & reader for lossless FITS-to-XISF calibration export.

Implements the PixInsight Extensible Image Serialization Format (XISF 1.0) monolithic
file layout:
  1. 16-byte binary signature header: ``b"XISF0100"`` + ``uint32(header_len)`` + ``uint32(0)``
  2. UTF-8 XML header containing ``<Image>`` metadata, ``<FITSKeyword>`` cards, and ``<Metadata>``
  3. Zero-byte padding to a 4096-byte aligned attachment offset
  4. Uncompressed little-endian planar binary pixel data preserving original dtype/bit depth
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
import zlib

from astropy.io import fits
import numpy as np

from skycull import APP_NAME, APP_VERSION

XISF_SIGNATURE = b"XISF0100"
XISF_NS = "http://www.pixinsight.com/xisf"
XISF_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XISF_SCHEMA_LOC = "http://www.pixinsight.com/xisf http://pixinsight.com/xisf/xisf-1.0.xsd"
XISF_BLOCK_ALIGN = 4096

# FITS container-structural keywords replaced by XISF <Image> attributes
_SKIP_FITS_KEYS = frozenset(
    {
        "",
        "SIMPLE",
        "BITPIX",
        "NAXIS",
        "NAXIS1",
        "NAXIS2",
        "NAXIS3",
        "NAXIS4",
        "EXTEND",
        "BZERO",
        "BSCALE",
        "PCOUNT",
        "GCOUNT",
        "XTENSION",
        "END",
    }
)

_XML_INVALID_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SAMPLE_FORMAT_TO_DTYPE: dict[str, np.dtype] = {
    "UInt8": np.dtype("<u1"),
    "UInt16": np.dtype("<u2"),
    "UInt32": np.dtype("<u4"),
    "UInt64": np.dtype("<u8"),
    "Float32": np.dtype("<f4"),
    "Float64": np.dtype("<f8"),
}


def _clean_xml_text(text: object) -> str:
    return _XML_INVALID_CTRL_RE.sub("", str(text if text is not None else ""))


def _format_fits_card_value(value: object) -> str:
    """Format a FITS card value according to XISF 1.0 Section 8.2.4 FITSKeyword conventions."""
    if value is None:
        return ""
    if isinstance(value, (bool, np.bool_)):
        return "T" if bool(value) else "F"
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        if not np.isfinite(float(value)):
            return "0"
        return repr(float(value))
    escaped = _clean_xml_text(value).replace("'", "''")
    return f"'{escaped}'"


def _compute_float_bounds(arr: np.ndarray) -> str:
    finite = arr[np.isfinite(arr)]
    if finite.size == 0:
        return "0:1"
    lo = float(np.min(finite))
    hi = float(np.max(finite))
    if lo >= 0.0 and hi <= 1.0:
        return "0:1"
    if lo >= 0.0 and hi <= 65535.0:
        return "0:65535"
    if hi <= lo:
        return f"{lo:g}:{lo + 1.0:g}"
    return f"{lo:g}:{hi:g}"


def _resolve_xisf_sample_format(arr: np.ndarray) -> tuple[str, np.dtype, str | None]:
    """Map a NumPy image array to XISF 1.0 ``(sampleFormat, little_endian_dtype, bounds_or_None)``."""
    kind = arr.dtype.kind
    itemsize = arr.dtype.itemsize

    if kind == "u":
        if itemsize == 1:
            return "UInt8", np.dtype("<u1"), None
        if itemsize == 2:
            return "UInt16", np.dtype("<u2"), None
        if itemsize == 4:
            return "UInt32", np.dtype("<u4"), None
        if itemsize == 8:
            return "UInt64", np.dtype("<u8"), None

    if kind == "i":
        min_val = int(np.min(arr)) if arr.size > 0 else 0
        if itemsize == 1 and min_val >= 0:
            return "UInt8", np.dtype("<u1"), None
        if itemsize <= 2:
            if min_val >= 0:
                return "UInt16", np.dtype("<u2"), None
            return "Float32", np.dtype("<f4"), _compute_float_bounds(arr.astype(np.float32))
        if itemsize == 4:
            if min_val >= 0:
                return "UInt32", np.dtype("<u4"), None
            return "Float64", np.dtype("<f8"), _compute_float_bounds(arr.astype(np.float64))
        return "Float64", np.dtype("<f8"), _compute_float_bounds(arr.astype(np.float64))

    if kind == "f":
        if itemsize <= 4:
            return "Float32", np.dtype("<f4"), _compute_float_bounds(arr)
        return "Float64", np.dtype("<f8"), _compute_float_bounds(arr)

    return "Float32", np.dtype("<f4"), _compute_float_bounds(arr.astype(np.float32))


def _normalize_planar_array(data: np.ndarray) -> tuple[np.ndarray, int, int, int, str]:
    """Normalize a FITS image array to XISF planar layout and return ``(arr, width, height, channels, color_space)``."""
    arr = np.asarray(data)
    while arr.ndim > 2 and 1 in arr.shape:
        arr = np.squeeze(arr, axis=arr.shape.index(1))

    if arr.ndim == 2:
        height, width = int(arr.shape[0]), int(arr.shape[1])
        return arr, width, height, 1, "Gray"

    if arr.ndim == 3:
        if arr.shape[0] in (3, 4) and arr.shape[1] > 4 and arr.shape[2] > 4:
            channels, height, width = int(arr.shape[0]), int(arr.shape[1]), int(arr.shape[2])
            return arr, width, height, channels, "RGB"
        if arr.shape[2] in (3, 4) and arr.shape[0] > 4 and arr.shape[1] > 4:
            planar = np.transpose(arr, (2, 0, 1))
            channels, height, width = int(planar.shape[0]), int(planar.shape[1]), int(planar.shape[2])
            return planar, width, height, channels, "RGB"

    raise ValueError(f"Unsupported FITS image shape for XISF export: {arr.shape}")


def _collect_fits_cards(primary_header: fits.Header, image_header: fits.Header) -> list[tuple[str, str, str]]:
    """Collect normalized ``(name, value, comment)`` FITS keyword triples preserving header metadata."""
    cards: list[tuple[str, str, str]] = []
    seen_non_multi: set[str] = set()

    headers = [image_header] if image_header is primary_header else [image_header, primary_header]
    for hdr in headers:
        for card in hdr.cards:
            key = _clean_xml_text(card.keyword).strip()
            if not key or key.upper() in _SKIP_FITS_KEYS:
                continue
            upper = key.upper()
            if upper in ("COMMENT", "HISTORY"):
                cards.append((upper, "", _clean_xml_text(card.value)))
                continue
            if upper in seen_non_multi:
                continue
            seen_non_multi.add(upper)
            cards.append((key, _format_fits_card_value(card.value), _clean_xml_text(card.comment)))
    return cards


def _build_xisf_xml(
    *,
    width: int,
    height: int,
    channels: int,
    sample_format: str,
    color_space: str,
    bounds: str | None,
    attachment_offset: int,
    attachment_size: int,
    fits_cards: list[tuple[str, str, str]],
    created_utc: str,
) -> bytes:
    """Serialize the XISF 1.0 XML header block as UTF-8 bytes."""
    root = ET.Element(
        "xisf",
        {
            "version": "1.0",
            "xmlns": XISF_NS,
            "xmlns:xsi": XISF_XSI_NS,
            "xsi:schemaLocation": XISF_SCHEMA_LOC,
        },
    )

    img_attrib = {
        "geometry": f"{width}:{height}:{channels}",
        "sampleFormat": sample_format,
        "pixelStorage": "Planar",
        "colorSpace": color_space,
        "byteOrder": "little",
        "location": f"attachment:{attachment_offset}:{attachment_size}",
    }
    if bounds is not None:
        img_attrib["bounds"] = bounds

    img_el = ET.SubElement(root, "Image", img_attrib)
    for name, value, comment in fits_cards:
        ET.SubElement(
            img_el,
            "FITSKeyword",
            {"name": name, "value": value, "comment": comment},
        )

    meta_el = ET.SubElement(root, "Metadata")
    ET.SubElement(
        meta_el,
        "Property",
        {"id": "XISF:CreationTime", "type": "TimePoint", "value": created_utc},
    )
    creator_el = ET.SubElement(
        meta_el,
        "Property",
        {"id": "XISF:CreatorApplication", "type": "String"},
    )
    creator_el.text = f"{APP_NAME} {APP_VERSION}"

    xml_body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml_body


def convert_fits_to_xisf(source_fits: str | Path, dest_xisf: str | Path) -> Path:
    """Convert a FITS calibration file into a PixInsight-compatible monolithic XISF 1.0 file.

    Preserves the original pixel dtype/bit depth and FITS header keywords without
    modifying or deleting ``source_fits``.
    """
    src = Path(source_fits).resolve()
    dst = Path(dest_xisf).resolve()

    with fits.open(src, memmap=False, ignore_missing_simple=True) as hdul:
        primary_header = hdul[0].header
        image_hdu = hdul[0]
        for hdu in hdul:
            if getattr(hdu, "data", None) is not None and np.ndim(hdu.data) >= 2:
                image_hdu = hdu
                break
        if image_hdu.data is None:
            raise ValueError(f"FITS file '{src.name}' contains no 2D/3D image data.")

        raw_data = np.array(image_hdu.data, copy=True)
        fits_cards = _collect_fits_cards(primary_header, image_hdu.header)

    planar, width, height, channels, color_space = _normalize_planar_array(raw_data)
    sample_format, le_dtype, bounds = _resolve_xisf_sample_format(planar)
    pixel_bytes = np.ascontiguousarray(planar, dtype=le_dtype).tobytes()
    data_size = len(pixel_bytes)
    created_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Pass 1: measure XML size and compute 4096-byte aligned attachment offset
    draft_xml = _build_xisf_xml(
        width=width,
        height=height,
        channels=channels,
        sample_format=sample_format,
        color_space=color_space,
        bounds=bounds,
        attachment_offset=0,
        attachment_size=data_size,
        fits_cards=fits_cards,
        created_utc=created_utc,
    )
    min_offset = 16 + len(draft_xml) + 64
    offset = ((min_offset + XISF_BLOCK_ALIGN - 1) // XISF_BLOCK_ALIGN) * XISF_BLOCK_ALIGN

    # Pass 2: build final XML with exact attachment offset
    xml_bytes = _build_xisf_xml(
        width=width,
        height=height,
        channels=channels,
        sample_format=sample_format,
        color_space=color_space,
        bounds=bounds,
        attachment_offset=offset,
        attachment_size=data_size,
        fits_cards=fits_cards,
        created_utc=created_utc,
    )
    if 16 + len(xml_bytes) > offset:
        offset = ((16 + len(xml_bytes) + XISF_BLOCK_ALIGN - 1) // XISF_BLOCK_ALIGN) * XISF_BLOCK_ALIGN
        xml_bytes = _build_xisf_xml(
            width=width,
            height=height,
            channels=channels,
            sample_format=sample_format,
            color_space=color_space,
            bounds=bounds,
            attachment_offset=offset,
            attachment_size=data_size,
            fits_cards=fits_cards,
            created_utc=created_utc,
        )

    padding_len = offset - (16 + len(xml_bytes))
    header_prefix = XISF_SIGNATURE + struct.pack("<II", len(xml_bytes), 0)

    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as fh:
        fh.write(header_prefix)
        fh.write(xml_bytes)
        if padding_len > 0:
            fh.write(b"\x00" * padding_len)
        fh.write(pixel_bytes)

    return dst


def _unshuffle_bytes(data: bytes, item_size: int) -> bytes:
    """Undo XISF byte-shuffling (Section 10.2) used by ``zlib+sh`` compressed blocks."""
    if item_size <= 1 or not data or (len(data) % item_size) != 0:
        return data
    n_items = len(data) // item_size
    arr = np.frombuffer(data, dtype=np.uint8).reshape((item_size, n_items))
    return arr.T.tobytes()


def read_xisf_header_and_data(
    xisf_path: str | Path,
    load_data: bool = True,
) -> tuple[np.ndarray | None, dict[str, str], dict[str, str]]:
    """Read a monolithic XISF 1.0 file's XML metadata and (optionally) pixel array.

    Supports uncompressed, ``zlib``, and ``zlib+sh`` attachments cleanly. If an image
    uses an unsupported third-party codec (such as ``lz4``), returns ``(None, attrs, keywords)``
    so callers still receive all FITS keywords and geometry without failing.
    """
    path = Path(xisf_path)
    with path.open("rb") as fh:
        prefix = fh.read(16)
        if len(prefix) < 16 or prefix[:8] != XISF_SIGNATURE:
            raise ValueError(f"Not a valid XISF 1.0 file: {xisf_path}")

        header_len, reserved = struct.unpack_from("<II", prefix, 8)
        if reserved != 0 or header_len <= 0:
            raise ValueError(f"Corrupt XISF header length in {xisf_path}")

        xml_bytes = fh.read(header_len)
        if len(xml_bytes) < header_len:
            raise ValueError(f"Truncated XISF XML header in {xisf_path}")

        root = ET.fromstring(xml_bytes)
        ns = {"x": XISF_NS}
        img_el = root.find("x:Image", ns)
        if img_el is None:
            img_el = root.find("Image")
        if img_el is None:
            raise ValueError(f"No <Image> element found in XISF header: {xisf_path}")

        attrs = dict(img_el.attrib)
        fits_keywords: dict[str, str] = {}
        for kw in img_el.findall("x:FITSKeyword", ns) + img_el.findall("FITSKeyword"):
            name = kw.attrib.get("name", "")
            if name and name not in fits_keywords:
                fits_keywords[name] = kw.attrib.get("value", "")

        if not load_data:
            return None, attrs, fits_keywords

        geom_parts = [int(p) for p in attrs["geometry"].split(":")]
        width, height = geom_parts[0], geom_parts[1]
        channels = geom_parts[2] if len(geom_parts) >= 3 else 1

        sample_format = attrs.get("sampleFormat", "")
        dtype = _SAMPLE_FORMAT_TO_DTYPE.get(sample_format)
        if dtype is None:
            return None, attrs, fits_keywords
        if attrs.get("byteOrder", "little").lower() == "big":
            dtype = dtype.newbyteorder(">")

        loc_parts = attrs.get("location", "").split(":")
        if len(loc_parts) != 3 or loc_parts[0] != "attachment":
            return None, attrs, fits_keywords
        offset = int(loc_parts[1])
        size = int(loc_parts[2])

        fh.seek(offset)
        blob = fh.read(size)
        if len(blob) < size:
            return None, attrs, fits_keywords

        compression = attrs.get("compression", "").strip()
        if compression:
            comp_parts = compression.split(":")
            codec = comp_parts[0].lower()
            try:
                if codec == "zlib":
                    blob = zlib.decompress(blob)
                elif codec == "zlib+sh":
                    raw_uncomp = zlib.decompress(blob)
                    item_size = int(comp_parts[2]) if len(comp_parts) >= 3 else dtype.itemsize
                    blob = _unshuffle_bytes(raw_uncomp, item_size)
                else:
                    # Unknown codec (e.g. lz4/zstd): keep metadata intact, skip pixel decode
                    return None, attrs, fits_keywords
            except Exception:
                return None, attrs, fits_keywords

        expected_count = width * height * channels
        flat = np.frombuffer(blob, dtype=dtype)
        if flat.size < expected_count:
            return None, attrs, fits_keywords
        flat = flat[:expected_count]

        storage = attrs.get("pixelStorage", "Planar").strip().lower()
        if channels == 1:
            arr = flat.reshape((height, width)).copy()
        elif storage == "normal":
            # Interleaved (H, W, C) -> normalize to planar (C, H, W)
            arr = np.transpose(flat.reshape((height, width, channels)), (2, 0, 1)).copy()
        else:
            arr = flat.reshape((channels, height, width)).copy()
        return arr, attrs, fits_keywords


def read_xisf_file(xisf_path: str | Path) -> tuple[np.ndarray, dict[str, str], dict[str, str]]:
    """Read back a monolithic XISF 1.0 file and return ``(pixel_array, image_attrs, fits_keywords)``."""
    arr, attrs, fits_keywords = read_xisf_header_and_data(xisf_path, load_data=True)
    if arr is None:
        raise ValueError(f"Could not decode pixel payload from XISF file: {xisf_path}")
    return arr, attrs, fits_keywords
