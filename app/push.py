"""Avisos push del administrador a la app del árbitro (/arbitro/). Las llaves VAPID se generan solas la
primera vez y se guardan en la base de datos (o se toman de VAPID_PRIVATE_KEY / VAPID_PUBLIC_KEY si existen)."""
import base64
import datetime as dt
import json
import os
import threading

from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Depends, HTTPException, Request
from py_vapid import Vapid01, Vapid02
from pywebpush import WebPushException, webpush
from sqlalchemy.orm import Session

from .api import db, require_admin
from urllib.parse import urlparse

from .models import AppSetting, PilotSub, PushMsg, PushMsgMeta, PushSub
from .referee import ref_match

MX = dt.timezone(dt.timedelta(hours=-6))
SUBJECT = os.getenv("VAPID_SUBJECT")  # si falta se usa la URL pública del servidor (Apple exige un "sub" válido)
_LOCK = threading.Lock()

push_pub = APIRouter(prefix="/api/push")
push_ref = APIRouter(prefix="/api/ref/push")
push_adm = APIRouter(prefix="/api/admin/push", dependencies=[Depends(require_admin)])


def keys(s: Session):
    """(pem_privada, publica_b64url). Se crean una vez y se reutilizan."""
    if os.getenv("VAPID_PRIVATE_KEY") and os.getenv("VAPID_PUBLIC_KEY"):
        return os.environ["VAPID_PRIVATE_KEY"].replace("\\n", "\n"), os.environ["VAPID_PUBLIC_KEY"]
    with _LOCK:
        pk, pub = s.get(AppSetting, "vapid_private"), s.get(AppSetting, "vapid_public")
        if pk and pub:
            return pk.value, pub.value
        v = Vapid01()
        v.generate_keys()
        pem = v.private_pem().decode()
        raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        pubk = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        s.merge(AppSetting(key="vapid_private", value=pem))
        s.merge(AppSetting(key="vapid_public", value=pubk))
        s.commit()
        return pem, pubk


@push_pub.get("/key")
def public_key(s: Session = Depends(db)):
    return {"key": keys(s)[1]}


def _sub(b: dict):
    try:
        ep, k = str(b["endpoint"]), b["keys"]
        p, a = str(k["p256dh"]), str(k["auth"])
    except (KeyError, TypeError):
        raise HTTPException(400, "Suscripción inválida")
    host = (urlparse(ep).hostname or "").lower()
    if not ep.startswith("https://") or len(ep) > 1000 or len(p) > 200 or len(a) > 100 or not host.endswith(PUSH_HOSTS):
        raise HTTPException(400, "Suscripción inválida")
    return ep, p, a


# Solo servicios de push reales (Google, Apple, Mozilla, Microsoft): evita que alguien registre direcciones arbitrarias
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "push.apple.com", "push.services.mozilla.com", "notify.windows.com")


def _save(s, Model, b):
    ep, p, a = _sub(b)
    x = s.query(Model).filter_by(endpoint=ep).first() or Model(endpoint=ep)
    x.p256dh, x.auth = p, a
    s.add(x); s.commit()
    return {"ok": True}


@push_pub.post("/piloto/subscribe")
def pilot_subscribe(b: dict, s: Session = Depends(db)):  # la app piloto no tiene sesión: suscripción anónima
    return _save(s, PilotSub, b)


@push_pub.post("/piloto/unsubscribe")
def pilot_unsubscribe(b: dict, s: Session = Depends(db)):
    s.query(PilotSub).filter_by(endpoint=str(b.get("endpoint", ""))).delete(); s.commit()
    return {"ok": True}


@push_ref.post("/subscribe")
def subscribe(b: dict, _m=Depends(ref_match), s: Session = Depends(db)):
    return _save(s, PushSub, b)


@push_ref.post("/unsubscribe")
def unsubscribe(b: dict, _m=Depends(ref_match), s: Session = Depends(db)):
    s.query(PushSub).filter_by(endpoint=str(b.get("endpoint", ""))).delete(); s.commit()
    return {"ok": True}


def mdict(m, target="arbitro"):
    return dict(id=m.id, target=target, title=m.title, body=m.body, sent=m.sent, failed=m.failed,
                created=m.created.replace(tzinfo=dt.timezone.utc).astimezone(MX).strftime("%Y-%m-%d %H:%M"))


@push_adm.get("")
def status(s: Session = Depends(db)):
    tg = {x.msg_id: x.target for x in s.query(PushMsgMeta)}
    return {"devices": s.query(PushSub).count(), "pilot_devices": s.query(PilotSub).count(),
            "messages": [mdict(m, tg.get(m.id, "arbitro")) for m in s.query(PushMsg).order_by(PushMsg.id.desc()).limit(30)]}


@push_adm.post("")
def send(b: dict, request: Request, s: Session = Depends(db)):
    title = str(b.get("title") or "").strip()[:60]
    body = str(b.get("body") or "").strip()[:240]
    if not title or not body:
        raise HTTPException(400, "Escribe título y mensaje")
    target = "piloto" if b.get("target") == "piloto" else "arbitro"
    Model, url = (PilotSub, "/piloto/") if target == "piloto" else (PushSub, "/arbitro/")
    pem, _ = keys(s)
    vapid = Vapid02.from_pem(pem.encode())  # encabezados RFC 8292 (Apple, Google, Mozilla)
    sub = SUBJECT or f"https://{request.url.hostname}"
    data = json.dumps({"title": title, "body": body, "url": url})
    sent = failed = removed = 0
    for x in s.query(Model).all():
        try:
            webpush({"endpoint": x.endpoint, "keys": {"p256dh": x.p256dh, "auth": x.auth}}, data,
                    vapid_private_key=vapid, vapid_claims={"sub": sub}, ttl=86400, timeout=10)
            sent += 1
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):  # el teléfono ya no existe o canceló: se limpia
                s.delete(x); removed += 1
            else:
                failed += 1
        except Exception:  # red caída, etc.
            failed += 1
    m = PushMsg(title=title, body=body, sent=sent, failed=failed)
    s.add(m); s.flush()
    s.add(PushMsgMeta(msg_id=m.id, target=target)); s.commit()
    return {**mdict(m, target), "removed": removed}
