import os

import uvicorn

from app import config  # noqa: F401  (importing it loads .env before the settings below are read)

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("GATEWAY_HOST", "127.0.0.1"),
        port=int(os.environ.get("GATEWAY_PORT", "8000")),
        log_level=os.environ.get("GATEWAY_LOG_LEVEL", "info"),
        server_header=False,
    )
