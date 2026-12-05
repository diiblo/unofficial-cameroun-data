#!/usr/bin/env python3
"""Déploiement direct de web/dist sur Cloudflare Workers Static Assets (stdlib Python 3).

Évite tout téléchargement npm/wrangler dans Docker (compatible Fedora/Kiri sans DNS conteneur).
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

API_BASE = "https://api.cloudflare.com/client/v4"
SCRIPT_NAME = "cameroon-dataviz"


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


def deploy_directory(dist_dir: Path, *, account_id: str, api_token: str) -> str:
    files_by_hash: dict[str, tuple[bytes, str]] = {}
    manifest: dict[str, dict[str, object]] = {}

    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = "/" + path.relative_to(dist_dir).as_posix()
        raw = path.read_bytes()
        ext = path.suffix.lstrip(".")
        digest = _asset_hash(raw, ext)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        manifest[rel] = {"hash": digest, "size": len(raw)}
        files_by_hash[digest] = (raw, ctype)

    print(f"    {len(manifest)} fichiers préparés ({sum(len(v[0]) for v in files_by_hash.values()) // 1024} Ko).")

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
    for idx, bucket in enumerate(buckets, start=1):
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
        print(f"    Lot {idx}/{len(buckets)} téléversé ({len(bucket)} fichiers).")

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


def main() -> int:
    dist_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "web/dist")
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise SystemExit("CLOUDFLARE_ACCOUNT_ID et CLOUDFLARE_API_TOKEN sont requis.")
    if not dist_dir.is_dir():
        raise SystemExit(f"Dossier introuvable : {dist_dir}")
    url = deploy_directory(dist_dir, account_id=account_id, api_token=api_token)
    print(f"DEPLOYED_URL={url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
