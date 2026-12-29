from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src.utils.paths import get_cookies_txt_path, get_yt_auth_profile_dir

logger = logging.getLogger("yt_music.cookie_exporter")

YOUTUBE_LOGIN_URL = (
    "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F"
)
_YOUTUBE_DOMAINS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "music.youtube.com",
    "m.youtube.com",
    "studio.youtube.com",
})
_GOOGLE_AUTH_DOMAINS = frozenset({
    "google.com",
    "accounts.google.com",
})
_AUTH_COOKIE_NAMES = frozenset({"SAPISID", "__Secure-3PAPISID", "SID"})
_ESSENTIAL_AUTH_COOKIE_NAMES = frozenset({
    "SAPISID",
    "APISID",
    "HSID",
    "SSID",
    "SID",
    "SIDCC",
    "__Secure-1PAPISID",
    "__Secure-3PAPISID",
    "__Secure-1PSID",
    "__Secure-3PSID",
    "__Secure-1PSIDTS",
    "__Secure-3PSIDTS",
    "__Secure-1PSIDCC",
    "__Secure-3PSIDCC",
    "__Secure-ENID",
    "__Secure-BUCKET",
    "LOGIN_INFO",
})
_ESSENTIAL_YOUTUBE_ONLY_COOKIES = frozenset({
    "VISITOR_INFO1_LIVE",
    "VISITOR_PRIVACY_METADATA",
    "YSC",
    "PREF",
    "SOCS",
    "CONSENT",
    "GPS",
})


@dataclass
class CookieExportResult:
    ok: bool
    cookies_path: Optional[Path] = None
    cookie_count: int = 0
    filtered_count: int = 0
    error: str = ""
    cancelled: bool = False


@dataclass
class CookieFileAudit:
    total_count: int = 0
    essential_count: int = 0
    extra_count: int = 0
    foreign_domain_count: int = 0
    has_auth_cookie: bool = False


def find_chromium_browser(preferred: Optional[str] = None) -> Optional[Path]:
    """Locate an installed Chromium browser on Windows (honors preferred browser first)."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

    by_brand: dict[str, tuple[list[Path], tuple[str, ...]]] = {
        "edge": (
            [
                Path(prog_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(prog) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
            ("msedge.exe", "msedge"),
        ),
        "chrome": (
            [
                Path(prog) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(prog_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe" if local_app else Path(),
            ],
            ("chrome.exe", "google-chrome"),
        ),
        "brave": (
            [
                Path(prog) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                Path(local_app) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe" if local_app else Path(),
            ],
            ("brave.exe", "brave"),
        ),
    }

    order = ["edge", "chrome", "brave"]
    pref = (preferred or "").strip().lower()
    if pref in by_brand:
        order = [pref, *[b for b in order if b != pref]]

    for brand in order:
        paths, exes = by_brand[brand]
        for path in paths:
            if path and str(path) != "." and path.is_file():
                return path
        for exe in exes:
            found = shutil.which(exe)
            if found:
                return Path(found)
    return None


def pick_free_local_port() -> int:
    """Bind an ephemeral port on 127.0.0.1 and return its number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _normalize_domain(domain: str) -> str:
    return (domain or "").strip().lower().lstrip(".")


def is_youtube_domain(domain: str) -> bool:
    normalized = _normalize_domain(domain)
    return normalized in _YOUTUBE_DOMAINS


def is_allowed_cookie_domain(domain: str) -> bool:
    normalized = _normalize_domain(domain)
    return normalized in _YOUTUBE_DOMAINS or normalized in _GOOGLE_AUTH_DOMAINS


def is_essential_cookie(domain: str, name: str) -> bool:
    """Return True only for cookies genuinely needed for YouTube auth/session."""
    clean_name = (name or "").strip()
    if not clean_name:
        return False
    normalized = _normalize_domain(domain)
    if normalized in _YOUTUBE_DOMAINS:
        return (
            clean_name in _ESSENTIAL_AUTH_COOKIE_NAMES
            or clean_name in _ESSENTIAL_YOUTUBE_ONLY_COOKIES
        )
    if normalized in _GOOGLE_AUTH_DOMAINS:
        return clean_name in _ESSENTIAL_AUTH_COOKIE_NAMES
    return False


def has_youtube_auth_cookies(cookies: list[dict[str, Any]]) -> bool:
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        domain = str(item.get("domain") or "")
        value = str(item.get("value") or "")
        if name in _AUTH_COOKIE_NAMES and value and is_allowed_cookie_domain(domain):
            return True
    return False


def format_netscape_cookies_detailed(
    cookies: list[dict[str, Any]],
    now_ts: Optional[int] = None,
) -> tuple[str, int, int]:
    """Convert CDP cookies into minimal Netscape cookies.txt (content, kept_count, filtered_count)."""
    current_ts = int(time.time()) if now_ts is None else int(now_ts)
    deduped: dict[tuple[str, str, str], tuple[int, str]] = {}
    filtered = 0

    for item in cookies:
        if not isinstance(item, dict):
            filtered += 1
            continue
        domain = str(item.get("domain") or "").strip()
        name = str(item.get("name") or "").replace("\t", " ").replace("\n", "").replace("\r", "").strip()
        value = str(item.get("value") or "").replace("\t", " ").replace("\n", "").replace("\r", "")
        if not domain or not name or not value or not is_essential_cookie(domain, name):
            filtered += 1
            continue
        raw_expires = item.get("expires")
        try:
            expires_int = int(float(raw_expires)) if raw_expires is not None else 0
        except (TypeError, ValueError):
            expires_int = 0
        if expires_int < 0:
            expires_int = 0
        if 0 < expires_int <= current_ts:
            filtered += 1
            continue

        path = str(item.get("path") or "/").strip() or "/"
        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if bool(item.get("secure")) else "FALSE"
        prefix = "#HttpOnly_" if bool(item.get("httpOnly")) else ""
        line = f"{prefix}{domain}\t{include_subdomains}\t{path}\t{secure}\t{expires_int}\t{name}\t{value}"
        key = (domain.lower(), path, name)
        if key in deduped:
            prev_exp, _ = deduped[key]
            # Prefer a later valid expiration; treat duplicate as filtered.
            filtered += 1
            if expires_int > prev_exp:
                deduped[key] = (expires_int, line)
        else:
            deduped[key] = (expires_int, line)

    lines = ["# Netscape HTTP Cookie File", "# Generated by YTMusicDesktop (essential YouTube cookies only)", ""]
    for _key in sorted(deduped.keys()):
        lines.append(deduped[_key][1])
    return "\n".join(lines) + "\n", len(deduped), filtered


def format_netscape_cookies(cookies: list[dict[str, Any]]) -> tuple[str, int]:
    """Convert CDP Storage.getCookies records into minimal Netscape cookies.txt format."""
    content, kept, _filtered = format_netscape_cookies_detailed(cookies)
    return content, kept


def inspect_cookie_file(path: Path) -> CookieFileAudit:
    """Read-only audit of a Netscape cookies.txt file to detect extra or unrelated cookies."""
    audit = CookieFileAudit()
    try:
        raw_text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return audit

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _sub, _path, _sec, _exp, name, value = parts[:7]
        audit.total_count += 1
        if not is_allowed_cookie_domain(domain):
            audit.foreign_domain_count += 1
            audit.extra_count += 1
            continue
        if is_essential_cookie(domain, name):
            audit.essential_count += 1
            if name in _AUTH_COOKIE_NAMES and value:
                audit.has_auth_cookie = True
        else:
            audit.extra_count += 1
    return audit


def write_cookies_atomic(target_path: Path, content: str) -> Path:
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    os.replace(tmp, dest)
    return dest


def delete_auth_cookies(app_data_dir: Path, custom_cookie_path: Optional[str] = None) -> None:
    """Delete exported cookies.txt and the dedicated yt_auth_profile directory."""
    targets = [get_cookies_txt_path(app_data_dir)]
    if custom_cookie_path:
        custom = Path(custom_cookie_path).expanduser()
        if custom.name.lower() == "cookies.txt" and custom.resolve() != targets[0].resolve():
            targets.append(custom)
    for path in targets:
        try:
            if path.is_file():
                path.unlink()
        except OSError as exc:
            logger.warning("Could not remove cookie file %s: %s", path, exc)

    profile_dir = get_yt_auth_profile_dir(app_data_dir)
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("WebSocket connection closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _ws_send_text(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81])  # FIN + text frame
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _ws_recv_text(sock: socket.socket) -> str:
    fragments: list[bytes] = []
    while True:
        first, second = _recv_exact(sock, 2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
        mask_key = _recv_exact(sock, 4) if masked else b""
        data = _recv_exact(sock, length)
        if masked:
            data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:  # close
            raise ConnectionError("WebSocket closed by remote")
        if opcode == 0x9:  # ping -> pong
            pong = bytearray([0x8A, 0x80])
            pmask = os.urandom(4)
            pong[1] = 0x80 | len(data)
            pong.extend(pmask)
            pong.extend(bytes(b ^ pmask[i % 4] for i, b in enumerate(data)))
            sock.sendall(bytes(pong))
            continue
        if opcode in (0x1, 0x0):
            fragments.append(data)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")


def _cdp_call(ws_url: str, method: str, msg_id: int = 1, timeout: float = 10.0) -> dict[str, Any]:
    """Minimal pure-stdlib RFC 6455 WebSocket client calling a single CDP method on loopback."""
    parsed = urllib.parse.urlparse(ws_url)
    host = parsed.hostname or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("Refusing CDP connection to non-loopback host")
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    handshake = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(handshake.encode("ascii"))
        resp = bytearray()
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP handshake failed")
            resp.extend(chunk)
        header_bytes = bytes(resp).split(b"\r\n\r\n", 1)[0]
        if b"101 " not in header_bytes.splitlines()[0]:
            raise ConnectionError("CDP WebSocket upgrade rejected")

        _ws_send_text(sock, json.dumps({"id": msg_id, "method": method}))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            raw_msg = _ws_recv_text(sock)
            msg = json.loads(raw_msg)
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg
    raise TimeoutError(f"Timed out waiting for CDP {method} response")


def cdp_get_cookies(ws_url: str, timeout: float = 10.0) -> list[dict[str, Any]]:
    """Call CDP Storage.getCookies over a loopback WebSocket debugger URL."""
    msg = _cdp_call(ws_url, "Storage.getCookies", msg_id=1, timeout=timeout)
    result = msg.get("result") or {}
    cookies = result.get("cookies")
    return cookies if isinstance(cookies, list) else []


def cdp_close_browser(ws_url: str, timeout: float = 3.0) -> bool:
    """Ask Chromium to shut down cleanly via CDP Browser.close (closes relaunched trees too)."""
    try:
        _cdp_call(ws_url, "Browser.close", msg_id=999, timeout=timeout)
        return True
    except Exception:
        return False


def _port_marker_path(profile_dir: Path) -> Path:
    return profile_dir / ".cdp_port"


def _close_previous_auth_browser(profile_dir: Path) -> None:
    marker = _port_marker_path(profile_dir)
    if not marker.is_file():
        return
    try:
        old_port = int(marker.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        marker.unlink(missing_ok=True)
        return
    old_ws = fetch_cdp_ws_url(old_port, timeout=1.0)
    if old_ws:
        cdp_close_browser(old_ws, timeout=2.5)
        for _ in range(10):
            if not fetch_cdp_ws_url(old_port, timeout=0.5):
                break
            time.sleep(0.25)
    marker.unlink(missing_ok=True)


def fetch_cdp_ws_url(port: int, timeout: float = 2.0) -> Optional[str]:
    url = f"http://127.0.0.1:{port}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        ws_url = str(payload.get("webSocketDebuggerUrl") or "").strip()
        return ws_url or None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _terminate_process(proc: Optional[subprocess.Popen[Any]]) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
    except OSError:
        pass


class CookieExportWorker(QThread):
    """Launch isolated Chromium with CDP, wait for YouTube login, export Netscape cookies.txt."""

    status_changed = pyqtSignal(str)
    completed = pyqtSignal(object)  # CookieExportResult

    def __init__(
        self,
        app_data_dir: Path,
        refresh_mode: bool = False,
        timeout_sec: int = 300,
        preferred_browser: Optional[str] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self._app_data_dir = Path(app_data_dir)
        self._refresh_mode = bool(refresh_mode)
        self._timeout_sec = max(30, int(timeout_sec))
        self._preferred_browser = preferred_browser
        self._cancel_event = threading.Event()
        self._capture_now_event = threading.Event()
        self._proc: Optional[subprocess.Popen[Any]] = None

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def request_capture_now(self) -> None:
        self._capture_now_event.set()

    def run(self) -> None:
        browser = find_chromium_browser(self._preferred_browser)
        if browser is None:
            self.completed.emit(CookieExportResult(ok=False, error="No Chromium browser (Edge/Chrome/Brave) found."))
            return

        profile_dir = get_yt_auth_profile_dir(self._app_data_dir)
        profile_dir.mkdir(parents=True, exist_ok=True)
        _close_previous_auth_browser(profile_dir)
        port = pick_free_local_port()
        target_url = "https://www.youtube.com/" if self._refresh_mode else YOUTUBE_LOGIN_URL
        cmd = [
            str(browser),
            f"--user-data-dir={profile_dir}",
            f"--remote-debugging-port={port}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        # Prevent Edge from relaunching into a detached child process on Windows.
        if browser.name.lower().startswith("msedge"):
            cmd.append("--edge-skip-compat-layer-relaunch")
        cmd.append(f"--app={target_url}")

        ws_url: Optional[str] = None
        port_marker = _port_marker_path(profile_dir)
        try:
            self.status_changed.emit(f"Opening {browser.name}...")
            # Do NOT pass CREATE_NO_WINDOW here so the user can see and sign in inside the browser window.
            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                port_marker.write_text(str(port), encoding="utf-8")
            except OSError:
                pass

            # Do NOT abort immediately when self._proc.poll() != None: Edge/Chrome launchers
            # often exit 0 right after delegating to the real browser process holding the CDP port.
            startup_deadline = time.monotonic() + 25.0
            while time.monotonic() < startup_deadline and not self._cancel_event.is_set():
                ws_url = fetch_cdp_ws_url(port, timeout=1.5)
                if ws_url:
                    break
                time.sleep(0.35)

            if self._cancel_event.is_set():
                self.completed.emit(CookieExportResult(ok=False, cancelled=True))
                return
            if not ws_url:
                self.completed.emit(CookieExportResult(ok=False, error="Could not connect to browser CDP endpoint."))
                return

            self.status_changed.emit("Waiting for YouTube sign-in...")
            deadline = time.monotonic() + self._timeout_sec
            cdp_miss_count = 0
            while time.monotonic() < deadline:
                if self._cancel_event.is_set():
                    self.completed.emit(CookieExportResult(ok=False, cancelled=True))
                    return

                force_save = self._capture_now_event.is_set()
                try:
                    cookies = cdp_get_cookies(ws_url, timeout=5.0)
                    cdp_miss_count = 0
                except Exception as exc:
                    cdp_miss_count += 1
                    logger.debug("CDP poll retry (%d): %s", cdp_miss_count, exc)
                    refreshed_ws = fetch_cdp_ws_url(port, timeout=1.0)
                    if refreshed_ws:
                        ws_url = refreshed_ws
                        time.sleep(0.6)
                        continue
                    if cdp_miss_count >= 3:
                        self.completed.emit(
                            CookieExportResult(ok=False, error="Browser window was closed before cookies were saved.")
                        )
                        return
                    time.sleep(1.0)
                    continue

                if force_save or has_youtube_auth_cookies(cookies):
                    content, count, filtered = format_netscape_cookies_detailed(cookies)
                    if count == 0:
                        if force_save:
                            self._capture_now_event.clear()
                            self.status_changed.emit("No essential YouTube cookies found yet.")
                            time.sleep(1.0)
                            continue
                    else:
                        out_path = write_cookies_atomic(get_cookies_txt_path(self._app_data_dir), content)
                        self.completed.emit(
                            CookieExportResult(
                                ok=True,
                                cookies_path=out_path,
                                cookie_count=count,
                                filtered_count=filtered,
                            )
                        )
                        return
                time.sleep(1.2)

            self.completed.emit(CookieExportResult(ok=False, error="Timed out waiting for YouTube sign-in."))
        except Exception as exc:
            logger.exception("Cookie export failed")
            self.completed.emit(CookieExportResult(ok=False, error=str(exc)))
        finally:
            if ws_url:
                cdp_close_browser(ws_url, timeout=2.5)
            _terminate_process(self._proc)
            self._proc = None
            try:
                port_marker.unlink(missing_ok=True)
            except OSError:
                pass
