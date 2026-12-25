"""Server entrypoint honoring PORT and binding 0.0.0.0 on Cloud Run / localhost locally."""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    host = "0.0.0.0" if os.environ.get("K_SERVICE") else "127.0.0.1"
    if not os.environ.get("K_SERVICE"):
        print(f"Telescope listening on http://localhost:{port}")
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        server_header=False,
        access_log=not bool(os.environ.get("K_SERVICE")),
    )


if __name__ == "__main__":
    main()
