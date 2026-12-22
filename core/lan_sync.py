"""Emisor LAN Zero-Trust para transferencia local de audio por Wi-Fi (solo lectura, HTTPS efímero + QR SVG)."""

from __future__ import annotations

import atexit
import datetime
import hashlib
import io
import ipaddress
import json
import os
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import segno
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

LAN_SYNC_PROTO = "lan-sync"
LAN_SYNC_VERSION = 1
DEFAULT_PORT_START = 8790
DEFAULT_PORT_END = 8809  # rango inclusivo 8790..8809
IDLE_TIMEOUT_SEC = 600  # 10 minutos
MAX_FAILED_AUTH = 10
CHUNK_SIZE = 65536  # 64 KB streaming

ALLOWED_SYNC_EXTS = {
    ".mp3": ("audio", "audio/mpeg"),
    ".m3u8": ("playlist", "audio/x-mpegurl; charset=utf-8"),
}


def _ip_priority(ip_str: str, default_ip: str) -> Tuple[int, int, str]:
    """
    Prioriza interfaces Wi-Fi/LAN típicas (192.168.x.x) frente a redes virtuales
    comunes en Windows como WSL, Docker o Hyper-V (172.16-31.x.x).
    """
    ip_obj = ipaddress.ip_address(ip_str)
    if ip_str.startswith("192.168."):
        subnet_rank = 0
    elif ip_str.startswith("10."):
        subnet_rank = 1
    elif ip_obj in ipaddress.ip_network("172.16.0.0/12"):
        subnet_rank = 2
    else:
        subnet_rank = 3
    is_default_rank = 0 if ip_str == default_ip else 1
    # Si la ruta por defecto es 192.168.* o 10.*, mantenerla primera;
    # si es 172.* (WSL/VPN) pero existe 192.168.*, preferir 192.168.* primero.
    if subnet_rank == 0:
        return (0, is_default_rank, ip_str)
    return (subnet_rank, is_default_rank, ip_str)


def _ip_label(ip_str: str, is_default: bool) -> str:
    if ip_str.startswith("192.168."):
        tag = "Wi-Fi / LAN"
    elif ip_str.startswith("10."):
        tag = "LAN / VPN"
    elif ipaddress.ip_address(ip_str) in ipaddress.ip_network("172.16.0.0/12"):
        tag = "Virtual / WSL / LAN"
    else:
        tag = "Red local"
    suffix = " · predeterminada" if is_default else ""
    return f"{ip_str} ({tag}{suffix})"


def detect_lan_ips() -> List[Dict[str, str]]:
    """Detecta direcciones IPv4 privadas disponibles en el equipo ordenadas por probabilidad de Wi-Fi real."""
    default_ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            cand = s.getsockname()[0]
            ip_obj = ipaddress.ip_address(cand)
            if ip_obj.is_private and not ip_obj.is_loopback and not ip_obj.is_link_local:
                default_ip = cand
    except Exception:
        pass

    found: set[str] = set()
    if default_ip:
        found.add(default_ip)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            cand = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(cand)
            except ValueError:
                continue
            if ip_obj.is_private and not ip_obj.is_loopback and not ip_obj.is_link_local:
                found.add(cand)
    except Exception:
        pass

    ordered = sorted(found, key=lambda ip: _ip_priority(ip, default_ip))
    if not ordered:
        ordered = ["127.0.0.1"]

    return [
        {
            "ip": ip,
            "label": _ip_label(ip, ip == default_ip),
            "is_default": ip == default_ip,
        }
        for ip in ordered
    ]


def _pick_free_lan_port(start: int = DEFAULT_PORT_START, end: int = DEFAULT_PORT_END) -> int:
    """Encuentra el primer puerto TCP disponible en 8790..8809 enlazando en 0.0.0.0."""
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No se encontró ningún puerto libre entre {start} y {end}.")


def _generate_ephemeral_tls(lan_ips: List[str]) -> Tuple[ssl.SSLContext, str]:
    """
    Genera un certificado autofirmado ECDSA P-256 efímero por sesión con todas las IPs LAN
    en SubjectAlternativeName (IPAddress), lo carga en SSLContext y elimina los archivos
    temporales inmediatamente para que la clave privada solo exista en RAM.
    """
    private_key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)

    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "LAN Audio Sync"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Local Network"),
        ]
    )

    san_entries: List[x509.GeneralName] = []
    seen_ips: set[str] = set()
    for raw_ip in [*lan_ips, "127.0.0.1"]:
        if not raw_ip or raw_ip in seen_ips:
            continue
        try:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(raw_ip)))
            seen_ips.add(raw_ip)
        except ValueError:
            continue

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=24))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(private_key, hashes.SHA256())
    )

    cert_sha256 = cert.fingerprint(hashes.SHA256()).hex().lower()
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    # Python ssl.load_cert_chain exige ruta temporal: cargar en RAM y borrar/sobrescribir de inmediato
    with tempfile.TemporaryDirectory(prefix="lansync_tls_") as tmp_dir:
        cert_file = Path(tmp_dir) / "cert.pem"
        key_file = Path(tmp_dir) / "key.pem"
        cert_file.write_bytes(cert_pem)
        key_file.write_bytes(key_pem)
        try:
            ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
        finally:
            try:
                key_file.write_bytes(b"\x00" * len(key_pem))
            except OSError:
                pass
            for p in (key_file, cert_file):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    return ctx, cert_sha256


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _scan_folder_manifest(folder: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], int, int, int]:
    """
    Indexa únicamente archivos regulares .mp3 y .m3u8 de primer nivel dentro de la carpeta.
    Asigna un ID opaco a cada archivo y nunca expone rutas locales del sistema.
    """
    audio_files: List[Path] = []
    playlist_files: List[Path] = []

    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            resolved = entry.resolve()
        except OSError:
            continue
        if resolved.parent != folder:
            continue
        ext = resolved.suffix.lower()
        if ext == ".mp3":
            audio_files.append(resolved)
        elif ext == ".m3u8":
            playlist_files.append(resolved)

    ordered = [*audio_files, *playlist_files]
    if not ordered:
        raise ValueError("La carpeta seleccionada no contiene archivos .mp3 ni .m3u8 para compartir.")

    manifest_files: List[Dict[str, Any]] = []
    files_by_id: Dict[str, Dict[str, Any]] = {}
    total_bytes = 0

    for idx, fpath in enumerate(ordered, 1):
        ext = fpath.suffix.lower()
        kind, mime = ALLOWED_SYNC_EXTS[ext]
        stat = fpath.stat()
        size = int(stat.st_size)
        digest = _sha256_file(fpath)
        opaque_id = f"f_{idx:04d}_{digest[:8]}"

        meta = {
            "id": opaque_id,
            "name": fpath.name,
            "kind": kind,
            "mime": mime.split(";", 1)[0].strip(),
            "size": size,
            "sha256": digest,
            "mtime": int(stat.st_mtime),
        }
        manifest_files.append(meta)
        files_by_id[opaque_id] = {
            **meta,
            "mime_header": mime,
            "path": fpath,
        }
        total_bytes += size

    return manifest_files, files_by_id, total_bytes, len(audio_files), len(playlist_files)


def build_qr_svg(payload: Dict[str, Any]) -> str:
    """Genera un SVG responsive con viewBox, módulos oscuros sobre fondo blanco y quiet zone blanca (4 módulos)."""
    compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    qr = segno.make(compact, error="m")
    buf = io.BytesIO()
    qr.save(
        buf,
        kind="svg",
        xmldecl=False,
        svgclass="lansync-qr-svg",
        omitsize=True,
        border=4,
        dark="#111111",
        light="#ffffff",
    )
    return buf.getvalue().decode("utf-8")


def diagnose_windows_firewall(port: int) -> Dict[str, Any]:
    """Diagnóstico rápido de solo lectura sobre el perfil de red de Windows (sin permisos admin)."""
    admin_cmd = (
        f'netsh advfirewall firewall add rule name="LAN Audio Sync" '
        f"dir=in action=allow protocol=TCP localport={port} profile=private"
    )
    result: Dict[str, Any] = {
        "network_name": "",
        "network_category": "unknown",
        "is_public": False,
        "warning": "",
        "admin_cmd": admin_cmd,
    }
    if os.name != "nt":
        return result

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-NetConnectionProfile | Select-Object Name,NetworkCategory | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=creationflags,
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode == 0 and raw:
            parsed = json.loads(raw)
            profiles = parsed if isinstance(parsed, list) else [parsed]
            # En PowerShell NetworkCategory puede llegar como string ("Public"/"Private") o int (0=Public, 1=Private, 2=Domain)
            chosen = profiles[0] if profiles else {}
            for p in profiles:
                cat = str(p.get("NetworkCategory", "")).lower()
                if cat in ("private", "1", "domainauthenticated", "2"):
                    chosen = p
                    break
            cat_raw = str(chosen.get("NetworkCategory", "")).strip()
            cat_low = cat_raw.lower()
            is_public = cat_low in ("public", "0")
            cat_label = "Pública" if is_public else ("Privada" if cat_low in ("private", "1") else cat_raw or "Desconocida")
            result["network_name"] = str(chosen.get("Name") or "")
            result["network_category"] = cat_label
            result["is_public"] = is_public
            if is_public:
                result["warning"] = (
                    "Tu red Wi-Fi actual está configurada como «Pública» en Windows. "
                    "Si el teléfono no logra conectar, cámbiala a «Red privada» en Configuración de Windows "
                    "o permite el puerto en el Firewall."
                )
    except Exception:
        pass
    return result


def _parse_byte_range(range_header: str, file_size: int) -> Optional[Tuple[int, int]]:
    """Parsea una cabecera HTTP Range simple 'bytes=start-end'."""
    h = (range_header or "").strip()
    if not h.lower().startswith("bytes="):
        return None
    spec = h[6:].split(",", 1)[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            suffix = int(end_s)
            if suffix <= 0:
                return None
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else file_size - 1
    except ValueError:
        return None
    if start < 0 or end < start or start >= file_size:
        return None
    return start, min(end, file_size - 1)


class _LanSyncHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: Tuple[str, int], handler_cls, manager: "LanSyncManager") -> None:
        self.manager = manager
        super().__init__(server_address, handler_cls)


class _LanSyncHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, body: Dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _reject_method(self) -> None:
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_POST(self) -> None:
        self._reject_method()

    def do_PUT(self) -> None:
        self._reject_method()

    def do_DELETE(self) -> None:
        self._reject_method()

    def do_PATCH(self) -> None:
        self._reject_method()

    def do_OPTIONS(self) -> None:
        self._reject_method()

    def _check_auth(self) -> bool:
        mgr: LanSyncManager = self.server.manager  # type: ignore[attr-defined]
        auth = self.headers.get("Authorization") or ""
        provided = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if mgr.verify_token(provided):
            return True
        self._send_json(401, {"error": "Token inválido o ausente."})
        return False

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._check_auth():
            return

        mgr: LanSyncManager = self.server.manager  # type: ignore[attr-defined]
        parsed = urlparse(self.path)
        path = parsed.path
        client_ip = self.client_address[0] if self.client_address else ""

        if path == "/sync/manifest":
            manifest = mgr.on_manifest_requested(client_ip)
            self._send_json(200, manifest)
            return

        if path.startswith("/sync/file/"):
            opaque_id = path[len("/sync/file/") :]
            if not opaque_id or "/" in opaque_id or "\\" in opaque_id or ".." in opaque_id:
                self._send_json(404, {"error": "Archivo no encontrado."})
                return
            entry = mgr.get_file_entry(opaque_id)
            if not entry:
                self._send_json(404, {"error": "Archivo no encontrado."})
                return
            self._stream_file(entry, client_ip)
            return

        self._send_json(404, {"error": "Ruta no disponible."})

    def _stream_file(self, entry: Dict[str, Any], client_ip: str) -> None:
        mgr: LanSyncManager = self.server.manager  # type: ignore[attr-defined]
        fpath: Path = entry["path"]
        if not fpath.exists() or not fpath.is_file():
            self._send_json(404, {"error": "El archivo ya no existe en disco."})
            return

        file_size = int(entry["size"])
        range_hdr = self.headers.get("Range")
        start = 0
        end = max(0, file_size - 1)
        status = 200

        if range_hdr:
            parsed_range = _parse_byte_range(range_hdr, file_size)
            if parsed_range is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            start, end = parsed_range
            status = 206

        length = (end - start + 1) if file_size > 0 else 0
        mgr.on_file_transfer_start(client_ip, entry["name"])

        self.send_response(status)
        self.send_header("Content-Type", entry["mime_header"])
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-SHA256", entry["sha256"])
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(entry['name'])}")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Connection", "close")
        self.end_headers()

        if self.command == "HEAD" or length == 0:
            if self.command != "HEAD":
                mgr.on_file_transfer_complete(entry["id"], 0)
            return

        sent = 0
        try:
            with fpath.open("rb") as f:
                if start > 0:
                    f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    remaining -= len(chunk)
                    mgr.on_bytes_streamed(len(chunk))
            if sent == length and start == 0 and end == file_size - 1:
                mgr.on_file_transfer_complete(entry["id"], sent)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, OSError):
            return


class LanSyncManager:
    """Gestiona el ciclo de vida de una sesión efímera de transferencia local por Wi-Fi."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._server: Optional[_LanSyncHTTPServer] = None
        self._server_thread: Optional[threading.Thread] = None
        self._watchdog_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        self._session_id = ""
        self._token = ""
        self._cert_sha256 = ""
        self._port = 0
        self._selected_ip = ""
        self._available_ips: List[Dict[str, str]] = []
        self._folder: Optional[Path] = None
        self._folder_name = ""
        self._manifest_files: List[Dict[str, Any]] = []
        self._files_by_id: Dict[str, Dict[str, Any]] = {}
        self._total_bytes = 0
        self._audio_count = 0
        self._playlist_count = 0
        self._firewall: Dict[str, Any] = {}

        self._state = "stopped"  # stopped | waiting | connected | transferring | revoked | expired
        self._client_ip = ""
        self._current_file = ""
        self._files_sent_ids: set[str] = set()
        self._bytes_sent = 0
        self._failed_auth = 0
        self._last_activity = 0.0
        self._expires_at = 0.0
        self._stop_reason = ""

        atexit.register(self.stop)

    def _build_qr_payload_locked(self) -> Dict[str, Any]:
        return {
            "proto": LAN_SYNC_PROTO,
            "v": LAN_SYNC_VERSION,
            "session_id": self._session_id,
            "ip": self._selected_ip,
            "port": self._port,
            "token": self._token,
            "cert_sha256": self._cert_sha256,
            "name": self._folder_name,
            "files": len(self._manifest_files),
            "bytes": self._total_bytes,
        }

    def start(self, folder_path: str, preferred_ip: str = "") -> Dict[str, Any]:
        folder = Path(folder_path).expanduser().resolve()
        if not folder.exists() or not folder.is_dir():
            raise ValueError(f"La carpeta no existe: {folder}")

        # Detener sesión anterior si existía
        self.stop()

        manifest_files, files_by_id, total_bytes, audio_count, playlist_count = _scan_folder_manifest(folder)
        available_ips = detect_lan_ips()
        ip_list = [item["ip"] for item in available_ips]

        selected_ip = preferred_ip.strip() if preferred_ip.strip() in ip_list else ip_list[0]
        port = _pick_free_lan_port(DEFAULT_PORT_START, DEFAULT_PORT_END)
        ssl_ctx, cert_sha256 = _generate_ephemeral_tls(ip_list)
        firewall = diagnose_windows_firewall(port)

        session_id = f"ls_{secrets.token_hex(6)}"
        token = secrets.token_urlsafe(32)
        now = time.time()

        server = _LanSyncHTTPServer(("0.0.0.0", port), _LanSyncHandler, self)
        server.socket = ssl_ctx.wrap_socket(server.socket, server_side=True)

        with self._lock:
            self._stop_event.clear()
            self._server = server
            self._active = True
            self._session_id = session_id
            self._token = token
            self._cert_sha256 = cert_sha256
            self._port = port
            self._selected_ip = selected_ip
            self._available_ips = available_ips
            self._folder = folder
            self._folder_name = folder.name or "Musica"
            self._manifest_files = manifest_files
            self._files_by_id = files_by_id
            self._total_bytes = total_bytes
            self._audio_count = audio_count
            self._playlist_count = playlist_count
            self._firewall = firewall

            self._state = "waiting"
            self._client_ip = ""
            self._current_file = ""
            self._files_sent_ids = set()
            self._bytes_sent = 0
            self._failed_auth = 0
            self._last_activity = now
            self._expires_at = now + IDLE_TIMEOUT_SEC
            self._stop_reason = ""

            qr_payload = self._build_qr_payload_locked()
            qr_svg = build_qr_svg(qr_payload)

        srv_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.15}, daemon=True, name="lansync-server")
        srv_thread.start()

        wd_thread = threading.Thread(target=self._watchdog_loop, args=(session_id,), daemon=True, name="lansync-watchdog")
        wd_thread.start()

        with self._lock:
            self._server_thread = srv_thread
            self._watchdog_thread = wd_thread
            return {
                "active": True,
                "proto": LAN_SYNC_PROTO,
                "version": LAN_SYNC_VERSION,
                "session_id": self._session_id,
                "ip": self._selected_ip,
                "available_ips": self._available_ips,
                "port": self._port,
                "cert_sha256": self._cert_sha256,
                "qr_svg": qr_svg,
                "folder": str(self._folder),
                "folder_name": self._folder_name,
                "total_files": len(self._manifest_files),
                "audio_count": self._audio_count,
                "playlist_count": self._playlist_count,
                "total_bytes": self._total_bytes,
                "expires_at": int(self._expires_at),
                "remaining_sec": IDLE_TIMEOUT_SEC,
                "firewall": self._firewall,
            }

    def select_ip(self, ip: str) -> Dict[str, Any]:
        with self._lock:
            if not self._active:
                raise ValueError("No hay una sesión de envío Wi-Fi activa.")
            valid_ips = {item["ip"] for item in self._available_ips}
            cleaned = (ip or "").strip()
            if cleaned not in valid_ips:
                raise ValueError("La IP seleccionada no pertenece a las interfaces LAN detectadas.")
            self._selected_ip = cleaned
            qr_svg = build_qr_svg(self._build_qr_payload_locked())
            return {
                "ip": self._selected_ip,
                "port": self._port,
                "qr_svg": qr_svg,
            }

    def _watchdog_loop(self, expected_session_id: str) -> None:
        while not self._stop_event.wait(2.0):
            should_expire = False
            with self._lock:
                if not self._active or self._session_id != expected_session_id:
                    return
                if time.time() >= self._expires_at:
                    should_expire = True
            if should_expire:
                self.stop(reason="Sesión expirada tras 10 minutos de inactividad.", final_state="expired")
                return

    def stop(self, reason: str = "", final_state: str = "stopped") -> Dict[str, Any]:
        with self._lock:
            server = self._server
            self._server = None
            was_active = self._active
            self._active = False
            self._state = final_state
            self._stop_reason = reason
            self._token = ""
            self._files_by_id = {}
            self._stop_event.set()

        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass

        return {"ok": True, "was_active": was_active, "state": final_state}

    def verify_token(self, provided: str) -> bool:
        revoke = False
        with self._lock:
            if not self._active or not self._token:
                return False
            if provided and secrets.compare_digest(provided, self._token):
                self._failed_auth = 0
                now = time.time()
                self._last_activity = now
                self._expires_at = now + IDLE_TIMEOUT_SEC
                return True
            self._failed_auth += 1
            if self._failed_auth >= MAX_FAILED_AUTH:
                revoke = True
        if revoke:
            threading.Thread(
                target=self.stop,
                kwargs={
                    "reason": "Sesión cerrada automáticamente tras demasiados intentos con token inválido.",
                    "final_state": "revoked",
                },
                daemon=True,
            ).start()
        return False

    def on_manifest_requested(self, client_ip: str) -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            self._last_activity = now
            self._expires_at = now + IDLE_TIMEOUT_SEC
            if client_ip:
                self._client_ip = client_ip
            if self._state == "waiting":
                self._state = "connected"
            return {
                "proto": LAN_SYNC_PROTO,
                "v": LAN_SYNC_VERSION,
                "session_id": self._session_id,
                "folder_name": self._folder_name,
                "total_files": len(self._manifest_files),
                "total_bytes": self._total_bytes,
                "expires_at": int(self._expires_at),
                "files": list(self._manifest_files),
            }

    def get_file_entry(self, opaque_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self._active:
                return None
            return self._files_by_id.get(opaque_id)

    def on_file_transfer_start(self, client_ip: str, filename: str) -> None:
        with self._lock:
            now = time.time()
            self._last_activity = now
            self._expires_at = now + IDLE_TIMEOUT_SEC
            if client_ip:
                self._client_ip = client_ip
            self._current_file = filename
            self._state = "transferring"

    def on_bytes_streamed(self, n_bytes: int) -> None:
        with self._lock:
            now = time.time()
            self._bytes_sent += max(0, int(n_bytes))
            self._last_activity = now
            self._expires_at = now + IDLE_TIMEOUT_SEC

    def on_file_transfer_complete(self, opaque_id: str, _sent_bytes: int) -> None:
        with self._lock:
            self._files_sent_ids.add(opaque_id)
            if len(self._files_sent_ids) >= len(self._manifest_files):
                self._current_file = ""

    def status(self) -> Dict[str, Any]:
        with self._lock:
            remaining = max(0, int(round(self._expires_at - time.time()))) if self._active else 0
            return {
                "active": self._active,
                "state": self._state,
                "session_id": self._session_id,
                "ip": self._selected_ip,
                "port": self._port,
                "folder_name": self._folder_name,
                "client_ip": self._client_ip,
                "current_file": self._current_file,
                "files_sent_count": len(self._files_sent_ids),
                "total_files": len(self._manifest_files),
                "bytes_sent": self._bytes_sent,
                "total_bytes": self._total_bytes,
                "remaining_sec": remaining,
                "stop_reason": self._stop_reason,
            }
