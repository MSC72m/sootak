import os

import uvicorn


if __name__ == "__main__":
    # Dev convenience entrypoint only — production/Docker run uvicorn directly
    # against sootak.app.api.main:app. Reload is opt-in (SOOTAK_DEV_RELOAD=1);
    # it must never be the silent default.
    uvicorn.run(
        "sootak.app.api.main:app",
        host="0.0.0.0",
        port=8000,
        reload=os.getenv("SOOTAK_DEV_RELOAD") == "1",
    )
