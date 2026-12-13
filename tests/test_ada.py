"""Testes da Miss Ada sem rede: modelo, destaques, congelar e conferir, árbitros."""
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'robo'))
import modelo as M  # noqa: E402
import fontes as F  # noqa: E402
import ada as A  # noqa: E402
import notificar as N  # noqa: E402

EQ = ['Benfica', 'Sporting CP', 'FC Porto', 'Sporting Braga', 'Vitoria de Guimaraes', 'Casa Pia', 'Estoril', 'Arouca', 'Rio Ave', 'Gil Vicente']


def jogo_falso(i, d, h, a, rnd, liga='por.1'):
    forte = {'Benfica': 1.4, 'Sporting CP': 1.4, 'FC Porto': 1.3}
    gh = rnd.choice([0, 1, 1, 2, 2, 3, 4]) if forte.get(h) else rnd.choice([0, 0, 1, 1, 2])
    ga = rnd.choice([0, 1, 1, 2]) if forte.get(a) else rnd.choice([0, 0, 1, 1, 2])
    der = M.e_derbi(h, a)
    st = {'gol': [gh, ga], 'can': [rnd.randint(2, 8), rnd.randint(1, 6)], 'ama': [rnd.randint(0, 4) + (2 if der else 0), rnd.randint(0, 4) + (2 if der else 0)],
          'rem': [rnd.randint(8, 18), rnd.randint(5, 14)], 'bal': [rnd.randint(2, 7), rnd.randint(1, 5)], 'fal': [rnd.randint(9, 16), rnd.randint(9, 16)]}
    return {'id': str(i), 'liga': liga, 'data': d.isoformat().replace('+00:00', 'Z'), 'h': h, 'a': a, 'st': st,
            'ver': [int(rnd.random() < 0.12), int(rnd.random() < 0.12)], 'pen': int(rnd.random() < 0.3), 'ref': rnd.choice(['A Silva', 'B Costa', None])}


def historia(n=400, fim=None):
    rnd = random.Random(7)
    fim = fim or datetime(2026, 12, 1, tzinfo=timezone.utc)
    out = []
    for i in range(n):
        h, a = rnd.sample(EQ, 2)
        out.append(jogo_falso(1000 + i, fim - timedelta(days=(n - i) * 1.5), h, a, rnd))
    return out


class Modelo(unittest.TestCase):
    def test_probabilidades_coerentes(self):
        H = historia()
        ada = M.Ada([A.para_modelo(g) for g in H])
        p = ada.prever('por.1', 'Benfica', 'Casa Pia', datetime(2026, 12, 2, tzinfo=timezone.utc), None)
        self.assertIsNotNone(p)
        pr = p['pr']
        for k in M.KEYS:   # linhas mais altas → probabilidade mais baixa
            ps = [pr[f'{k}>{L}'] for L in M.LINES[k]]
            self.assertEqual(ps, sorted(ps, reverse=True), k)
            self.assertTrue(all(0 <= x <= 1 for x in ps))
        self.assertGreater(p['esp']['gol'][0], p['esp']['gol'][1])   # o Benfica marca mais do que o Casa Pia
        self.assertIn('ver', pr); self.assertIn('pen', pr); self.assertIn('btts', pr)

    def test_derbi_sobe_cartoes(self):
        H = historia(600)
        ada = M.Ada([A.para_modelo(g) for g in H])
        d0 = datetime(2026, 12, 2, tzinfo=timezone.utc)
        der = ada.prever('por.1', 'Benfica', 'Sporting CP', d0)
        self.assertIsNotNone(der['derbi'])
        self.assertGreater(der['derbi']['ama'], 1.1)
        self.assertIsNone(ada.prever('por.1', 'Benfica', 'Arouca', d0)['derbi'])

    def test_arbitro(self):
        H = historia()
        for g in H:
            if g['ref'] == 'A Silva':
                g['st']['ama'] = [5, 5]
        ada = M.Ada([A.para_modelo(g) for g in H])
        d0 = datetime(2026, 12, 2, tzinfo=timezone.utc)
        a = ada.prever('por.1', 'Arouca', 'Rio Ave', d0, 'A Silva')
        b = ada.prever('por.1', 'Arouca', 'Rio Ave', d0, None)
        self.assertGreater(a['arbitro']['ama'], 1.2)
        self.assertGreater(a['pr']['ama>4.5'], b['pr']['ama>4.5'])
        self.assertEqual(ada.prever('por.1', 'Arouca', 'Rio Ave', d0, 'Antonio Silva')['arbitro']['jogos'], a['arbitro']['jogos'])   # nome completo = abreviado
        c = ada.prever('por.1', 'Arouca', 'Rio Ave', d0, 'Desconhecido')
        self.assertEqual(c['arbitro']['jogos'], 0)

    def test_sem_historia(self):
        self.assertIsNone(M.Ada([]).prever('por.1', 'Benfica', 'Arouca', datetime(2026, 12, 2, tzinfo=timezone.utc)))

    def test_resultado(self):
        g = {'st': {'gol': [2, 1], 'can': [5, 5], 'ama': [2, 1], 'rem': [10, 10], 'bal': [4, 3], 'fal': [10, 12]}, 'ver': [0, 1], 'pen': 0}
        self.assertTrue(M.resultado('gol>2.5', g)); self.assertFalse(M.resultado('can>10.5', g)); self.assertTrue(M.resultado('btts', g))
        self.assertTrue(M.resultado('ver', g)); self.assertFalse(M.resultado('pen', g)); self.assertIsNone(M.resultado('pen', {**g, 'pen': None}))


class Destaques(unittest.TestCase):
    def test_linha_apertada(self):
        pr = {f'can>{L}': p for L, p in zip([6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5], [0.95, 0.9, 0.83, 0.7, 0.5, 0.3, 0.15])}
        d = A.destaques(pr)
        mais = [x for x in d if x['m'] == 'can']
        self.assertEqual(len(mais), 1)
        self.assertEqual(mais[0]['L'], 8.5)                       # a linha mais alta que ainda tem ≥80% (7.5 e 12.5 fora? 12.5 menos de 85%)
        pr2 = {f'gol>{L}': p for L, p in zip(M.LINES['gol'], [0.9, 0.6, 0.35, 0.15, 0.05])}
        g = [x for x in A.destaques(pr2) if x['m'] == 'gol'][0]
        self.assertEqual((g['lado'], g['L']), ('menos', 3.5))       # «menos de 3,5 golos» 85%


class Autocorrecao(unittest.TestCase):
    def test_puxa_na_direcao_certa(self):
        B = [[0, 0, 0.0] for _ in range(10)]
        B[8] = [300, 210, 255.0]            # disse ~85%, aconteceu 70%
        corr = A.correcao({'cal_bruto': {'can': B}})
        self.assertLess(corr['can'][8], -0.08)
        pr = {f'can>{L}': p for L, p in zip([6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5], [0.95, 0.9, 0.85, 0.7, 0.5, 0.3, 0.15])}
        c = A.corrigir(pr, corr)
        self.assertLess(c['can>8.5'], 0.85)
        self.assertEqual(c['can>10.5'], 0.5)                     # escalões sem desvio ficam iguais
        ps = [c[f'can>{L}'] for L in M.LINES['can'] if f'can>{L}' in c]
        self.assertEqual(ps, sorted(ps, reverse=True))           # a ordem das linhas mantém-se

    def test_sem_dados_nao_mexe(self):
        B = [[10, 2, 8.5]] + [[0, 0, 0.0]] * 9
        self.assertEqual(A.correcao({'cal_bruto': {'ama': B}}), {})


class Boletim(unittest.TestCase):
    def test_alvo_70(self):
        it = lambda i, p, m='can': {'id': str(i), 'liga': 'por.1', 'casa': f'C{i}', 'fora': f'F{i}', 'data': '2026-12-10T20:00Z',
                                     'dest': [{'k': f'{m}>8.5', 'lado': 'mais', 'm': m, 'L': 8.5, 'p': p}]}
        b = A.montar_boletim([it(1, 0.9), it(2, 0.88), it(3, 0.86), it(4, 0.81), it(5, 0.95, 'fal')])
        self.assertEqual([s['id'] for s in b['sel']], ['1', '2'])   # 0,9×0,88=0,79; ×0,86=0,68 < 70%; 81% e faltas ficam de fora
        self.assertGreaterEqual(b['p'], 0.70)
        self.assertIsNone(A.montar_boletim([it(4, 0.81)]))


class Prioridade(unittest.TestCase):
    def test_cantos_antes_dos_cartoes(self):
        it = {'id': '1', 'liga': 'por.1', 'casa': 'A', 'fora': 'B', 'data': '2026-12-10T20:00Z',
              'dest': [{'k': 'ama>2.5', 'lado': 'mais', 'm': 'ama', 'L': 2.5, 'p': 0.95}, {'k': 'can_c>3.5', 'lado': 'mais', 'm': 'can_c', 'L': 3.5, 'p': 0.85}]}
        b = A.montar_boletim([it])
        self.assertEqual(b['sel'][0]['m'], 'can_c')
        self.assertIsNone(A.montar_boletim([{**it, 'europa': True}]))   # europeus fora do boletim
        so_cartoes = {**it, 'dest': [it['dest'][0]]}
        self.assertIsNone(A.montar_boletim([so_cartoes]))                # só cartões → não entra no boletim

    def test_destaques_por_familia(self):
        pr = {'can_c>3.5': 0.86, 'can_c>4.5': 0.7, 'ama>2.5': 0.9, 'rem_f>8.5': 0.84, 'gol>1.5': 0.81}
        d = A.destaques(pr, 'Benfica', 'Arouca')
        self.assertEqual([x['fam'] for x in d], ['can', 'rem', 'gol'])   # cartões: não há nas casas portuguesas
        self.assertEqual(d[0]['eq'], 'Benfica'); self.assertEqual(d[1]['eq'], 'Arouca')
        self.assertEqual(A.grupo('can_c>3.5'), 'can_eq'); self.assertEqual(A.grupo('gol_casa>0.5'), 'gol')

    def test_linhas_de_equipa(self):
        H = historia()
        ada = M.Ada([A.para_modelo(g) for g in H])
        p = ada.prever('por.1', 'Benfica', 'Casa Pia', datetime(2026, 12, 2, tzinfo=timezone.utc))
        ps = [p['pr'][f'can_c>{L}'] for L in M.EQ_LINES['can']]
        self.assertEqual(ps, sorted(ps, reverse=True))
        g = {'st': {'gol': [1, 0], 'can': [6, 2], 'ama': [1, 1], 'rem': [15, 7], 'bal': [5, 2], 'fal': [10, 10]}, 'ver': [0, 0], 'pen': 0}
        self.assertTrue(M.resultado('can_c>5.5', g)); self.assertFalse(M.resultado('can_f>2.5', g)); self.assertTrue(M.resultado('rem_f>6.5', g))

    def test_europa(self):
        H = historia(400)
        rnd = random.Random(3)
        d0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for i in range(80):   # jogos europeus com equipas de duas ligas
            h, a = rnd.choice(EQ[:3]), rnd.choice(['Ajax', 'PSV', 'Feyenoord'])
            if i % 2: h, a = a, h
            H.append(jogo_falso(5000 + i, d0 - timedelta(days=200 - i * 2), h, a, rnd, liga='uefa.europa'))
        for i in range(150):
            h, a = rnd.sample(['Ajax', 'PSV', 'Feyenoord', 'Twente'], 2)
            H.append(jogo_falso(6000 + i, d0 - timedelta(days=300 - i * 2), h, a, rnd, liga='ned.1'))
        ada = M.Ada([A.para_modelo(g) for g in H])
        p = ada.prever('uefa.europa', 'FC Porto', 'Ajax', d0 + timedelta(days=1))
        self.assertIsNotNone(p); self.assertTrue(p['europa'])
        self.assertGreater(p['amostra']['casa'], 20)


class Onzes(unittest.TestCase):
    def test_habituais_e_faltas(self):
        hist = {str(i): {'id': str(i), 'liga': 'por.1', 'data': f'2026-11-{10 + i:02d}T20:00Z', 'h': 'Benfica', 'a': f'X{i}'} for i in range(5)}
        xi = ['GK', 'D1', 'D2', 'D3', 'D4', 'M1', 'M2', 'M3', 'A1', 'A2', 'Golo']
        onzes = {str(i): [xi if i != 2 else xi[:-1] + ['Outro'], []] for i in range(5)}
        hab, n = A.habituais(hist, 'Benfica', '2026-12-01', onzes, {})
        self.assertEqual(n, 5)
        self.assertIn('Golo', hab)                 # 4 de 5 jogos
        self.assertNotIn('Outro', hab)


class Notificacoes(unittest.TestCase):
    def test_mensagens(self):
        from datetime import datetime, timedelta, timezone
        agora = datetime.now(timezone.utc).replace(hour=12)
        hoje = agora.strftime('%Y-%m-%d')
        futuro = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat().replace('+00:00', 'Z')
        bols = {hoje: {'sel': [{'casa': 'Benfica', 'data': futuro}], 'p': 0.84},
                'antigo': {'sel': [{'casa': 'A', 'ok': True}, {'casa': 'B', 'ok': False}], 'p': 0.7, 'res': False}}
        bols[(agora - timedelta(days=1)).strftime('%Y-%m-%d')] = {'sel': [{'casa': 'A', 'ok': True}, {'casa': 'B', 'ok': False}], 'p': 0.7, 'res': False}
        est = {}
        m = N.mensagens(bols, est, agora)
        chaves = [x[0] for x in m]
        self.assertIn(f'bol|{hoje}', chaves)
        self.assertTrue(any(k.startswith('res|') and 'antigo' not in k for k in chaves))
        self.assertIn('Falhou por 1 seleção', [x for x in m if x[0].startswith('res|')][0][2])
        est['notif'] = chaves
        self.assertEqual(N.mensagens(bols, est, agora), [])          # não repete

    def test_sem_segredo(self):
        import os, tempfile
        os.environ.pop('ADA_VAPID_PRIVATE', None)
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(N.correr(Path(t), {}, {}, None)['n'], 0)


class Robo(unittest.TestCase):
    def test_congelar_e_conferir(self):
        agora = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
        H = historia(400, fim=agora - timedelta(days=1))
        estado = {'fase': 1}
        jogo_id = '777'
        ko = agora + timedelta(hours=2)

        def eventos(liga, datas):
            if liga != 'por.1':
                return []
            if len(datas) == 8:   # próximos (um dia)
                if datas != f'{ko:%Y%m%d}':
                    return []
                st = 'pre' if estado['fase'] == 1 else 'post'
                return [{'id': jogo_id, 'liga': liga, 'data': ko.isoformat().replace('+00:00', 'Z'), 'casa': 'Benfica', 'fora': 'Sporting CP',
                         'lc': 'x', 'lf': 'y', 'estado': st, 'feito': st == 'post', 'det': '', 'res': ['2', '1'] if st == 'post' else [None, None]}]
            ev = [{'id': g['id'], 'liga': liga, 'data': g['data'], 'feito': True, 'estado': 'post'} for g in H if g['data'][:7].replace('-', '') == datas]
            if estado['fase'] == 2 and datas == f'{ko:%Y%m}':
                ev.append({'id': jogo_id, 'liga': liga, 'data': ko.isoformat(), 'feito': True, 'estado': 'post'})
            return ev
        byid = {g['id']: g for g in H}

        def resumo(liga, eid):
            if eid == jogo_id:
                return {'id': jogo_id, 'liga': liga, 'data': ko.isoformat().replace('+00:00', 'Z'), 'h': 'Benfica', 'a': 'Sporting CP',
                        'st': {'gol': [2, 1], 'can': [6, 3], 'ama': [4, 3], 'rem': [14, 9], 'bal': [6, 3], 'fal': [15, 14]}, 'ver': [0, 1], 'pen': 1, 'ref': None}
            return byid.get(eid)
        orig = (F.eventos, F.resumo, F.fd_arbitros, F.agora, F.onze)
        F.eventos, F.resumo, F.fd_arbitros = eventos, resumo, lambda ep: []
        F.onze = lambda liga, eid: [['J%d' % i for i in range(11)], ['K%d' % i for i in range(11)]] if eid == jogo_id else [['J%d' % i for i in range(1, 12)], ['K%d' % i for i in range(11)]]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                F.agora = lambda: agora
                p1 = A.main(tmp)
                self.assertEqual(len(p1['jogos']), 1)
                j = p1['jogos'][0]
                self.assertTrue(j['derbi'])
                self.assertIn('ama>4.5', j['pr'])
                self.assertTrue(j['onze']['ok'])                      # jogo daqui a 2 h: titulares já conhecidos
                self.assertIn('faltam', j['onze']['casa'])
                self.assertTrue(Path(tmp, 'previsoes.json').exists())
                # depois do jogo
                estado['fase'] = 2
                F.agora = lambda: ko + timedelta(hours=3)
                p2 = A.main(tmp)
                self.assertEqual(p2['recentes'][0]['id'], jogo_id)
                self.assertEqual(p2['recentes'][0]['tot']['ama'], 7)
                self.assertIn('cal', p2['estatisticas'])
                self.assertTrue(Path(tmp, 'arquivo', f'{ko:%Y-%m}.json').exists())
                self.assertIn('cal_bruto', p2['estatisticas'])
                if p1['boletins']:                                   # boletim do dia conferido
                    self.assertIn('res', p2['boletins'][0])
                    self.assertEqual(p2['estatisticas']['boletins'][0], 1)
                # a previsão congelada não muda depois do apito
                self.assertEqual(A.ler(Path(tmp, 'previsoes.json'), {}), {})
        finally:
            F.eventos, F.resumo, F.fd_arbitros, F.agora, F.onze = orig


class Arbitros(unittest.TestCase):
    def test_casar(self):
        hist = {'1': {'id': '1', 'liga': 'eng.1', 'data': '2026-11-29T15:00Z', 'h': 'Manchester United', 'a': 'West Ham United',
                      'st': {'gol': [2, 0]}, 'ref': None},
                '2': {'id': '2', 'liga': 'eng.1', 'data': '2026-12-06T15:00Z', 'h': 'West Ham United', 'a': 'Manchester United',
                      'st': {'gol': [1, 1]}, 'ref': None}}
        d = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
        fd = [{'liga': 'eng.1', 'd': d('2026-11-29'), 'h': 'Man United', 'a': 'West Ham', 'ref': 'M Oliver', 'g': ('2', '0')},
              {'liga': 'eng.1', 'd': d('2026-12-06'), 'h': 'West Ham', 'a': 'Man United', 'ref': 'A Taylor', 'g': ('1', '1')}]
        n, alias = A.casar_arbitros(hist, fd)
        self.assertEqual(n, 2)
        self.assertEqual(alias['Man United'], 'Manchester United')
        self.assertEqual(hist['1']['ref'], 'M Oliver')


class ModeloV2(unittest.TestCase):
    def test_cantos_remates_menos_encolhidos(self):
        """v2: cantos/remates com PRIOR 5 → forte vs fraco mais afastados; golos e cartões iguais ao modelo antigo."""
        H = [A.para_modelo(g) for g in historia()]
        d0 = datetime(2026, 12, 2, tzinfo=timezone.utc)
        novo = M.Ada(H).prever('por.1', 'Benfica', 'Casa Pia', d0, None)
        guarda = dict(M.PRIOR_K)
        try:
            M.PRIOR_K.clear()
            velho = M.Ada(H).prever('por.1', 'Benfica', 'Casa Pia', d0, None)
        finally:
            M.PRIOR_K.update(guarda)
        for k in ('can', 'rem', 'bal'):   # cada força fica mais longe de 1 (menos puxada para a média), nunca do outro lado
            for lado in ('casa', 'fora'):
                for i in (0, 1):
                    a, b = novo['forca'][k][lado][i], velho['forca'][k][lado][i]
                    self.assertGreaterEqual(abs(a - 1) + 1e-3, abs(b - 1), (k, lado, i))
                    self.assertTrue((a - 1) * (b - 1) >= -1e-6, (k, lado, i))
        for k in ('gol', 'ama', 'fal'):
            self.assertEqual([round(x, 9) for x in novo['esp'][k]], [round(x, 9) for x in velho['esp'][k]], k)

    def test_autocorrecao_recomeca_so_nas_familias_novas(self):
        agg = {'cal_bruto': {'gol': [[50, 30, 28.0]] * 10, 'can_eq': [[60, 40, 35.0]] * 10, 'rem': [[70, 30, 33.0]] * 10, 'ama': [[45, 20, 22.0]] * 10}}
        self.assertTrue(A.migrar_modelo(agg))
        self.assertEqual(sorted(agg['cal_bruto']), ['ama', 'gol'])                 # golos e cartões continuam
        self.assertEqual(sorted(agg['cal_bruto_antigo']['1']), ['can_eq', 'rem'])  # o resto fica guardado
        self.assertEqual(agg['modelo_v'], M.MODELO_V)
        self.assertFalse(A.migrar_modelo(agg))                                      # só uma vez
        self.assertNotIn('can_eq', A.correcao(agg))


class CerebroFugir(unittest.TestCase):
    def test_uma_linha_por_zona_e_jogo(self):
        pr = {'can>7.5': 0.9, 'can>8.5': 0.8, 'can>9.5': 0.6, 'can>12.5': 0.2, 'can>13.5': 0.1, 'can_c>3.5': 0.85, 'ama>2.5': 0.95}
        z = A.zonas_do_jogo(pr)
        self.assertEqual(z[('can', 'mais', '')], ('can>8.5', 0.8))          # a mais apertada com 75%+
        self.assertEqual(z[('can', 'menos', '')][0], 'can>12.5')             # menos de 12,5 (80%)
        self.assertIn(('can_eq', 'mais', 'c'), z)
        self.assertFalse(any(k[0] == 'ama' for k in z))                      # cartões não contam (não há nas casas)

    def test_so_fica_fraca_com_prova(self):
        agg = {'zonas': {'por.1|can|menos': [40, 28, 34.0],     # prometia 85%, acertou 70% em 40 → fraca
                         'eng.1|can|menos': [10, 5, 8.5],       # poucos jogos → ainda não julga
                         'todas|rem|mais': [200, 172, 170.0],   # acerta o que promete
                         'esp.1|gol|mais': [40, 33, 34.4]}}     # 82,5% vs 86% → pouco e pode ser sorte
        f = A.zonas_fracas(agg)
        self.assertEqual(list(f), ['por.1|can|menos'])
        self.assertEqual(f['por.1|can|menos']['acertou'], 0.7)

    def test_destaques_fogem_das_zonas_fracas(self):
        pr = {'can>12.5': 0.12, 'can>11.5': 0.18, 'rem>20.5': 0.9, 'gol>1.5': 0.85}
        fracas = {'por.1|can|menos': {'n': 40, 'prometia': 0.85, 'acertou': 0.7}}
        fug = []
        d = A.destaques(pr, 'A', 'B', 'por.1', fracas, fug)
        self.assertNotIn('can', [x['fam'] for x in d])                      # o «menos» dos cantos saiu
        self.assertEqual([x['fam'] for x in d], ['rem', 'gol'])
        self.assertTrue(fug and fug[0]['zona'] == 'por.1|can|menos')
        d2 = A.destaques(pr, 'A', 'B', 'eng.1', fracas, [])                  # noutra liga continua
        self.assertIn('can', [x['fam'] for x in d2])
        self.assertEqual(len(A.limpar_fugir(fug + fug)), 1)


class Semente(unittest.TestCase):
    def test_semente_so_uma_vez(self):
        import json as _j
        with tempfile.TemporaryDirectory() as d:
            sem = {'modelo_v': M.MODELO_V, 'cal_bruto': {'can': [[0, 0, 0.0]] * 9 + [[300, 240, 270.0]]}}
            (Path(d) / f'semente_v{M.MODELO_V}.json').write_text(_j.dumps(sem))
            agg = {'cal_bruto': {'can': [[0, 0, 0.0]] * 9 + [[10, 9, 9.2]]}}
            self.assertTrue(A.semear(agg, Path(d)))
            self.assertEqual(agg['cal_bruto']['can'][9], [310, 249, 279.2])
            self.assertFalse(A.semear(agg, Path(d)))                       # não volta a somar
            self.assertLess(A.correcao(agg)['can'][9], 0)                     # 90% prometidos, ~80% → puxa para baixo


class MaisDois(unittest.TestCase):
    def test_modelo_de_tempo(self):
        v2 = M.p_ganha_ou_2(2.2, 0.8); vc, vf = M.p_vitorias(2.2, 0.8)
        self.assertGreater(v2, vc)                          # inclui as vitórias e os «salvos»
        self.assertLess(v2 - vc, 0.05)                      # os salvos são poucos (estudo: 1 a 2 em 100)
        self.assertAlmostEqual(M.p_ganha_ou_2(1.3, 1.3), M.p_ganha_ou_2(1.3, 1.3))
        self.assertGreater(M.p_ganha_ou_2(1.3, 1.0), M.p_ganha_ou_2(1.0, 1.3))

    def test_conferir_com_minutos(self):
        j = {'st': {'gol': [2, 2]}, 'gm': [[10, 'h'], [30, 'h'], [60, 'a'], [88, 'a']]}   # esteve 2-0 e empatou
        self.assertTrue(M.resultado('v2_c', j)); self.assertFalse(M.resultado('vit_c', j))
        self.assertFalse(M.resultado('v2_f', j))
        j2 = {'st': {'gol': [1, 3]}, 'gm': [[5, 'h'], [50, 'a'], [70, 'a'], [80, 'a']]}
        self.assertTrue(M.resultado('v2_f', j2)); self.assertFalse(M.resultado('v2_c', j2))
        self.assertIsNone(M.resultado('v2_c', {'st': {'gol': [1, 0]}}))                # sem minutos → não confere
        self.assertEqual(A.grupo('v2_c'), 'v2_eq')

    def test_previsao_e_destaque(self):
        H = [A.para_modelo(g) for g in historia()]
        p = M.Ada(H).prever('por.1', 'Benfica', 'Casa Pia', datetime(2026, 12, 2, tzinfo=timezone.utc), None)['pr']
        self.assertTrue(p['v2_c'] >= p['vit_c'] and p['v2_f'] >= p['vit_f'])
        d = A.destaques({'v2_c': 0.86, 'v2_f': 0.05, 'can>12.5': 0.5}, 'Benfica', 'Arouca', 'por.1')
        self.assertEqual([(x['fam'], x['eq']) for x in d], [('v2', 'Benfica')])
        z = A.zonas_do_jogo({'v2_c': 0.86, 'v2_f': 0.9})
        self.assertIn(('v2_eq', 'mais', 'c'), z); self.assertIn(('v2_eq', 'mais', 'f'), z)
        self.assertFalse(any(k[1] == 'menos' and k[0] == 'v2_eq' for k in z))        # o «menos» de +2 não existe nas casas
        self.assertEqual(F.minuto("45'+2'"), 47); self.assertEqual(F.minuto("67'"), 67)


class TipoDeJogo(unittest.TestCase):
    def test_tipos(self):
        self.assertEqual(A.tipo_jogo({'vit_c': 0.7, 'vit_f': 0.1}), 'claro')
        self.assertEqual(A.tipo_jogo({'vit_c': 0.4, 'vit_f': 0.3}), 'equilibrado')
        self.assertEqual(A.tipo_jogo({'vit_c': 0.7}, {'ama': 1.2}), 'derbi')
        self.assertIsNone(A.tipo_jogo({}))
        self.assertEqual(A.zona_de('por.1', 'can>9.5', 'menos', 'equilibrado')[-1], 'tipo:equilibrado|can|menos')

    def test_foge_por_tipo_em_todas_as_ligas(self):
        fracas = {'tipo:equilibrado|can|menos': {'n': 50, 'prometia': 0.85, 'acertou': 0.72}}
        pr = {'can>12.5': 0.12, 'rem>20.5': 0.9}
        fug = []
        d = A.destaques(pr, 'Benfica', 'Braga', 'eng.1', fracas, fug, 'equilibrado')
        self.assertEqual([x['fam'] for x in d], ['rem'])
        self.assertEqual(fug[0]['zona'], 'tipo:equilibrado|can|menos')
        self.assertIn('can', [x['fam'] for x in A.destaques(pr, 'A', 'B', 'eng.1', fracas, [], 'claro')])   # noutro tipo de jogo não


if __name__ == '__main__':
    unittest.main()
