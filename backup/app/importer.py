"""Importa equipos y jugadores desde un .xlsx de dos columnas: Equipo | Jugador.
Solo agrega: nunca borra ni modifica lo existente. Nombres comparados sin importar mayúsculas."""
import datetime as dt
import io

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook

from .models import Match, Player, Team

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


# ---------------------------------------------------------------- calendario
CAL_COLS = ["Jornada", "Fecha", "Hora", "Local", "Visitante", "Cancha"]


def calendar_template_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Calendario"
    ws.append(CAL_COLS)
    for col, w in zip("ABCDEF", (10, 14, 10, 28, 28, 18)):
        ws.column_dimensions[col].width = w
    info = wb.create_sheet("Instrucciones")
    for line in ("Una fila por partido, con estas columnas: Jornada, Fecha, Hora, Local, Visitante, Cancha.",
                 "Fecha: dd/mm/aaaa o aaaa-mm-dd. Hora: 18:00. Los nombres de equipo deben existir ya en el sistema (importa antes los equipos).",
                 "Solo se agregan partidos nuevos; los que ya existen (misma fecha, hora y rivales) se ignoran.",
                 "Un equipo no puede tener dos partidos a menos de 60 minutos el mismo día.",
                 "El PIN del árbitro se genera solo para cada partido."):
        info.append([line])
    info.column_dimensions["A"].width = 110
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(str(v).strip(), f).date()
        except ValueError:
            pass
    return None


def _time(v):
    if isinstance(v, dt.datetime):
        return v.time().replace(second=0, microsecond=0)
    if isinstance(v, dt.time):
        return v.replace(second=0, microsecond=0)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1:  # hora guardada como fracción de día
        m = round(v * 1440)
        return dt.time(m // 60, m % 60)
    for f in ("%H:%M", "%H:%M:%S", "%I:%M %p"):
        try:
            return dt.datetime.strptime(str(v).strip(), f).time().replace(second=0)
        except ValueError:
            pass
    return None


def parse_calendar(data: bytes):
    """-> (filas [dict], errores [str]). Requiere encabezados."""
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Archivo demasiado grande (máximo 2 MB)")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        raw = list(wb.worksheets[0].iter_rows(values_only=True, max_col=8))
    except Exception:
        raise HTTPException(422, "No pude leer el archivo. Debe ser un .xlsx con las columnas " + ", ".join(CAL_COLS))
    if len(raw) > MAX_ROWS + 1:
        raise HTTPException(422, f"Demasiadas filas (máximo {MAX_ROWS})")
    if not raw:
        raise HTTPException(422, "El archivo está vacío")
    head = {norm(c).casefold(): i for i, c in enumerate(raw[0]) if c is not None}
    missing = [c for c in CAL_COLS if c.casefold() not in head]
    if missing:
        raise HTTPException(422, "Faltan columnas en la primera fila: " + ", ".join(missing))
    ix = {c: head[c.casefold()] for c in CAL_COLS}
    rows, errors = [], []
    for n, r in enumerate(raw[1:], 2):
        cell = lambda c: r[ix[c]] if ix[c] < len(r) else None
        if all(cell(c) in (None, "") for c in CAL_COLS):
            continue
        bad = []
        rnd = cell("Jornada")
        try:
            rnd = int(rnd) if not isinstance(rnd, bool) and float(rnd) == int(float(rnd)) and int(float(rnd)) > 0 else None
        except (TypeError, ValueError):
            rnd = None
        if rnd is None: bad.append("jornada (número entero)")
        d, tm = _date(cell("Fecha")), _time(cell("Hora"))
        if d is None: bad.append("fecha")
        if tm is None: bad.append("hora")
        home, away, venue = norm(cell("Local")), norm(cell("Visitante")), norm(cell("Cancha"))
        if not home: bad.append("local")
        if not away: bad.append("visitante")
        if not venue: bad.append("cancha")
        elif len(venue) > MAX_NAME: bad.append("cancha (muy larga)")
        if bad:
            errors.append(f"Fila {n}: revisa " + ", ".join(bad))
        else:
            rows.append(dict(n=n, round=rnd, date=d, time=tm, home=home, away=away, venue=venue))
    return rows, errors


def plan_calendar(s, sid, rows):
    """Compara con la BD. -> (partidos nuevos [dict], ya existentes, errores [str])"""
    teams = {t.name.casefold(): t for t in s.query(Team).filter_by(season_id=sid)}
    pool = [(m.date, m.time.hour * 60 + m.time.minute, {m.home_id, m.away_id}, f"#{m.id}") for m in s.query(Match).filter_by(season_id=sid)]
    exact = {(m.date, m.time.replace(second=0), m.home_id, m.away_id) for m in s.query(Match).filter_by(season_id=sid)}
    new, existing, errors = [], 0, []
    for r in rows:
        h, a = teams.get(r["home"].casefold()), teams.get(r["away"].casefold())
        miss = [n for n, t in ((r["home"], h), (r["away"], a)) if t is None]
        if miss:
            errors.append(f"Fila {r['n']}: el equipo «{miss[0]}» no existe (impórtalo antes)")
            continue
        if h.id == a.id:
            errors.append(f"Fila {r['n']}: local y visitante son el mismo equipo")
            continue
        if (r["date"], r["time"], h.id, a.id) in exact:
            existing += 1
            continue
        mins = r["time"].hour * 60 + r["time"].minute
        clash = next((lab for d, m, ts, lab in pool if d == r["date"] and ts & {h.id, a.id} and abs(m - mins) < 60), None)
        if clash:
            errors.append(f"Fila {r['n']}: choque de horario con el partido {clash}")
            continue
        pool.append((r["date"], mins, {h.id, a.id}, f"de la fila {r['n']}"))
        exact.add((r["date"], r["time"], h.id, a.id))
        new.append(dict(r, home_id=h.id, away_id=a.id, home=h.name, away=a.name))
    return new, existing, errors


def apply_calendar(s, sid, new, pin_fn):
    for r in new:
        m = Match(season_id=sid, round=r["round"], date=r["date"], time=r["time"], venue=r["venue"], home_id=r["home_id"], away_id=r["away_id"])
        s.add(m)
        s.flush()
        m.pin = pin_fn(s, m.id)
        s.flush()
    s.commit()


def calendar_summary(new, existing, parse_errors, plan_errors):
    errors = parse_errors + plan_errors
    rounds = {}
    for r in new:
        rounds[r["round"]] = rounds.get(r["round"], 0) + 1
    return dict(matches_new=len(new), matches_existing=existing,
                rounds=[dict(round=k, new=v) for k, v in sorted(rounds.items())],
                sample=[f"J{r['round']} · {r['date']:%d/%m} {r['time']:%H:%M} · {r['home']} vs {r['away']}" for r in new[:8]],
                errors=errors[:20], errors_total=len(errors))
