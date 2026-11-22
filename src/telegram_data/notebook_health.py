"""Contrôle HTTP authentifié de Jupyter, sans afficher son jeton d’accès."""

import json
import os
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


def main() -> int:
    directory = os.environ.get("JUPYTER_RUNTIME_DIR")
    if not directory:
        return 1
    for path in sorted(Path(directory).glob("jpserver-*.json")):
        try:
            token = json.loads(path.read_text(encoding="utf-8")).get("token")
            if not isinstance(token, str) or not token:
                continue
            request = Request("http://127.0.0.1:8888/api/status", headers={"Authorization": "token " + token})
            with build_opener(ProxyHandler({})).open(request, timeout=2) as response:
                if response.status == 200:
                    return 0
        except (OSError, URLError, ValueError, AttributeError):
            continue
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
