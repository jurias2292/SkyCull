"""Privacy-safe, one-way GitHub release update checker for SkyCull.

Performs a single read-only HTTPS GET against the public ``version.json`` manifest
in the SkyCull GitHub repository (with a cache-busting query string), compares
semantic versions locally, sends zero user/system/telemetry data, and fails silently
whenever the machine is offline or GitHub is unreachable.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
import time
import urllib.error
import urllib.request

from PySide6.QtCore import QThread, Signal

from skycull import APP_VERSION

logger = logging.getLogger("skycull.utils.updater")

VERSION_MANIFEST_URL = (
    "https://raw.githubusercontent.com/jurias2292/SkyCull/main/version.json"
)
AUTO_UPDATE_SETTING_KEY = "check_updates_on_startup"


@dataclass(slots=True)
class UpdateCheckResult:
    """Outcome of a one-way version check against ``version.json``."""

    status: str  # "update_available" | "up_to_date" | "offline"
    current_version: str
    latest_version: str = ""
    release_date: str = ""
    download_url: str = ""
    notes: str = ""


def parse_semver(version_text: str) -> tuple[int, ...]:
    """Parse a semantic version string such as ``'1.3.0'`` or ``'v1.3.1'`` into integer components."""
    cleaned = (version_text or "").strip().lstrip("vV")
    nums = [int(tok) for tok in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote_version: str, current_version: str = APP_VERSION) -> bool:
    """Return True if ``remote_version`` is strictly greater than ``current_version``."""
    remote = parse_semver(remote_version)
    local = parse_semver(current_version)
    max_len = max(len(remote), len(local))
    remote_pad = remote + (0,) * (max_len - len(remote))
    local_pad = local + (0,) * (max_len - len(local))
    return remote_pad > local_pad


def build_cache_busted_url(manifest_url: str = VERSION_MANIFEST_URL) -> str:
    """Append a millisecond cache-busting query parameter to ``manifest_url``."""
    sep = "&" if "?" in manifest_url else "?"
    return f"{manifest_url}{sep}t={int(time.time() * 1000)}"


def parse_version_manifest(
    payload_text: str,
    current_version: str = APP_VERSION,
) -> UpdateCheckResult:
    """Parse a JSON ``version.json`` payload and compare it locally against ``current_version``."""
    try:
        data = json.loads(payload_text)
    except (ValueError, TypeError):
        return UpdateCheckResult(status="offline", current_version=current_version)

    if not isinstance(data, dict):
        return UpdateCheckResult(status="offline", current_version=current_version)

    latest_version = str(data.get("version", "")).strip()
    release_date = str(data.get("release_date", "")).strip()
    download_url = str(data.get("download_url", "")).strip()
    notes = str(data.get("notes", "")).strip()

    if not latest_version:
        return UpdateCheckResult(status="offline", current_version=current_version)

    if download_url and not download_url.lower().startswith("https://"):
        download_url = ""

    if is_newer_version(latest_version, current_version):
        return UpdateCheckResult(
            status="update_available",
            current_version=current_version,
            latest_version=latest_version,
            release_date=release_date,
            download_url=download_url or "https://github.com/jurias2292/SkyCull/releases/latest",
            notes=notes,
        )

    return UpdateCheckResult(
        status="up_to_date",
        current_version=current_version,
        latest_version=latest_version,
        release_date=release_date,
        download_url=download_url,
        notes=notes,
    )


def check_for_updates(
    current_version: str = APP_VERSION,
    manifest_url: str = VERSION_MANIFEST_URL,
    timeout_s: float = 5.0,
) -> UpdateCheckResult:
    """Fetch ``version.json`` over read-only HTTPS with zero user data; fail silently offline."""
    url = build_cache_busted_url(manifest_url)
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "User-Agent": "SkyCull",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) != 200:
                return UpdateCheckResult(status="offline", current_version=current_version)
            raw = resp.read(65_536).decode("utf-8", errors="replace")
        return parse_version_manifest(raw, current_version=current_version)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        logger.debug("Update check skipped (offline or unreachable): %s", exc)
        return UpdateCheckResult(status="offline", current_version=current_version)


class UpdateCheckWorker(QThread):
    """Background worker that runs ``check_for_updates`` without blocking the UI."""

    check_finished = Signal(object)  # UpdateCheckResult

    def __init__(
        self,
        current_version: str = APP_VERSION,
        manifest_url: str = VERSION_MANIFEST_URL,
        timeout_s: float = 5.0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._current_version = current_version
        self._manifest_url = manifest_url
        self._timeout_s = timeout_s

    def run(self) -> None:
        result = check_for_updates(
            current_version=self._current_version,
            manifest_url=self._manifest_url,
            timeout_s=self._timeout_s,
        )
        self.check_finished.emit(result)
