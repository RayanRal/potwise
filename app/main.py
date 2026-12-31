from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.web import importing, investments, overview, pages

app = FastAPI(title="Potwise", docs_url=None, redoc_url=None, openapi_url=None)
# Keeps other websites open in the same browser from reading or changing anything here.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.middleware("http")(pages.only_from_this_site)
app.add_exception_handler(pages.PotwiseError, pages.show_error)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "web/static"), name="static")
app.include_router(overview.router)
app.include_router(pages.router)
app.include_router(investments.router)
app.include_router(importing.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
