"""Robô da Miss Ada: recolhe jogos e estatísticas, prevê os próximos jogos, congela as previsões antes do
apito, confere depois e publica dados/ada.json para a app. Só leitura de fontes grátis; sem odds.

Uso: python robo/ada.py [pasta_dados]   (por omissão ./dados)
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fontes as F  # noqa: E402
import modelo as M  # noqa: E402
import notificar as N  # noqa: E402

INICIO = datetime(2025, 7, 1, tzinfo=timezone.utc)   # história usada (época passada + a atual)
HORAS = 60            # prevê os jogos das próximas 60 horas
ORCAMENTO = 9000      # máximo de resumos da ESPN por corrida
DEST_MIN = 0.80       # destaque = linha com 80% ou mais
DEST_MERC = {'gol': (1.5, 3.5), 'can': (7.5, 12.5), 'ama': (2.5, 6.5), 'rem': (20.5, 28.5), 'bal': (6.5, 10.5), 'fal': (20.5, 28.5),
             'can_c': (2.5, 6.5), 'can_f': (2.5, 6.5), 'rem_c': (8.5, 16.5), 'rem_f': (8.5, 16.5), 'bal_c': (2.5, 6.5), 'bal_f': (2.5, 6.5)}
# famílias por ordem de prioridade: na Betano (Portugal) há cantos e remates, mas não cartões → os cartões ficam em 4.º
FAMILIAS = [('can', ('can', 'can_c', 'can_f')), ('rem', ('rem', 'rem_c', 'rem_f', 'bal', 'bal_c', 'bal_f')), ('gol', ('gol', 'btts')),
            ('v2', ('v2_c', 'v2_f')),
            ('ama', ('ama',)), ('fal', ('fal',))]
FAM_DE = {m: f for f, ms in FAMILIAS for m in ms}
GRUPOS = ['gol', 'can', 'ama', 'rem', 'bal', 'fal', 'btts', 'ver', 'pen']
# autocorreção: quando um escalão de percentagens (ex.: 80–90% nos cantos) tem jogos conferidos suficientes e o que aconteceu
# se afasta do que ela disse, as previsões seguintes desse escalão são puxadas na direção certa (com travão)
CORR_MIN = 40         # previsões conferidas num escalão antes de mexer
CORR_K = 100          # travão: com 100 previsões conferidas corrige metade do desvio
FAM_V2 = ('can', 'rem', 'bal', 'can_eq', 'rem_eq', 'bal_eq')   # famílias que mudaram no modelo v2
# boletim seguro do dia: no máximo uma seleção por jogo, cada uma com 82%+, juntas acima de 70%
BOL_MIN_P = 0.82
BOL_ALVO = 0.70
BOL_MAX = 6
# 13/12/2026: só entra no boletim e nos destaques o que se pode apostar nas casas portuguesas (vimos Betano, Betclic e
# Solverde): cantos (todas), remates e remates à baliza (Betano) e golos (todas). Cartões e faltas não há em nenhuma →
# continuam a ser calculados, guardados e autocorrigidos (estudo), mas só aparecem na ficha do jogo.
APOSTAVEL = ('can', 'rem', 'gol', 'v2')       # v2 = «ganha ou chega a +2 golos» (Betano e Betclic), desde 13/12/2026
BOL_FAM = APOSTAVEL                      # prioridade no boletim: cantos, remates, golos
try:
    from zoneinfo import ZoneInfo
    LISBOA = ZoneInfo('Europe/Lisbon')
except Exception:  # noqa: BLE001
    LISBOA = timezone.utc


def dia_lx(iso: str) -> str:
    return F.utc(iso).astimezone(LISBOA).strftime('%Y-%m-%d')


def migrar_modelo(agg: dict) -> bool:
    """Modelo novo: a autocorreção das famílias que mudaram recomeça; o que tinha aprendido fica guardado."""
    if agg.get('modelo_v', 1) == M.MODELO_V:
        return False
    cb = agg.get('cal_bruto') or {}
    velho = {g: cb.pop(g) for g in FAM_V2 if g in cb}
    if velho:
        agg.setdefault('cal_bruto_antigo', {})[str(agg.get('modelo_v', 1))] = velho
    agg['modelo_v'] = M.MODELO_V
    return True


# ---------- 🧠 cérebro «fugir»: a Ada aprende sozinha onde falha mais do que promete ----------
# Uma «zona» é liga × mercado × lado (ex.: «Liga Portugal · cantos do jogo · menos»), e também o mesmo mercado e lado em
# todas as ligas juntas. Em cada jogo conferido conta, por zona, a linha mais apertada que ela dava com 75% ou mais (uma por
# jogo, para não contar a mesma coisa várias vezes). Quando uma zona tem 30+ jogos e acerta 5+ pontos abaixo do que
# prometia, e isso já não se explica por sorte, fica «a fugir»: sai dos destaques e do boletim e aparece como aviso.
ZONA_P = 0.75
ZONA_MIN = 30
ZONA_DESVIO = 0.05
ZONA_Z = -1.65
ZONA_GRUPOS = ('gol', 'can', 'rem', 'bal', 'can_eq', 'rem_eq', 'bal_eq', 'btts', 'v2_eq')


def tipo_jogo(pr: dict, derbi=None) -> str | None:
    """Tipo de jogo, para o cérebro «fugir» (13/12/2026): dérbi, favorito claro (vitória 60%+) ou equilibrado."""
    if derbi:
        return 'derbi'
    v = max(pr.get('vit_c') or 0, pr.get('vit_f') or 0)
    if not v:
        return None                       # previsões antigas, sem vitória calculada
    return 'claro' if v >= 0.60 else 'equilibrado'


def zona_de(liga: str, k: str, lado: str, tipo: str | None = None) -> tuple[str, ...]:
    z = (f'{liga}|{grupo(k)}|{lado}', f'todas|{grupo(k)}|{lado}')
    return z + (f'tipo:{tipo}|{grupo(k)}|{lado}',) if tipo else z


def zonas_do_jogo(pr: dict) -> dict:
    """Por zona (sem liga), a linha mais apertada com 75%+ neste jogo: {(grupo, lado, equipa): (k, p_prometida)}."""
    out = {}
    for k, p in pr.items():
        g = grupo(k)
        if g not in ZONA_GRUPOS:
            continue
        b = k.split('>')[0]
        eq = 'c' if b.endswith('_c') else 'f' if b.endswith('_f') else ''
        for lado, q in (('mais', p),) if g == 'v2_eq' else (('mais', p), ('menos', 1 - p)):
            if q >= ZONA_P:
                chave = (g, lado, eq)
                if chave not in out or q < out[chave][1]:
                    out[chave] = (k, q)
    return out


def limpar_fugir(fug: list) -> list:
    """Um aviso por zona (o mais forte), no máximo 4."""
    melhor = {}
    for f in fug:
        if f['zona'] not in melhor or f['p'] > melhor[f['zona']]['p']:
            melhor[f['zona']] = f
    return sorted(melhor.values(), key=lambda f: -f['p'])[:4]


def zonas_fracas(agg: dict) -> dict:
    out = {}
    for z, (n, h, sp) in (agg.get('zonas') or {}).items():
        if n < ZONA_MIN:
            continue
        pm = sp / n
        dz = (h - sp) / math.sqrt(max(1e-9, n * pm * (1 - pm)))
        if (h - sp) / n <= -ZONA_DESVIO and dz <= ZONA_Z:
            out[z] = {'n': n, 'prometia': round(pm, 3), 'acertou': round(h / n, 3)}
    return out


def a_fugir(liga: str, k: str, lado: str, fracas: dict, tipo: str | None = None) -> dict | None:
    for z in zona_de(liga, k, lado, tipo):
        if z in fracas:
            return {'zona': z, **fracas[z]}
    return None


def pr_compacto(pr: dict) -> dict:
    """Para a app: linhas praticamente certas (abaixo de 2% ou acima de 98%) ficam de fora; 3 casas decimais."""
    return {k: round(v, 3) for k, v in pr.items() if '>' not in k or 0.02 <= v <= 0.98}


def semear(agg: dict, pasta: Path | None = None) -> bool:
    """Uma só vez por modelo: a autocorreção do modelo novo arranca com o que o estudo às cegas já mostrou
    (Portugal + Inglaterra, cada escalão limitado a 300 previsões, para os jogos novos continuarem a mandar)."""
    if agg.get('semente') == M.MODELO_V:
        return False
    f = (pasta or Path(__file__).parent) / f'semente_v{M.MODELO_V}.json'
    if not f.exists():
        return False
    S = json.loads(f.read_text(encoding='utf-8'))
    if S.get('modelo_v') != M.MODELO_V:
        return False
    cb = agg.setdefault('cal_bruto', {})
    for g, bins in S['cal_bruto'].items():
        cur = cb.setdefault(g, [[0, 0, 0.0] for _ in range(10)])
        for i, (n, h, sp) in enumerate(bins):
            cur[i][0] += n; cur[i][1] += h; cur[i][2] = round(cur[i][2] + sp, 4)
    agg['semente'] = M.MODELO_V
    return True


def correcao(agg: dict) -> dict:
    """Desvio a somar em cada escalão, aprendido com as previsões BRUTAS já conferidas."""
    out = {}
    for g, B in (agg.get('cal_bruto') or {}).items():
        d = [round((b[1] - b[2]) / (b[0] + CORR_K), 4) if b[0] >= CORR_MIN else 0.0 for b in B]
        if any(d):
            out[g] = d
    return out


def corrigir(pr: dict, corr: dict) -> dict:
    out = {}
    for k, p in pr.items():
        C = corr.get(grupo(k))
        if C:
            p = min(0.99, max(0.01, p + C[min(9, int(p * 10))]))
        out[k] = round(p, 4)
    todas = list(M.LINES.items()) + [(f'{b}_{l}', Ls) for b, Ls in M.EQ_LINES.items() for l in ('c', 'f')]
    for m, Ls in todas:                    # as linhas continuam por ordem (mais de 9,5 nunca acima de mais de 8,5)
        topo = 1.0
        for L in Ls:
            key = f'{m}>{L}'
            if key in out:
                out[key] = min(out[key], topo)
                topo = out[key]
    return out


def montar_boletim(itens: list[dict]) -> dict | None:
    cand = []
    for it in itens:
        if it.get('europa'):
            continue                                  # competições europeias: menos testadas, ficam de fora
        for fam in BOL_FAM:                           # a primeira família (por prioridade) que tiver 82%+
            ds = [d for d in it.get('dest', []) if FAM_DE.get(d['m']) == fam and d['p'] >= BOL_MIN_P]
            if ds:
                d = max(ds, key=lambda x: x['p'])
                cand.append({**d, 'id': it['id'], 'liga': it['liga'], 'casa': it['casa'], 'fora': it['fora'], 'data': it['data']})
                break
    cand.sort(key=lambda c: (BOL_FAM.index(FAM_DE[c['m']]), -c['p']))
    sel, prod = [], 1.0
    for c in cand:
        if len(sel) >= BOL_MAX or prod * c['p'] < BOL_ALVO:
            continue
        sel.append(c)
        prod *= c['p']
    return {'sel': sel, 'p': round(prod, 4)} if sel else None


def ler(p: Path, defeito):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return defeito


def gravar(p: Path, obj, compacto=True):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':') if compacto else None, indent=None if compacto else 1), encoding='utf-8')


def grupo(k: str) -> str:
    if k.startswith('gol_'):
        return 'gol'
    b = k.split('>')[0]
    return b.split('_')[0] + '_eq' if b[-2:] in ('_c', '_f') else b


def destaques(pr: dict, casa: str = '', fora: str = '', liga: str = '', fracas: dict | None = None, fugir: list | None = None, tipo: str | None = None) -> list[dict]:
    """Por mercado, a linha mais «apertada» que ainda tem 80%+ (mais de ou menos de); depois, um por família
    que se possa apostar em Portugal (cantos, remates, golos), o mais seguro de cada uma."""
    cand_m = []
    for m, (lo, hi) in DEST_MERC.items():
        base = m.split('_')[0]
        Ls = M.EQ_LINES[base] if '_' in m else M.LINES[m]
        cand = []
        for L in Ls:
            p = pr.get(f'{m}>{L}')
            if p is None or L < lo or L > hi:
                continue
            if p >= DEST_MIN:
                cand.append({'k': f'{m}>{L}', 'lado': 'mais', 'm': m, 'L': L, 'p': p})
            if 1 - p >= DEST_MIN:
                cand.append({'k': f'{m}>{L}', 'lado': 'menos', 'm': m, 'L': L, 'p': round(1 - p, 4)})
        if fracas:
            ok = []
            for c in cand:
                f = a_fugir(liga, c['k'], c['lado'], fracas, tipo)
                if f:
                    if fugir is not None:
                        fugir.append({**c, **f})
                else:
                    ok.append(c)
            cand = ok
        if cand:
            cand_m.append(min(cand, key=lambda c: c['p']))
    for m in ('v2_c', 'v2_f'):
        p2 = pr.get(m)
        if p2 is not None and p2 >= DEST_MIN:
            c = {'k': m, 'lado': 'mais', 'm': m, 'L': 0, 'p': p2}
            f = a_fugir(liga, m, 'mais', fracas, tipo) if fracas else None
            if f:
                if fugir is not None:
                    fugir.append({**c, **f})
            else:
                cand_m.append(c)
    b = pr.get('btts')
    if b is not None and (b >= DEST_MIN or 1 - b >= DEST_MIN):
        cand_m.append({'k': 'btts', 'lado': 'mais' if b >= DEST_MIN else 'menos', 'm': 'btts', 'L': 0, 'p': b if b >= DEST_MIN else round(1 - b, 4)})
    out = []
    for fam, _ in FAMILIAS:
        if fam not in APOSTAVEL:          # cartões e faltas: não há nas casas portuguesas
            continue
        cs = [c for c in cand_m if FAM_DE[c['m']] == fam]
        if cs:
            c = max(cs, key=lambda x: x['p'])
            c['fam'] = fam
            if c['m'].endswith('_c'):
                c['eq'] = casa
            elif c['m'].endswith('_f'):
                c['eq'] = fora
            out.append(c)
    return out[:4]


ONZE_HORAS = 3        # procura os titulares nos jogos que começam nas próximas 3 horas


def habituais(hist: dict, equipa: str, antes: str, onzes: dict, liga_de: dict) -> tuple[set, int]:
    """Jogadores titulares em pelo menos 4 dos últimos 5 jogos da equipa (onzes guardados ou pedidos à ESPN)."""
    G = sorted([g for g in hist.values() if equipa in (g['h'], g['a']) and g['data'] < antes], key=lambda g: g['data'])[-5:]
    cont, n = Counter(), 0
    for g in G:
        if g['id'] not in onzes:
            try:
                onzes[g['id']] = F.onze(g['liga'], g['id']) or []
            except Exception:  # noqa: BLE001
                onzes[g['id']] = []
        xi = onzes[g['id']]
        if not xi:
            continue
        n += 1
        cont.update(xi[0] if g['h'] == equipa else xi[1])
    return ({p for p, c in cont.items() if c >= 4} if n >= 4 else set()), n


def para_modelo(g: dict) -> dict:
    return {**g, 'd': F.utc(g['data'])}


def casar_arbitros(hist: dict, fd: list[dict]) -> tuple[int, dict]:
    """Liga os nomes do football-data aos da ESPN (pelo dia e pelo resultado) e põe o árbitro nos jogos."""
    por_dia = defaultdict(list)
    for g in hist.values():
        if g['liga'] in F.FD_DIV.values():
            por_dia[(g['liga'], F.utc(g['data']).date())].append(g)
    votos = defaultdict(Counter)

    def sim(a, b):
        A, B = set(M.nz(a).split()), set(M.nz(b).split())
        return len(A & B) / max(1, len(A | B)) + (0.3 if M.nz(a)[:4] == M.nz(b)[:4] else 0)
    for r in fd:
        if r.get('prox') or not r.get('g') or r['g'][0] in (None, ''):
            continue
        for dd in (0, -1, 1):
            for g in por_dia.get((r['liga'], (r['d'] + timedelta(days=dd)).date()), []):
                try:
                    if [int(r['g'][0]), int(r['g'][1])] != g['st']['gol']:
                        continue
                except ValueError:
                    continue
                if sim(r['h'], g['h']) + sim(r['a'], g['a']) > 0.25:
                    votos[r['h']][g['h']] += 1
                    votos[r['a']][g['a']] += 1
    alias = {fdn: c.most_common(1)[0][0] for fdn, c in votos.items() if c}
    n = 0
    idx = defaultdict(list)
    for g in hist.values():
        idx[(g['liga'], g['h'], g['a'])].append(g)
    for r in fd:
        h, a = alias.get(r['h']), alias.get(r['a'])
        if not h or not a or r.get('prox'):
            continue
        for g in idx.get((r['liga'], h, a), []):
            if abs((F.utc(g['data']) - r['d']).days) <= 2 and not g.get('ref'):
                g['ref'] = r['ref']
                n += 1
    return n, alias


def main(pasta: str = 'dados') -> dict:
    D = Path(pasta)
    hist = ler(D / 'historico.json', {})          # id → jogo acabado
    estado = ler(D / 'estado.json', {'meses_feitos': {}})
    prev = ler(D / 'previsoes.json', {})          # id → previsão congelada (jogos ainda por conferir)
    agg = ler(D / 'estatisticas.json', {})
    # modelo v2: a autocorreção de cantos e remates recomeça do zero (o que aprendeu era sobre o modelo antigo);
    # o que tinha aprendido fica guardado em cal_bruto_antigo. Golos e cartões continuam com o que já sabiam.
    migrar_modelo(agg)
    agora = F.agora()
    log = []
    if semear(agg):
        log.append(f'autocorreção do modelo v{M.MODELO_V}: arrancou com o estudo às cegas')

    # 1) história: meses por liga (os meses já fechados não se repetem)
    pedir = []
    proximos = []
    for liga in F.LIGAS:
        feitos = set(estado['meses_feitos'].get(liga, []))
        for m in F.meses(INICIO, agora):
            if m in feitos:
                continue
            try:
                evs = F.eventos(liga, m)
            except Exception as e:  # noqa: BLE001
                log.append(f'{liga} {m}: {e}')
                continue
            novos = [e for e in evs if e['feito'] and e['id'] not in hist]
            pedir += [(liga, e['id']) for e in novos]
            fim_mes = datetime(int(m[:4]) + (m[4:] == '12'), (int(m[4:]) % 12) + 1, 1, tzinfo=timezone.utc)
            if fim_mes + timedelta(days=3) < agora and not novos and all(e['feito'] or e['estado'] == 'post' for e in evs):
                estado['meses_feitos'].setdefault(liga, []).append(m)
        for dd in range(-1, 4):   # a ESPN não aceita intervalos de datas: um pedido por dia
            try:
                proximos += F.eventos(liga, f'{agora + timedelta(days=dd):%Y%m%d}')
            except Exception as e:  # noqa: BLE001
                log.append(f'{liga} {agora + timedelta(days=dd):%d/%m}: {e}')
    pedir = pedir[:ORCAMENTO]
    with cf.ThreadPoolExecutor(8) as ex:
        for r in ex.map(lambda x: _resumo_seguro(*x), pedir):
            if r:
                hist[r['id']] = r
    log.append(f'resumos novos: {len(pedir)}; história: {len(hist)} jogos')

    # 2) árbitros (Inglaterra e Escócia)
    fd = F.fd_arbitros(sorted({F.epoca_fd(agora - timedelta(days=365)), F.epoca_fd(agora)}))
    n_ref, alias = casar_arbitros(hist, fd)
    log.append(f'árbitros: {len(fd)} linhas football-data, {n_ref} jogos ganharam árbitro, {len(alias)} nomes casados')
    fd_prox = {}
    for r in fd:
        if r.get('prox') and alias.get(r['h']) and alias.get(r['a']):
            fd_prox[(r['liga'], alias[r['h']], alias[r['a']])] = r['ref']

    # 3) previsões dos próximos jogos (congeladas no apito)
    ada = M.Ada([para_modelo(g) for g in hist.values()])
    corr = correcao(agg)
    fracas = zonas_fracas(agg)
    jogos = []
    vistos = set()
    for e in sorted(proximos, key=lambda e: e['data']):
        if e['id'] in vistos:
            continue
        vistos.add(e['id'])
        ko = F.utc(e['data'])
        if e['estado'] == 'pre' and ko > agora and ko < agora + timedelta(hours=HORAS):
            arb = fd_prox.get((e['liga'], e['casa'], e['fora']))
            p = ada.prever(e['liga'], e['casa'], e['fora'], ko, arb)
            if not p:
                continue
            velho = prev.get(e['id']) or {}
            pr0 = p['pr']
            p['pr'] = corrigir(pr0, corr)
            item = {**{k: e[k] for k in ('id', 'liga', 'data', 'casa', 'fora', 'lc', 'lf')}, **p, 'pr0': pr0, 'corrigido': p['pr'] != pr0,
                    'dest': destaques(p['pr'], e['casa'], e['fora'], e['liga'], fracas, fug := [], tipo_jogo(p['pr'], p.get('derbi'))), 'fugir': limpar_fugir(fug), 'feito_em': agora.isoformat(timespec='minutes'), 'mv': M.MODELO_V}
            item.pop('forca', None)
            if velho.get('onze'):
                item['onze'] = velho['onze']
            prev[e['id']] = item
            jogos.append(item)
        elif e['id'] in prev and ko <= agora:
            j = dict(prev[e['id']])
            j['estado'], j['det'], j['res'] = e['estado'], e['det'], e['res']
            jogos.append(j)

    # 3b) onzes: nos jogos que começam em breve, quem dos titulares habituais ficou de fora (só informação, não mexe nas contas)
    onzes = ler(D / 'onzes.json', {})
    n_onze = 0
    for gid, pv in prev.items():
        ko = F.utc(pv['data'])
        if not (agora < ko < agora + timedelta(hours=ONZE_HORAS)) or (pv.get('onze') or {}).get('ok'):
            continue
        try:
            xi = F.onze(pv['liga'], gid)
        except Exception:  # noqa: BLE001
            xi = None
        if not xi:
            continue
        info = {'ok': True, 'em': agora.isoformat(timespec='minutes')}
        for lado, eq, hoje in (('casa', pv['casa'], xi[0]), ('fora', pv['fora'], xi[1])):
            hab, n = habituais(hist, eq, pv['data'], onzes, {})
            info[lado] = {'faltam': sorted(hab - set(hoje)), 'hab': len(hab), 'jogos': n}
        pv['onze'] = info
        n_onze += 1
    for j in jogos:                      # a lista publicada leva o mesmo
        if j['id'] in prev and prev[j['id']].get('onze'):
            j['onze'] = prev[j['id']]['onze']
    if len(onzes) > 6000:
        onzes = dict(list(onzes.items())[-4000:])
    log.append(f'onzes: {n_onze} jogo(s) com titulares conhecidos')

    # 4) conferir as previsões dos jogos acabados
    recentes = ler(D / 'recentes.json', [])
    arquivo = defaultdict(list)
    conferidos = 0
    for gid in list(prev):
        g = hist.get(gid)
        pv = prev[gid]
        if not g:
            if F.utc(pv['data']) < agora - timedelta(days=5):
                prev.pop(gid)               # adiado/cancelado: não conta
            continue
        res = {k: M.resultado(k, g) for k in pv['pr']}
        for nome, PR in (('cal', pv['pr']), ('cal_bruto', pv.get('pr0') or pv['pr'])):
            for k, p in PR.items():
                y = res.get(k)
                if y is None:
                    continue
                if nome == 'cal_bruto' and grupo(k) in FAM_V2 and pv.get('mv', 1) != M.MODELO_V:
                    continue                # previsão do modelo antigo: não ensina a autocorreção do modelo novo
                b = min(9, int(p * 10))
                a = agg.setdefault(nome, {}).setdefault(grupo(k), [[0, 0, 0.0] for _ in range(10)])
                a[b][0] += 1; a[b][1] += int(y); a[b][2] = round(a[b][2] + p, 4)
        if pv.get('mv', 1) == M.MODELO_V:           # 🧠 zonas: o que ela prometia com 75%+ e o que aconteceu
            for (g_, lado, _eq), (k, q) in zonas_do_jogo(pv['pr']).items():
                y = res.get(k)
                if y is None:
                    continue
                ok = y if lado == 'mais' else not y
                for z in zona_de(pv['liga'], k, lado, tipo_jogo(pv['pr'], pv.get('derbi'))):
                    a = agg.setdefault('zonas', {}).setdefault(z, [0, 0, 0.0])
                    a[0] += 1; a[1] += int(ok); a[2] = round(a[2] + q, 4)
        dres = []
        for d in pv.get('dest', []):
            y = res.get(d['k'])
            if y is None:
                continue
            ok = y if d['lado'] == 'mais' else not y
            s = agg.setdefault('dest', {}).setdefault(grupo(d['k']), [0, 0, 0.0])
            s[0] += 1; s[1] += int(ok); s[2] = round(s[2] + d['p'], 4)
            dres.append({**d, 'ok': ok})
        tot = {k: sum(v) for k, v in g['st'].items()}
        reg = {'id': gid, 'liga': pv['liga'], 'data': pv['data'], 'casa': pv['casa'], 'fora': pv['fora'], 'lc': pv.get('lc'), 'lf': pv.get('lf'),
               'tot': {**tot, 'ver': sum(g['ver']), 'pen': g.get('pen')}, 'esp': {k: round(sum(v), 1) for k, v in pv['esp'].items()}, 'dest': dres,
               'derbi': bool(pv.get('derbi')), 'arbitro': (pv.get('arbitro') or {}).get('nome')}
        recentes.insert(0, reg)
        arquivo[pv['data'][:7]].append({**reg, 'pr': pv['pr'], 'pr0': pv.get('pr0'), 'res': {k: v for k, v in res.items() if v is not None}})
        prev.pop(gid)
        conferidos += 1
    recentes = sorted(recentes, key=lambda r: r['data'], reverse=True)[:150]
    for mes, regs in arquivo.items():
        A = ler(D / 'arquivo' / f'{mes}.json', [])
        ids = {r['id'] for r in A}
        A += [r for r in regs if r['id'] not in ids]
        gravar(D / 'arquivo' / f'{mes}.json', A)
    log.append(f'conferidos agora: {conferidos}; por conferir: {len(prev)}')

    # 5) boletim seguro: um por dia (hora de Lisboa), refeito até ao apito do primeiro jogo e depois congelado
    bols = ler(D / 'boletins.json', {})
    for dia in sorted({dia_lx(v['data']) for v in prev.values()}):
        b = bols.get(dia)
        if b and (b.get('res') or any(F.utc(s['data']) <= agora for s in b['sel'])):
            continue                          # congelado
        itens = [v for v in prev.values() if dia_lx(v['data']) == dia and F.utc(v['data']) > agora]
        nb = montar_boletim(itens)
        if nb:
            bols[dia] = {**nb, 'dia': dia, 'feito_em': agora.isoformat(timespec='minutes')}
        elif dia in bols:
            bols.pop(dia)
    for dia, b in bols.items():
        if b.get('res') or not all(s['id'] in hist for s in b['sel']):
            continue
        oks = []
        for s_ in b['sel']:
            y = M.resultado(s_['k'], hist[s_['id']])
            oks.append(None if y is None else (y if s_['lado'] == 'mais' else not y))
        if any(o is None for o in oks):
            continue
        for s_, o in zip(b['sel'], oks):
            s_['ok'] = o
        b['res'] = all(oks)
        st = agg.setdefault('boletins', [0, 0, 0.0])
        st[0] += 1; st[1] += int(b['res']); st[2] = round(st[2] + b['p'], 4)
    # boletins sem jogos conferidos ao fim de 5 dias (adiados): saem
    for dia in [d for d, b in bols.items() if not b.get('res') and F.utc(max(s['data'] for s in b['sel'])) < agora - timedelta(days=5)]:
        bols.pop(dia)
    bols = dict(sorted(bols.items())[-120:])
    agg['fracas'] = zonas_fracas(agg)            # 🧠 zonas onde ela falha mais do que promete (a fugir)
    agg['correcao'] = {g: {'n': sum(b[0] for b in (agg.get('cal_bruto') or {}).get(g, [])), 'max': round(max(abs(x) for x in d), 3)} for g, d in correcao(agg).items()}

    # 5b) notificações (só com o segredo ADA_VAPID_PRIVATE)
    try:
        notif = N.correr(D, bols, estado, agora.astimezone(LISBOA))
    except Exception as e:  # noqa: BLE001
        notif = {'n': 0, 'info': f'notificações: erro {e}'[:120]}
    log.append(notif.get('info', ''))

    # 6) publicar
    pub = {
        'atualizado': agora.isoformat(timespec='minutes'),
        'ligas': {k: {'nome': v, 'bandeira': F.BANDEIRA.get(k.split('.')[0], '')} for k, v in F.LIGAS.items()},
        'jogos': [{**{k: v for k, v in j.items() if k != 'pr0'}, 'pr': pr_compacto(j.get('pr') or {})} for j in sorted(jogos, key=lambda j: j['data'])],
        'estatisticas': agg,
        'recentes': recentes[:60],
        'boletins': [bols[d] for d in sorted(bols, reverse=True)[:30]],
        # estatísticas finais dos jogos dos últimos 10 dias, para a app conferir os boletins que tu jogaste
        'finais': {g['id']: {'st': g['st'], 'ver': g['ver'], 'pen': g.get('pen'), 'gm': g.get('gm')} for g in hist.values() if F.utc(g['data']) > agora - timedelta(days=10)},
        'notif': {'n': notif.get('n', 0), 'h': notif.get('h', []), 'publica': N.VAPID_PUBLIC, 'caixa': N.CAIXA},
        'historia': {'jogos': len(hist), 'com_arbitro': sum(1 for g in hist.values() if g.get('ref')),
                     'por_liga': dict(Counter(g['liga'] for g in hist.values()))},
        'log': log,
    }
    gravar(D / 'historico.json', hist)
    gravar(D / 'estado.json', estado, compacto=False)
    gravar(D / 'previsoes.json', prev)
    gravar(D / 'estatisticas.json', agg, compacto=False)
    gravar(D / 'recentes.json', recentes)
    gravar(D / 'boletins.json', bols)
    gravar(D / 'onzes.json', onzes)
    gravar(D / 'ada.json', pub)
    print('\n'.join(log))
    return pub


def _resumo_seguro(liga, eid):
    try:
        return F.resumo(liga, eid)
    except Exception:  # noqa: BLE001
        return None


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'dados')
