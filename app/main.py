from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .rotation import Settings
from .service import Service

STATIC = Path(__file__).parent.parent / "static"


def create_app(service: Service) -> FastAPI:
    app = FastAPI(title="Stock Signals", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Other websites can send simple cross-origin requests to localhost, but not custom headers.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "stock-signals":
            return JSONResponse({"detail": "Forbidden"}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        response.headers["Cache-Control"] = "no-cache"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.get("/api/state")
    def state():
        return service.snapshot()

    @app.post("/api/refresh")
    def refresh():
        return {"started": service.refresh(force=True)}

    @app.put("/api/settings")
    def settings(new: Settings):
        service.update_settings(new)
        return service.snapshot()

    @app.post("/api/paper/reset")
    def reset():
        service.reset_paper()
        return service.snapshot()

    @app.post("/api/paper/resume")
    def resume():
        service.resume_paper()
        return service.snapshot()

    @app.get("/api/stock/{ticker}")
    def stock(ticker: str):
        try:
            return service.stock(ticker)
        except KeyError:
            raise HTTPException(404, "Unknown fund")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
