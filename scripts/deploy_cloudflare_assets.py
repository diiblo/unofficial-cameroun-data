#!/usr/bin/env python3
"""CLI léger de déploiement de web/dist sur Cloudflare Workers Static Assets."""

from __future__ import annotations

import os
from pathlib import Path
import sys

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telegram_data.cloudflare_deploy import deploy_directory  # noqa: E402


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
