"""Modelo da Miss Ada: percentagens de golos, cantos, cartões, remates, faltas, vermelhos e penáltis.

Sem odds. Cada equipa tem uma força «a favor» e «contra» em cada estatística, relativa à média da liga,
com os jogos recentes a pesar mais e encolhida para a média quando há poucos jogos. O total esperado
de um jogo passa por uma binomial negativa (Poisson nos golos) para dar a probabilidade de cada linha.
Ajustes: árbitro (cartões, faltas, vermelhos, penáltis) e dérbi (aprendidos com os jogos passados).

Estudo às cegas (dez 2026, 7959 jogos da Premier League + 2046 da Liga Portugal, cada jogo previsto só
com os anteriores): as percentagens batem certo; ver README.
"""
from __future__ import annotations

import math
import unicodedata
import re
from datetime import datetime

KEYS = ['gol', 'can', 'ama', 'rem', 'bal', 'fal']
NOMES = {'gol': 'golos', 'can': 'cantos', 'ama': 'cartões amarelos', 'rem': 'remates', 'bal': 'remates à baliza', 'fal': 'faltas'}
# 13/12/2026: cantos e remates com todas as linhas de meio em meio, como nas casas (a Betano mostra 23,5 / 24,5 / 25,5…)
def _r(a, b): return [x + 0.5 for x in range(a, b + 1)]
LINES = {'gol': [0.5, 1.5, 2.5, 3.5, 4.5], 'can': _r(5, 14), 'ama': [1.5, 2.5, 3.5, 4.5, 5.5, 6.5],
         'rem': _r(15, 32), 'bal': _r(3, 13), 'fal': [18.5, 20.5, 22.5, 24.5, 26.5, 28.5]}
# linhas de cada equipa (cantos, remates e remates à baliza de uma só equipa)
EQ_KEYS = ['can', 'rem', 'bal']
EQ_LINES = {'can': _r(0, 10), 'rem': _r(3, 24), 'bal': _r(0, 9)}
EUROPA = {'uefa.champions', 'uefa.europa', 'uefa.europa.conf'}
HALF = 250.0      # dias: meia-vida do peso de um jogo
PRIOR = 20.0      # jogos «fictícios» na média da liga
# v2 (13/12/2026): cantos e remates com menos «puxar para a média». Com 20, a Ada encolhia as diferenças entre
# fortes e fracos (equipas fracas: previa 8,9 remates, saíam 7,6; fortes: 15,1 → 16,5). Testado às cegas com
# ~20 mil jogos-equipa (Portugal e Inglaterra): com 5 o erro desce por equipa e nos totais. Golos e cartões ficam a 20.
PRIOR_K = {'can': 5.0, 'rem': 5.0, 'bal': 5.0}
MODELO_V = 2
JANELA = 800      # dias de história usados
MIN_JOGOS = 120   # jogos da liga precisos para prever


def nz(s: str | None) -> str:
    s = unicodedata.normalize('NFD', s or '').encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', s).split())


def refkey(s: str | None) -> str:
    """«Michael Oliver» (ESPN) e «M Oliver» (football-data) → «m oliver»."""
    t = nz(s).split()
    return f'{t[0][0]} {t[-1]}' if len(t) >= 2 else ' '.join(t)


# dérbis e clássicos (nomes como a ESPN os escreve; comparação sem acentos)
DERBIS = [
    # Portugal
    ('Benfica', 'Sporting CP'), ('Benfica', 'FC Porto'), ('FC Porto', 'Sporting CP'), ('FC Porto', 'Boavista'),
    ('Sporting Braga', 'Vitoria de Guimaraes'), ('Benfica', 'Sporting Braga'), ('FC Porto', 'Sporting Braga'), ('Sporting CP', 'Sporting Braga'),
    # Inglaterra
    ('Manchester United', 'Manchester City'), ('Liverpool', 'Everton'), ('Arsenal', 'Tottenham Hotspur'), ('Manchester United', 'Liverpool'),
    ('Chelsea', 'Tottenham Hotspur'), ('Arsenal', 'Chelsea'), ('Newcastle United', 'Sunderland'), ('Arsenal', 'Manchester United'),
    ('Chelsea', 'Manchester United'), ('Liverpool', 'Manchester City'), ('Chelsea', 'Liverpool'), ('Arsenal', 'Liverpool'),
    ('Manchester City', 'Arsenal'), ('Manchester City', 'Chelsea'), ('West Ham United', 'Tottenham Hotspur'), ('Aston Villa', 'Birmingham City'),
    ('Crystal Palace', 'Brighton & Hove Albion'), ('Leeds United', 'Manchester United'), ('Sheffield United', 'Sheffield Wednesday'),
    ('Nottingham Forest', 'Derby County'), ('Bristol City', 'Cardiff City'), ('Swansea City', 'Cardiff City'), ('West Bromwich Albion', 'Wolverhampton Wanderers'),
    ('Southampton', 'Portsmouth'), ('Ipswich Town', 'Norwich City'), ('Millwall', 'West Ham United'),
    # Espanha
    ('Real Madrid', 'Barcelona'), ('Real Madrid', 'Atletico Madrid'), ('Sevilla', 'Real Betis'), ('Athletic Club', 'Real Sociedad'),
    ('Barcelona', 'Espanyol'), ('Valencia', 'Levante'), ('Barcelona', 'Atletico Madrid'), ('Celta Vigo', 'Deportivo La Coruna'),
    # Itália
    ('Internazionale', 'AC Milan'), ('AS Roma', 'Lazio'), ('Juventus', 'Torino'), ('Juventus', 'Internazionale'), ('Genoa', 'Sampdoria'),
    ('Napoli', 'Juventus'), ('AC Milan', 'Juventus'), ('Napoli', 'AS Roma'),
    # Alemanha
    ('Borussia Dortmund', 'Schalke 04'), ('Bayern Munich', 'Borussia Dortmund'), ('Hamburg SV', 'Werder Bremen'), ('FC Cologne', 'Borussia Monchengladbach'),
    ('Bayern Munich', '1860 Munich'), ('Hertha Berlin', 'Union Berlin'),
    # França
    ('Paris Saint-Germain', 'Marseille'), ('Lyon', 'Saint-Etienne'), ('Nice', 'AS Monaco'), ('Lens', 'Lille'), ('Marseille', 'Lyon'),
    # Países Baixos
    ('Ajax Amsterdam', 'Feyenoord Rotterdam'), ('Ajax Amsterdam', 'PSV Eindhoven'), ('PSV Eindhoven', 'Feyenoord Rotterdam'),
    # Escócia e Turquia
    ('Celtic', 'Rangers'), ('Heart of Midlothian', 'Hibernian'), ('Dundee', 'Dundee United'), ('Aberdeen', 'Rangers'),
    ('Galatasaray', 'Fenerbahce'), ('Galatasaray', 'Besiktas'), ('Fenerbahce', 'Besiktas'), ('Trabzonspor', 'Fenerbahce'),
]
_DER = {frozenset((nz(a), nz(b))) for a, b in DERBIS}


def e_derbi(casa: str, fora: str) -> bool:
    return frozenset((nz(casa), nz(fora))) in _DER


def _dias(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 86400.0


def pois_cdf(k: int, lam: float) -> float:
    s, t = 0.0, math.exp(-lam)
    for i in range(k + 1):
        s += t
        t *= lam / (i + 1)
    return s


def nb_cdf(k: int, mu: float, disp: float) -> float:
    """Binomial negativa com média mu e variância disp*mu (disp<=1 → Poisson)."""
    if disp <= 1.02:
        return pois_cdf(k, mu)
    r = mu / (disp - 1)
    p = r / (r + mu)
    s, t = 0.0, p ** r
    for i in range(k + 1):
        s += t
        t *= (i + r) / (i + 1) * (1 - p)
    return s


def mais_de(line: float, mu: float, disp: float = 1.0) -> float:
    return max(0.0, min(1.0, 1 - nb_cdf(int(math.floor(line)), mu, disp)))


class Ada:
    """Recebe os jogos já feitos (por ordem de data) e prevê o próximo."""

    def __init__(self, jogos: list[dict]):
        # jogo: {id, liga, d (datetime), h, a, ref, st:{k:(h,a)}, ver:(h,a), pen:int|None}
        self.jogos = sorted(jogos, key=lambda g: g['d'])

    def _hist(self, liga: str, d0: datetime):
        return [g for g in self.jogos if g['liga'] == liga and 0 < _dias(d0, g['d']) < JANELA]

    def _todas(self, d0: datetime):
        return [g for g in self.jogos if 0 < _dias(d0, g['d']) < JANELA]

    def prever(self, liga: str, casa: str, fora: str, d0: datetime, arbitro: str | None = None) -> dict | None:
        G = self._hist(liga, d0)
        euro = liga in EUROPA
        if len(G) < (60 if euro else MIN_JOGOS):
            return None
        W = [0.5 ** (_dias(d0, g['d']) / HALF) for g in G]
        SW = sum(W)
        # competições europeias: as equipas vêm de ligas diferentes, por isso a força de cada uma vem de TODOS os jogos dela
        # (cada jogo comparado com a média da sua própria competição); os europeus pesam o dobro e os da liga
        # nacional são puxados para a média (uma liga fraca infla os números)
        if euro:
            TG = self._todas(d0)
            medias = {}

            def media(lg):
                if lg not in medias:
                    GL = [g for g in TG if g['liga'] == lg]
                    ww = [0.5 ** (_dias(d0, g['d']) / HALF) for g in GL]
                    sw = sum(ww) or 1.0
                    medias[lg] = {k: (max(0.05, sum(w * g['st'][k][0] for w, g in zip(ww, GL)) / sw), max(0.05, sum(w * g['st'][k][1] for w, g in zip(ww, GL)) / sw)) for k in KEYS}
                return medias[lg]
            jogos_eq = {t: [g for g in TG if t in (g['h'], g['a'])] for t in (casa, fora)}
        esp, forca = {}, {}
        for k in KEYS:
            mh = sum(w * g['st'][k][0] for w, g in zip(W, G)) / SW
            ma = sum(w * g['st'][k][1] for w, g in zip(W, G)) / SW

            def rate(team):
                fa = fd = wa = 0.0
                n = 0
                if euro:
                    for g in jogos_eq[team]:
                        lmh, lma = media(g['liga'])[k]
                        w = 0.5 ** (_dias(d0, g['d']) / HALF) * (2.0 if g['liga'] in EUROPA else 1.0)
                        if g['h'] == team:
                            ra, rd = g['st'][k][0] / lmh, g['st'][k][1] / lma
                        else:
                            ra, rd = g['st'][k][1] / lma, g['st'][k][0] / lmh
                        if g['liga'] not in EUROPA:
                            ra, rd = 1 + 0.6 * (ra - 1), 1 + 0.6 * (rd - 1)
                        fa += w * ra; fd += w * rd; wa += w; n += 1
                    return (fa + PRIOR_K.get(k, PRIOR)) / (wa + PRIOR_K.get(k, PRIOR)), (fd + PRIOR_K.get(k, PRIOR)) / (wa + PRIOR_K.get(k, PRIOR)), n
                for w, g in zip(W, G):
                    if g['h'] == team:
                        fa += w * g['st'][k][0] / mh; fd += w * g['st'][k][1] / ma; wa += w; n += 1
                    elif g['a'] == team:
                        fa += w * g['st'][k][1] / ma; fd += w * g['st'][k][0] / mh; wa += w; n += 1
                return (fa + PRIOR_K.get(k, PRIOR)) / (wa + PRIOR_K.get(k, PRIOR)), (fd + PRIOR_K.get(k, PRIOR)) / (wa + PRIOR_K.get(k, PRIOR)), n
            ah, dh, nh = rate(casa)
            aa, da, na = rate(fora)
            esp[k] = [mh * ah * da, ma * aa * dh]
            forca[k] = {'casa': [round(ah, 3), round(dh, 3)], 'fora': [round(aa, 3), round(da, 3)]}
        n_casa = len(jogos_eq[casa]) if euro else sum(1 for g in G if casa in (g['h'], g['a']))
        n_fora = len(jogos_eq[fora]) if euro else sum(1 for g in G if fora in (g['h'], g['a']))

        # médias da liga para vermelhos e penáltis
        lg_ama = sum(w * sum(g['st']['ama']) for w, g in zip(W, G)) / SW
        lg_ver = sum(w * sum(g['ver']) for w, g in zip(W, G)) / SW
        P = [(w, g) for w, g in zip(W, G) if g.get('pen') is not None]
        lg_pen = (sum(w * g['pen'] for w, g in P) / sum(w for w, _ in P)) if P else None

        # árbitro: razão observada / média da liga, encolhida (todas as ligas onde apitou)
        arb = None
        if arbitro:
            T = [g for g in self._todas(d0) if g.get('ref') and refkey(g['ref']) == refkey(arbitro)]
            if T:
                # comparar com a média da liga de cada jogo
                med = {}
                for g in T:
                    if g['liga'] not in med:
                        GL = self._hist(g['liga'], d0) or G
                        med[g['liga']] = (sum(sum(x['st']['ama']) for x in GL) / len(GL), sum(sum(x['ver']) for x in GL) / len(GL),
                                          sum(sum(x['st']['fal']) for x in GL) / len(GL))
                ww = [0.5 ** (_dias(d0, g['d']) / (HALF * 2)) for g in T]
                sw = sum(ww)
                obs_a = sum(w * sum(g['st']['ama']) / med[g['liga']][0] for w, g in zip(ww, T))
                obs_v = sum(w * sum(g['ver']) / max(med[g['liga']][1], 0.05) for w, g in zip(ww, T))
                obs_f = sum(w * sum(g['st']['fal']) / med[g['liga']][2] for w, g in zip(ww, T))
                arb = {'nome': arbitro, 'jogos': len(T),
                       'ama': (obs_a + 8) / (sw + 8), 'ver': (obs_v + 25) / (sw + 25), 'fal': (obs_f + 12) / (sw + 12),
                       'cart_jogo': round(sum(sum(g['st']['ama']) for g in T) / len(T), 2)}
            else:
                arb = {'nome': arbitro, 'jogos': 0, 'ama': 1.0, 'ver': 1.0, 'fal': 1.0, 'cart_jogo': None}

        # dérbi: aprendido com todos os dérbis passados (todas as ligas), relativo à média da liga do jogo
        der = None
        if e_derbi(casa, fora):
            D = [g for g in self._todas(d0) if e_derbi(g['h'], g['a'])]
            der = {}
            medias = {}
            for k in KEYS + ['ver']:
                obs = n = 0.0
                for g in D:
                    if g['liga'] not in medias:
                        GL = self._hist(g['liga'], d0) or G
                        medias[g['liga']] = {kk: sum(sum(x['st'][kk]) for x in GL) / len(GL) for kk in KEYS}
                        medias[g['liga']]['ver'] = max(0.05, sum(sum(x['ver']) for x in GL) / len(GL))
                    v = sum(g['ver']) if k == 'ver' else sum(g['st'][k])
                    obs += v / medias[g['liga']][k]
                    n += 1
                prior = 30 if k == 'ver' else 15
                der[k] = (obs + prior) / (n + prior)
            der['n'] = len(D)

        # dispersão (variância/média) dos totais na liga
        disp = {}
        for k in KEYS:
            tot = [sum(g['st'][k]) for g in G[-600:]]
            m = sum(tot) / len(tot)
            v = sum((x - m) ** 2 for x in tot) / len(tot)
            disp[k] = max(1.0, v / m)

        # dispersão de cada equipa num jogo (casa e fora juntas)
        # (variância à volta da média de cada equipa, para não contar como «acaso» a diferença entre equipas)
        disp_eq = {}
        GG = G[-600:]
        for k in EQ_KEYS:
            por_eq = {}
            for g in GG:
                por_eq.setdefault((g['h'], 0), []).append(g['st'][k][0])
                por_eq.setdefault((g['a'], 1), []).append(g['st'][k][1])
            num = den = 0.0
            for xs in por_eq.values():
                if len(xs) < 4:
                    continue
                m = sum(xs) / len(xs)
                num += sum((x - m) ** 2 for x in xs) * len(xs) / (len(xs) - 1)
                den += sum(xs)
            disp_eq[k] = max(1.0, num / den) if den else 1.0

        # totais esperados com ajustes
        mult = {k: 1.0 for k in KEYS}
        if der:
            for k in KEYS:
                mult[k] *= der[k]
        if arb and arb['jogos']:
            mult['ama'] *= arb['ama']
            mult['fal'] *= arb['fal'] ** 0.5
        for k in KEYS:
            esp[k] = [x * mult[k] for x in esp[k]]

        pr = {}
        for k in KEYS:
            mu = sum(esp[k])
            dk = 1.0 if k == 'gol' else disp[k] * (0.92 if (k == 'ama' and arb and arb['jogos']) else 1.0)
            for L in LINES[k]:
                pr[f'{k}>{L}'] = round(mais_de(L, mu, dk), 4)
        for k in EQ_KEYS:   # linhas de cada equipa
            for lado, mu in (('c', esp[k][0]), ('f', esp[k][1])):
                for L in EQ_LINES[k]:
                    pr[f'{k}_{lado}>{L}'] = round(mais_de(L, mu, disp_eq[k]), 4)
        lh, la = esp['gol']
        pr['btts'] = round((1 - math.exp(-lh)) * (1 - math.exp(-la)), 4)
        # golos de cada equipa
        pr['gol_casa>0.5'] = round(1 - math.exp(-lh), 4)
        pr['gol_fora>0.5'] = round(1 - math.exp(-la), 4)
        vm = lg_ver * (arb['ver'] if arb and arb['jogos'] else 1.0) * (der['ver'] if der else 1.0)
        pr['ver'] = round(1 - math.exp(-vm), 4)
        if lg_pen is not None:
            pr['pen'] = round(1 - math.exp(-lg_pen), 4)

        return {
            'esp': {k: [round(x, 2) for x in v] for k, v in esp.items()},
            'pr': pr,
            'arbitro': ({**arb, 'ama': round(arb['ama'], 3), 'ver': round(arb['ver'], 3), 'fal': round(arb['fal'], 3)} if arb else None),
            'derbi': ({k: round(v, 3) for k, v in der.items()} if der else None),
            'media_liga': {'ama': round(lg_ama, 2), 'ver': round(lg_ver, 3), 'pen': round(lg_pen, 3) if lg_pen is not None else None},
            'amostra': {'casa': n_casa, 'fora': n_fora, 'liga': len(G)},
            'forca': forca,
            'europa': euro,
        }


def resultado(pr_key: str, jogo: dict) -> bool | None:
    """Confere uma linha com o jogo acabado. jogo tem st, ver, pen."""
    if pr_key == 'btts':
        return jogo['st']['gol'][0] > 0 and jogo['st']['gol'][1] > 0
    if pr_key == 'gol_casa>0.5':
        return jogo['st']['gol'][0] > 0
    if pr_key == 'gol_fora>0.5':
        return jogo['st']['gol'][1] > 0
    if pr_key == 'ver':
        return sum(jogo['ver']) > 0
    if pr_key == 'pen':
        return None if jogo.get('pen') is None else jogo['pen'] > 0
    k, L = pr_key.split('>')
    if '_' in k:
        base, lado = k.split('_')
        if base not in EQ_KEYS or lado not in ('c', 'f'):
            return None
        return jogo['st'][base][0 if lado == 'c' else 1] > float(L)
    if k not in KEYS:
        return None
    return sum(jogo['st'][k]) > float(L)
