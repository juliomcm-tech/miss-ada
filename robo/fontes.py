"""Fontes grátis da Miss Ada (só leitura).
- ESPN: jogos, estatísticas por jogo (golos, cantos, amarelos, vermelhos, remates, à baliza, faltas) e penáltis.
- football-data.co.uk: árbitro de cada jogo em Inglaterra e na Escócia (já feitos e próximos).
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

UA = 'Mozilla/5.0 (Miss Ada; +https://juliomcm-tech.github.io/miss-ada/)'
ESPN = 'https://site.api.espn.com/apis/site/v2/sports/soccer'

LIGAS = {
    'por.1': 'Liga Portugal', 'eng.1': 'Premier League', 'eng.2': 'Championship', 'esp.1': 'La Liga', 'esp.2': 'La Liga 2',
    'ita.1': 'Serie A', 'ita.2': 'Serie B', 'ger.1': 'Bundesliga', 'ger.2': '2. Bundesliga', 'fra.1': 'Ligue 1', 'fra.2': 'Ligue 2',
    'ned.1': 'Eredivisie', 'sco.1': 'Escócia', 'tur.1': 'Turquia',
    'uefa.champions': 'Liga dos Campeões', 'uefa.europa': 'Liga Europa', 'uefa.europa.conf': 'Liga Conferência',
}
BANDEIRA = {'por': '🇵🇹', 'eng': '🏴󠁧󠁢󠁥󠁮󠁧󠁿', 'esp': '🇪🇸', 'ita': '🇮🇹', 'ger': '🇩🇪', 'fra': '🇫🇷', 'ned': '🇳🇱', 'sco': '🏴󠁧󠁢󠁳󠁣󠁴󠁿', 'tur': '🇹🇷', 'uefa': '🇪🇺'}
# football-data: divisão → liga ESPN (só estas trazem árbitro)
FD_DIV = {'E0': 'eng.1', 'E1': 'eng.2', 'SC0': 'sco.1'}

STATS = {'can': 'wonCorners', 'ama': 'yellowCards', 'rem': 'totalShots', 'bal': 'shotsOnTarget', 'fal': 'foulsCommitted'}


def get(url: str, raw: bool = False, tries: int = 3, timeout: int = 30):
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    b = gzip.decompress(b)
                return b if raw else json.loads(b)
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(1 + 2 * i)
    raise RuntimeError(f'{url}: {err}')


def eventos(liga: str, datas: str) -> list[dict]:
    """datas: AAAAMM ou AAAAMMDD-AAAAMMDD. Devolve jogos resumidos do scoreboard."""
    d = get(f'{ESPN}/{liga}/scoreboard?dates={datas}&limit=1000')
    out = []
    for e in d.get('events', []):
        comp = (e.get('competitions') or [{}])[0]
        cs = {c.get('homeAway'): c for c in comp.get('competitors', [])}
        if 'home' not in cs or 'away' not in cs:
            continue
        st = (e.get('status') or {}).get('type') or {}
        tm = lambda c: c.get('team') or {}
        out.append({
            'id': str(e['id']), 'liga': liga, 'data': e.get('date'),
            'casa': tm(cs['home']).get('displayName'), 'fora': tm(cs['away']).get('displayName'),
            'lc': tm(cs['home']).get('logo'), 'lf': tm(cs['away']).get('logo'),
            'estado': st.get('state'), 'feito': bool(st.get('completed')), 'det': st.get('detail') or st.get('shortDetail'),
            'res': [cs['home'].get('score'), cs['away'].get('score')],
        })
    return out


def resumo(liga: str, eid: str) -> dict | None:
    """Estatísticas de um jogo acabado, no formato do modelo."""
    s = get(f'{ESPN}/{liga}/summary?event={eid}')
    comp = ((s.get('header') or {}).get('competitions') or [{}])[0]
    cs = {c.get('homeAway'): c for c in comp.get('competitors', [])}
    if 'home' not in cs or 'away' not in cs:
        return None
    nome = {k: (c.get('team') or {}).get('displayName') for k, c in cs.items()}
    box = {(b.get('team') or {}).get('displayName'): {x.get('name'): x.get('displayValue') for x in b.get('statistics') or []}
           for b in (s.get('boxscore') or {}).get('teams') or []}
    H, A = box.get(nome['home']), box.get(nome['away'])
    if not H or not A:
        return None
    try:
        gi = lambda x, k: int(float(x[k]))
        st = {'gol': [int(cs['home'].get('score')), int(cs['away'].get('score'))]}
        for k, n in STATS.items():
            st[k] = [gi(H, n), gi(A, n)]
        ver = [gi(H, 'redCards'), gi(A, 'redCards')]
    except Exception:  # noqa: BLE001 — jogo sem estatísticas completas
        return None
    ke = s.get('keyEvents') or []
    pen = sum(1 for k in ke if str((k.get('type') or {}).get('text', '')).startswith('Penalty'))
    off = (s.get('gameInfo') or {}).get('officials') or []
    ref = (off[0].get('displayName') or off[0].get('fullName')) if off else None
    # minutos dos golos (para o «ganha ou chega a +2»): [[minuto, 'h'|'a'], …]; None se não baterem com o resultado
    gm = []
    for k in ke:
        if not k.get('scoringPlay'):
            continue
        mm = minuto((k.get('clock') or {}).get('displayValue'))
        tn = (k.get('team') or {}).get('displayName')
        lado = 'h' if tn == nome['home'] else 'a' if tn == nome['away'] else None
        if mm is None or lado is None:
            gm = None
            break
        gm.append([mm, lado])
    if gm is not None and len(gm) != st['gol'][0] + st['gol'][1]:
        gm = None
    return {'id': str(eid), 'liga': liga, 'data': comp.get('date'), 'h': nome['home'], 'a': nome['away'], 'st': st, 'ver': ver,
            'pen': pen if ke else None, 'ref': ref, 'gm': gm if ke else None}


def minuto(s) -> int | None:
    """«45'+2'» → 47; «67'» → 67."""
    try:
        return sum(int(x) for x in str(s).replace("'", '').split('+') if x.strip())
    except Exception:  # noqa: BLE001
        return None


def onze(liga: str, eid: str) -> list[list[str]] | None:
    """Titulares de cada equipa (casa, fora), se a ESPN já os tiver; senão None."""
    s = get(f'{ESPN}/{liga}/summary?event={eid}')
    R = {r.get('homeAway'): r for r in s.get('rosters') or []}
    if 'home' not in R or 'away' not in R:
        return None
    xi = lambda r: [((p.get('athlete') or {}).get('displayName') or '') for p in r.get('roster') or [] if p.get('starter')]
    h, a = xi(R['home']), xi(R['away'])
    return [h, a] if len(h) >= 10 and len(a) >= 10 else None


# ---------------- football-data: árbitros ----------------
def _fd_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip('﻿'))))


def fd_data(s: str) -> datetime | None:
    for f in ('%d/%m/%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(s, f).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def fd_arbitros(epocas: list[str]) -> list[dict]:
    """Jogos com árbitro (feitos e próximos) de Inglaterra e Escócia."""
    out = []
    for ep in epocas:
        for div in FD_DIV:
            try:
                txt = get(f'https://www.football-data.co.uk/mmz4281/{ep}/{div}.csv', raw=True).decode('latin-1')
            except Exception:  # noqa: BLE001
                continue
            for r in _fd_rows(txt):
                d = fd_data(r.get('Date', ''))
                if d and r.get('Referee', '').strip():
                    out.append({'liga': FD_DIV[div], 'd': d, 'h': r['HomeTeam'], 'a': r['AwayTeam'], 'ref': r['Referee'].strip(),
                                'g': (r.get('FTHG'), r.get('FTAG'))})
    try:
        txt = get('https://www.football-data.co.uk/fixtures.csv', raw=True).decode('latin-1')
        for r in _fd_rows(txt):
            if r.get('Div') in FD_DIV and r.get('Referee', '').strip():
                d = fd_data(r.get('Date', ''))
                if d:
                    out.append({'liga': FD_DIV[r['Div']], 'd': d, 'h': r['HomeTeam'], 'a': r['AwayTeam'], 'ref': r['Referee'].strip(), 'g': None, 'prox': True})
    except Exception:  # noqa: BLE001
        pass
    return out


def epoca_fd(d: datetime) -> str:
    y = d.year if d.month >= 7 else d.year - 1
    return f'{y % 100:02d}{(y + 1) % 100:02d}'


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(timezone.utc)


def agora() -> datetime:
    return datetime.now(timezone.utc)


def meses(desde: datetime, ate: datetime) -> list[str]:
    out, y, m = [], desde.year, desde.month
    while (y, m) <= (ate.year, ate.month):
        out.append(f'{y}{m:02d}')
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def janela(d0: datetime, dias: int) -> str:
    return f'{d0:%Y%m%d}-{d0 + timedelta(days=dias):%Y%m%d}'
