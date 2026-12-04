"""Todo lo derivado se calcula desde partidos + eventos; nada se guarda duplicado."""
from sqlalchemy.orm import selectinload

from .models import Match, Player, Season, Team


def current_season(db):
    s = db.query(Season).order_by(Season.id.desc()).first()
    if not s:
        s = Season(name="Apertura 2026")
        db.add(s)
        db.commit()
    return s.id


def scores(db, sid):
    tm = {pid: tid for pid, tid in db.query(Player.id, Player.team_id)}
    out = {}
    for m in db.query(Match).filter_by(season_id=sid).options(selectinload(Match.goals)):
        h = a = 0
        for g in m.goals:
            t = tm[g.player_id]
            c = (m.away_id if t == m.home_id else m.home_id) if g.own else t
            if c == m.home_id:
                h += 1
            else:
                a += 1
        out[m.id] = [h, a]
    return out


def standings(db, sid):
    sc = scores(db, sid)
    rows = {t.id: dict(id=t.id, name=t.name, pj=0, pg=0, pe=0, pp=0, gf=0, gc=0)
            for t in db.query(Team).filter_by(season_id=sid)}
    for m in db.query(Match).filter_by(season_id=sid, status="finished"):
        h, a = sc[m.id]
        H, A = rows[m.home_id], rows[m.away_id]
        H["pj"] += 1; A["pj"] += 1
        H["gf"] += h; H["gc"] += a; A["gf"] += a; A["gc"] += h
        if h > a: H["pg"] += 1; A["pp"] += 1
        elif h < a: A["pg"] += 1; H["pp"] += 1
        else: H["pe"] += 1; A["pe"] += 1
    for r in rows.values():
        r["dg"] = r["gf"] - r["gc"]
        r["pts"] = 3 * r["pg"] + r["pe"]
    out = sorted(rows.values(), key=lambda r: (-r["pts"], -r["dg"], -r["gf"], r["name"]))
    for i, r in enumerate(out, 1):
        r["pos"] = i
    return out


def scorers(db, sid):
    pl = {p.id: p for p in db.query(Player)}
    tn = {t.id: t.name for t in db.query(Team)}
    c = {}
    for m in db.query(Match).filter_by(season_id=sid, status="finished").options(selectinload(Match.goals)):
        for g in m.goals:
            if not g.own and not pl[g.player_id].guest:
                c[g.player_id] = c.get(g.player_id, 0) + 1
    rows = [dict(player=pl[i].name, team=tn[pl[i].team_id], team_id=pl[i].team_id, goals=n) for i, n in c.items()]
    rows.sort(key=lambda r: (-r["goals"], r["player"]))
    for i, r in enumerate(rows, 1):
        r["pos"] = i
    return rows


def fouls(db, sid):
    pl = {p.id: p for p in db.query(Player)}
    tn = {t.id: t.name for t in db.query(Team)}
    c = {}
    for m in db.query(Match).filter_by(season_id=sid, status="finished").options(selectinload(Match.fouls)):
        for f in m.fouls:
            if not pl[f.player_id].guest:
                c[f.player_id] = c.get(f.player_id, 0) + 1
    rows = [dict(player=pl[i].name, team=tn[pl[i].team_id], team_id=pl[i].team_id, fouls=n) for i, n in c.items()]
    rows.sort(key=lambda r: (-r["fouls"], r["player"]))
    for i, r in enumerate(rows, 1):
        r["pos"] = i
    return rows


def team_players(db, tid):
    st = {p.id: dict(id=p.id, name=p.name, pj=0, goals=0, yellow=0, red=0, fouls=0)
          for p in db.query(Player).filter_by(team_id=tid, guest=False)}
    q = db.query(Match).filter(Match.status == "finished", (Match.home_id == tid) | (Match.away_id == tid))
    for m in q.options(selectinload(Match.participants), selectinload(Match.goals), selectinload(Match.cards), selectinload(Match.fouls)):
        for x in m.participants:
            if x.player_id in st: st[x.player_id]["pj"] += 1
        for g in m.goals:
            if g.player_id in st and not g.own: st[g.player_id]["goals"] += 1
        for c in m.cards:
            if c.player_id in st: st[c.player_id]["yellow" if c.type == "yellow" else "red"] += 1
        for f in m.fouls:
            if f.player_id in st: st[f.player_id]["fouls"] += 1
    return sorted(st.values(), key=lambda r: (-r["goals"], -r["pj"], r["name"]))
