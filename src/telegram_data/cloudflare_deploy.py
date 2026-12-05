"""Déploiement direct de web/dist sur Cloudflare Workers Static Assets (stdlib Python 3).

Évite tout téléchargement npm/wrangler dans Docker (compatible Fedora/Kiri sans DNS conteneur).
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

API_BASE = "https://api.cloudflare.com/client/v4"
SCRIPT_NAME = "cameroon-dataviz"
PUBLIC_WEB_URL = "https://cameroon-dataviz.diiblo.workers.dev"
FORBIDDEN_PII_FIELDS = ("clean_text", "raw_text", "phone_number")


def _cf_request(
    method: str,
    path: str,
    *,
    token: str,
    body: bytes | None = None,
    content_type: str | None = None,
) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = Request(f"{API_BASE}{path}", data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Cloudflare API {method} {path} -> HTTP {err.code}: {detail}") from None
    except URLError as err:
        raise RuntimeError(f"Cloudflare API {method} {path} inaccessible : {err.reason}") from None


def _multipart(parts: list[tuple[str, bytes, str | None, str | None]]) -> tuple[bytes, str]:
    boundary = f"----cfboundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, data, filename, ctype in parts:
        chunks.append(f"--{boundary}\r\n".encode())
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        chunks.append(f"{disp}\r\n".encode())
        if ctype:
            chunks.append(f"Content-Type: {ctype}\r\n".encode())
        chunks.append(b"\r\n")
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _asset_hash(raw: bytes, ext: str) -> str:
    # Hash 32 hex chars (format attendu par Workers Assets manifest)
    h = hashlib.sha256()
    h.update(base64.b64encode(raw))
    h.update(ext.encode("utf-8"))
    return h.hexdigest()[:32]


def _assert_zero_pii_snapshot(raw: bytes) -> None:
    text = raw.decode("utf-8")
    for forbidden in FORBIDDEN_PII_FIELDS:
        if forbidden in text:
            raise ValueError(f"Donnée PII interdite détectée dans /data/web_snapshot.json : {forbidden}")


def deploy_directory(
    dist_dir: Path,
    *,
    account_id: str,
    api_token: str,
    extra_files: dict[str, bytes] | None = None,
) -> str:
    raw_by_path: dict[str, bytes] = {}
    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = "/" + path.relative_to(dist_dir).as_posix()
        raw_by_path[rel] = path.read_bytes()

    if extra_files:
        for rel_path, content in extra_files.items():
            norm = rel_path if rel_path.startswith("/") else "/" + rel_path
            raw_by_path[norm] = content

    if "/data/web_snapshot.json" in raw_by_path:
        _assert_zero_pii_snapshot(raw_by_path["/data/web_snapshot.json"])

    files_by_hash: dict[str, tuple[bytes, str]] = {}
    manifest: dict[str, dict[str, object]] = {}
    for rel, raw in sorted(raw_by_path.items()):
        ext = Path(rel).suffix.lstrip(".")
        digest = _asset_hash(raw, ext)
        ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
        manifest[rel] = {"hash": digest, "size": len(raw)}
        files_by_hash[digest] = (raw, ctype)

    # 1. Créer la session d'upload d'assets
    sess = _cf_request(
        "POST",
        f"/accounts/{account_id}/workers/scripts/{SCRIPT_NAME}/assets-upload-session",
        token=api_token,
        body=json.dumps({"manifest": manifest}).encode("utf-8"),
        content_type="application/json",
    )["result"]

    completion_jwt = sess["jwt"]
    buckets: list[list[str]] = sess.get("buckets") or []

    # 2. Téléverser uniquement les fichiers manquants par lots
    for bucket in buckets:
        parts: list[tuple[str, bytes, str | None, str | None]] = []
        for digest in bucket:
            raw, ctype = files_by_hash[digest]
            parts.append((digest, base64.b64encode(raw), digest, ctype))
        body, content_type = _multipart(parts)
        up = _cf_request(
            "POST",
            f"/accounts/{account_id}/workers/assets/upload?base64=true",
            token=sess["jwt"],
            body=body,
            content_type=content_type,
        )["result"]
        if up and up.get("jwt"):
            completion_jwt = up["jwt"]

    # 3. Publier le Worker Static Assets (SPA)
    metadata = {
        "compatibility_date": "2026-12-05",
        "assets": {
            "jwt": completion_jwt,
            "config": {"not_found_handling": "single-page-application"},
        },
    }
    body, content_type = _multipart(
        [("metadata", json.dumps(metadata).encode("utf-8"), None, "application/json")]
    )
    _cf_request(
        "PUT",
        f"/accounts/{account_id}/workers/scripts/{SCRIPT_NAME}",
        token=api_token,
        body=body,
        content_type=content_type,
    )

    # 4. Activer le sous-domaine workers.dev
    _cf_request(
        "POST",
        f"/accounts/{account_id}/workers/scripts/{SCRIPT_NAME}/subdomain",
        token=api_token,
        body=json.dumps({"enabled": True}).encode("utf-8"),
        content_type="application/json",
    )

    sub = _cf_request("GET", f"/accounts/{account_id}/workers/subdomain", token=api_token)["result"]["subdomain"]
    return f"https://{SCRIPT_NAME}.{sub}.workers.dev"
