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
        # request.client is always the socket peer; X-Forwarded-For is interpreted in exactly one place,
        # core.rate_limiter.client_ip (TRUSTED_PROXY_COUNT / TRUSTED_PROXIES), for rate limits and the audit log.
        proxy_headers=False,
        workers=int(os.getenv("WEB_CONCURRENCY", "1")),
    )


if __name__ == "__main__":
    main()
