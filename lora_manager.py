#!/usr/bin/env python3
"""LoRA Manager: a small web UI for downloading and browsing LoRAs on a pod.

CivitAI links go through ``download_with_aria.CivitAIDownloader`` unchanged, so
every CivitAI file keeps its SHA-256 and exact-size verification. Any other
HTTPS ``.safetensors`` link (Hugging Face, a LoRA Trainer delivery link) is
streamed with resume support and accepted only when its safetensors header and
tensor offsets are valid.

The server uses only the standard library plus ``requests`` (already pinned by
the downloader). The page lives in ``lora_manager_static/``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import socket
import struct
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

import download_with_aria as dwa

DEFAULT_PORT = 8190
STATIC_DIR = Path(__file__).resolve().parent / "lora_manager_static"
STATE_DIR_NAME = ".lora-manager"
# .pt/.ckpt LoRAs still exist on CivitAI (often as a second file next to the
# .safetensors one). ComfyUI loads them, so the library lists them too.
LORA_EXTENSIONS = {".safetensors", ".pt", ".ckpt"}
MAX_SCAN_FILES = 5000
MAX_SCAN_DEPTH = 6
MAX_REQUEST_BYTES = 64 * 1024
MAX_SAFETENSORS_HEADER = 100 * 1024 * 1024
MAX_REDIRECTS = 8
MAX_JOBS_KEPT = 50
# The page has no login, so cap what anyone holding the URL can pile up, and
# keep headroom on the (persistent, paid) network volume.
MAX_ACTIVE_JOBS = 20
FREE_SPACE_HEADROOM = 1024 * 1024 * 1024
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; connect-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; "
    # image.civitai.com redirects to CDN hosts such as blobs-b2.civitai.com.
    # hearmemanai.com serves the logo and favicon (no binaries in the runtime repo).
    "img-src 'self' data: https://*.civitai.com https://hearmemanai.com; "
    # Muted preview loops in the details window come from CivitAI's CDN.
    "media-src https://*.civitai.com; "
    "frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
)
# Signed links (LoRA Trainer purchases, S3/GCS/CDN URLs) carry their secret in
# the query string. Any "?key=value..." run is dropped from text shown or logged.
_QUERY_RE = re.compile(r"\?[^\s'\"()<>]*=[^\s'\"()<>]*")
DOWNLOAD_CHUNK = 1024 * 1024
LOOKUP_RETRY_SECONDS = 600
PREVIEW_PARAMS = "anim=false,width=450"
MAX_GALLERY_ITEMS = 12
MAX_DESCRIPTION_CHARS = 60_000
MAX_DETAILS_HEADER = 16 * 1024 * 1024
HF_HOSTS = {"huggingface.co", "hf.co"}
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
LORA_MODEL_TYPES = {"LORA", "LOCON", "DORA", "LYCORIS"}
LORA_KEY_HINTS = ("lora", "lokr", "hada_", "loha", "oft_", ".alpha", "dora_scale")


class UserError(Exception):
    """A failure whose message is safe and useful to show in the page."""

    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def scrub(value: object) -> str:
    """Redact tokens and drop query strings, which may hold link signatures."""
    return _QUERY_RE.sub("?…", dwa.redact(value))


def log(event: str, **fields: object) -> None:
    fields = {key: scrub(value) for key, value in fields.items()}
    dwa.StructuredLogger(sys.stdout).info(f"lora-manager.{event}", **fields)


def human_error(exc: BaseException) -> str:
    """Turn downloader and network failures into one actionable sentence."""
    text = scrub(exc)
    if re.search(r"\b401\b|unauthori", text, re.IGNORECASE):
        return (
            "CivitAI refused the token (HTTP 401). Check it in your CivitAI "
            "account settings, or add one above."
        )
    if re.search(r"\b403\b|forbidden", text, re.IGNORECASE):
        return (
            "Access denied (HTTP 403). The file may be early access, private, or "
            "need a token with download permission."
        )
    if "not enough disk space" in text:
        return "Not enough disk space on the pod for this file."
    if "aria2c is not installed" in text:
        return "aria2c is not installed on this pod."
    return text[:400]


def env_token() -> str:
    for name in ("CIVITAI_TOKEN", "civitai_token", "CIVITAI_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value and value != "replace_with_ids":
            return value
    return ""


def preview_url(url: str | None) -> str | None:
    """Ask CivitAI's image CDN for a small still frame, even for video previews."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "image.civitai.com":
        return None
    parts = parsed.path.split("/")
    # /<key>/<uuid>/<params>/<name> or /<key>/<uuid>/<name>
    if len(parts) == 5:
        parts[3] = PREVIEW_PARAMS
    elif len(parts) == 4:
        parts.insert(3, PREVIEW_PARAMS)
    else:
        return None
    # Keep the original filename: the CDN serves a still JPEG for an .mp4 name
    # with anim=false, but the full video when the extension is changed.
    return f"https://image.civitai.com{'/'.join(parts)}"


def civitai_media_url(url: str | None, params: str) -> str | None:
    """Rewrite a CivitAI image/video URL to the given CDN size parameters."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "image.civitai.com":
        return None
    parts = parsed.path.split("/")
    if len(parts) == 5:
        parts[3] = params
    elif len(parts) == 4:
        parts.insert(3, params)
    else:
        return None
    return f"https://image.civitai.com{'/'.join(parts)}"


def gallery(images: list | None, limit: int = MAX_GALLERY_ITEMS) -> list[dict]:
    """Small images and muted video loops for the details window, least explicit
    first (the same order the preview uses)."""
    ranked = sorted(
        (image for image in images or [] if isinstance(image, dict)),
        key=lambda image: image.get("nsfwLevel") or 0,
    )
    media = []
    for image in ranked:
        url = image.get("url")
        poster = civitai_media_url(url, PREVIEW_PARAMS)
        if not poster:
            continue
        if image.get("type") == "video":
            src = civitai_media_url(url, "width=450,optimized=true")
            media.append({"type": "video", "src": src, "poster": poster})
        else:
            media.append({"type": "image", "src": civitai_media_url(url, "width=450")})
        if len(media) >= limit:
            break
    return media


TRAINING_KEYS = {
    # kohya-ss / sd-scripts
    "ss_base_model_version": "Base model",
    "ss_network_module": "Network",
    "ss_network_dim": "Rank",
    "ss_network_alpha": "Alpha",
    "ss_resolution": "Resolution",
    "ss_num_epochs": "Epochs",
    "ss_steps": "Steps",
    "ss_output_name": "Output name",
    # ModelSpec / ai-toolkit and others
    "modelspec.title": "Title",
    "modelspec.architecture": "Architecture",
    "modelspec.trigger_phrase": "Trigger phrase",
    "modelspec.description": "Description",
    "software": "Trained with",
}


def training_metadata(path: Path) -> dict:
    """Readable training facts from a safetensors __metadata__ block, if any."""
    if path.suffix.lower() != ".safetensors":
        return {}
    try:
        with path.open("rb") as handle:
            length = header_length(handle.read(8))
            if length > MAX_DETAILS_HEADER:
                return {}
            header = parse_safetensors_header(
                struct.pack("<Q", length) + handle.read(length)
            )
    except (OSError, UserError):
        return {}
    raw = header.get("__metadata__")
    if not isinstance(raw, dict):
        return {}
    facts = []
    for key, label in TRAINING_KEYS.items():
        value = raw.get(key)
        if isinstance(value, str) and value.strip() and value.strip() != "None":
            facts.append({"label": label, "value": value.strip()[:300]})
    tags: dict[str, int] = {}
    try:
        frequency = json.loads(raw.get("ss_tag_frequency") or "{}")
        for bucket in frequency.values() if isinstance(frequency, dict) else []:
            for tag, count in (bucket or {}).items():
                if isinstance(count, int):
                    tags[str(tag).strip()] = tags.get(str(tag).strip(), 0) + count
    except ValueError:
        pass
    top = [tag for tag, _ in sorted(tags.items(), key=lambda kv: -kv[1]) if tag][:20]
    return {"facts": facts, "tags": top} if facts or top else {}


def trigger_phrase(path: Path) -> str | None:
    """The trigger phrase a trainer stored in the file, for LoRAs not on CivitAI."""
    for fact in training_metadata(path).get("facts", []):
        if fact["label"] == "Trigger phrase":
            return fact["value"]
    return None


def first_preview(images: list | None) -> str | None:
    """Pick the image CivitAI rates least explicit, keeping its order on ties."""
    ranked = sorted(
        (image for image in images or [] if isinstance(image, dict)),
        key=lambda image: image.get("nsfwLevel") or 0,
    )
    for image in ranked:
        candidate = preview_url((image or {}).get("url"))
        if candidate:
            return candidate
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(dwa.HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def parse_safetensors_header(prefix: bytes) -> dict:
    """Return the JSON header of a safetensors file from its first bytes."""
    if len(prefix) < 8:
        raise UserError("The file is too short to be a safetensors file.")
    (length,) = struct.unpack("<Q", prefix[:8])
    if length < 2 or length > MAX_SAFETENSORS_HEADER:
        raise UserError("This is not a valid safetensors file (bad header size).")
    if len(prefix) < 8 + length:
        raise UserError("The safetensors header is incomplete.")
    try:
        header = json.loads(prefix[8 : 8 + length].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UserError("This is not a valid safetensors file (bad header).") from exc
    if not isinstance(header, dict):
        raise UserError("This is not a valid safetensors file (bad header).")
    return header


def header_length(prefix: bytes) -> int:
    if len(prefix) < 8:
        raise UserError("The file is too short to be a safetensors file.")
    (length,) = struct.unpack("<Q", prefix[:8])
    if length < 2 or length > MAX_SAFETENSORS_HEADER:
        raise UserError("This is not a valid safetensors file (bad header size).")
    return length


def validate_safetensors_file(path: Path) -> dict:
    """Check the header and that every tensor lies inside the file."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        length = header_length(handle.read(8))
        header = parse_safetensors_header(
            struct.pack("<Q", length) + handle.read(length)
        )
    data_size = size - 8 - length
    for name, info in header.items():
        if name == "__metadata__":
            continue
        offsets = (info or {}).get("data_offsets") if isinstance(info, dict) else None
        if (
            not isinstance(offsets, list)
            or len(offsets) != 2
            or not all(isinstance(v, int) for v in offsets)
            or not 0 <= offsets[0] <= offsets[1] <= data_size
        ):
            raise UserError(
                "The downloaded file is truncated or not a valid safetensors file."
            )
    return header


def looks_like_lora(header: dict) -> bool:
    keys = [key.lower() for key in header if key != "__metadata__"]
    return any(hint in key for key in keys for hint in LORA_KEY_HINTS)


def safe_filename(name: str) -> str:
    name = unquote(name or "").strip()
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    try:
        cleaned = dwa.CivitAIDownloader._validated_filename(name)
    except dwa.DownloaderError as exc:
        raise UserError(f"Unusable filename: {exc}") from exc
    if Path(cleaned).suffix.lower() != ".safetensors":
        raise UserError("Only .safetensors files can be saved here.")
    return cleaned


def filename_from_disposition(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", value, re.IGNORECASE)
    if match:
        return unquote(match.group(1).strip().strip('"'))
    match = re.search(r'filename\s*=\s*"([^"]+)"', value, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(r"filename\s*=\s*([^;]+)", value, re.IGNORECASE)
    return match.group(1).strip() if match else None


# ---------------------------------------------------------------------------
# Outbound fetches for arbitrary links: HTTPS only, public addresses only
# ---------------------------------------------------------------------------


def _host_is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise UserError(f"Could not resolve {host}.") from None
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            return False
    return True


def check_public_https(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise UserError("Only https:// links are supported.")
    if parsed.username or parsed.password:
        raise UserError("Links with embedded credentials are not supported.")
    if not _host_is_public(parsed.hostname):
        raise UserError("That link points at a private network address.")


def normalize_direct_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host in HF_HOSTS and "/blob/" in parsed.path:
        url = parsed._replace(
            path=parsed.path.replace("/blob/", "/resolve/", 1)
        ).geturl()
    return url


def is_huggingface(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return host in HF_HOSTS


def open_public(
    session: requests.Session, url: str, headers: dict | None = None
) -> requests.Response:
    """GET with manual redirects so every hop is checked before it is fetched."""
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        check_public_https(current)
        hop_headers = dict(headers or {})
        if hf_token and is_huggingface(current):
            hop_headers["Authorization"] = f"Bearer {hf_token}"
        response = session.get(
            current,
            headers=hop_headers,
            stream=True,
            allow_redirects=False,
            timeout=dwa.HTTP_TIMEOUT,
        )
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise UserError("The server redirected without a destination.")
            current = urljoin(current, location)
            continue
        if response.status_code in {401, 403}:
            response.close()
            hint = (
                " Set HF_TOKEN on the pod for gated or private Hugging Face repos."
                if is_huggingface(url)
                else " The link may have expired."
            )
            raise UserError(
                f"The server refused access (HTTP {response.status_code}).{hint}"
            )
        if response.status_code == 404:
            response.close()
            raise UserError("Nothing was found at that link (HTTP 404).")
        if response.status_code not in {200, 206}:
            response.close()
            raise UserError(f"The server answered HTTP {response.status_code}.")
        return response
    raise UserError("Too many redirects.")


def read_prefix(session: requests.Session, url: str, length: int) -> bytes:
    response = open_public(session, url, {"Range": f"bytes=0-{length - 1}"})
    try:
        data = b""
        for chunk in response.iter_content(chunk_size=min(length, 65536)):
            data += chunk
            if len(data) >= length:
                break
        return data[:length]
    finally:
        response.close()


def total_size(response: requests.Response) -> int | None:
    content_range = response.headers.get("Content-Range", "")
    match = re.search(r"/(\d+)$", content_range)
    if match:
        return int(match.group(1))
    if response.status_code == 200:
        length = response.headers.get("Content-Length")
        if length and length.isdigit():
            return int(length)
    return None


# ---------------------------------------------------------------------------
# Library index: file -> sha256 -> CivitAI metadata, kept on the volume
# ---------------------------------------------------------------------------


class Library:
    def __init__(self, loras_dir: Path, session: requests.Session, token_fn):
        self.root = loras_dir
        self.state_dir = loras_dir / STATE_DIR_NAME
        self.index_path = self.state_dir / "index.json"
        self.meta_dir = self.state_dir / "meta"
        self.session = session
        self.token_fn = token_fn
        self.lock = threading.RLock()
        self.index: dict[str, dict] = {}
        self.wake = threading.Event()
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.index = {k: v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.index = {}

    def _save(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.index, indent=1), encoding="utf-8")
        os.replace(tmp, self.index_path)

    def _meta_path(self, sha: str) -> Path:
        if not re.fullmatch(r"[A-F0-9]{64}", sha):
            raise ValueError("invalid sha256")
        return self.meta_dir / f"{sha}.json"

    def read_meta(self, sha: str | None) -> dict | None:
        if not sha:
            return None
        try:
            return json.loads(self._meta_path(sha).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def write_meta(self, sha: str, meta: dict) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        path = self._meta_path(sha)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta), encoding="utf-8")
        os.replace(tmp, path)

    # -- paths -------------------------------------------------------------
    def resolve_rel(self, rel: str) -> Path:
        candidate = (self.root / rel).resolve()
        root = self.root.resolve()
        parts = Path(rel).parts
        if (
            root not in candidate.parents
            or any(part.startswith(".") for part in parts)
            or candidate.suffix.lower() not in LORA_EXTENSIONS
        ):
            raise UserError("That is not a LoRA file in the LoRA folder.")
        if (self.root / rel).is_symlink() or not candidate.is_file():
            raise UserError("That file no longer exists.", HTTPStatus.NOT_FOUND)
        return candidate

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def scan_files(self) -> list[Path]:
        found: list[Path] = []
        root = self.root.resolve()
        if not root.is_dir():
            return found
        for current, dirs, files in os.walk(root, followlinks=False):
            depth = len(Path(current).relative_to(root).parts)
            dirs[:] = [
                d for d in dirs if not d.startswith(".") and depth < MAX_SCAN_DEPTH
            ]
            for name in files:
                path = Path(current) / name
                if (
                    name.startswith(".")
                    or path.suffix.lower() not in LORA_EXTENSIONS
                    or path.is_symlink()
                ):
                    continue
                found.append(path)
                if len(found) >= MAX_SCAN_FILES:
                    return found
        return found

    # -- recording ---------------------------------------------------------
    def record(
        self, path: Path, sha: str | None = None, origin: dict | None = None
    ) -> None:
        stat = path.stat()
        with self.lock:
            entry = {
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "sha256": sha,
                "origin": origin or {},
                "lookup": "pending",
            }
            if sha and self.read_meta(sha) is not None:
                entry["lookup"] = "done"
            self.index[self.rel(path)] = entry
            self._save()
        self.wake.set()

    def known_hashes(self) -> set[str]:
        with self.lock:
            return {e["sha256"] for e in self.index.values() if e.get("sha256")}

    def delete(self, rel: str) -> None:
        path = self.resolve_rel(rel)
        key = self.rel(path)
        path.unlink()
        with self.lock:
            self.index.pop(key, None)
            self._save()
        log("deleted", path=key)

    # -- listing -----------------------------------------------------------
    def list(self) -> dict:
        files = self.scan_files()
        items = []
        changed = False
        with self.lock:
            seen = set()
            for path in files:
                try:
                    stat = path.stat()
                except OSError:
                    continue
                rel = self.rel(path)
                seen.add(rel)
                entry = self.index.get(rel)
                if (
                    entry is None
                    or entry.get("size") != stat.st_size
                    or entry.get("mtime_ns") != stat.st_mtime_ns
                ):
                    entry = {
                        "size": stat.st_size,
                        "mtime_ns": stat.st_mtime_ns,
                        "sha256": None,
                        "origin": (entry or {}).get("origin", {}),
                        "lookup": "pending",
                    }
                    self.index[rel] = entry
                    changed = True
                if "trigger" not in entry:
                    # Read once per file version (the entry resets when the
                    # file changes): a trainer's trigger phrase, if it set one.
                    entry["trigger"] = trigger_phrase(path)
                    changed = True
                meta = self.read_meta(entry.get("sha256"))
                items.append(self._item(rel, entry, meta))
            for rel in list(self.index):
                if rel not in seen:
                    del self.index[rel]
                    changed = True
            if changed:
                self._save()
        if any(item["pending"] for item in items):
            self.wake.set()
        items.sort(key=lambda item: item["mtime"], reverse=True)
        return {
            "items": items,
            "count": len(items),
            "bytes": sum(item["size"] for item in items),
        }

    @staticmethod
    def _item(rel: str, entry: dict, meta: dict | None) -> dict:
        origin = entry.get("origin") or {}
        found = bool(meta and meta.get("found"))
        return {
            "path": rel,
            "filename": Path(rel).name,
            "size": entry.get("size", 0),
            "mtime": entry.get("mtime_ns", 0),
            "pending": entry.get("lookup") == "pending",
            "lookupError": entry.get("lookup") == "error",
            "trigger": entry.get("trigger"),
            "source": "civitai" if found else origin.get("source", "local"),
            "host": origin.get("host"),
            "civitai": (
                {
                    key: meta.get(key)
                    for key in (
                        "modelId",
                        "versionId",
                        "modelName",
                        "versionName",
                        "baseModel",
                        "trainedWords",
                        "preview",
                    )
                }
                if found
                else None
            ),
        }

    # -- details window ----------------------------------------------------
    def details(self, rel: str) -> dict:
        """Everything the "See more" window shows for one file. CivitAI extras
        (gallery, descriptions) are fetched once and cached beside the meta."""
        path = self.resolve_rel(rel)
        key = self.rel(path)
        with self.lock:
            entry = dict(self.index.get(key) or {})
        meta = self.read_meta(entry.get("sha256"))
        item = self._item(key, entry, meta) if entry else None
        result = {
            "file": {
                "path": key,
                "filename": path.name,
                "size": path.stat().st_size,
                "source": (item or {}).get("source", "local"),
                "host": (item or {}).get("host"),
            },
            "civitai": (item or {}).get("civitai"),
            "training": training_metadata(path),
            "extras": None,
            "extrasError": None,
        }
        sha = entry.get("sha256")
        if result["civitai"] and sha:
            try:
                result["extras"] = self.civitai_extras(sha, meta)
            except (requests.RequestException, ValueError, TypeError) as exc:
                log("details-failed", path=key, message=exc)
                result["extrasError"] = "Couldn't load details from CivitAI. Try again."
        return result

    def civitai_extras(self, sha: str, meta: dict) -> dict:
        cache = self.meta_dir / f"{sha}.details.json"
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        token = self.token_fn()
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        def fetch(path: str) -> dict:
            response = self.session.get(
                f"{dwa.CIVITAI_API_BASE}/v1/{path}",
                headers=headers,
                timeout=dwa.HTTP_TIMEOUT,
            )
            try:
                response.raise_for_status()
                data = response.json()
            finally:
                response.close()
            if not isinstance(data, dict):
                raise TypeError("unexpected CivitAI response")
            return data

        version = fetch(f"model-versions/{int(meta['versionId'])}")
        model = fetch(f"models/{int(meta['modelId'])}")
        extras = {
            "media": gallery(version.get("images")),
            "versionDescription": str(version.get("description") or "")[
                :MAX_DESCRIPTION_CHARS
            ],
            "description": str(model.get("description") or "")[:MAX_DESCRIPTION_CHARS],
            "creator": (model.get("creator") or {}).get("username"),
            "downloads": (model.get("stats") or {}).get("downloadCount"),
        }
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(extras), encoding="utf-8")
        os.replace(tmp, cache)
        return extras

    # -- background enrichment ---------------------------------------------
    def enrich_forever(self) -> None:
        while True:
            self.wake.wait(timeout=LOOKUP_RETRY_SECONDS)
            self.wake.clear()
            try:
                self.enrich_pending()
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                log("enrich-error", message=exc)

    def enrich_pending(self) -> None:
        with self.lock:
            todo = [
                rel
                for rel, entry in self.index.items()
                if entry.get("lookup") in {"pending", "error"}
            ]
        for rel in todo:
            self.enrich_one(rel)

    def enrich_one(self, rel: str) -> None:
        with self.lock:
            entry = dict(self.index.get(rel) or {})
        if not entry:
            return
        sha = entry.get("sha256")
        if not sha:
            path = self.root / rel
            try:
                sha = sha256_file(path)
            except OSError as exc:
                log("hash-failed", path=rel, message=exc)
                with self.lock:
                    current = self.index.get(rel)
                    if current:
                        current["lookup"] = "error"
                        self._save()
                return
        status = "done"
        if self.read_meta(sha) is None:
            try:
                self.write_meta(sha, self.lookup_hash(sha))
            except (requests.RequestException, ValueError) as exc:
                log("lookup-failed", path=rel, message=exc)
                status = "error"
        with self.lock:
            current = self.index.get(rel)
            if current and current.get("size") == entry.get("size"):
                current["sha256"] = sha
                current["lookup"] = status
                self._save()

    def lookup_hash(self, sha: str) -> dict:
        token = self.token_fn()
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.session.get(
            f"{dwa.CIVITAI_API_BASE}/v1/model-versions/by-hash/{sha}",
            headers=headers,
            timeout=dwa.HTTP_TIMEOUT,
        )
        try:
            if response.status_code == 404:
                return {"found": False}
            response.raise_for_status()
            data = response.json()
        finally:
            response.close()
        if not isinstance(data, dict) or not data.get("id"):
            return {"found": False}
        return version_meta(data, (data.get("model") or {}).get("name"))


def preferred_file(files: list[dict]) -> dict:
    """The file to tick by default: CivitAI's primary, then safetensors, then
    the first. Same order as CivitAIDownloader._select_version_file."""
    for test in (
        lambda f: f.get("primary"),
        lambda f: f.get("format") == "SafeTensor",
        lambda f: True,
    ):
        for item in files:
            if test(item):
                return item
    raise UserError("This version has no downloadable files.")


def version_meta(version: dict, model_name: str | None) -> dict:
    return {
        "found": True,
        "modelId": version.get("modelId"),
        "versionId": version.get("id"),
        "modelName": model_name or (version.get("model") or {}).get("name"),
        "versionName": version.get("name"),
        "baseModel": version.get("baseModel"),
        "trainedWords": [
            str(word) for word in (version.get("trainedWords") or []) if word
        ][:12],
        "preview": first_preview(version.get("images")),
    }


# ---------------------------------------------------------------------------
# Download jobs
# ---------------------------------------------------------------------------


@dataclass
class Job:
    id: str
    kind: str
    filename: str
    request: dict
    status: str = "queued"
    bytes_done: int = 0
    bytes_total: int | None = None
    speed: float = 0.0
    error: str | None = None
    note: str | None = None
    created: float = field(default_factory=time.time)

    def public(self) -> dict:
        data = asdict(self)
        data.pop("request")
        return data


class Manager:
    def __init__(self, loras_dir: Path):
        self.loras_dir = loras_dir
        self.session = dwa.build_http_session()
        self.session_token = ""  # nosec B105
        self.token_lock = threading.Lock()
        self.library = Library(loras_dir, self.session, self.token)
        self.jobs: dict[str, Job] = {}
        self.jobs_lock = threading.Lock()
        self.queue: queue.Queue[str] = queue.Queue()

    # -- token -------------------------------------------------------------
    def token(self) -> str:
        with self.token_lock:
            return self.session_token or env_token()

    def token_source(self) -> str:
        with self.token_lock:
            if self.session_token:
                return "session"
        return "env" if env_token() else "none"

    def set_token(self, value: str) -> None:
        value = (value or "").strip()
        if value and (len(value) > 256 or not re.fullmatch(r"[\x21-\x7e]+", value)):
            raise UserError("That does not look like a CivitAI API token.")
        with self.token_lock:
            self.session_token = value

    # -- resolve -----------------------------------------------------------
    def resolve(self, link: str) -> dict:
        link = (link or "").strip()
        if not link:
            raise UserError("Paste a CivitAI, Hugging Face, or .safetensors link.")
        if len(link) > 4096:
            raise UserError("That link is too long.")
        try:
            reference = dwa.parse_civitai_reference(link)
        except dwa.IdentifierError as exc:
            parsed = urlparse(link)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if host in dwa.CIVITAI_HOSTS or not parsed.scheme:
                raise UserError(str(exc)) from exc
            return self.resolve_direct(link)
        return self.resolve_civitai(reference)

    def _civitai(self) -> dwa.CivitAIDownloader:
        return dwa.CivitAIDownloader(
            self.token(),
            self.loras_dir,
            logger=dwa.StructuredLogger(io.StringIO()),
            session=self.session,
        )

    def resolve_civitai(self, reference: dwa.CivitAIReference) -> dict:
        civitai = self._civitai()
        try:
            version_data = None
            model_id = reference.model_id
            if reference.kind in {"version", "air"}:
                # Always ask CivitAI which model owns the version, so an AIR or
                # URL whose model and version disagree is caught, not guessed.
                version_data = civitai._fetch_version(reference.version_id)
                if version_data is None:
                    raise UserError("CivitAI could not find that model version.")
                owner = str(version_data.get("modelId") or "")
                if model_id and owner and owner != model_id:
                    raise UserError(
                        f"Version {reference.version_id} belongs to model {owner}, "
                        f"not model {model_id}. Check the link or AIR."
                    )
                model_id = owner or model_id
            elif reference.kind == "auto":
                version_data = civitai._fetch_version(reference.version_id)
                model_guess = civitai._fetch_model(reference.version_id)
                if version_data and model_guess:
                    raise UserError(
                        f"{reference.version_id} is both a model ID and a version "
                        f"ID. Paste model:{reference.version_id} or "
                        f"version:{reference.version_id}, or the full CivitAI link."
                    )
                if version_data:
                    model_id = str(version_data.get("modelId") or "")
                elif model_guess:
                    model_id = reference.version_id
                    reference = dwa.CivitAIReference(
                        reference.original, "model", model_id=model_id
                    )
                else:
                    raise UserError("CivitAI has no model or version with that ID.")
                if version_data:
                    reference = dwa.CivitAIReference(
                        reference.original,
                        "version",
                        model_id=model_id,
                        version_id=reference.version_id,
                    )
            model = civitai._fetch_model(model_id) if model_id else None
        except dwa.DownloaderError as exc:
            raise UserError(human_error(exc)) from exc
        if model is None:
            raise UserError("CivitAI could not find that model.")
        if str(model.get("type", "")).upper() not in LORA_MODEL_TYPES:
            raise UserError(
                f"This is a {model.get('type', 'non-LoRA')} model. LoRA Manager "
                "only downloads LoRAs."
            )

        known = self.library.known_hashes()
        versions = []
        for version in model.get("modelVersions") or []:
            files = []
            for item in version.get("files") or []:
                if item.get("type") not in {"Model", None}:
                    continue
                metadata = item.get("metadata") or {}
                sha = str((item.get("hashes") or {}).get("SHA256") or "").upper()
                files.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "sizeBytes": round(float(item.get("sizeKB") or 0) * 1024),
                        "format": metadata.get("format"),
                        "fp": metadata.get("fp"),
                        "size": metadata.get("size"),
                        "primary": bool(item.get("primary")),
                        "downloaded": bool(sha and sha in known),
                    }
                )
            if files:
                versions.append(
                    {
                        "id": version.get("id"),
                        "name": version.get("name"),
                        "baseModel": version.get("baseModel"),
                        "publishedAt": version.get("publishedAt")
                        or version.get("createdAt"),
                        "files": files,
                        "preview": first_preview(version.get("images")),
                    }
                )
        if not versions:
            raise UserError("This model has no downloadable files.")

        selected_version = next(
            (v for v in versions if str(v["id"]) == str(reference.version_id)),
            None,
        )
        if reference.version_id and selected_version is None:
            raise UserError("That version is not available for download.")
        version_pinned = selected_version is not None
        selected_version = selected_version or versions[0]
        files = selected_version["files"]
        if reference.file_id:
            chosen = [f for f in files if str(f["id"]) == str(reference.file_id)]
            if not chosen:
                raise UserError("That file does not belong to this version.")
        elif len(files) == 1:
            chosen = files
        else:
            chosen = [
                preferred_file([f for f in files if not f["downloaded"]] or files)
            ]
        single_version = len(versions) == 1
        auto = bool(
            reference.file_id
            or (len(files) == 1 and (version_pinned or single_version))
        )
        creator = (model.get("creator") or {}).get("username")
        return {
            "kind": "civitai",
            "model": {
                "id": model.get("id"),
                "name": model.get("name"),
                "type": model.get("type"),
                "creator": creator,
                "downloads": (model.get("stats") or {}).get("downloadCount"),
            },
            "versions": versions,
            "selectedVersionId": selected_version["id"],
            "selectedFileIds": [f["id"] for f in chosen],
            "autoStart": auto,
        }

    def resolve_direct(self, link: str) -> dict:
        url = normalize_direct_url(link)
        check_public_https(url)
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        response = open_public(self.session, url, {"Range": "bytes=0-7"})
        try:
            size = total_size(response)
            disposition = response.headers.get("Content-Disposition")
            prefix = b""
            for chunk in response.iter_content(chunk_size=8):
                prefix += chunk
                if len(prefix) >= 8:
                    break
        finally:
            response.close()
        name = filename_from_disposition(disposition) or parsed.path
        if not name.lower().endswith(".safetensors"):
            raise UserError(
                "That link is not a .safetensors file. Paste a direct file link "
                "(on Hugging Face, open the file and copy its URL)."
            )
        filename = safe_filename(name)
        length = header_length(prefix[:8])
        header = parse_safetensors_header(read_prefix(self.session, url, 8 + length))
        tensors = sum(1 for key in header if key != "__metadata__")
        exists = (self.loras_dir / filename).exists()
        return {
            "kind": "direct",
            "source": "huggingface" if host in HF_HOSTS else "link",
            "host": host,
            "url": url,
            "filename": filename,
            "sizeBytes": size,
            "tensors": tensors,
            "looksLikeLora": looks_like_lora(header),
            "exists": exists,
        }

    # -- queueing ----------------------------------------------------------
    def enqueue(self, body: dict) -> list[dict]:
        kind = body.get("kind")
        jobs: list[Job] = []
        if kind == "civitai":
            model_id = str(body.get("modelId") or "")
            version_id = str(body.get("versionId") or "")
            files = body.get("files") or []
            if not re.fullmatch(r"[1-9]\d*", model_id) or not re.fullmatch(
                r"[1-9]\d*", version_id
            ):
                raise UserError("Missing model or version.")
            if not isinstance(files, list) or not files or len(files) > 20:
                raise UserError("Pick at least one file.")
            for item in files:
                file_id = str((item or {}).get("id") or "")
                if not re.fullmatch(r"[1-9]\d*", file_id):
                    raise UserError("Invalid file selection.")
                jobs.append(
                    Job(
                        id=secrets.token_hex(6),
                        kind="civitai",
                        filename=str(item.get("name") or f"file {file_id}")[:240],
                        bytes_total=int(item.get("sizeBytes") or 0) or None,
                        request={
                            "kind": "civitai",
                            "modelId": model_id,
                            "versionId": version_id,
                            "fileId": file_id,
                        },
                    )
                )
        elif kind == "direct":
            url = normalize_direct_url(str(body.get("url") or ""))
            check_public_https(url)
            filename = safe_filename(str(body.get("filename") or ""))
            jobs.append(
                Job(
                    id=secrets.token_hex(6),
                    kind="direct",
                    filename=filename,
                    bytes_total=body.get("sizeBytes")
                    if isinstance(body.get("sizeBytes"), int)
                    else None,
                    request={"kind": "direct", "url": url, "filename": filename},
                )
            )
        else:
            raise UserError("Unknown download type.")
        with self.jobs_lock:
            active = sum(
                1 for j in self.jobs.values() if j.status in {"queued", "running"}
            )
            if active + len(jobs) > MAX_ACTIVE_JOBS:
                raise UserError(
                    f"Too many downloads waiting ({active}). Let some finish first.",
                    HTTPStatus.TOO_MANY_REQUESTS,
                )
            for job in jobs:
                self.jobs[job.id] = job
            self._trim()
        for job in jobs:
            self.queue.put(job.id)
            log("queued", kind=job.kind, name=job.filename)
        return [job.public() for job in jobs]

    def retry(self, job_id: str) -> list[dict]:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "failed":
                raise UserError("Only failed downloads can be retried.")
            job.status, job.error, job.bytes_done, job.speed = "queued", None, 0, 0.0
        self.queue.put(job.id)
        return [job.public()]

    def _trim(self) -> None:
        finished = [
            j
            for j in sorted(self.jobs.values(), key=lambda j: j.created)
            if j.status in {"done", "failed"}
        ]
        while len(self.jobs) > MAX_JOBS_KEPT and finished:
            self.jobs.pop(finished.pop(0).id, None)

    def list_jobs(self) -> list[dict]:
        with self.jobs_lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
            return [job.public() for job in jobs]

    def work_forever(self) -> None:
        while True:
            job_id = self.queue.get()
            with self.jobs_lock:
                job = self.jobs.get(job_id)
            if job is None:
                continue
            job.status = "running"
            try:
                if job.kind == "civitai":
                    self.run_civitai(job)
                else:
                    self.run_direct(job)
                job.status = "done"
                if job.bytes_total:
                    job.bytes_done = job.bytes_total
                log("ready", name=job.filename, note=job.note or "")
            except UserError as exc:
                job.status, job.error = "failed", str(exc)
            except dwa.DownloaderError as exc:
                job.status, job.error = "failed", human_error(exc)
            except requests.RequestException as exc:
                job.status, job.error = "failed", human_error(exc)
            except Exception as exc:  # noqa: BLE001 - one bad job must not stop the queue
                job.status, job.error = "failed", human_error(exc)
            job.speed = 0.0
            if job.status == "failed":
                log("failed", name=job.filename, message=job.error or "")

    # -- civitai -----------------------------------------------------------
    def run_civitai(self, job: Job) -> None:
        request = job.request
        air = f"civitai:{request['modelId']}@{request['versionId']}+{request['fileId']}"
        civitai = self._civitai()
        resource = civitai.resolve_identifier(air)
        job.filename = resource.filename
        job.bytes_total = resource.size_bytes
        self._require_space(resource.size_bytes)
        done = threading.Event()
        watcher = threading.Thread(
            target=self._watch_staging,
            args=(job, resource.file_id, done),
            daemon=True,
        )
        watcher.start()
        try:
            outcome = civitai._download_resource(resource)
        finally:
            done.set()
            watcher.join(timeout=2)
        if outcome.status == "cached":
            job.note = "Already downloaded"
        for artifact in outcome.artifacts:
            sha = (
                outcome.sha256
                if artifact == outcome.path and len(outcome.artifacts) == 1
                else None
            )
            if artifact.suffix.lower() in LORA_EXTENSIONS:
                self.library.record(artifact, sha, {"source": "civitai"})

    def _watch_staging(self, job: Job, file_id: str, done: threading.Event) -> None:
        last_bytes, last_time = 0, time.monotonic()
        pattern = f".civitai-{file_id}-*.part"
        while not done.wait(1.0):
            parts = list(self.loras_dir.glob(pattern))
            if not parts:
                continue
            try:
                stat = parts[0].stat()
            except OSError:
                continue
            # aria2 writes several segments into a sparse file; allocated blocks
            # track real progress better than the apparent size.
            current = min(stat.st_blocks * 512, stat.st_size)
            if job.bytes_total:
                current = min(current, job.bytes_total)
            now = time.monotonic()
            if now > last_time:
                job.speed = max(0.0, (current - last_bytes) / (now - last_time))
            job.bytes_done, last_bytes, last_time = current, current, now

    # -- direct ------------------------------------------------------------
    def run_direct(self, job: Job) -> None:
        url = job.request["url"]
        filename = safe_filename(job.request["filename"])
        # One staging file per exact link and target name, so two files served
        # from the same path (different query) never share a partial.
        key = hashlib.sha256(f"{url}\0{filename}".encode()).hexdigest()[:16]
        staging = self.loras_dir / f".lora-manager-{key}.part"
        validator_path = self.loras_dir / f".lora-manager-{key}.validator"
        self.loras_dir.mkdir(parents=True, exist_ok=True)
        if staging.is_symlink() or validator_path.is_symlink():
            raise UserError("Unsafe staging file.")

        offset = staging.stat().st_size if staging.exists() else 0
        validator = ""
        if offset:
            try:
                validator = validator_path.read_text(encoding="utf-8").strip()
            except OSError:
                validator = ""
            if not validator:
                offset = 0  # nothing proves the server still has the same file
        headers = {}
        if offset:
            # If-Range: the server sends the rest only if the file is unchanged,
            # otherwise the whole file (200), and we start over.
            headers = {"Range": f"bytes={offset}-", "If-Range": validator}
        try:
            response = open_public(self.session, url, headers)
        except UserError as exc:
            if not offset or "HTTP 416" not in str(exc):
                raise
            # The partial is larger than the file now is: discard and restart.
            offset = 0
            response = open_public(self.session, url, {})
        try:
            if offset and response.status_code != 206:
                offset = 0  # file changed or range ignored; start over
            size = total_size(response)
            if size is not None and offset > size:
                offset = 0
                response.close()
                response = open_public(self.session, url, {})
                size = total_size(response)
            etag = response.headers.get("ETag") or ""
            # If-Range needs a strong ETag; otherwise use Last-Modified.
            new_validator = (
                etag
                if etag and not etag.startswith("W/")
                else response.headers.get("Last-Modified")
            )
            if new_validator:
                validator_path.write_text(new_validator, encoding="utf-8")
            else:
                validator_path.unlink(missing_ok=True)
            job.bytes_total = size or job.bytes_total
            if size:
                self._require_space(size - offset)
            mode = "ab" if offset else "wb"
            job.bytes_done = offset
            window_bytes, window_start = 0, time.monotonic()
            with staging.open(mode) as handle:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    job.bytes_done += len(chunk)
                    window_bytes += len(chunk)
                    elapsed = time.monotonic() - window_start
                    if elapsed >= 1.0:
                        job.speed = window_bytes / elapsed
                        window_bytes, window_start = 0, time.monotonic()
        finally:
            response.close()

        actual = staging.stat().st_size
        if size and actual > size:
            staging.unlink(missing_ok=True)
            validator_path.unlink(missing_ok=True)
            raise UserError(
                "The download came out larger than expected. Retry to start over."
            )
        if size and actual < size:
            raise UserError(
                f"Download stopped early ({actual} of {size} bytes). Retry to resume."
            )
        validator_path.unlink(missing_ok=True)
        try:
            header = validate_safetensors_file(staging)
        except UserError:
            staging.unlink(missing_ok=True)
            raise
        sha = sha256_file(staging)
        target = self.loras_dir / filename
        if target.exists():
            if not target.is_symlink() and sha256_file(target) == sha:
                staging.unlink()
                job.note = "Already downloaded"
                self.library.record(target, sha, self._origin(url))
                return
            stem, suffix = target.stem, target.suffix
            counter = 1
            while target.exists() or target.is_symlink():
                target = self.loras_dir / f"{stem}_{counter}{suffix}"
                counter += 1
            job.filename = target.name
        os.replace(staging, target)
        if not looks_like_lora(header):
            job.note = "Saved, but it does not look like a LoRA"
        self.library.record(target, sha, self._origin(url))

    def _require_space(self, needed: int) -> None:
        free = shutil.disk_usage(self.loras_dir).free
        if free < max(0, needed) + FREE_SPACE_HEADROOM:
            raise UserError(
                "Not enough disk space: the pod keeps at least 1 GB free after "
                "each download."
            )

    @staticmethod
    def _origin(url: str) -> dict:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return {"source": "huggingface" if host in HF_HOSTS else "link", "host": host}

    def status(self) -> dict:
        return {
            "token": self.token_source(),
            "lorasDir": str(self.loras_dir),
            "comfyUrl": os.environ.get("LORA_MANAGER_COMFY_URL", ""),
        }


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    manager: Manager
    server_version = "LoRAManager/1"

    def log_message(self, format: str, *args) -> None:
        return  # keep the pod log quiet; jobs log their own one-liners

    # -- responses ---------------------------------------------------------
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: object, status: int = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json")

    def _error(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._json({"error": message}, status)

    def _body(self) -> dict:
        # Cross-site protection that works behind RunPod's proxy (which may
        # forward a Host different from the browser's Origin):
        # 1. Browsers label every request with Sec-Fetch-Site. Only the page
        #    itself ("same-origin") may write. "same-site" is refused too, since
        #    other pods share the proxy.runpod.net domain.
        # 2. The media type must be exactly application/json. Browsers send
        #    that cross-site only after a CORS preflight, which this server
        #    never answers. A substring check is not enough:
        #    "text/plain; x=application/json" needs no preflight.
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site and fetch_site not in {"same-origin", "none"}:
            raise UserError("Cross-site request refused.", HTTPStatus.FORBIDDEN)
        media_type = (self.headers.get("Content-Type") or "").split(";", 1)[0]
        if media_type.strip().lower() != "application/json":
            raise UserError("Expected JSON.", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        raw_length = (self.headers.get("Content-Length") or "0").strip()
        if not raw_length.isdigit():
            raise UserError("Invalid Content-Length.")
        length = int(raw_length)
        if length > MAX_REQUEST_BYTES:
            raise UserError("Request too large.", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError as exc:
            raise UserError("Invalid JSON.") from exc
        if not isinstance(data, dict):
            raise UserError("Invalid JSON.")
        return data

    # -- routing -----------------------------------------------------------
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        manager = self.manager
        try:
            if method == "GET" and path == "/api/status":
                return self._json(manager.status())
            if method == "GET" and path == "/api/downloads":
                return self._json({"jobs": manager.list_jobs()})
            if method == "GET" and path == "/api/loras":
                return self._json(manager.library.list())
            if method == "GET" and path == "/api/loras/details":
                rel = (parse_qs(parsed.query).get("path") or [""])[0]
                return self._json(manager.library.details(rel))
            if method == "POST" and path == "/api/token":
                manager.set_token(str(self._body().get("token") or ""))
                return self._json(manager.status())
            if method == "POST" and path == "/api/resolve":
                return self._json(manager.resolve(str(self._body().get("link") or "")))
            if method == "POST" and path == "/api/downloads":
                return self._json({"jobs": manager.enqueue(self._body())})
            match = re.fullmatch(r"/api/downloads/([0-9a-f]{12})/retry", path)
            if method == "POST" and match:
                self._body()
                return self._json({"jobs": manager.retry(match.group(1))})
            if method == "DELETE" and path == "/api/loras":
                self._body()
                rel = (parse_qs(parsed.query).get("path") or [""])[0]
                manager.library.delete(rel)
                return self._json({"ok": True})
            if method == "GET":
                return self._static(path)
            return self._error("Not found.", HTTPStatus.NOT_FOUND)
        except UserError as exc:
            return self._error(str(exc), exc.status)
        except Exception as exc:  # noqa: BLE001 - never leak a traceback to the page
            log("request-error", path=path, message=exc)
            return self._error(human_error(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def _static(self, path: str) -> None:
        name = "index.html" if path in {"/", ""} else path.lstrip("/")
        if "/" in name or name.startswith("."):
            return self._error("Not found.", HTTPStatus.NOT_FOUND)
        file = STATIC_DIR / name
        content_type = STATIC_TYPES.get(file.suffix)
        if content_type is None or not file.is_file():
            return self._error("Not found.", HTTPStatus.NOT_FOUND)
        self._send(HTTPStatus.OK, file.read_bytes(), content_type)


def build_server(host: str, port: int, manager: Manager) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"manager": manager})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LoRA Manager web UI")
    parser.add_argument("--loras-dir", required=True, help="ComfyUI models/loras")
    parser.add_argument(
        "--host",
        # All interfaces: RunPod's proxy reaches the pod on its network interface.
        default="0.0.0.0",  # nosec B104
        help="bind address",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("LORA_MANAGER_PORT", DEFAULT_PORT)),
    )
    args = parser.parse_args(argv)
    loras_dir = Path(args.loras_dir).expanduser()
    loras_dir.mkdir(parents=True, exist_ok=True)
    manager = Manager(loras_dir.resolve())
    threading.Thread(target=manager.work_forever, daemon=True).start()
    threading.Thread(target=manager.library.enrich_forever, daemon=True).start()
    manager.library.wake.set()
    server = build_server(args.host, args.port, manager)
    log("listening", port=args.port, loras=loras_dir, token=manager.token_source())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
