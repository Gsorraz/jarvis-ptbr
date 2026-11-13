"""Diagnóstico por voz: "Jarvis, o Chrome não abre, analisa o motivo" (vale para QUALQUER programa, não só o Manager Gold).

SÓ LEITURA: lê o log de Aplicativo do Windows (falhas 1000/1001/1026 dos últimos dias), confere se o programa existe e se está rodando,
traduz o código da exceção, e pesquisa o que sobrar na internet (DuckDuckGo, como o resto do Jarvis). Não abre, não fecha, não instala,
não mexe em nada. Se você confirmar que resolveu ("resolveu"), a solução vai para a base (aprendido.md).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Callable

import jarvis_comandos as c
from jarvis_comandos import Contexto, Fala

DIAS = 3
MAX_EVENTOS = 400
ARQ_PS1 = c.PASTA / "diag-eventos.ps1"
_NOME_OK = re.compile(r"[^A-Za-z0-9 ._-]+")

_PS1 = r"""param([string]$Nome, [int]$Dias = 3, [int]$Max = 400)
$ErrorActionPreference = 'SilentlyContinue'
$ini = (Get-Date).AddDays(-$Dias)
$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1001,1026; StartTime=$ini} -MaxEvents $Max
$achou = @()
foreach ($e in $ev) {
  $m = [string]$e.Message
  if ($m -like "*$Nome*") { $achou += [pscustomobject]@{ quando = $e.TimeCreated.ToString('s'); id = $e.Id; texto = $m.Substring(0, [Math]::Min(1500, $m.Length)) } }
}
$achou | Select-Object -First 8 | ConvertTo-Json -Compress -AsArray
"""

# código de exceção -> o que costuma ser (curto, para falar)
CODIGOS = {
    "c0000005": "violação de acesso à memória (bug do programa, driver ou memória/antivírus interferindo)",
    "c0000135": "falta uma DLL necessária (reinstale o programa ou o Visual C++/.NET que ele usa)",
    "c0000142": "uma DLL não conseguiu iniciar (reinstalar o programa e o Visual C++ costuma resolver)",
    "c000007b": "mistura de 32 e 64 bits (instale o Visual C++ x86 e x64)",
    "c0000409": "falha de segurança/pilha (programa ou driver corrompido; atualize ou reinstale)",
    "c0000374": "memória corrompida (heap); atualize o programa e os drivers",
    "c00000fd": "estouro de pilha (bug do programa; atualize)",
    "e0434352": "exceção do .NET (veja a mensagem; instale/repare o .NET Framework)",
    "e06d7363": "exceção de C++ não tratada (bug do programa; atualize ou reinstale)",
    "80000003": "ponto de parada (normalmente depuração; reinstale)",
    "c0000094": "divisão por zero dentro do programa (bug; atualize)",
    "c0000022": "acesso negado (permissão: tente como administrador ou veja o antivírus)",
    "c000001d": "instrução ilegal (instalação corrompida ou processador incompatível)",
}


def limpar_nome(bruto: str) -> str:
    return re.sub(r"\s+", " ", _NOME_OK.sub(" ", bruto or "")).strip()[:40]


def _variantes_do_nome(nome: str) -> list:
    """O nome como falado e o executável provável (APELIDOS_PROCESSOS do Jarvis: "vs code" -> code)."""
    import jarvis_otimizar as o

    n = c.norm(nome)
    saida = [nome]
    ap = o.APELIDOS_PROCESSOS.get(n)
    if ap:
        saida.append(ap)
    if " " in nome:
        saida.append(nome.replace(" ", ""))
    return list(dict.fromkeys(x for x in saida if len(x) >= 3))


def ler_eventos(nome: str) -> list:
    """Eventos de falha do programa nos últimos dias (lista de dicts). [] se nada, ou se o Windows não devolveu."""
    nome = limpar_nome(nome)
    if len(nome) < 3:
        return []
    try:
        if not ARQ_PS1.exists() or ARQ_PS1.read_text("utf-8-sig") != _PS1:
            ARQ_PS1.parent.mkdir(parents=True, exist_ok=True)
            ARQ_PS1.write_text(_PS1, "utf-8-sig")
    except OSError:
        return []
    achados: list = []
    for v in _variantes_do_nome(nome):
        try:
            r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ARQ_PS1), "-Nome", v,
                                "-Dias", str(DIAS), "-Max", str(MAX_EVENTOS)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, shell=False,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            dados = json.loads(r.stdout.strip() or "[]")
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            c.log(f"diag: não consegui ler o log do Windows: {exc}")
            continue
        if isinstance(dados, list):
            achados += [d for d in dados if isinstance(d, dict)]
        if achados:
            break
    return achados


def analisar_evento(texto: str) -> dict:
    """Do texto do evento: programa, módulo que falhou, código da exceção e a tradução dele."""
    def pega(rotulo: str) -> str:
        m = re.search(rf"{rotulo}[^:]*:\s*([^\r\n]+)", texto or "", re.I)
        return m.group(1).strip() if m else ""

    programa = pega(r"(?:Faulting application name|Nome do aplicativo com falha)")
    modulo = pega(r"(?:Faulting module name|Nome do m[óo]dulo com falha)")
    codigo = pega(r"(?:Exception code|C[óo]digo de exce[çc][ãa]o)").lower().replace("0x", "")
    if not codigo:
        m = re.search(r"\b(?:0x)?(c0000[0-9a-f]{3}|e0434352|e06d7363|8000000[0-9a-f])\b", texto or "", re.I)
        codigo = m.group(1).lower() if m else ""
    excecao_net = ""
    m = re.search(r"(?:Exception Info|Informa[çc][õo]es de exce[çc][ãa]o):\s*([A-Za-z0-9_.]+(?:Exception)?)", texto or "")
    if m:
        excecao_net = m.group(1)
    return {"programa": programa, "modulo": modulo, "codigo": codigo.strip(), "traducao": CODIGOS.get(codigo.strip().lstrip("0") and codigo.strip(), ""),
            "excecao_net": excecao_net}


def _explicar(nome: str, eventos: list) -> tuple[str, str]:
    """(texto falado, consulta para a internet)."""
    if not eventos:
        return (f"Não achei nenhuma falha de {nome} no log do Windows dos últimos {DIAS} dias. ", f"{nome} não abre Windows 11")
    ult = eventos[0]
    a = analisar_evento(ult.get("texto", ""))
    quando = str(ult.get("quando", ""))[:16].replace("T", " às ")
    partes = [f"Achei {len(eventos)} registro{'s' if len(eventos) > 1 else ''} de falha de {nome} nos últimos {DIAS} dias. O último foi em {quando}."]
    if a["modulo"] and a["modulo"].lower() not in ("unknown", "desconhecido", "(null)"):
        partes.append(f"O módulo que falhou foi {a['modulo']}.")
    if a["codigo"]:
        partes.append(f"Código {a['codigo']}: {a['traducao'] or 'não conheço esse código'}.")
    if a["excecao_net"]:
        partes.append(f"Exceção do .NET: {a['excecao_net']}.")
    consulta = " ".join(x for x in (nome, a["modulo"] if a["modulo"].lower() not in ("unknown", "(null)") else "", a["codigo"], a["excecao_net"], "erro Windows") if x)
    return " ".join(partes) + " ", consulta


_RE_DIAG = re.compile(
    r"^(?:(?:analis[ae]r?|verific[ae]r?|ve|olh[ae]r?|diagnostic[ae]r?|descubr[ae]r?)(?: (?:o |a )?(?:motivo|por ?que|porque|problema|erro|causa))?(?: (?:d[oae]|que|de))? )?"
    r"(?:(?:o|a|os|as|um|uma) )?(?:(?:programa|app|aplicativo|sistema|jogo) )?(?:(?:d[oae]|o) )?(?P<n>[a-z0-9 ._-]{2,40}?) "
    r"(?:nao (?:abre|esta abrindo|quer abrir|inicia|esta iniciando|carrega|funciona|roda|executa)|(?:fica|esta|ta) (?:travando|travado|fechando sozinho|crashando|dando erro)|"
    r"(?:travou|fechou sozinho|crashou|deu erro|parou de funcionar|nao abriu)|fecha sozinho|trava|crasha|da erro)"
    r"(?:,? (?:analis[ae]r?|verific[ae]r?|descubr[ae]r?|ve|olh[ae]r?)(?: (?:o )?(?:motivo|porque|por que|problema|causa))?)?$")
_RE_DIAG2 = re.compile(r"^(?:analis[ae]r?|descubr[ae]r?|ve|verific[ae]r?|olh[ae]r?)(?: (?:o )?(?:motivo|porque|por que|problema|causa))? (?:de|do|da|por que|porque|pq) "
                       r"(?:(?:o|a) )?(?:(?:programa|app|aplicativo|jogo) )?(?P<n>[a-z0-9 ._-]{2,40}?) "
                       r"(?:nao (?:abre|esta abrindo|inicia|funciona|carrega)|travando|travou|fechando sozinho|dando erro)$")


def _diagnosticar(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 16:
        return None
    m = _RE_DIAG.match(t) or _RE_DIAG2.match(t)
    if not m:
        return None
    nome_norm = m.group("n").strip()
    if nome_norm in ("isso", "ele", "ela", "esse", "essa", "esse programa", "o programa", "programa"):
        nome_norm = _ULTIMO_DIAG["nome"]
        if not nome_norm:
            return "De qual programa você está falando?"
    if nome_norm.split()[0] in ("meu", "minha", "tudo", "nada", "ninguem", "ele", "voce", "eu", "a", "o") and len(nome_norm.split()) < 3:
        return None
    # o nome como foi falado (com maiúsculas), para a busca; só letras/números
    inicio = t.find(nome_norm)
    nome = limpar_nome(f.original(inicio, inicio + len(nome_norm))) if inicio >= 0 else limpar_nome(nome_norm)
    if len(nome) < 3:
        return None
    _ULTIMO_DIAG["nome"] = nome
    try:
        ctx.falar(f"Vou analisar o {nome}. Um instante.")
    except Exception:  # noqa: BLE001
        pass
    eventos = ler_eventos(nome)
    texto, consulta = _explicar(nome, eventos)
    import jarvis_base as jb

    # o que o Jarvis sabe: base própria (aprendido.md etc.) primeiro, depois a internet
    achados = jb.buscar(consulta + " " + nome, maximo=1)
    if achados and achados[0][0] >= 0.7:
        jb.ULTIMO.update(achados=achados, consulta=consulta, ts=time.time(), solucao=None)
        return texto + "Na minha base: " + jb.responder(ctx, consulta, achados, passos=True)
    try:
        net = c.responder_pesquisa(ctx, f"Como resolver: {consulta}", consulta, False)
    except Exception as exc:  # noqa: BLE001
        c.log(f"diag: a pesquisa falhou: {exc}")
        net = ""
    if net and not net.startswith(("Não consegui pesquisar", "Não encontrei", "A pesquisa na internet precisa", "Não consegui resumir")):
        jb.ULTIMO.update(achados=[], consulta=consulta, ts=time.time(), solucao=(f"{nome}: {consulta}"[:110], net))
        return texto + "Na internet: " + net + " Se resolver, diga: resolveu, e eu guardo na base."
    jb.ULTIMO.update(achados=[], consulta=consulta, ts=time.time(), solucao=None)
    return texto + "Não achei uma solução pronta na internet agora." + ("" if eventos else " Tente abrir como administrador e confira o antivírus.")


_ULTIMO_DIAG = {"nome": ""}

HANDLERS: list[Callable] = [_diagnosticar]
