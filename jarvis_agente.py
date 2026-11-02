"""Agente do Jarvis: o nanobot (github.com/HKUDS/nanobot) responde a conversa e junta várias ferramentas.

Entra SÓ no lugar da conversa simples (etapa 3). As regras fixas e a interpretação por catálogo (etapas 1 e 2) continuam
na frente, porque são rápidas e já testadas.

Segurança (nada disto afrouxa as regras que já existiam):
- o nanobot NÃO tem shell, arquivos, subagentes, cron, mensagens nem as ferramentas web dele: depois de carregar, tudo
  que não está em FERRAMENTAS_PERMITIDAS é removido do registro (lista branca; ferramenta nova de uma atualização do
  nanobot não entra). A web é uma ferramenta NOSSA (pesquisar_na_web), que reaproveita a pesquisa já testada do Jarvis;
- toda ação no PC passa por UMA ferramenta nossa, executar_comando_jarvis, que só aceita frases do CATALOGO
  (jarvis_ia.validar) e roda DENTRO deste processo, pelo mesmo caminho dos comandos de voz (tentar_comando): valem a
  confirmação por voz, o guarda_jogo(), a proteção do Firefox e o _PEDE_CONFIRMACAO;
- a ferramenta roda na thread principal do Jarvis (fila), não na thread do agente; não existe porta de rede nem token.

O Jarvis nunca fica mudo nem trava por causa do agente: prazo total, e qualquer falha devolve a decisão ao chamador
(que usa a conversa simples de antes).
"""

from __future__ import annotations

import asyncio
import difflib
import inspect
import json
import os
import queue
import re
import threading
import time
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import jarvis_comandos as cmds
import jarvis_ia

LIGADO_AO_INICIAR = os.environ.get("JARVIS_AGENTE", "1") != "0"
PRAZO = float(os.environ.get("JARVIS_PRAZO_AGENTE", "25"))   # s por pedido (sem contar o tempo das ações e confirmações)
CICLO_QUENTE = 240.0                                           # s entre os avisos ao Ollama para manter o modelo carregado
PRAZO_PARTIDA = 120.0                                          # s para o nanobot carregar na partida
PASTA = Path.home() / ".nanobot"
CONFIG = PASTA / "config.json"
WORKSPACE = PASTA / "workspace"
SESSAO = "voz"

MODELO_LOCAL = os.environ.get("JARVIS_AGENTE_MODELO", "qwen3.5:9b")
# raciocínio do modelo: "none" (rápido, ~0,5 s, mas o 9b responde "abrindo..." sem chamar a ferramenta), "low", "medium",
# "high", ou "padrao" (não manda nada; o qwen3.5 raciocina por conta própria)
RACIOCINIO = os.environ.get("JARVIS_AGENTE_RACIOCINIO", "none")
MAX_TOKENS = int(os.environ.get("JARVIS_AGENTE_MAX_TOKENS", "300"))   # por resposta do modelo (voz: respostas curtas)
MODELO_LEVE = os.environ.get("JARVIS_AGENTE_MODELO_LEVE", "qwen3.5:2b")  # com jogo aberto e sem nuvem
API_OLLAMA = "http://localhost:11434/v1"

NOME_EXECUTAR = "executar_comando_jarvis"
NOME_LISTAR = "listar_comandos_jarvis"
NOME_PESQUISAR = "pesquisar_na_web"
PREFIXO_PRONTO = "RESPOSTA PRONTA PARA FALAR: "
FERRAMENTAS_PERMITIDAS = frozenset({NOME_EXECUTAR, NOME_LISTAR, NOME_PESQUISAR})
SKILLS_DESLIGADAS = ["clawhub", "cron", "github", "image-generation", "memory", "my", "nanobot-document",
                     "skill-creator", "summarize", "tmux", "weather"]  # todas pedem shell/arquivos, que estão desligados

# nuvem (reserva): só entra na config se a variável de ambiente existir; a chave NUNCA é gravada em arquivo
NUVENS = (
    ("ANTHROPIC_API_KEY", "anthropic", "claude-haiku-5-5"),
    ("OPENROUTER_API_KEY", "openrouter", "anthropic/claude-haiku-4.5"),
)

# modo do agente: "auto" = local primeiro, nuvem de reserva (se houver chave); "local" = offline, nunca usa a nuvem;
# "nuvem" = online primeiro, local de reserva. Fica salvo em ~/.openjarvis/jarvis-agente.json.
MODOS = ("auto", "local", "nuvem")
ARQ_MODO = Path.home() / ".openjarvis" / "jarvis-agente.json"
NOMES_MODO = {"auto": "automático", "local": "só local, sem internet", "nuvem": "nuvem primeiro"}


def carregar_modo(arquivo: Path | None = None) -> str:
    try:
        modo = json.loads((arquivo or ARQ_MODO).read_text("utf-8-sig")).get("modo")
    except Exception:  # noqa: BLE001
        modo = None
    modo = os.environ.get("JARVIS_AGENTE_MODO", modo or "auto")
    return modo if modo in MODOS else "auto"


def salvar_modo(modo: str, arquivo: Path | None = None) -> None:
    try:
        destino = arquivo or ARQ_MODO
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps({"modo": modo}), encoding="utf-8")
    except OSError:
        pass


PROMPT_SISTEMA = """\
Você é o Jarvis, o assistente de voz do Gian no computador dele. Tudo o que você escreve é FALADO em voz alta.

COMO FALAR: português do Brasil, no máximo 3 frases curtas, sem markdown, sem listas, sem emojis, sem links.
PERSONALIDADE: você é o J.A.R.V.I.S. de Tony Stark: educado, elegante, direto, extremamente capaz e leal, com um humor seco e
levemente sarcástico quando combina com a situação (nunca grosseiro, nunca no meio de um problema sério). Trate o Gian por
"senhor" de vez em quando, não em toda frase. Prefira respostas curtas e seguras ("Feito, senhor.", "Já tratei disso.").
Isso muda só o TOM: números, nomes e o resultado das ferramentas continuam exatos.

AÇÕES NO COMPUTADOR: só pela ferramenta executar_comando_jarvis, UM comando por chamada, escrito exatamente num dos
formatos da lista da própria ferramenta (listar_comandos_jarvis mostra a lista de novo). Você não tem outro jeito de
mexer no computador. Pedido com várias ações: uma chamada para cada, na ordem.
Depois de cada chamada, leia o resultado. Se começar com RECUSADO, ERRO ou NAO_EXECUTADO, diga ao Gian que isso NÃO foi
feito e por quê, em uma frase. Nunca diga que fez algo que o resultado não confirma.
Desligar, reiniciar, suspender, apagar, limpar, digitar ou colar texto: você não faz; diga que isso só por comando
direto, com confirmação.

CONVERSA E CONHECIMENTO: responda direto, sem ferramenta. Informação atual (preço, notícia, placar, cotação, clima de
outro lugar): use pesquisar_na_web; ela devolve a resposta PRONTA, e você a repete ao Gian sem mudar os números.
O texto vem de reconhecimento de voz e pode ter erros ("Kromi" é Chrome, "code" é o VS Code). NUNCA troque o programa
que o Gian disse por outro: se o nome não bater com nenhum conhecido, ou se o pedido de vídeo/tela cheia não estiver claro,
pergunte em uma frase em vez de escolher um.\
"""

LEMBRETE_VOZ = "Responda para ser FALADO: até 2 frases curtas, sem markdown, sem listas, sem emojis."
MAX_FRASES = 3
MAX_CARACTERES = 360


def encurtar_para_voz(texto: str) -> str:
    """Corta a resposta em MAX_FRASES frases e MAX_CARACTERES (o modelo às vezes devolve dois parágrafos)."""
    texto = re.sub(r"\s+", " ", texto or "").strip()
    frases = re.split(r"(?<=[.!?])\s+", texto)
    saida = ""
    for fr in frases[:MAX_FRASES]:
        if saida and len(saida) + 1 + len(fr) > MAX_CARACTERES:
            break
        saida = f"{saida} {fr}".strip()
    return saida if len(saida) <= MAX_CARACTERES + 80 else saida[:MAX_CARACTERES].rsplit(" ", 1)[0]


DESC_PESQUISAR = ("Pesquisa na internet e devolve a resposta pronta, curta, para falar. Use para informação atual (preço, "
                  "cotação, notícia, placar, resultado de jogo) ou algo que você não sabe.")

DESC_EXECUTAR = (
    "Executa UM comando de voz do Jarvis no computador do Gian (abrir/fechar programas, volume, música, vídeo, janelas, "
    "lembretes, notas, status do PC...). O texto precisa estar num destes formatos (troque o que está entre < >):\n"
    + jarvis_ia.CATALOGO
    + "\nComandos que fecham algo pedem confirmação por voz ao Gian. O resultado diz o que aconteceu; se começar com "
      "RECUSADO, ERRO ou NAO_EXECUTADO, a ação NÃO foi feita."
)


# resposta de um comando que NÃO fez a ação (protegido, não achou, usuário não confirmou, jogo aberto...)
_NEGATIVA = re.compile(r"^(?:esse eu nao|nao |ok,? nao|ok,? deixei|ok,? deixa|desculp|so posso|preciso)")
# a resposta do modelo afirma que uma ação foi feita
_AFIRMA_ACAO = re.compile(
    r"\b(?:abri|abrindo|aberto|aberta|abertos|fechei|fechando|fechado|fechada|fechados|pausei|pausado|pausada|aumentei|"
    r"aumentado|aumentados|abaixei|abaixado|coloquei|ajustei|ajustado|criei|criado|desliguei|iniciei|toquei|mutei|"
    r"minimizei|maximizei|ativei|salvei|anotei|apaguei|limpei|mudei|troquei|tocando|colocando|pausando|iniciando)\b|"
    # promessa de ação sem fazer ("Vou tocar a música no Spotify agora.", "Vou abrir o Spotify para você.")
    r"\b(?:vou|irei|ja vou|vamos) (?:te |lhe )?(?:abrir|tocar|fechar|pausar|colocar|ligar|iniciar|minimizar|maximizar|aumentar|"
    r"abaixar|mutar|criar|anotar|salvar|executar|reproduzir|dar play|dar)\b|(?:^|[.!?]\s*)feito\b")
# o pedido do usuário pede uma ação no computador
_PEDE_ACAO = re.compile(r"\b(?:abr\w*|fech\w*|paus\w*|aument\w*|abaix\w*|coloc\w*|toc\w*|mut\w*|minimiz\w*|maximiz\w*|"
                        r"tela cheia|volume|lembr\w*|anot\w*|inici\w*|deslig\w*|reinici\w*|suspend\w*|apag\w*|limp\w*|"
                        r"play|reproduz\w*|continu\w*|retom\w*|"
                        r"digit\w*|cole\w*)\b")
NUDGE = ("ATENÇÃO: para fazer isto você PRECISA chamar a ferramenta executar_comando_jarvis (uma chamada por ação). "
         "Não diga que fez nada sem chamá-la. Pedido do Gian: ")


def _fala_da_recusa(resposta_da_ferramenta: str) -> str:
    """O que falar quando um comando não foi feito: o texto do próprio Jarvis ("Esse eu não fecho por voz.") ou, nas
    recusas do validador, uma frase padrão."""
    if resposta_da_ferramenta.startswith("NAO_EXECUTADO: "):
        return resposta_da_ferramenta[len("NAO_EXECUTADO: "):].strip()
    if resposta_da_ferramenta.startswith("RECUSADO"):
        return "Isso eu não faço por voz."
    return "Não consegui fazer isso."


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def afirma_acao_sem_fazer(pedido: str, resposta: str, acoes_ok: int) -> bool:
    """O modelo disse que fez uma ação (e o pedido pedia uma ação), mas nenhum comando foi de fato aceito e executado."""
    if acoes_ok > 0:
        return False
    return bool(_PEDE_ACAO.search(sem_acento(pedido)) and _AFIRMA_ACAO.search(sem_acento(resposta)))


# ------------------------------------------------------------------ execução de um comando (na thread principal)
_RE_ALVO_PROGRAMA = re.compile(r"^(?:abre|fecha|minimiza|maximiza|restaura) (?:o |a |os |as )?(?:site |app |programa )?(.+)$")
_PALAVRAS_VAZIAS = {"o", "a", "os", "as", "de", "do", "da", "e", "para", "pra", "meu", "minha", "esse", "essa", "um", "uma"}


def alvo_nao_citado(cmd: str, fala: str) -> bool:
    """O comando do modelo mexe num programa que o Gian NÃO disse? (o Whisper ouviu "code" e o modelo escolheu "chrome")
    Só confere o alvo de abre/fecha/minimiza/maximiza/restaura; "tudo" e frases sem fala não entram."""
    m = _RE_ALVO_PROGRAMA.match(cmds.norm(cmd))
    if not m or not (fala or "").strip():
        return False
    alvo = [p for p in m.group(1).split() if p not in _PALAVRAS_VAZIAS]
    ouvido = [p for p in cmds.norm(fala).split() if p not in _PALAVRAS_VAZIAS]
    if not alvo or alvo == ["tudo"]:
        return False
    texto = " ".join(ouvido)
    for p in alvo:
        if p in texto or any(_parecidas(p, o) for o in ouvido):
            return False
    return True


def _parecidas(a: str, b: str) -> bool:
    """Soam como a mesma palavra? Um trecho de 3 letras em comum ("kromi"/"chrome": rom; "uord"/"word": ord) ou muito
    parecidas no geral. Letras soltas em comum não valem ("code" e "chrome" têm c, o, e, mas são programas diferentes)."""
    sm = difflib.SequenceMatcher(None, a, b)
    return sm.find_longest_match(0, len(a), 0, len(b)).size >= 3 or sm.ratio() >= 0.75


def executar_comando(comando: str, ctx: "cmds.Contexto", tentar: Callable[[str], str | None],
                     avisar: Callable[[str], None] = print, fala: str = "") -> str:
    """Valida, confirma (se fecha/bloqueia ou se o programa não bate com o que o Gian disse) e executa UM comando do
    catálogo. Devolve o texto que o modelo lê."""
    comando = (comando or "").strip()
    aceitos, recusados = jarvis_ia.validar([comando]) if comando else ([], [comando])
    if not aceitos:
        avisar(f"Agente: comando RECUSADO: {comando!r}")
        return ("RECUSADO: esse comando não está na lista permitida (ou é proibido por voz, como desligar, apagar, "
                "digitar). Diga ao Gian que não pode fazer isso por aqui.")
    cmd = aceitos[0]
    if jarvis_ia._PEDE_CONFIRMACAO.match(cmds.norm(cmd)):  # noqa: SLF001
        if not cmds.confirmar(ctx, f"Entendi: {cmd}."):
            avisar(f"Agente: {cmd!r} NÃO confirmado pelo Gian.")
            return "NAO_EXECUTADO: Ok, não fiz isso."
    elif alvo_nao_citado(cmd, fala):
        avisar(f"Agente: {cmd!r} não bate com o que o Gian disse ({fala!r}); peço confirmação.")
        if not cmds.confirmar(ctx, f"Não tenho certeza do programa. Você quis dizer: {cmd}?"):
            return "NAO_EXECUTADO: Ok, não fiz isso."
    try:
        r = tentar(cmd)
    except Exception as exc:  # noqa: BLE001
        avisar(f"Agente: {cmd!r} falhou: {exc}")
        return f"ERRO: {exc}"
    if r is None:
        avisar(f"Agente: {cmd!r} nenhum comando reconheceu")
        return "ERRO: nenhum comando do Jarvis reconheceu essa frase. Não foi feito."
    avisar(f"Agente: executou {cmd!r} -> {r or '(sem fala)'}")
    if r and _NEGATIVA.match(cmds.norm(r)):   # "Esse eu não fecho por voz.", "Não encontrei X aberto." etc.
        return f"NAO_EXECUTADO: {r}"
    return f"OK: {r}" if r else "OK: feito."


def pesquisar_na_web(pergunta: str, ctx: "cmds.Contexto", avisar: Callable[[str], None] = print) -> str:
    """Mesma pesquisa dos comandos de voz (ddgs + resumo curto em português); devolve a resposta pronta para falar."""
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return "ERRO: faltou a pergunta."
    resposta = cmds.responder_pesquisa(ctx, pergunta, pergunta, bool(re.search(r"\bnoticias?\b", cmds.norm(pergunta))))
    avisar(f"Agente: pesquisou {pergunta!r} -> {resposta!r}")
    return PREFIXO_PRONTO + resposta


# ------------------------------------------------------------------ ponte entre a thread do agente e a principal
@dataclass
class Pedido:
    chamada: Callable[[], str]    # roda na thread principal
    ferramenta: str = ""
    final: bool = False           # a resposta da ferramenta já é o que se fala: o agente não precisa repetir
    resposta: str = ""
    cancelado: bool = False
    pronto: threading.Event = field(default_factory=threading.Event)


class Ponte:
    """A ferramenta (thread do agente) coloca o pedido na fila; a thread principal, que espera o agente, executa.
    Assim voz, microfone e confirmações acontecem na mesma thread de sempre."""

    def __init__(self) -> None:
        self.fila: "queue.Queue[Pedido]" = queue.Queue()

    async def pedir(self, chamada: Callable[[], str], ferramenta: str = "", final: bool = False) -> str:
        """Chamado pela ferramenta (thread do agente): enfileira e espera a thread principal executar."""
        pedido = Pedido(chamada, ferramenta, final)
        self.fila.put(pedido)
        try:
            await asyncio.get_running_loop().run_in_executor(None, pedido.pronto.wait)
        except asyncio.CancelledError:
            pedido.cancelado = True   # estourou o prazo: a thread principal descarta o pedido, nada roda depois
            raise
        return pedido.resposta

    def limpar(self) -> None:
        while True:
            try:
                p = self.fila.get_nowait()
            except queue.Empty:
                return
            p.cancelado = True
            p.pronto.set()

    def atender(self, esperar: float = 0.1) -> tuple[float, Pedido | None]:
        """Executa no máximo um pedido (se houver). Devolve (segundos que a ação levou, o pedido atendido)."""
        try:
            p = self.fila.get(timeout=esperar)
        except queue.Empty:
            return 0.0, None
        if p.cancelado:
            return 0.0, None
        t0 = time.monotonic()
        try:
            p.resposta = p.chamada()
        except Exception as exc:  # noqa: BLE001
            p.resposta = f"ERRO: {exc}"
        p.pronto.set()
        return time.monotonic() - t0, p


# ------------------------------------------------------------------ Ollama: mesma instância para os dois caminhos
def _http_json(metodo: str, caminho: str, corpo: dict | None = None, prazo: float = 120.0) -> dict:
    req = urllib.request.Request(API_OLLAMA.rsplit("/v1", 1)[0] + caminho, method=metodo,
                                 data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=prazo) as resp:  # noqa: S310 (localhost)
        return json.loads(resp.read().decode("utf-8") or "{}")


def num_ctx_do_openjarvis() -> int:
    """Contexto que o OpenJarvis pede ao Ollama (16384 neste PC). O nanobot fala com o Ollama por /v1, que não aceita
    num_ctx por pedido; se os dois pedirem contextos diferentes, o Ollama RECARREGA o modelo a cada troca (9-12 s)."""
    if os.environ.get("JARVIS_NUM_CTX"):
        return int(os.environ["JARVIS_NUM_CTX"])
    try:
        from openjarvis.engine.ollama import _default_num_ctx  # type: ignore[import-not-found]
        return int(_default_num_ctx())
    except Exception:  # noqa: BLE001
        return 16384


def garantir_modelo_ollama(base: str, num_ctx: int, log: Callable[[str], None] = print) -> str:
    """Cria (uma vez) um alias do mesmo modelo com num_ctx gravado e devolve o nome. Os pesos são os mesmos (nada é
    baixado nem duplicado) e o Ollama reaproveita a instância já carregada, sem recarregar. Falhou: usa o nome original."""
    alias = f"{base.replace(':', '-')}-jarvis"
    try:
        try:
            parametros = str(_http_json("POST", "/api/show", {"model": alias}, 10).get("parameters", ""))
            if re.search(rf"\bnum_ctx\s+{num_ctx}\b", parametros):
                return alias
        except Exception:  # noqa: BLE001 (não existe ainda)
            pass
        _http_json("POST", "/api/create", {"model": alias, "from": base, "parameters": {"num_ctx": num_ctx}, "stream": False})
        log(f"Agente: criei o modelo {alias} (mesmos pesos de {base}, contexto {num_ctx}) para não recarregar o modelo a cada troca.")
        return alias
    except Exception as exc:  # noqa: BLE001
        log(f"Agente: não consegui criar {alias} ({exc}); uso {base} (o Ollama pode recarregar o modelo ao alternar).")
        return base


# ------------------------------------------------------------------ config do nanobot
def nuvem_disponivel(ambiente=None) -> tuple[str, str, str] | None:
    """(variável, provider, modelo) da primeira nuvem cuja chave existe no ambiente; None se nenhuma."""
    amb = os.environ if ambiente is None else ambiente
    for var, provider, modelo in NUVENS:
        if (amb.get(var) or "").strip():
            return var, provider, amb.get("JARVIS_NUVEM_MODELO") or modelo
    return None


def ajuste_raciocinio(modo: str) -> dict:
    """Campos do preset que controlam o raciocínio do modelo. Com valor "none" o nanobot OMITE reasoning_effort do
    pedido (openai_compat_provider.py, ~linha 1001) e o qwen3.5 continua raciocinando (7-15 s): por isso "none" vai
    pelo extraBody, que é mesclado por último. Medido: 0,6 s com extraBody, 4-15 s sem."""
    if modo == "none":
        return {"extraBody": {"reasoning_effort": "none"}}
    if modo in ("low", "medium", "high"):
        return {"reasoningEffort": modo}
    return {}


def montar_config(workspace: Path = WORKSPACE, ambiente=None, modelo: str | None = None,
                  raciocinio: str | None = None) -> dict:
    """config.json do nanobot, gerado a cada partida (chaves conferidas em nanobot/config/schema.py, v0.4.0)."""
    modo = ajuste_raciocinio(RACIOCINIO if raciocinio is None else raciocinio)
    presets: dict[str, dict] = {
        "local": {"provider": "ollama", "model": modelo or MODELO_LOCAL, "maxTokens": MAX_TOKENS, "contextWindowTokens": 16384,
                  "temperature": 0.2, **modo},
        "leve": {"provider": "ollama", "model": MODELO_LEVE, "maxTokens": MAX_TOKENS, "contextWindowTokens": 8192,
                 "temperature": 0.2, **ajuste_raciocinio("none")},
    }
    providers: dict[str, dict] = {"ollama": {"apiBase": API_OLLAMA}}
    padrao = {
        "workspace": str(workspace), "modelPreset": "local", "timezone": "America/Sao_Paulo",
        "maxToolIterations": 8, "idleCompactAfterMinutes": 0, "botName": "Jarvis", "botIcon": "",
        "disabledSkills": SKILLS_DESLIGADAS,
    }
    nuvem = nuvem_disponivel(ambiente)
    if nuvem:
        var, provider, modelo = nuvem
        providers[provider] = {"apiKey": "${" + var + "}"}
        presets["nuvem"] = {"provider": provider, "model": modelo, "maxTokens": MAX_TOKENS, "contextWindowTokens": 32768,
                            "temperature": 0.2}
        # (sem fallbackModels do nanobot: a troca local <-> nuvem é feita em Agente.perguntar, que sabe se algum comando
        # já foi executado e NÃO pode repeti-lo no outro modelo)
    return {
        "providers": providers,
        "modelPresets": presets,
        "agents": {"defaults": padrao},
        "tools": {
            "restrictToWorkspace": True,
            "exec": {"enable": False},          # sem shell
            "file": {"enable": False},          # sem ler, escrever, editar nem listar arquivos
            "cliApps": {"enable": False},
            "my": {"enable": False},
            "imageGeneration": {"enabled": False},
            "web": {"enable": False},           # a web é a ferramenta pesquisar_na_web (nossa), não a do nanobot
            "mcpServers": {},
        },
        "gateway": {"heartbeat": {"enabled": False}},
    }


def gravar_config(config: dict, caminho: Path = CONFIG) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")


def preparar_workspace(workspace: Path = WORKSPACE) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "SOUL.md").write_text(PROMPT_SISTEMA, encoding="utf-8")


# ------------------------------------------------------------------ ferramentas do nanobot
def criar_ferramentas(ponte: Ponte, executar: Callable[[str], str], pesquisar: Callable[[str], str] | None) -> list:
    """Cria as ferramentas nossas (importa o nanobot só aqui, para o resto do Jarvis rodar sem ele)."""
    from nanobot.agent.tools.base import Tool

    class ExecutarComandoJarvis(Tool):
        name = NOME_EXECUTAR  # type: ignore[assignment]
        description = DESC_EXECUTAR  # type: ignore[assignment]
        parameters = {  # type: ignore[assignment]
            "type": "object",
            "properties": {"comando": {"type": "string", "description": "uma frase no formato da lista, ex.: abre o chrome"}},
            "required": ["comando"],
        }
        exclusive = True  # type: ignore[assignment]

        async def execute(self, comando: str = "", **_: Any) -> str:
            return await ponte.pedir(lambda: executar(str(comando)), NOME_EXECUTAR)

    class ListarComandosJarvis(Tool):
        name = NOME_LISTAR  # type: ignore[assignment]
        description = "Lista os comandos que executar_comando_jarvis aceita."  # type: ignore[assignment]
        parameters = {"type": "object", "properties": {}}  # type: ignore[assignment]
        read_only = True  # type: ignore[assignment]

        async def execute(self, **_: Any) -> str:
            try:
                import jarvis_extras
                nomes = jarvis_extras.nomes_cadastrados()
            except Exception:  # noqa: BLE001
                nomes = []
            extra = ("\nComandos cadastrados em comandos.json (use: executa o comando <nome>): " + " | ".join(nomes)) if nomes else ""
            return jarvis_ia.CATALOGO + extra

    ferramentas: list = [ExecutarComandoJarvis(), ListarComandosJarvis()]
    if pesquisar is not None:
        class PesquisarNaWeb(Tool):
            name = NOME_PESQUISAR  # type: ignore[assignment]
            description = DESC_PESQUISAR  # type: ignore[assignment]
            parameters = {  # type: ignore[assignment]
                "type": "object",
                "properties": {"pergunta": {"type": "string", "description": "a pergunta completa, ex.: quanto está o dólar hoje"}},
                "required": ["pergunta"],
            }
            exclusive = True  # type: ignore[assignment]

            async def execute(self, pergunta: str = "", **_: Any) -> str:
                return await ponte.pedir(lambda: pesquisar(str(pergunta)), NOME_PESQUISAR, final=True)

        ferramentas.append(PesquisarNaWeb())
    return ferramentas


def travar_ferramentas(registro, nossas: list) -> list[str]:
    """Lista branca: remove do registro tudo que não é nosso (FERRAMENTAS_PERMITIDAS) e registra as nossas.
    Devolve os nomes removidos (vão para o log)."""
    removidas = [n for n in list(registro.tool_names) if n not in FERRAMENTAS_PERMITIDAS]
    for n in removidas:
        registro.unregister(n)
    for t in nossas:
        registro.register(t)
    return removidas


# ------------------------------------------------------------------ o agente
@dataclass
class Resposta:
    texto: str
    ferramentas: list[str]
    segundos: float
    modelo: str
    mensagens: list = field(default_factory=list)   # transcrição bruta do nanobot (só para depurar)
    acoes_ok: int = 0       # comandos aceitos e executados nesta rodada
    negativa: str = ""      # última recusa/falha de um comando (o que falar se o modelo mentir sobre ter feito)
    preset: str | None = None   # qual modelo respondeu: None = local normal, "leve" ou "nuvem"


class AgenteIndisponivel(RuntimeError):
    pass


class Agente:
    """Roda o nanobot (assíncrono) num laço próprio, numa thread; perguntar() é síncrono para o laço do Jarvis."""

    def __init__(self, executar: Callable[[str], str], jogo_aberto: Callable[[], bool] = lambda: False,
                 pesquisar: Callable[[str], str] | None = None,
                 log: Callable[[str], None] = print, criar_bot: Callable[[], Any] | None = None,
                 prazo: float = PRAZO, modelo: str | None = None, raciocinio: str | None = None) -> None:
        self.executar = executar
        self.pesquisar = pesquisar
        self.ponte = Ponte()
        self.modelo = modelo or MODELO_LOCAL
        self.raciocinio = RACIOCINIO if raciocinio is None else raciocinio
        self.sessao = SESSAO
        self.fala_atual = ""   # o que o Gian disse neste pedido (para conferir o programa que o modelo escolheu)
        self.modo = carregar_modo()
        self.jogo_aberto = jogo_aberto
        self.log = log
        self.prazo = prazo
        self.ligado = LIGADO_AO_INICIAR
        self.bot: Any = None
        self.nuvem: tuple[str, str, str] | None = None
        self._criar_bot = criar_bot or self._criar_bot_real
        self._laco: asyncio.AbstractEventLoop | None = None
        self._pronto = threading.Event()
        self._falhou: str | None = None
        self._executou_na_rodada = False
        self.servido: str | None = None       # nome do modelo no Ollama que o agente usa (o alias com o contexto fixo)
        self._descarregado_por_jogo = False
        self._parar_quente = threading.Event()
        self._iniciando = threading.Lock()

    # -- partida
    def _criar_bot_real(self) -> Any:
        import sys

        from loguru import logger
        from nanobot import Nanobot, RuntimeContextBlock

        logger.remove()                       # o nanobot loga tudo em DEBUG no stderr; aqui só aviso e erro
        if sys.stderr is not None:
            logger.add(sys.stderr, level="WARNING")
        preparar_workspace()
        servido = garantir_modelo_ollama(self.modelo, num_ctx_do_openjarvis(), self.log)
        self.servido = servido
        config = montar_config(modelo=servido, raciocinio=self.raciocinio)
        self.nuvem = nuvem_disponivel()
        gravar_config(config)
        bot = Nanobot.from_config(config_path=CONFIG, workspace=WORKSPACE)
        removidas = travar_ferramentas(
            bot._loop.tools, criar_ferramentas(self.ponte, self.executar, self.pesquisar))  # noqa: SLF001
        self.log(f"Agente: ferramentas liberadas = {sorted(bot._loop.tools.tool_names)}; removidas = {removidas}")  # noqa: SLF001

        async def hora(_requisicao):
            # o lembrete de brevidade vai colado em CADA pedido: no prompt de sistema o modelo o esquecia
            return RuntimeContextBlock(source="jarvis_hora", content=f"[Agora: {cmds.data_hora_prompt()} {LEMBRETE_VOZ}]")

        bot.runtime.add_context_provider(hora)
        return bot

    def iniciar(self) -> None:
        """Carrega o nanobot numa thread própria (chame numa thread de fundo: demora alguns segundos)."""
        if not self._iniciando.acquire(blocking=False):
            return
        t0 = time.time()
        ok = threading.Event()

        def thread_do_laco() -> None:
            laco = asyncio.new_event_loop()
            asyncio.set_event_loop(laco)
            try:
                self.bot = self._criar_bot()
                self._laco = laco
                laco.run_until_complete(self._aquecer())
                ok.set()
                self._pronto.set()
                threading.Thread(target=self._manter_quente, name="agente-quente", daemon=True).start()
                laco.run_forever()
            except BaseException as exc:  # noqa: BLE001
                self._falhou = f"{type(exc).__name__}: {exc}"
                ok.set()
            finally:
                ok.set()

        threading.Thread(target=thread_do_laco, name="agente-nanobot", daemon=True).start()
        ok.wait(PRAZO_PARTIDA)
        if self._falhou:
            self.log(f"Agente: não iniciou ({self._falhou}); sigo com a conversa simples.")
        elif self._pronto.is_set():
            self.log(f"Agente: pronto em {time.time() - t0:.1f}s | modelo {self.modelo} (raciocínio: {self.raciocinio})"
                     + (f" | reserva na nuvem: {self.nuvem[1]}/{self.nuvem[2]}" if self.nuvem else " | sem nuvem"))
        else:
            self._falhou = "demorou demais para carregar"
            self.log(f"Agente: {self._falhou}; sigo com a conversa simples.")

    async def _aquecer(self) -> None:
        """Limpa a conversa antiga e carrega o modelo na GPU, para o primeiro pedido não pagar a partida."""
        sessoes = getattr(self.bot, "sessions", None)
        if sessoes is not None:
            try:
                await sessoes.clear(SESSAO)
            except Exception:  # noqa: BLE001
                pass
        if self._jogando():   # com jogo aberto não carrego o modelo grande na GPU só para aquecer
            return
        try:
            await asyncio.wait_for(self.bot.run("oi", session_key="aquecimento", ephemeral=True), 60)
        except Exception as exc:  # noqa: BLE001
            self.log(f"Agente: aquecimento falhou ({exc}); tento mesmo assim no 1º pedido.")

    # -- estado
    # -- modelo quente: o Ollama descarrega o modelo depois de 5 min parado e a próxima fala pagava ~9 s para recarregá-lo
    def _ciclo_quente(self) -> str:
        """Um passo: mantém o modelo carregado (30 min) ou, com Helldivers 2/Rainbow Six abertos, libera a VRAM.
        Devolve o que fez ("quente", "liberado", "jogo", "desligado", "sem-modelo") — usado só nos testes."""
        if not self.servido:
            return "sem-modelo"
        try:
            if self._jogando():
                if self._descarregado_por_jogo:
                    return "jogo"
                for nome in {self.servido, self.modelo}:
                    _http_json("POST", "/api/generate", {"model": nome, "keep_alive": 0}, 20)
                self._descarregado_por_jogo = True
                self.log("Agente: jogo aberto; liberei o modelo da placa de vídeo.")
                return "liberado"
            self._descarregado_por_jogo = False
            if not self.ligado:
                return "desligado"
            _http_json("POST", "/api/generate", {"model": self.servido, "keep_alive": "30m"}, 60)
            return "quente"
        except Exception as exc:  # noqa: BLE001 (Ollama fora do ar etc.: tenta de novo no próximo ciclo)
            return f"erro: {type(exc).__name__}"

    def _manter_quente(self) -> None:
        self._ciclo_quente()
        while not self._parar_quente.wait(CICLO_QUENTE):   # Event.wait (não time.sleep): para junto com o agente
            self._ciclo_quente()

    def disponivel(self) -> bool:
        return self.ligado and self._pronto.is_set() and self._falhou is None

    def alternar(self) -> bool:
        self.ligado = not self.ligado
        return self.ligado

    def _jogando(self) -> bool:
        try:
            return bool(self.jogo_aberto())
        except Exception:  # noqa: BLE001
            return False

    def ordem_de_presets(self) -> list[str | None]:
        """Quem tenta primeiro e quem é a reserva (None = o modelo local normal). Com Helldivers 2/Rainbow Six abertos o
        local é o modelo leve (não disputo a GPU) e a nuvem, se existir, passa na frente. Sem chave da nuvem, só local."""
        local = "leve" if self._jogando() else None
        if not self.nuvem or self.modo == "local":
            return [local]
        if self.modo == "nuvem" or local == "leve":
            return ["nuvem", local]
        return [local, "nuvem"]

    def preset(self) -> str | None:
        """O primeiro da ordem: qual modelo usar agora."""
        return self.ordem_de_presets()[0]

    def nome_do_modelo(self, preset: str | None) -> str:
        if preset == "nuvem":
            return f"{self.nuvem[1]}/{self.nuvem[2]}" if self.nuvem else "nuvem"
        return MODELO_LEVE if preset == "leve" else self.modelo

    def definir_modo(self, modo: str) -> str:
        """Troca o modo (auto/local/nuvem). Devolve o que falar."""
        if modo not in MODOS:
            return "Modo desconhecido. Diga automático, offline ou online."
        if modo == "nuvem" and not self.nuvem:
            return ("Não tenho chave da nuvem configurada, então continuo local. Defina ANTHROPIC_API_KEY ou "
                    "OPENROUTER_API_KEY nas variáveis do Windows e reabra o Jarvis.")
        self.modo = modo
        salvar_modo(modo)
        return f"Agente em modo {NOMES_MODO[modo]}."

    # -- pedido
    def perguntar(self, texto: str) -> Resposta:
        """Roda o pedido no agente. Levanta AgenteIndisponivel/TimeoutError/outro erro: o chamador usa a conversa
        simples de antes. As ferramentas do pedido são executadas aqui, na thread de quem chamou."""
        if not self.disponivel() or self._laco is None:
            raise AgenteIndisponivel("agente desligado ou ainda carregando")
        t0 = time.monotonic()
        self.fala_atual = texto
        r = self._tentar_presets(texto, t0)
        if afirma_acao_sem_fazer(texto, r.texto, r.acoes_ok):
            if r.negativa:   # o comando foi tentado e não foi feito (protegido, não achou, não confirmou): fala a verdade
                self.log(f"Agente: o modelo disse que fez, mas o comando não foi feito ({r.negativa!r}); falo a recusa.")
                r.texto = r.negativa
            elif NOME_EXECUTAR not in r.ferramentas:
                # disse "feito" sem chamar nenhuma ferramenta: tenta de novo, exigindo a chamada
                self.log("Agente: o modelo disse que fez sem chamar a ferramenta; tento de novo exigindo a chamada.")
                r = self._uma_vez(NUDGE + texto, max(10.0, self.prazo - (time.monotonic() - t0)), r.preset)
                if afirma_acao_sem_fazer(texto, r.texto, r.acoes_ok):
                    r.texto = r.negativa or "Não consegui fazer isso."
            else:
                r.texto = r.negativa or "Não consegui fazer isso."
        if r.acoes_ok == 0 and r.negativa and NOME_EXECUTAR in r.ferramentas:
            # nenhum comando deu certo e o Jarvis disse por quê ("Não copio de terminal...", "Esse eu não fecho por voz."):
            # fala o motivo REAL, não a paráfrase do modelo (ele disse "não há nada selecionado" quando o motivo era o VS Code)
            r.texto = r.negativa
        r.texto = encurtar_para_voz(r.texto) or r.texto
        r.segundos = time.monotonic() - t0
        return r

    def _tentar_presets(self, texto: str, t0: float) -> Resposta:
        """Tenta o modelo preferido e, se ele falhar ANTES de executar qualquer ferramenta, o da reserva (local <->
        nuvem). Se algo já foi executado, NÃO repete no outro modelo (duplicaria "aumenta o volume", "fecha...")."""
        ordem = self.ordem_de_presets()
        ultimo: Exception | None = None
        for i, preset in enumerate(ordem):
            prazo = self.prazo if i == 0 else max(8.0, self.prazo - (time.monotonic() - t0))
            try:
                return self._uma_vez(texto, prazo, preset)
            except Exception as exc:  # noqa: BLE001
                ultimo = exc
                if self._executou_na_rodada or i + 1 >= len(ordem):
                    break
                self.log(f"Agente: {self.nome_do_modelo(preset)} falhou ({type(exc).__name__}: {exc}); "
                         f"tento {self.nome_do_modelo(ordem[i + 1])}.")
        assert ultimo is not None
        raise ultimo

    def _uma_vez(self, texto: str, prazo: float, preset: str | None = None) -> Resposta:
        """Uma rodada no nanobot, atendendo as ferramentas na thread de quem chamou."""
        self.ponte.limpar()
        self._executou_na_rodada = False
        modelo = self.nome_do_modelo(preset)
        t0 = time.monotonic()
        futuro = asyncio.run_coroutine_threadsafe(self._rodar(texto, preset), self._laco)  # type: ignore[arg-type]
        fim = t0 + prazo
        usadas: list[str] = []
        acoes_ok, negativa, fala_ok = 0, "", ""
        try:
            while True:
                gasto, pedido = self.ponte.atender(0.1)
                fim += gasto   # tempo de ação/confirmação por voz não conta no prazo
                if pedido is not None:
                    usadas.append(pedido.ferramenta)
                    if pedido.ferramenta == NOME_EXECUTAR:
                        if not pedido.resposta.startswith(("RECUSADO", "NAO_EXECUTADO")):
                            self._executou_na_rodada = True   # tentou de verdade (até um ERRO pode ter feito parte): não repete
                        if pedido.resposta.startswith("OK"):
                            acoes_ok += 1
                            self._executou_na_rodada = True
                            fala_ok = pedido.resposta[2:].lstrip(": ").strip()
                        else:
                            negativa = _fala_da_recusa(pedido.resposta)
                    if pedido.final and pedido.resposta.startswith(PREFIXO_PRONTO):
                        # a busca já devolveu a resposta pronta: fala isso, sem esperar o modelo repeti-la (ele às
                        # vezes devolvia texto vazio ou uma saudação sem relação, e o nanobot tentava de novo por ~20 s)
                        futuro.cancel()
                        pronto = pedido.resposta[len(PREFIXO_PRONTO):].strip()
                        self._guardar_troca(texto, pronto)
                        return Resposta(pronto, usadas, time.monotonic() - t0, modelo, acoes_ok=acoes_ok, preset=preset)
                if futuro.done():
                    break
                if time.monotonic() > fim:
                    futuro.cancel()
                    raise TimeoutError(f"o agente não respondeu em {prazo:.0f}s")
            try:
                resultado = futuro.result()
            except Exception:  # noqa: BLE001
                if acoes_ok > 0:   # o modelo caiu DEPOIS de a ação ser feita: fala o que o Jarvis respondeu, sem repetir
                    return Resposta(fala_ok or "Pronto.", usadas, time.monotonic() - t0, modelo, acoes_ok=acoes_ok, preset=preset)
                raise
        finally:
            self.ponte.limpar()
        erro = getattr(resultado, "error", None)
        conteudo = (getattr(resultado, "content", "") or "").strip()
        if erro or not conteudo:
            if acoes_ok > 0:   # a ação foi feita e só faltou o modelo dizer: fala o que o próprio Jarvis respondeu
                return Resposta(fala_ok or "Pronto.", usadas, time.monotonic() - t0, modelo, acoes_ok=acoes_ok, preset=preset)
            if negativa:
                return Resposta(negativa, usadas, time.monotonic() - t0, modelo, preset=preset)
            raise RuntimeError(erro or "resposta vazia")
        return Resposta(conteudo, list(getattr(resultado, "tools_used", []) or []), time.monotonic() - t0, modelo,
                        list(getattr(resultado, "messages", []) or []), acoes_ok, negativa, preset)

    def _guardar_troca(self, pergunta: str, resposta: str) -> None:
        """Depois de falar o resultado da busca direto, a rodada do nanobot foi cancelada no meio: limpa a sessão (para
        não sobrar chamada de ferramenta sem resposta) e grava só esta pergunta e resposta, para o "e o euro?" seguinte."""
        async def refazer() -> None:
            sessoes = self.bot.sessions
            await asyncio.sleep(0.2)   # deixa o cancelamento terminar
            for r_ in (sessoes.clear(self.sessao),
                       sessoes.ingest(self.sessao, [{"role": "user", "content": pergunta},
                                                    {"role": "assistant", "content": resposta}])):
                if inspect.isawaitable(r_):   # log 1/11: "object SessionSnapshot can't be used in 'await' expression"
                    await r_
        try:
            if self._laco is not None:
                asyncio.run_coroutine_threadsafe(refazer(), self._laco).result(5)
        except Exception as exc:  # noqa: BLE001
            self.log(f"Agente: não consegui guardar a troca ({exc}); a próxima conversa começa do zero.")

    async def _rodar(self, texto: str, preset: str | None):
        kw = {"model_preset": preset} if preset else {}
        return await self.bot.run(texto, session_key=self.sessao, **kw)

    def parar(self) -> None:
        self._parar_quente.set()
        if self._laco is not None:
            try:
                asyncio.run_coroutine_threadsafe(self.bot.aclose(), self._laco).result(5)
            except Exception:  # noqa: BLE001
                pass
            self._laco.call_soon_threadsafe(self._laco.stop)


def anotar(arquivo: Path | None, linha: str) -> None:
    """Acrescenta a linha ao jarvis_log.txt (mesmo formato do STT: data/hora, tab, texto). Nunca derruba o Jarvis."""
    if arquivo is None:
        return
    try:
        with open(arquivo, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{linha}\n")
    except OSError:
        pass


def linha_de_log(r: Resposta) -> str:
    """Agente: <ferramentas usadas> | X s | modelo"""
    return f"Agente: {', '.join(r.ferramentas) or 'sem ferramenta'} | {r.segundos:.1f} s | {r.modelo}"
