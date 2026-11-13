"""Dicionário de pronúncia do Jarvis: troca, só na hora de FALAR, palavras que a voz lê "brasileirado" por uma grafia que ela pronuncia certo.

Exemplo: o Kokoro lê "Spotify" como "Spotife". Escrito "Spotifai", sai certo. O texto mostrado na tela e gravado no log não muda; só o que vai para a síntese.
Não gasta VRAM nem tempo perceptível (uma troca de texto).

Seu próprio dicionário: %USERPROFILE%\\.openjarvis\\pronuncia.json  ->  {"palavra": "como falar"}.
  - Vale na hora (o arquivo é relido quando muda), sem reiniciar o Jarvis.
  - Uma entrada sua com o mesmo nome troca a do Jarvis; com o valor "" (vazio) DESLIGA a troca daquela palavra.
  - Escreva como se pronuncia em português: "Spotify": "Spotifai", "mouse": "máuse". Maiúsculas e minúsculas tanto faz.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ARQUIVO = Path.home() / ".openjarvis" / "pronuncia.json"

# Troca só onde a grafia é bem previsível em português. Foram escolhidas sem ouvir a voz: confira de ouvido e ajuste no pronuncia.json.
PADRAO: dict[str, str] = {
    "spotify": "Spotifai",
    "wi-fi": "uai-fai",
    "wifi": "uai-fai",
    "youtube": "iutúbi",
    "whatsapp": "uótsapi",
    "discord": "discórdi",
    "google": "gúgol",
    "firefox": "faiarfóx",
    "windows": "uíndous",
    "steam": "stim",
    "mouse": "máuse",
    "e-mail": "imeil",
    "email": "imeil",
    "notebook": "nótibuk",
    "instagram": "instagrã",
    "tiktok": "tiquitóqui",
    "netflix": "nétflix",
    "outlook": "áutluk",
    "excel": "écsel",
    "zoom": "zum",
}

_cache: dict = {"mtime": None, "tabela": None, "regex": None}


def _ler_usuario() -> dict[str, str]:
    try:
        dados = json.loads(ARQUIVO.read_text("utf-8-sig"))
    except Exception:  # noqa: BLE001 (ausente ou quebrado = só o padrão; nunca derruba a fala)
        return {}
    if not isinstance(dados, dict):
        return {}
    return {str(k).strip().lower(): ("" if v is None else str(v)) for k, v in dados.items() if str(k).strip()}


def tabela() -> dict[str, str]:
    """Padrão + do usuário (do usuário manda; valor vazio desliga a palavra)."""
    try:
        st = os.stat(ARQUIVO)
        mtime = (st.st_mtime_ns, st.st_size)   # horário E tamanho: duas gravações seguidas na mesma fração de tempo não passam despercebidas
    except OSError:
        mtime = None
    if _cache["tabela"] is not None and _cache["mtime"] == mtime:
        return _cache["tabela"]
    mescla = {**PADRAO, **_ler_usuario()}
    mescla = {k: v for k, v in mescla.items() if v.strip()}
    palavras = sorted(mescla, key=len, reverse=True)   # a mais longa primeiro ("e-mail" antes de "mail")
    regex = (re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(p) for p in palavras) + r")(?![\w-])", re.IGNORECASE)
             if palavras else None)
    _cache.update(mtime=mtime, tabela=mescla, regex=regex)
    return mescla


def aplicar(texto: str) -> str:
    """Texto para a síntese, com as pronúncias trocadas. Sem nada a trocar devolve o mesmo texto."""
    if not texto:
        return texto
    try:
        tab = tabela()
        regex = _cache["regex"]
        if regex is None:
            return texto
        return regex.sub(lambda m: tab.get(m.group(0).lower(), m.group(0)), texto)
    except Exception:  # noqa: BLE001
        return texto
