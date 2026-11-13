"""Escolha de voz do Jarvis, salva em %USERPROFILE%\\.openjarvis\\config_voz.json

{"voz": "pm_alex", "velocidade": 1.0, "pasta_modelos": "F:\\\\...\\\\vozes"}

A velocidade vai de 0.8 a 1.3. Quem muda a voz (comando de voz, menu da bandeja)
usa estas funções; quem fala (voz_kokoro) lê a config a cada fala, então a
troca vale na hora, sem reiniciar.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

ARQUIVO = Path.home() / ".openjarvis" / "config_voz.json"

VEL_MIN, VEL_MAX, VEL_PASSO = 0.8, 1.3, 0.1
VOZ_PADRAO = "pm_alex"

# apelido falado -> (id da voz no Kokoro, nome com artigo, descrição)
VOZES = {
    "dora": ("pf_dora", "da Dora", "feminina"),
    "alex": ("pm_alex", "do Alex", "masculina"),
    "santa": ("pm_santa", "do Santa", "masculina grave"),
}
# Vozes MISTURADAS (09/11): o Kokoro só tem 3 vozes em português; as outras 51 do arquivo são de outros idiomas (falariam com sotaque
# estrangeiro). Misturar os vetores de estilo das três cria timbres novos SEM gastar VRAM nem tempo (é uma média de números).
# id da voz -> {voz base: peso}. Escolhidas sem ouvir: se alguma soar estranha, mude os pesos aqui ou apague a linha.
MISTURAS: dict[str, dict[str, float]] = {
    "mix_luna": {"pf_dora": 0.75, "pm_alex": 0.25},     # feminina, um pouco mais firme
    "mix_aurora": {"pf_dora": 0.8, "pm_santa": 0.2},    # feminina, mais madura
    "mix_bruno": {"pm_alex": 0.6, "pm_santa": 0.4},     # masculina, intermediária entre o Alex e o Santa
    "mix_theo": {"pm_alex": 0.7, "pf_dora": 0.3},       # masculina, mais suave
}
VOZES.update({
    "luna": ("mix_luna", "da Luna", "feminina, mistura"),
    "aurora": ("mix_aurora", "da Aurora", "feminina madura, mistura"),
    "bruno": ("mix_bruno", "do Bruno", "masculina, mistura"),
    "theo": ("mix_theo", "do Theo", "masculina suave, mistura"),
})
_POR_ID = {v[0]: (k, v[1], v[2]) for k, v in VOZES.items()}

_cache: dict = {"mtime": None, "dados": None}
_ultima_pasta: list = []  # última "pasta_modelos" lida de um config válido (sobrevive a config quebrado)


def _padrao() -> dict:
    return {"voz": VOZ_PADRAO, "velocidade": 1.0}


def _validar(dados: dict) -> dict:
    """Corrige valores inválidos (arquivo editado à mão ou corrompido)."""
    saida = dict(dados)
    if not isinstance(saida.get("voz"), str) or saida["voz"] not in _POR_ID:
        saida["voz"] = VOZ_PADRAO
    if not isinstance(saida.get("pasta_modelos", ""), str):
        saida.pop("pasta_modelos")
    try:
        vel = float(saida.get("velocidade", 1.0))
    except (TypeError, ValueError):
        vel = 1.0
    saida["velocidade"] = round(min(VEL_MAX, max(VEL_MIN, vel)), 2)
    return saida


def _recuperar_pasta() -> dict:
    """Tira "pasta_modelos" de um config corrompido (para salvar() não apagar o caminho dos modelos)."""
    try:
        bruto = ARQUIVO.read_text("utf-8-sig", errors="ignore")
        m = re.search(r'"pasta_modelos"\s*:\s*"((?:[^"\\]|\\.)*)"', bruto)
        if m:
            return {"pasta_modelos": json.loads('"' + m.group(1) + '"')}
    except (OSError, ValueError):
        pass
    return {}


def carregar() -> dict:
    """Config atual (sempre válida; cai no padrão se o arquivo faltar ou estiver quebrado)."""
    try:
        mtime = os.path.getmtime(ARQUIVO)
    except OSError:
        return _padrao()
    if _cache["mtime"] == mtime and _cache["dados"] is not None:
        return dict(_cache["dados"])
    try:
        dados = json.loads(ARQUIVO.read_text("utf-8-sig"))  # aceita BOM
        if not isinstance(dados, dict):
            raise ValueError("config não é um objeto")
    except (OSError, ValueError):
        # arquivo quebrado: usa o padrão, mas não perde o lugar dos modelos
        return {**_padrao(), **(_recuperar_pasta() or ({"pasta_modelos": _ultima_pasta[0]} if _ultima_pasta else {}))}
    dados = _validar({**_padrao(), **dados})
    if dados.get("pasta_modelos"):
        _ultima_pasta[:] = [dados["pasta_modelos"]]
    _cache.update(mtime=mtime, dados=dados)
    return dict(dados)


def salvar(dados: dict) -> dict:
    dados = _validar({**carregar(), **dados})
    ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARQUIVO.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, ARQUIVO)
    _cache["mtime"] = None  # força reler (o mtime acabou de mudar)
    return dados


def achar_voz(nome: str) -> str | None:
    """'Dora' / 'dora' / 'pf_dora' -> 'pf_dora'; desconhecida -> None."""
    n = (nome or "").strip().lower()
    if n in VOZES:
        return VOZES[n][0]
    return n if n in _POR_ID else None


def trocar_voz(nome: str) -> dict | None:
    voz = achar_voz(nome)
    if voz is None:
        return None
    extra = {"voz_chatterbox": ""} if carregar().get("voz_chatterbox") else {}   # Dora/Alex/Santa valem sobre uma voz extra do Chatterbox
    return salvar({"voz": voz, **extra})


def nome_da_voz(voz: str | None = None) -> str:
    """Nome com artigo para falar: 'da Dora', 'do Alex', 'do Santa'."""
    return _POR_ID.get(voz or carregar()["voz"], _POR_ID[VOZ_PADRAO])[1]


def ajustar_velocidade(delta: float | None = None, valor: float | None = None) -> tuple:
    """Muda a velocidade; devolve (config, mudou?). Respeita 0.8 a 1.3."""
    atual = carregar()["velocidade"]
    novo = valor if valor is not None else atual + (delta or 0.0)
    novo = round(min(VEL_MAX, max(VEL_MIN, novo)), 2)
    if abs(novo - atual) < 1e-9:
        return carregar(), False
    return salvar({"velocidade": novo}), True
