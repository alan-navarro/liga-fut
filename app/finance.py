"""Finanzas: cuota fija por equipo por partido, pagos totales o parciales por jornada, semáforo de adeudos y comprobantes."""
import datetime as dt
import html
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from . import stats
from .api import db, or_404, require_admin
from .models import FeePayment, Match, Team, TeamContact

FEE = 800  # pesos por equipo por partido
METHODS = {"efectivo": "Efectivo", "transferencia": "Transferencia", "terminal": "Terminal"}
LEAGUE = "Canchas JED"
MX = dt.timezone(dt.timedelta(hours=-6))  # Ciudad de México: sin horario de verano desde 2022

fin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
receipts = APIRouter()


def folio(pid):
    return f"JED-{pid:06d}"


def light(owed_rounds):
    """Semáforo por jornadas con adeudo: 0-1 verde, 2-3 amarillo, 4+ rojo."""
    return "green" if owed_rounds <= 1 else "yellow" if owed_rounds <= 3 else "red"


def team_rounds(s, sid):
    """{team_id: {round: [partidos jugados (finalizados), partidos totales]}}"""
    out = {}
    for m in s.query(Match).filter_by(season_id=sid):
        for t in (m.home_id, m.away_id):
            c = out.setdefault(t, {}).setdefault(m.round, [0, 0])
            c[0] += m.status == "finished"
            c[1] += 1
    return out


def paid_map(s, sid):
    out = {}
    for p in s.query(FeePayment).filter_by(season_id=sid, void=False):
        k = (p.team_id, p.round)
        out[k] = out.get(k, 0) + float(p.amount)
    return out


def pdict(p, tname):
    return dict(id=p.id, folio=folio(p.id), team_id=p.team_id, team=tname, round=p.round, amount=float(p.amount),
                method=p.method, created=p.created.replace(tzinfo=dt.timezone.utc).astimezone(MX).strftime("%Y-%m-%d %H:%M"),
                token=p.token, void=p.void)


@fin.get("/finance")
def finance(s: Session = Depends(db)):
    sid = stats.current_season(s)
    tr, paid = team_rounds(s, sid), paid_map(s, sid)
    rounds = sorted({r for t in tr.values() for r in t})
    rows, tot_charge, tot_paid = [], 0.0, 0.0
    for t in s.query(Team).filter_by(season_id=sid).order_by(Team.name):
        cells, owed_r, owed_amt = {}, 0, 0.0
        for r in rounds:
            played, total = tr.get(t.id, {}).get(r, [0, 0])
            charge, pd_ = FEE * played, paid.get((t.id, r), 0.0)
            if total == 0 and pd_ == 0:
                st = "none"  # no juega esa jornada
            elif played == 0:
                st = "advance" if pd_ else "pending"  # partido aún no jugado
            elif pd_ >= charge:
                st = "paid"
            else:
                st = "partial" if pd_ else "unpaid"
                owed_r += 1
                owed_amt += charge - pd_
            cells[r] = dict(charge=charge, paid=pd_, max=FEE * total, status=st)
            tot_charge += charge
            tot_paid += pd_
        rows.append(dict(id=t.id, name=t.name, cells=cells, owed_rounds=owed_r, owed=round(owed_amt, 2), light=light(owed_r)))
    return dict(fee=FEE, rounds=rounds, teams=rows, charged=round(tot_charge, 2), collected=round(tot_paid, 2),
                owed=round(sum(r["owed"] for r in rows), 2))


@fin.get("/finance/payments")
def payments(team_id: int | None = None, round: int | None = None, s: Session = Depends(db)):
    sid = stats.current_season(s)
    tn = {t.id: t.name for t in s.query(Team)}
    q = s.query(FeePayment).filter_by(season_id=sid)
    if team_id is not None:
        q = q.filter_by(team_id=team_id)
    if round is not None:
        q = q.filter_by(round=round)
    return [pdict(p, tn.get(p.team_id, "—")) for p in q.order_by(FeePayment.id.desc()).limit(300)]


@fin.post("/finance/payments")
def add_payment(b: dict, s: Session = Depends(db)):
    sid = stats.current_season(s)
    t = or_404(s.get(Team, b.get("team_id")))
    if t.season_id != sid:
        raise HTTPException(400, "El equipo no es de la temporada actual")
    method = b.get("method")
    if method not in METHODS:
        raise HTTPException(400, "Método de pago inválido")
    try:
        rnd = int(b.get("round"))
        amount = round(float(b.get("amount")), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "Jornada o monto inválido")
    total = team_rounds(s, sid).get(t.id, {}).get(rnd, [0, 0])[1]
    if not total:
        raise HTTPException(400, f"{t.name} no tiene partido en la jornada {rnd}")
    if not (0 < amount <= 1_000_000):
        raise HTTPException(400, "El monto debe ser mayor a 0")
    left = FEE * total - paid_map(s, sid).get((t.id, rnd), 0.0)
    if amount > left + 0.001:
        raise HTTPException(400, f"Excede lo que falta por pagar en la jornada {rnd}: ${left:,.2f}" if left > 0 else f"La jornada {rnd} ya está pagada")
    p = FeePayment(team_id=t.id, season_id=sid, round=rnd, amount=amount, method=method, token=secrets.token_urlsafe(16))
    s.add(p); s.commit()
    return pdict(p, t.name)


@fin.post("/finance/payments/{pid}/void")
def void_payment(pid: int, s: Session = Depends(db)):
    p = or_404(s.get(FeePayment, pid))
    p.void = True; s.commit()
    return {"ok": True}


# ---- Punto de contacto ----
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@fin.put("/teams/{tid}/contact")
def set_contact(tid: int, b: dict, s: Session = Depends(db)):
    or_404(s.get(Team, tid))
    name = str(b.get("name") or "").strip()[:80]
    email = str(b.get("email") or "").strip()[:120]
    phone = re.sub(r"[^\d+]", "", str(b.get("phone") or ""))[:20]
    if email and not EMAIL.match(email):
        raise HTTPException(400, "Correo inválido")
    if phone and len(re.sub(r"\D", "", phone)) < 10:
        raise HTTPException(400, "El teléfono debe tener al menos 10 dígitos")
    c = s.get(TeamContact, tid) or TeamContact(team_id=tid)
    c.name, c.email, c.phone = name, email, phone
    s.add(c); s.commit()
    return {"ok": True}


# ---- Comprobante público (por enlace no adivinable) ----
RECEIPT = """<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Comprobante {folio} · {league}</title><link rel="icon" href="/favicon.svg">
<style>
:root{{--bg:#0b0b0c;--c:#141416;--ln:#2c2c31;--tx:#f4f4f1;--mu:#9a9aa1;--ac:#c8ff3c}}
*{{box-sizing:border-box;margin:0}}body{{background:var(--bg);color:var(--tx);font:16px/1.4 system-ui,-apple-system,sans-serif;padding:24px 16px}}
.r{{max-width:420px;margin:0 auto;background:var(--c);border:1px solid var(--ln);border-radius:20px;padding:24px}}
.h{{display:flex;align-items:center;gap:12px;border-bottom:1px dashed var(--ln);padding-bottom:16px;margin-bottom:16px}}
.h img{{width:52px;height:52px;border-radius:12px}}.h b{{display:block;font-size:20px}}.h span{{color:var(--mu);font-size:13px}}
.amt{{font:800 40px/1 system-ui;color:var(--ac);margin:6px 0 18px}}
dl{{display:grid;grid-template-columns:auto 1fr;gap:10px 16px}}dt{{color:var(--mu)}}dd{{text-align:right;font-weight:600}}
.void{{border:2px solid #ff4d3d;color:#ff4d3d;border-radius:10px;text-align:center;font-weight:800;padding:8px;margin-bottom:14px;letter-spacing:.1em}}
.f{{color:var(--mu);font-size:12px;text-align:center;margin-top:18px}}button{{display:block;margin:16px auto 0;padding:10px 18px;border-radius:99px;border:1px solid var(--tx);background:none;color:var(--tx);font:600 14px system-ui;cursor:pointer}}
@media print{{body{{background:#fff;color:#000}}.r{{border-color:#999;background:#fff}}.amt{{color:#000}}dt,.f,.h span{{color:#444}}button{{display:none}}}}
</style></head><body><div class="r">
<div class="h"><img src="/logo.svg" alt="{league}"><div><b>{league}</b><span>Comprobante de pago</span></div></div>
{void}<div class="mu" style="color:var(--mu);font-size:13px">Monto recibido</div><div class="amt">${amount}</div>
<dl><dt>Folio</dt><dd>{folio}</dd><dt>Equipo</dt><dd>{team}</dd><dt>Concepto</dt><dd>Cuota de partido</dd><dt>Jornada</dt><dd>{round}</dd>
<dt>Método</dt><dd>{method}</dd><dt>Fecha y hora</dt><dd>{created}</dd></dl>
<button onclick="print()">Guardar como PDF / imprimir</button>
<p class="f">Comprobante generado por {league}. Hora del centro de México.</p></div></body></html>"""


@receipts.get("/comprobante/{token}", response_class=HTMLResponse, include_in_schema=False)
def receipt(token: str, s: Session = Depends(db)):
    p = s.query(FeePayment).filter_by(token=token[:40]).first()
    if not p:
        raise HTTPException(404, "Comprobante no encontrado")
    t = s.get(Team, p.team_id)
    e = html.escape
    d = pdict(p, t.name if t else "—")
    return HTMLResponse(RECEIPT.format(
        league=e(LEAGUE), folio=e(d["folio"]), team=e(d["team"]), round=d["round"], method=e(METHODS.get(p.method, p.method)),
        amount=f"{d['amount']:,.2f}", created=e(d["created"]),
        void='<div class="void">ANULADO</div>' if p.void else ""),
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
