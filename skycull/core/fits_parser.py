"""Safe Astropy FITS header/image parser, noon-cutoff night grouping, and STF auto-stretch."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import re

import numpy as np
from astropy.io import fits

from skycull.core.models import FrameRecord

SUPPORTED_FITS_EXTENSIONS = (".fits", ".fit", ".fts")
SUPPORTED_XISF_EXTENSIONS = (".xisf",)
SUPPORTED_IMAGE_EXTENSIONS = SUPPORTED_FITS_EXTENSIONS + SUPPORTED_XISF_EXTENSIONS

_FILENAME_DATETIME_RE = re.compile(
    r"(?P<y>20\d{2})[-_]? (?P<m>0[1-9]|1[0-2])[-_]?(?P<d>0[1-9]|[12]\d|3[01])"
    r"(?:[T_\- ](?P<H>[01]\d|2[0-3])[-_:]?(?P<M>[0-5]\d)(?:[-_:]?(?P<S>[0-5]\d))?)?",
    re.VERBOSE,
)


@dataclass(slots=True)
class ParsedFitsHeader:
    """Normalized metadata extracted from a FITS file header."""

    file_path: str
    file_name: str
    frame_type: str
    target_name: str
    filter_name: str
    telescope_name: str
    exposure_s: float | None
    gain: float | None
    offset_val: float | None
    sensor_temp_c: float | None
    date_obs: str
    obs_night: str
    bayer_pattern: str
    sitelong: float | None
    width: int | None
    height: int | None
    pixel_scale_arcsec: float | None = None
    camera_name: str = ""
    focal_length_mm: float | None = None
    rotator_deg: float | None = None
    focus_pos: int | None = None
    binning: int | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    fov_w_deg: float | None = None
    fov_h_deg: float | None = None
    header_panel: str = ""


def is_fits_file(path: Path) -> bool:
    """Return True if ``path`` has a supported FITS extension."""
    return path.is_file() and path.suffix.lower() in SUPPORTED_FITS_EXTENSIONS


def is_xisf_file(path: Path) -> bool:
    """Return True if ``path`` has an ``.xisf`` extension."""
    return path.is_file() and path.suffix.lower() in SUPPORTED_XISF_EXTENSIONS


def is_supported_image_file(path: Path) -> bool:
    """Return True if ``path`` has a supported FITS or XISF image extension."""
    return path.is_file() and path.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS


def discover_fits_files(paths: Sequence[str | Path], recursive: bool = True) -> list[Path]:
    """Expand a sequence of files/directories into a sorted, deduplicated list of FITS/XISF paths."""
    found: dict[Path, None] = {}
    for raw in paths:
        p = Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            if is_supported_image_file(p):
                found[p.resolve()] = None
        elif p.is_dir():
            iterator = p.rglob("*") if recursive else p.glob("*")
            for candidate in iterator:
                if is_supported_image_file(candidate):
                    found[candidate.resolve()] = None
    return sorted(found.keys(), key=lambda item: str(item).lower())


def _first_header_str(header: fits.Header, keys: Sequence[str], default: str = "") -> str:
    for key in keys:
        if key in header and header[key] is not None:
            val = str(header[key]).strip()
            if val:
                return val
    return default


def _first_header_float(header: fits.Header, keys: Sequence[str]) -> float | None:
    for key in keys:
        if key in header and header[key] is not None:
            try:
                val = float(header[key])
                if np.isfinite(val):
                    return val
            except (TypeError, ValueError):
                continue
    return None


def _first_header_int(header: fits.Header, keys: Sequence[str]) -> int | None:
    for key in keys:
        if key in header and header[key] is not None:
            try:
                return int(header[key])
            except (TypeError, ValueError):
                continue
    return None


def classify_frame_type(header_value: str | None, file_name: str = "") -> str:
    """Normalize IMAGETYP / FRAMETYP header (or filename prefix) into LIGHT/FLAT/DARK/BIAS/UNKNOWN."""
    candidates = [header_value or "", Path(file_name).stem]
    for raw in candidates:
        token = raw.strip().upper()
        if not token:
            continue
        if "FLAT" in token:
            return "FLAT"
        if "DARK" in token:
            return "DARK"
        if "BIAS" in token or "ZERO" in token:
            return "BIAS"
        if "LIGHT" in token or "SCIENCE" in token or "OBJECT" in token:
            return "LIGHT"
    return "UNKNOWN"


def _parse_iso_datetime(raw: str) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_filename_datetime(file_name: str) -> datetime | None:
    if not file_name:
        return None
    match = _FILENAME_DATETIME_RE.search(Path(file_name).stem)
    if not match:
        return None
    try:
        year = int(match.group("y"))
        month = int(match.group("m"))
        day = int(match.group("d"))
        hour = int(match.group("H")) if match.group("H") is not None else 22
        minute = int(match.group("M")) if match.group("M") is not None else 0
        second = int(match.group("S")) if match.group("S") is not None else 0
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def compute_observation_night(
    date_obs: str | None,
    sitelong: float | None = None,
    fallback_mtime: float | None = None,
    file_name: str = "",
) -> str:
    """Assign an observing night ``YYYY-MM-DD`` using a local 12:00 noon cutoff.

    Priority:
      1. FITS header ``DATE-OBS`` (converted to local solar/standard time via ``sitelong`` if present)
      2. Timestamp parsed from ``file_name`` (e.g. ``20261222-214227``)
      3. File modification timestamp (``fallback_mtime``)
    """
    dt: datetime | None = _parse_iso_datetime(date_obs or "")
    if dt is not None:
        if dt.tzinfo is not None:
            if sitelong is not None and np.isfinite(sitelong):
                tz_hours = int(round(sitelong / 15.0))
                local_dt = dt.astimezone(timezone(timedelta(hours=tz_hours))).replace(tzinfo=None)
            else:
                local_dt = dt.replace(tzinfo=None)
        elif sitelong is not None and np.isfinite(sitelong):
            tz_hours = int(round(sitelong / 15.0))
            local_dt = dt + timedelta(hours=tz_hours)
        else:
            local_dt = dt
        return (local_dt - timedelta(hours=12)).date().isoformat()

    fn_dt = _parse_filename_datetime(file_name)
    if fn_dt is not None:
        return (fn_dt - timedelta(hours=12)).date().isoformat()

    if fallback_mtime is not None:
        local_dt = datetime.fromtimestamp(fallback_mtime)
        return (local_dt - timedelta(hours=12)).date().isoformat()

    return "UNKNOWN"


def build_auto_session_name(
    frames: Sequence[FrameRecord],
    created_dt: datetime | None = None,
) -> str:
    """Build an automatic session label with date + time like ``M 42 (2026-12-24 22:15)``."""
    ts_str = (created_dt or datetime.now()).strftime("%Y-%m-%d %H:%M")
    if not frames:
        return ts_str

    lights = [f for f in frames if f.frame_type in ("LIGHT", "UNKNOWN")]
    pool = lights or list(frames)

    targets: list[str] = []
    seen_targets: set[str] = set()
    for frame in pool:
        tgt = (frame.target_name or "").strip()
        if tgt and tgt.upper() not in seen_targets:
            seen_targets.add(tgt.upper())
            targets.append(tgt)

    if not targets:
        return ts_str
    if len(targets) <= 2:
        target_part = " + ".join(targets)
    else:
        target_part = f"{targets[0]} +{len(targets) - 1} targets"
    return f"{target_part} ({ts_str})"


def extract_luminance(
    data: np.ndarray,
    bayer_pattern: str | None = None,
) -> tuple[np.ndarray, float]:
    """Convert mono, 2D OSC/Bayer, or 3D RGB FITS data into a contiguous 2D float32 luminance array.

    Returns ``(luminance_2d, pixel_scale)`` where ``pixel_scale`` is ``2.0`` when
    2x2 Bayer superpixel binning is applied (eliminating Bayer checkerboard artifacts)
    and ``1.0`` otherwise.
    """
    arr = np.asarray(data)
    # Remove any singleton axes (e.g., (1, H, W) or (H, W, 1))
    while arr.ndim > 2 and 1 in arr.shape:
        arr = np.squeeze(arr, axis=arr.shape.index(1))

    if arr.ndim == 3:
        # Handle channel-first (3, H, W) or channel-last (H, W, 3) RGB FITS cubes
        if arr.shape[0] in (3, 4) and arr.shape[1] > 4 and arr.shape[2] > 4:
            r, g, b = arr[0].astype(np.float32), arr[1].astype(np.float32), arr[2].astype(np.float32)
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        elif arr.shape[2] in (3, 4) and arr.shape[0] > 4 and arr.shape[1] > 4:
            r, g, b = arr[:, :, 0].astype(np.float32), arr[:, :, 1].astype(np.float32), arr[:, :, 2].astype(np.float32)
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        else:
            lum = np.mean(arr.astype(np.float32), axis=0)
        lum = np.nan_to_num(lum, nan=0.0, posinf=0.0, neginf=0.0)
        return np.ascontiguousarray(lum, dtype=np.float32), 1.0

    if arr.ndim != 2:
        raise ValueError(f"Unsupported FITS image shape: {arr.shape}")

    lum = np.asarray(arr, dtype=np.float32)
    lum = np.nan_to_num(lum, nan=0.0, posinf=0.0, neginf=0.0)

    cleaned_bayer = (bayer_pattern or "").strip().upper()
    if cleaned_bayer and lum.shape[0] >= 4 and lum.shape[1] >= 4:
        # 2x2 superpixel luminance removes Bayer mosaic grid modulation cleanly
        h = (lum.shape[0] // 2) * 2
        w = (lum.shape[1] // 2) * 2
        superpixel = 0.25 * (
            lum[0:h:2, 0:w:2]
            + lum[0:h:2, 1:w:2]
            + lum[1:h:2, 0:w:2]
            + lum[1:h:2, 1:w:2]
        )
        return np.ascontiguousarray(superpixel, dtype=np.float32), 2.0

    return np.ascontiguousarray(lum, dtype=np.float32), 1.0


def _select_image_hdu(hdul: fits.HDUList) -> fits.hdu.base.ExtensionHDU | fits.PrimaryHDU:
    """Return the first HDU containing 2D/3D image data, falling back to primary HDU."""
    for hdu in hdul:
        if getattr(hdu, "data", None) is not None and np.ndim(hdu.data) >= 2:
            return hdu
    return hdul[0]


def compute_pixel_scale_arcsec(
    pixel_size_um: float | None,
    focal_length_mm: float | None,
) -> float | None:
    """Compute image scale in arcsec/pixel (``206.265 * pixel_um / focal_mm``) when valid."""
    if pixel_size_um is None or focal_length_mm is None:
        return None
    try:
        px = float(pixel_size_um)
        fl = float(focal_length_mm)
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(px) and np.isfinite(fl)) or px <= 0.0 or fl <= 0.0:
        return None
    scale = 206.265 * px / fl
    if 0.02 <= scale <= 120.0:
        return round(scale, 3)
    return None


def compute_fov_deg(
    width: int | None,
    height: int | None,
    x_pixel_um: float | None,
    y_pixel_um: float | None,
    focal_length_mm: float | None,
) -> tuple[float | None, float | None]:
    """Compute frame field of view ``(fov_w_deg, fov_h_deg)`` in decimal degrees when valid."""
    if not width or not height or width <= 0 or height <= 0:
        return None, None
    if focal_length_mm is None or not np.isfinite(focal_length_mm) or focal_length_mm <= 0.0:
        return None, None
    px_x = x_pixel_um if (x_pixel_um is not None and np.isfinite(x_pixel_um) and x_pixel_um > 0.0) else None
    px_y = y_pixel_um if (y_pixel_um is not None and np.isfinite(y_pixel_um) and y_pixel_um > 0.0) else px_x
    if px_x is None or px_y is None:
        return None, None
    sensor_w_mm = float(width) * float(px_x) / 1000.0
    sensor_h_mm = float(height) * float(px_y) / 1000.0
    fov_w = 2.0 * math.degrees(math.atan(sensor_w_mm / (2.0 * float(focal_length_mm))))
    fov_h = 2.0 * math.degrees(math.atan(sensor_h_mm / (2.0 * float(focal_length_mm))))
    if not (0.01 <= fov_w <= 120.0 and 0.01 <= fov_h <= 120.0):
        return None, None
    return round(fov_w, 4), round(fov_h, 4)


_SEXAGESIMAL_RE = re.compile(
    r"^\s*(?P<sign>[+-])?\s*(?P<d>\d{1,3})\s*[:\s°dDhH]\s*(?P<m>\d{1,2})(?:\s*[:\s'mM]\s*(?P<s>\d{1,2}(?:\.\d+)?))?"
)


def parse_ra_deg(raw: object) -> float | None:
    """Parse Right Ascension from decimal degrees or sexagesimal hours (``HH:MM:SS`` / ``HH MM SS``)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float, np.number)):
        val = float(raw)
        if np.isfinite(val) and -360.0 <= val <= 360.0:
            return round(val % 360.0, 6)
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        if np.isfinite(val) and -360.0 <= val <= 360.0:
            return round(val % 360.0, 6)
        return None
    except ValueError:
        pass
    match = _SEXAGESIMAL_RE.match(text)
    if not match:
        return None
    h = float(match.group("d"))
    m = float(match.group("m"))
    s = float(match.group("s") or 0.0)
    if h >= 24.0 or m >= 60.0 or s >= 60.0:
        return None
    deg = (h + m / 60.0 + s / 3600.0) * 15.0
    return round(deg % 360.0, 6)


def parse_dec_deg(raw: object) -> float | None:
    """Parse Declination from decimal degrees or sexagesimal degrees (``±DD:MM:SS`` / ``±DD MM SS``)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float, np.number)):
        val = float(raw)
        if np.isfinite(val) and -90.0 <= val <= 90.0:
            return round(val, 6)
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        if np.isfinite(val) and -90.0 <= val <= 90.0:
            return round(val, 6)
        return None
    except ValueError:
        pass
    match = _SEXAGESIMAL_RE.match(text)
    if not match:
        return None
    sign = -1.0 if match.group("sign") == "-" else 1.0
    d = float(match.group("d"))
    m = float(match.group("m"))
    s = float(match.group("s") or 0.0)
    if d > 90.0 or m >= 60.0 or s >= 60.0:
        return None
    deg = sign * (d + m / 60.0 + s / 3600.0)
    if -90.0 <= deg <= 90.0:
        return round(deg, 6)
    return None


def _unquote_xisf_keyword(raw_value: str) -> str:
    val = raw_value.strip()
    if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
        val = val[1:-1].replace("''", "'")
    return val.strip()


def _load_xisf_frame(
    path: Path,
    load_data: bool = True,
) -> tuple[ParsedFitsHeader, np.ndarray | None]:
    """Read an XISF 1.0 file's XML FITSKeywords + optional pixel payload into ParsedFitsHeader."""
    from skycull.core.xisf_writer import read_xisf_header_and_data

    mtime = path.stat().st_mtime if path.exists() else None
    raw_data, attrs, raw_keywords = read_xisf_header_and_data(path, load_data=load_data)
    kw_upper = {k.upper(): v for k, v in raw_keywords.items()}

    def _xstr(keys: Sequence[str], default: str = "") -> str:
        for k in keys:
            if k in kw_upper:
                cleaned = _unquote_xisf_keyword(kw_upper[k])
                if cleaned:
                    return cleaned
        return default

    def _xflt(keys: Sequence[str]) -> float | None:
        for k in keys:
            if k in kw_upper:
                try:
                    val = float(_unquote_xisf_keyword(kw_upper[k]))
                    if np.isfinite(val):
                        return val
                except (TypeError, ValueError):
                    continue
        return None

    width: int | None = None
    height: int | None = None
    geom = attrs.get("geometry", "")
    if geom:
        parts = geom.split(":")
        if len(parts) >= 2:
            try:
                width = int(parts[0])
                height = int(parts[1])
            except ValueError:
                pass

    def _xint(keys: Sequence[str]) -> int | None:
        val = _xflt(keys)
        return int(round(val)) if val is not None else None

    date_obs = _xstr(("DATE-OBS", "DATE-LOC", "DATE"))
    sitelong = _xflt(("SITELONG", "LONG-OBS"))
    focal_length_mm = _xflt(("FOCALLEN", "FOCALLENGTH"))
    x_pix_um = _xflt(("XPIXSZ", "PIXSIZE1", "PIXELSIZE"))
    y_pix_um = _xflt(("YPIXSZ", "PIXSIZE2"))
    pixel_scale_arcsec = compute_pixel_scale_arcsec(x_pix_um, focal_length_mm)
    fov_w_deg, fov_h_deg = compute_fov_deg(width, height, x_pix_um, y_pix_um, focal_length_mm)
    ra_deg = None
    for k in ("RA", "OBJCTRA", "CRVAL1", "TELRA"):
        if k in kw_upper:
            ra_deg = parse_ra_deg(_unquote_xisf_keyword(kw_upper[k]))
            if ra_deg is not None:
                break
    dec_deg = None
    for k in ("DEC", "OBJCTDEC", "CRVAL2", "TELDEC"):
        if k in kw_upper:
            dec_deg = parse_dec_deg(_unquote_xisf_keyword(kw_upper[k]))
            if dec_deg is not None:
                break
    obs_night = compute_observation_night(
        date_obs, sitelong=sitelong, fallback_mtime=mtime, file_name=path.name
    )
    frame_type = classify_frame_type(_xstr(("IMAGETYP", "FRAMETYP", "OBSTYPE")), path.name)

    parsed = ParsedFitsHeader(
        file_path=str(path),
        file_name=path.name,
        frame_type=frame_type,
        target_name=_xstr(("OBJECT", "TARGET")),
        filter_name=_xstr(("FILTER", "FILTNAME")),
        telescope_name=_xstr(("TELESCOP", "TELESCOPE")),
        exposure_s=_xflt(("EXPTIME", "EXPOSURE")),
        gain=_xflt(("GAIN", "EGAIN")),
        offset_val=_xflt(("OFFSET", "BLKLEVEL", "BIAS", "PEDESTAL")),
        sensor_temp_c=_xflt(("CCD-TEMP", "SET-TEMP", "TEMPERAT")),
        date_obs=date_obs,
        obs_night=obs_night,
        bayer_pattern=_xstr(("BAYERPAT", "COLORTYP")),
        sitelong=sitelong,
        width=width,
        height=height,
        pixel_scale_arcsec=pixel_scale_arcsec,
        camera_name=_xstr(("INSTRUME", "CAMERA")),
        focal_length_mm=focal_length_mm,
        rotator_deg=_xflt(("ROTATOR", "ROTATANG", "CAMANGLE")),
        focus_pos=_xint(("FOCUSPOS", "FOCPOS")),
        binning=_xint(("XBINNING", "CCDXBIN")),
        ra_deg=ra_deg,
        dec_deg=dec_deg,
        fov_w_deg=fov_w_deg,
        fov_h_deg=fov_h_deg,
        header_panel=_xstr(("PANEL", "MOSAIC")),
    )
    return parsed, raw_data


def load_fits_frame(
    file_path: str | Path,
    load_data: bool = True,
) -> tuple[ParsedFitsHeader, np.ndarray | None]:
    """Safely open a FITS or XISF file and return ``(ParsedFitsHeader, image_array)``."""
    path = Path(file_path).resolve()
    if path.suffix.lower() in SUPPORTED_XISF_EXTENSIONS:
        return _load_xisf_frame(path, load_data=load_data)

    mtime = path.stat().st_mtime if path.exists() else None

    with fits.open(path, memmap=False, ignore_missing_simple=True) as hdul:
        primary_header = hdul[0].header
        image_hdu = _select_image_hdu(hdul)
        header = image_hdu.header

        # Merge fallback keys from primary header when image lives in an extension HDU
        def _str(keys: Sequence[str], default: str = "") -> str:
            val = _first_header_str(header, keys)
            return val if val else _first_header_str(primary_header, keys, default)

        def _flt(keys: Sequence[str]) -> float | None:
            val = _first_header_float(header, keys)
            return val if val is not None else _first_header_float(primary_header, keys)

        def _int(keys: Sequence[str]) -> int | None:
            val = _first_header_int(header, keys)
            return val if val is not None else _first_header_int(primary_header, keys)

        raw_data = np.array(image_hdu.data, copy=True) if (load_data and image_hdu.data is not None) else None

        width = _int(("NAXIS1",))
        height = _int(("NAXIS2",))
        if raw_data is not None and raw_data.ndim >= 2:
            if raw_data.ndim == 2:
                height, width = int(raw_data.shape[0]), int(raw_data.shape[1])
            elif raw_data.ndim == 3 and raw_data.shape[0] in (3, 4):
                height, width = int(raw_data.shape[1]), int(raw_data.shape[2])
            elif raw_data.ndim == 3:
                height, width = int(raw_data.shape[0]), int(raw_data.shape[1])

        date_obs = _str(("DATE-OBS", "DATE-LOC", "DATE"))
        sitelong = _flt(("SITELONG", "LONG-OBS"))
        focal_length_mm = _flt(("FOCALLEN", "FOCALLENGTH"))
        x_pix_um = _flt(("XPIXSZ", "PIXSIZE1", "PIXELSIZE"))
        y_pix_um = _flt(("YPIXSZ", "PIXSIZE2"))
        pixel_scale_arcsec = compute_pixel_scale_arcsec(x_pix_um, focal_length_mm)
        fov_w_deg, fov_h_deg = compute_fov_deg(width, height, x_pix_um, y_pix_um, focal_length_mm)

        def _raw_hdr(keys: Sequence[str]) -> object:
            for k in keys:
                if k in header and header[k] is not None:
                    return header[k]
                if k in primary_header and primary_header[k] is not None:
                    return primary_header[k]
            return None

        ra_deg = None
        for k in ("RA", "OBJCTRA", "CRVAL1", "TELRA"):
            ra_deg = parse_ra_deg(_raw_hdr((k,)))
            if ra_deg is not None:
                break
        dec_deg = None
        for k in ("DEC", "OBJCTDEC", "CRVAL2", "TELDEC"):
            dec_deg = parse_dec_deg(_raw_hdr((k,)))
            if dec_deg is not None:
                break

        obs_night = compute_observation_night(
            date_obs, sitelong=sitelong, fallback_mtime=mtime, file_name=path.name
        )
        frame_type = classify_frame_type(_str(("IMAGETYP", "FRAMETYP", "OBSTYPE")), path.name)

        parsed = ParsedFitsHeader(
            file_path=str(path),
            file_name=path.name,
            frame_type=frame_type,
            target_name=_str(("OBJECT", "TARGET")),
            filter_name=_str(("FILTER", "FILTNAME")),
            telescope_name=_str(("TELESCOP", "TELESCOPE")),
            exposure_s=_flt(("EXPTIME", "EXPOSURE")),
            gain=_flt(("GAIN", "EGAIN")),
            offset_val=_flt(("OFFSET", "BLKLEVEL", "BIAS", "PEDESTAL")),
            sensor_temp_c=_flt(("CCD-TEMP", "SET-TEMP", "TEMPERAT")),
            date_obs=date_obs,
            obs_night=obs_night,
            bayer_pattern=_str(("BAYERPAT", "COLORTYP")),
            sitelong=sitelong,
            width=width,
            height=height,
            pixel_scale_arcsec=pixel_scale_arcsec,
            camera_name=_str(("INSTRUME", "CAMERA")),
            focal_length_mm=focal_length_mm,
            rotator_deg=_flt(("ROTATOR", "ROTATANG", "CAMANGLE")),
            focus_pos=_int(("FOCUSPOS", "FOCPOS")),
            binning=_int(("XBINNING", "CCDXBIN")),
            ra_deg=ra_deg,
            dec_deg=dec_deg,
            fov_w_deg=fov_w_deg,
            fov_h_deg=fov_h_deg,
            header_panel=_str(("PANEL", "MOSAIC")),
        )
        return parsed, raw_data


def parse_fits_header(file_path: str | Path) -> ParsedFitsHeader:
    """Read FITS metadata without loading the full pixel payload into memory."""
    parsed, _ = load_fits_frame(file_path, load_data=False)
    return parsed


def group_frames_by_night(frames: Sequence[FrameRecord]) -> dict[str, list[FrameRecord]]:
    """Group ``FrameRecord`` items by their local noon-cutoff observation night."""
    grouped: dict[str, list[FrameRecord]] = defaultdict(list)
    for frame in frames:
        night = frame.obs_night or compute_observation_night(frame.date_obs)
        grouped[night].append(frame)
    return dict(sorted(grouped.items(), key=lambda kv: kv[0]))


def _downsample_2d(arr: np.ndarray, max_dim: int) -> np.ndarray:
    h, w = arr.shape
    longest = max(h, w)
    if longest <= max_dim:
        return arr
    step = max(1, int(np.ceil(longest / max_dim)))
    h_trim = (h // step) * step
    w_trim = (w // step) * step
    if h_trim == 0 or w_trim == 0:
        return arr[::step, ::step]
    # Fast block average preserves stars and reduces noise for clean previews/thumbnails
    return arr[:h_trim, :w_trim].reshape(h_trim // step, step, w_trim // step, step).mean(axis=(1, 3))


def prepare_preview_luminance(
    data: np.ndarray,
    bayer_pattern: str | None = None,
    max_dim: int | None = 1600,
) -> np.ndarray:
    """Extract and optionally downsample normalized [0..1] float32 luminance for instant interactive stretching."""
    lum, _scale = extract_luminance(data, bayer_pattern=bayer_pattern)
    if max_dim is not None:
        lum = _downsample_2d(lum, max_dim=max_dim)

    finite = lum[np.isfinite(lum)]
    if finite.size == 0:
        return np.zeros(lum.shape, dtype=np.float32)

    lo = float(np.min(finite))
    hi = float(np.max(finite))
    span = hi - lo
    if span <= 1e-9:
        return np.zeros(lum.shape, dtype=np.float32)

    return np.ascontiguousarray(np.clip((lum - lo) / span, 0.0, 1.0), dtype=np.float32)


def compute_stf_parameters(
    norm_lum: np.ndarray,
    target_bg: float = 0.22,
    shadow_clip_sigma: float = 2.8,
) -> tuple[float, float, float]:
    """Compute STF ``(shadows, midtone, highlights)`` in [0..1] for normalized luminance."""
    if norm_lum.size == 0:
        return 0.0, 0.5, 1.0
    med = float(np.median(norm_lum))
    mad = float(np.median(np.abs(norm_lum - med)))
    sigma = 1.4826 * mad

    if sigma <= 1e-7:
        shadows = max(0.0, med - 0.05)
    else:
        shadows = max(0.0, med - shadow_clip_sigma * sigma)

    highlights = 1.0
    denom = max(highlights - shadows, 1e-6)
    x_med = float(np.clip((med - shadows) / denom, 0.0, 1.0))
    if x_med <= 1e-6 or x_med >= 1.0 - 1e-6:
        midtone = 0.5
    else:
        t = float(np.clip(target_bg, 0.05, 0.45))
        m = (x_med * (t - 1.0)) / (x_med * (2.0 * t - 1.0) - t)
        midtone = float(np.clip(m, 1e-4, 1.0 - 1e-4))
    return float(np.clip(shadows, 0.0, 0.98)), midtone, highlights


def stretch_normalized_image(
    norm_lum: np.ndarray,
    stf: bool = True,
    shadows: float = 0.0,
    midtone: float = 0.25,
    highlights: float = 1.0,
    target_bg: float = 0.22,
    shadow_clip_sigma: float = 2.8,
) -> np.ndarray:
    """Apply STF auto-stretch or manual Shadows/Midtones/Highlights MTF stretch to normalized [0..1] float32 data."""
    if norm_lum.size == 0:
        return np.zeros(norm_lum.shape, dtype=np.uint8)

    if stf:
        s, m, h = compute_stf_parameters(
            norm_lum,
            target_bg=target_bg,
            shadow_clip_sigma=shadow_clip_sigma,
        )
    else:
        s = float(np.clip(shadows, 0.0, 0.98))
        h = float(np.clip(highlights, s + 0.01, 1.0))
        m = float(np.clip(midtone, 1e-4, 1.0 - 1e-4))

    clipped = np.clip((norm_lum - s) / max(h - s, 1e-6), 0.0, 1.0)
    if abs(m - 0.5) <= 1e-5:
        stretched = clipped
    else:
        stretched = ((m - 1.0) * clipped) / (((2.0 * m - 1.0) * clipped) - m)
        stretched = np.clip(stretched, 0.0, 1.0)

    return np.ascontiguousarray((stretched * 255.0).astype(np.uint8))


def auto_stretch_image(
    data: np.ndarray,
    bayer_pattern: str | None = None,
    max_dim: int | None = 1600,
    stf: bool = True,
    target_bg: float = 0.22,
    shadow_clip_sigma: float = 2.8,
    shadows: float = 0.0,
    midtone: float = 0.25,
    highlights: float = 1.0,
) -> np.ndarray:
    """Produce a display-ready 8-bit grayscale preview using STF auto-stretch or manual MTF stretch."""
    norm = prepare_preview_luminance(data, bayer_pattern=bayer_pattern, max_dim=max_dim)
    if not stf and shadows == 0.0 and midtone == 0.25 and highlights == 1.0:
        # Preserve smooth linear fallback when called without explicit manual params
        p1, p998 = np.percentile(norm, (1.0, 99.8))
        denom = max(float(p998 - p1), 1e-6)
        linear = np.clip((norm - p1) / denom, 0.0, 1.0)
        return np.ascontiguousarray((linear * 255.0).astype(np.uint8))
    return stretch_normalized_image(
        norm,
        stf=stf,
        shadows=shadows,
        midtone=midtone,
        highlights=highlights,
        target_bg=target_bg,
        shadow_clip_sigma=shadow_clip_sigma,
    )
