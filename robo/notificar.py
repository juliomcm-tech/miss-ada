"""Notificações da Miss Ada (Web Push, sem servidor).

- A app manda a inscrição do telemóvel para a caixa pública CAIXA (ntfy.sh); o robô lê-a, guarda as inscrições
  cifradas (AES-GCM, chave tirada do segredo ADA_VAPID_PRIVATE) em dados/subs.enc e envia com pywebpush.
- Sem o segredo ADA_VAPID_PRIVATE, não faz nada (e diz isso no registo).
Mensagens: boletim seguro do dia pronto, resultado do boletim, boas-vindas e teste.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.request
from pathlib import Path

VAPID_PUBLIC = 'BLTmmF4dqM3_83baiG6kgWZUJkYueeRe61DsoxFCVjgs40JtqJwulTQjEN0Q4IrhhGjWsJvpMvzGKMP39ov6lKg'
CAIXA = 'miss-ada-jmcm-inscricoes-q8v2xk'
CONTACTO = 'mailto:juliomcm@hotmail.com'
URL_APP = 'https://juliomcm-tech.github.io/miss-ada/'


def _chave(priv: str) -> bytes:
    return hashlib.sha256(('miss-ada-subs|' + priv).encode()).digest()


def _ler_subs(D: Path, priv: str) -> dict:
    p = D / 'subs.enc'
    if not p.exists():
        return {}
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        b = base64.b64decode(p.read_text())
        return json.loads(AESGCM(_chave(priv)).decrypt(b[:12], b[12:], None))
    except Exception:  # noqa: BLE001
        return {}


def _gravar_subs(D: Path, priv: str, subs: dict):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    n = os.urandom(12)
    (D / 'subs.enc').write_text(base64.b64encode(n + AESGCM(_chave(priv)).encrypt(n, json.dumps(subs).encode(), None)).decode())


def resumo(ep: str) -> str:
    return hashlib.sha256(ep.encode()).hexdigest()[:10]


def _caixa(desde: str) -> list[dict]:
    try:
        req = urllib.request.Request(f'https://ntfy.sh/{CAIXA}/json?poll=1&since={desde}', headers={'User-Agent': 'Miss Ada'})
        with urllib.request.urlopen(req, timeout=30) as r:
            linhas = r.read().decode().splitlines()
    except Exception:  # noqa: BLE001
        return []
    out = []
    for l in linhas:
        try:
            m = json.loads(l)
            if m.get('event') == 'message':
                out.append(m)
        except Exception:  # noqa: BLE001
            pass
    return out


def _enviar(sub: dict, priv: str, titulo: str, corpo: str, tag: str) -> str:
    from pywebpush import webpush, WebPushException
    try:
        webpush(subscription_info=sub, data=json.dumps({'title': titulo, 'body': corpo, 'tag': tag, 'url': URL_APP}, ensure_ascii=False),
                vapid_private_key=priv, vapid_claims={'sub': CONTACTO}, ttl=6 * 3600, headers={'Urgency': 'high'})
        return 'ok'
    except WebPushException as e:
        code = getattr(getattr(e, 'response', None), 'status_code', None)
        return 'apagar' if code in (404, 410) else f'erro {code}'
    except Exception as e:  # noqa: BLE001
        return f'erro {e}'[:80]


def mensagens(bols: dict, estado: dict, agora_lx) -> list[tuple[str, str, str, str]]:
    """(chave, título, corpo, tag) das mensagens novas. estado['notif'] guarda as já enviadas."""
    feitas = set(estado.setdefault('notif', []))
    out = []
    hoje = agora_lx.strftime('%Y-%m-%d')
    b = bols.get(hoje)
    if b and not b.get('res') and agora_lx.hour >= 11 and f'bol|{hoje}' not in feitas:
        ini = min(s['data'] for s in b['sel'])
        from datetime import datetime, timezone
        if datetime.fromisoformat(ini.replace('Z', '+00:00')) > datetime.now(timezone.utc):
            sel = ' · '.join(f"{s['casa']}" for s in b['sel'][:3])
            out.append((f'bol|{hoje}', f"🛡️ Boletim da Ada: {len(b['sel'])} seleç{'ões' if len(b['sel']) > 1 else 'ão'} · {round(b['p'] * 100)}%",
                        f'{sel}. Abre a Ada para ver e tocar em «Betano».', f'bol-{hoje}'))
    for dia, b in bols.items():
        from datetime import timedelta
        if b.get('res') is None or f'res|{dia}' in feitas or dia < (agora_lx.date() - timedelta(days=2)).isoformat():
            continue
        ok = sum(1 for s in b['sel'] if s.get('ok'))
        corpo = 'Todas as seleções certas.' if b['res'] else (f"Falhou por 1 seleção ({ok} de {len(b['sel'])} certas)." if ok == len(b['sel']) - 1 else f"{ok} de {len(b['sel'])} certas.")
        out.append((f'res|{dia}', ('✅ Boletim da Ada certo!' if b['res'] else '❌ Boletim da Ada falhou'), corpo, f'res-{dia}'))
    return out


def correr(D: Path, bols: dict, estado: dict, agora_lx) -> dict:
    priv = os.environ.get('ADA_VAPID_PRIVATE', '').strip()
    if not priv:
        return {'n': 0, 'info': 'sem o segredo ADA_VAPID_PRIVATE: notificações desligadas'}
    subs = _ler_subs(D, priv)
    desde = estado.get('caixa_desde', '48h')
    caixa = _caixa(desde)
    novos, testes = [], []
    for m in caixa:
        try:
            j = json.loads(m.get('message') or '{}')
        except Exception:  # noqa: BLE001
            continue
        sub = j.get('sub') or {}
        ep = sub.get('endpoint', '')
        if not ep.startswith('https://'):
            continue
        h = resumo(ep)
        if j.get('tipo') == 'off':
            subs.pop(h, None)
        elif j.get('tipo') in ('sub', 'teste'):
            if h not in subs:
                novos.append(h)
            subs[h] = sub
            if j.get('tipo') == 'teste':
                testes.append(h)
    if caixa:
        estado['caixa_desde'] = str(max(int(m.get('time', 0)) for m in caixa) + 1)
    enviados, apagar = 0, set()
    for h in novos:
        if _enviar(subs[h], priv, '👋 Olá! Sou a Miss Ada', 'Vou avisar-te quando o boletim seguro estiver pronto e quando for conferido.', 'ola') == 'ok':
            enviados += 1
    for h in testes:
        r = _enviar(subs[h], priv, '🔔 Teste da Miss Ada', 'Se estás a ler isto, as notificações funcionam.', 'teste')
        enviados += r == 'ok'
    msgs = mensagens(bols, estado, agora_lx)
    for chave, titulo, corpo, tag in msgs:
        for h, sub in subs.items():
            r = _enviar(sub, priv, titulo, corpo, tag)
            if r == 'ok':
                enviados += 1
            elif r == 'apagar':
                apagar.add(h)
        estado['notif'].append(chave)
    for h in apagar:
        subs.pop(h, None)
    estado['notif'] = estado['notif'][-200:]
    _gravar_subs(D, priv, subs)
    return {'n': len(subs), 'h': sorted(subs), 'enviadas': enviados, 'info': f'{len(subs)} telemóvel(is) inscrito(s), {enviados} enviada(s)'}
