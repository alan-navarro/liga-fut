from pathlib import Path

from fastapi import FastAPI, Request

from . import autoclose
from fastapi.staticfiles import StaticFiles

from .api import adm, public
from .finance import fin, receipts
from .push import push_adm, push_pub, push_ref
from .referee import ref
from .models import Base, engine

Base.metadata.create_all(engine)  # TODO: migrar a Alembic antes de producción
app = FastAPI(title="Liga API")


@app.middleware("http")
async def _autoclose(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        autoclose.maybe_run()  # cierra partidos olvidados antes de responder (máx. cada 20 s)
    return await call_next(request)
app.include_router(public)
app.include_router(adm)
app.include_router(ref)
app.include_router(fin)
app.include_router(receipts)
app.include_router(push_pub)
app.include_router(push_ref)
app.include_router(push_adm)
app.mount("/admin", StaticFiles(directory=Path(__file__).parent / "static" / "admin", html=True), name="admin")
app.mount("/arbitro", StaticFiles(directory=Path(__file__).parent / "static" / "arbitro", html=True), name="arbitro")
app.mount("/piloto", StaticFiles(directory=Path(__file__).parent / "static" / "piloto", html=True), name="piloto")  # demo sin base de datos


@app.get("/healthz", include_in_schema=False)
def healthz():  # chequeo de salud de Render: no toca la base de datos (así no se cae si Neon está despertando)
    return {"ok": True}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static" / "web", html=True), name="web")  # sitio público (al final)
