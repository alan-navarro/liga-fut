"""Importa equipos y jugadores desde un .xlsx de dos columnas: Equipo | Jugador.
Solo agrega: nunca borra ni modifica lo existente. Nombres comparados sin importar mayúsculas."""
import io

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook

from .models import Player, Team

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 3000
MAX_NAME = 80  # largo de la columna en la BD


def norm(v):
    return " ".join(str(v).split()) if v is not None else ""


def template_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Jugadores"
    ws.append(["Equipo", "Jugador"])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 32
    info = wb.create_sheet("Instrucciones")
    for line in ("Llena la hoja «Jugadores»: una fila por jugador, con el nombre del equipo y el del jugador.",
                 "Borra cualquier fila de ejemplo antes de subir el archivo.",
                 "Solo se agregan equipos y jugadores nuevos; nada existente se borra ni se modifica.",
                 "Solo se lee la primera hoja y las dos primeras columnas."):
        info.append([line])
    info.column_dimensions["A"].width = 100
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def parse(data: bytes):
    """-> (filas [(equipo, jugador)], errores [str])"""
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Archivo demasiado grande (máximo 2 MB)")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        raw = list(ws.iter_rows(values_only=True, max_col=2))
    except Exception:
        raise HTTPException(422, "No pude leer el archivo. Debe ser un .xlsx con las columnas Equipo y Jugador")
    if len(raw) > MAX_ROWS + 1:
        raise HTTPException(422, f"Demasiadas filas (máximo {MAX_ROWS})")
    rows, errors = [], []
    for i, r in enumerate(raw, 1):
        team, player = (norm(x) for x in (tuple(r) + (None, None))[:2])
        if i == 1 and team.casefold() == "equipo" and player.casefold() == "jugador":
            continue
        if not team and not player:
            continue
        if not team or not player:
            errors.append(f"Fila {i}: falta el {'equipo' if not team else 'jugador'}")
        elif len(team) > MAX_NAME or len(player) > MAX_NAME:
            errors.append(f"Fila {i}: nombre de más de {MAX_NAME} caracteres")
        else:
            rows.append((team, player))
    return rows, errors


def plan(s, sid, rows):
    """Compara con la BD. -> (equipos [dict], duplicados dentro del archivo)"""
    existing = {t.name.casefold(): t for t in s.query(Team).filter_by(season_id=sid)}
    have = {t.id: {p.name.casefold() for p in t.players if not p.guest} for t in existing.values()}
    teams, dup = {}, 0
    for team, player in rows:
        k = team.casefold()
        if k not in teams:
            ex = existing.get(k)
            teams[k] = dict(name=ex.name if ex else team, is_new=ex is None, new=[], existing=[], ex=ex, seen=set())
        t = teams[k]
        pk = player.casefold()
        if pk in t["seen"]:
            dup += 1
            continue
        t["seen"].add(pk)
        (t["existing"] if t["ex"] and pk in have[t["ex"].id] else t["new"]).append(player)
    return list(teams.values()), dup


def apply(s, sid, teams):
    for t in teams:
        obj = t["ex"]
        if obj is None:
            obj = Team(season_id=sid, name=t["name"])
            s.add(obj)
            s.flush()
        for name in t["new"]:
            s.add(Player(team_id=obj.id, name=name))
    s.commit()


def summary(teams, dup, errors):
    return dict(
        teams=[dict(name=t["name"], is_new=t["is_new"], new=len(t["new"]), existing=len(t["existing"])) for t in teams],
        teams_new=sum(t["is_new"] for t in teams), teams_existing=sum(not t["is_new"] for t in teams),
        players_new=sum(len(t["new"]) for t in teams), players_existing=sum(len(t["existing"]) for t in teams),
        duplicates=dup, errors=errors[:20], errors_total=len(errors))
