import io
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

import requests


@dataclass
class DriveFile:
    """
    Lightweight in-memory file object that mimics Streamlit's uploaded file interface.
    """

    name: str
    _content: bytes

    def read(self) -> bytes:
        return self._content


_FILE_PATTERNS = [
    re.compile(r"https://drive\.google\.com/file/d/([^/]+)/", re.IGNORECASE),
    re.compile(r"https://drive\.google\.com/open\?id=([^&]+)", re.IGNORECASE),
    re.compile(r"https://drive\.google\.com/uc\?id=([^&]+)", re.IGNORECASE),
]

_FOLDER_PATTERN = re.compile(
    r"https://drive\.google\.com/drive/folders/([^?]+)", re.IGNORECASE
)


def _extract_file_id(url: str) -> Optional[str]:
    for pat in _FILE_PATTERNS:
        m = pat.search(url)
        if m:
            return m.group(1)
    return None


def _is_folder_url(url: str) -> Optional[str]:
    m = _FOLDER_PATTERN.search(url)
    return m.group(1) if m else None


def _download_drive_file(file_id: str, session: Optional[requests.Session] = None) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Download a publicly accessible Drive file using the export endpoint.
    """
    sess = session or requests.Session()
    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    resp = sess.get(url, allow_redirects=True, timeout=30)
    if resp.status_code != 200:
        return None, f"Failed to download Drive file {file_id}: HTTP {resp.status_code}"
    return resp.content, None


def fetch_drive_files(urls: List[str]) -> Tuple[List[DriveFile], List[str]]:
    """
    Fetch publicly accessible Drive files from a list of URLs.

    - Direct file links are downloaded.
    - Folder links are currently not expanded via API, but a clear message is returned.
    """
    files: List[DriveFile] = []
    warnings: List[str] = []
    sess = requests.Session()

    for raw in urls:
        url = raw.strip()
        if not url:
            continue
        folder_id = _is_folder_url(url)
        if folder_id:
            warnings.append(
                f"Folder link detected ({url}). Automatic folder expansion is not yet configured; "
                "please paste direct file links from this folder instead."
            )
            continue

        file_id = _extract_file_id(url)
        if not file_id:
            warnings.append(f"Could not parse Google Drive link: {url}")
            continue

        content, err = _download_drive_file(file_id, session=sess)
        if err or content is None:
            warnings.append(err or f"Unknown error downloading {url}")
            continue

        # We do not have the original filename via this endpoint; synthesize one.
        files.append(DriveFile(name=f"drive_file_{file_id}.bin", _content=content))

    return files, warnings

