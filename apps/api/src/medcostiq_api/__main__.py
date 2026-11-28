"""``python -m medcostiq_api`` → uvicorn server."""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "medcostiq_api.main:app_factory",
        factory=True,
        host=os.getenv("HOST", "0.0.0.0"),  # noqa: S104 - container entrypoint
        port=int(os.getenv("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        workers=int(os.getenv("WEB_CONCURRENCY", "1")),
    )


if __name__ == "__main__":
    main()
