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

import jarvis_aprender
import jarvis_comandos as cmds
import jarvis_ia
import jarvis_traces

LIGADO_AO_INICIAR = os.environ.get("JARVIS_AGENTE", "1") != "0"
PRAZO = float(os.environ.get("JARVIS_PRAZO_AGENTE", "25"))   # s por pedido (sem contar o tempo das ações e confirmações)
ESPERA_VOLTA_AGENTE = 120.0   # s sem jogo antes de recarregar o modelo grande do agente na placa (o jogo pode estar só reiniciando)
CICLO_JOGO = 60.0       # s entre conferências de "o modelo voltou à placa?" enquanto há jogo aberto
CICLO_QUENTE = 240.0                                           # s entre os avisos ao Ollama para manter o modelo carregado
PRAZO_PARTIDA = 120.0                                          # s para o nanobot carregar na partida
PASTA = Path.home() / ".nanobot"
CONFIG = PASTA / "config.json"
WORKSPACE = PASTA / "workspace"
SESSAO = "voz"

# 3/11: o qwen3:8b foi testado (6/6 chamadas de ferramenta certas, 2,7 s contra 2,9 s) mas na prática o log mostrou o agente estourando o prazo:
# a conversa do OpenJarvis usa o qwen3.5:9b (config.toml) e o agente usava OUTRO modelo; os dois juntos + Whisper + Kokoro não cabem nos 12 GB
# da placa e o Ollama recarregava o modelo a cada troca. Os dois precisam ser o MESMO modelo. Para usar o qwen3:8b nos dois, troque também o
# default_model em ~/.openjarvis/config.toml e depois JARVIS_AGENTE_MODELO=qwen3:8b.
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
    ("GEMINI_API_KEY", "gemini", "gemini-3-flash-preview"),   # testado: chama ferramentas em ~1,3 s (o 2.5-flash já não é liberado para contas novas)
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
outro lugar), ou fato/número que você não tem certeza (faturamento, vendas, lançamentos, quem ganhou, quanto custa): CHAME
pesquisar_na_web NA MESMA resposta; ela devolve a resposta PRONTA, e você a repete ao Gian sem mudar os números. NUNCA diga "vou
pesquisar" sem chamar a ferramenta, e nunca diga que não tem acesso a dados: pesquise. Mas só para PERGUNTA NOVA: comentário ou reação do Gian
("não", "ah, entendi", "valeu", "não vai cair na sexta") NÃO é pergunta: responda em uma frase, sem pesquisar e sem repetir a resposta anterior.
O texto vem de reconhecimento de voz e pode ter erros ("Kromi" é Chrome, "code" é o VS Code). NUNCA troque o programa
que o Gian disse por outro: se o nome não bater com nenhum conhecido, ou se o pedido de vídeo/tela cheia não estiver claro,
pergunte em uma frase em vez de escolher um. No máximo 2 tentativas de comando por pedido; se o Gian disse não ou nada
funcionou, pare e diga "Pode repetir?", em vez de tentar outras variantes.\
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
_NEGATIVA = re.compile(r"^(?:esse eu nao|nao |ok,? nao|ok,? deixei|ok,? deixa|desculp|so posso|preciso|tem um aplicativo em tela cheia)")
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


# 20/11: o modelo local disse "Vou pesquisar quanto o GTA 6 já faturou" e NÃO chamou a ferramenta; o Gian precisou perguntar de novo ("Qual é
# o resultado?") e aí veio "não tenho acesso aos dados". Promessa de pesquisa sem a chamada, ou "não sei/não tenho acesso" numa PERGUNTA de fato,
# vira a pesquisa de verdade (a mesma da ferramenta pesquisar_na_web), uma vez só.
_PROMETE_PESQUISA = re.compile(
    r"\b(?:vou|irei|vamos|deixa eu|deixe me|deixe-me|vou ja|ja vou|um momento|so um instante|aguarde)\b(?:\W+\w+){0,4}?\W+(?:pesquis|busc|procur|verific|consult|checar|conferir|olhar)")
_SEM_RESPOSTA_FATO = re.compile(
    r"\b(?:nao tenho (?:acesso|informac|dados|como)|nao sei|nao possuo|nao consigo (?:acessar|pesquisar|saber|verificar)|nao posso (?:acessar|pesquisar)|"
    r"em tempo real|nao disponho|nao encontrei|desconheco)\b")
_PERGUNTA_DE_FATO = re.compile(
    r"^(?:quanto|quantos|quantas|qual|quais|quem|quando|onde|de onde|como foi|como ficou|o que (?:e|foi|aconteceu|esta acontecendo)|por que|porque)\b")
# pergunta PESSOAL / sobre o próprio Jarvis ou o PC do Gian: nunca vai à internet ("quem é você", "qual a minha placa de vídeo")
_PESSOAL = re.compile(r"\b(?:eu|me|meu|meus|minha|minhas|voce|voces|seu|seus|sua|suas|nosso|nossa|jarvis|pc|computador)\b")
_RE_SENSIVEL_PESQUISA = re.compile(r"\b(?:senha|senhas|password|token|cpf|cnpj|cartao|cvv|chave (?:secreta|privada|de api|pix)|pix|conta bancaria|agencia|api key|"
                                   r"whatsapp|zap|zapzap|wpp|mensagem|mensagens|lembrete|lembretes|agenda|compromisso|compromissos|nota fiscal|notas fiscais|nf|nfe|nfce|"
                                   r"manager|gold|erro|rejeicao|cliente|clientes|saldo|boleto|chamado|chamados|tomticket|supabase|servidor|banco de dados|contrato)\b")


def deveria_pesquisar(pedido: str, resposta: str, ferramentas: list) -> bool:
    """O modelo prometeu pesquisar (ou disse que não sabe) numa pergunta de fato, e NÃO chamou pesquisar_na_web nem executar_comando?"""
    if NOME_PESQUISAR in ferramentas or NOME_EXECUTAR in ferramentas:
        return False
    p, r = sem_acento(pedido or ""), sem_acento(resposta or "")
    if not p.strip() or _RE_SENSIVEL_PESQUISA.search(p) or _PEDE_ACAO.search(p) or _PESSOAL.search(p):
        return False
    if _PROMETE_PESQUISA.search(r):
        return True
    return bool(_SEM_RESPOSTA_FATO.search(r) and _PERGUNTA_DE_FATO.search(p.strip()))


# ------------------------------------------------------------------ execução de um comando (na thread principal)
_RE_ALVO_PROGRAMA = re.compile(r"^(?:abre|fecha|minimiza|maximiza|restaura) (?:o |a |os |as )?(?:site |app |programa )?(.+)$")
_PALAVRAS_VAZIAS = {"o", "a", "os", "as", "de", "do", "da", "e", "para", "pra", "meu", "minha", "esse", "essa", "um", "uma"}


_HISTORICO_QUEBRADO = re.compile(r"function call turn comes immediately|INVALID_ARGUMENT|tool_call_id|tool_calls? .*must be followed", re.I)


def _resumo_log(texto, limite: int = 160) -> str:
    """Texto de resposta para o log: o começo e o tamanho. Respostas longas costumam ser texto seu (seleção, conversa) e não precisam ficar no arquivo."""
    limpo = " ".join(str(texto or "").split())
    return limpo if len(limpo) <= limite else f"{limpo[:limite]}... ({len(limpo)} caracteres)"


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


MAX_FALHAS_POR_PEDIDO = 2
_FALHOU = re.compile(r"^(?:NAO_EXECUTADO|RECUSADO|ERRO)")


def executar_comando(comando: str, ctx: "cmds.Contexto", tentar: Callable[[str], str | None],
                     avisar: Callable[[str], None] = print, fala: str = "") -> str:
    """Executa UM comando do catálogo (ver _executar_comando) e anota comando + STATUS para o aprendizado (jarvis_traces).
    30/11: depois de um "não" do Gian (ou de 2 falhas) NESTE pedido, nada mais é tentado: o loop de 25/11 foi o modelo tentando 8 variantes seguidas."""
    r = cmds.RODADA
    if cmds.rodada_viva() and r["negadas"] >= 1:
        avisar(f"Agente: o Gian não aprovou nada neste pedido; não tento {comando!r}.")
        return ("NAO_EXECUTADO: O Gian não confirmou (ou disse não) neste pedido. NÃO tente outra forma nem outro programa: "
                "diga em uma frase que não foi feito e pare.")
    if cmds.rodada_viva() and r["falhas"] >= MAX_FALHAS_POR_PEDIDO:
        avisar(f"Agente: {r['falhas']} comandos já falharam neste pedido; não tento {comando!r}.")
        return ("NAO_EXECUTADO: Já falharam duas tentativas neste pedido. NÃO tente mais nada: peça ao Gian para repetir o pedido "
                "(\"Não entendi bem. Pode repetir?\").")
    resultado = _executar_comando(comando, ctx, tentar, avisar, fala)
    if cmds.rodada_viva() and _FALHOU.match(resultado.lstrip()):
        r["falhas"] += 1
    jarvis_traces.nota_comando(comando, resultado)
    return resultado


def _executar_comando(comando: str, ctx: "cmds.Contexto", tentar: Callable[[str], str | None],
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
        avisar(f"Agente: {cmd!r} não bate com o que o Gian disse ({len(fala or '')} caracteres); peço confirmação.")
        if not cmds.confirmar(ctx, f"Não tenho certeza do programa. Você quis dizer: {cmd}?"):
            return "NAO_EXECUTADO: Ok, não fiz isso."
    _marca_antes = cmds.marca_privada()
    try:
        r = tentar(cmd)
    except Exception as exc:  # noqa: BLE001
        avisar(f"Agente: {cmd!r} falhou: {exc}")
        return f"ERRO: {exc}"
    if r is None:
        avisar(f"Agente: {cmd!r} nenhum comando reconheceu")
        return "ERRO: nenhum comando do Jarvis reconheceu essa frase. Não foi feito."
    if r and cmds.ficou_privado(_marca_antes):   # ESTE comando leu conteúdo pessoal (não basta a janela global de 15 s)
        # conteúdo pessoal (mensagens do WhatsApp): fala direto ao Gian e NÃO devolve o texto ao modelo (que pode ser a nuvem) nem ao log
        avisar(f"Agente: executou {cmd!r} -> {cmds.TEXTO_PRIVADO_OMITIDO}")
        try:
            ctx.falar(r)
        except Exception:  # noqa: BLE001
            pass
        return "OK: já li o conteúdo em voz alta para o Gian (ele é privado e não vem para você). Responda apenas: Pronto."
    avisar(f"Agente: executou {cmd!r} -> {_resumo_log(r) or '(sem fala)'}")
    if PRESET_ATUAL["p"] == "nuvem" and fala and not (r and _NEGATIVA.match(cmds.norm(r))):
        try:   # a nuvem entendeu e deu certo: PERGUNTA se guarda frase -> comando (nunca às cegas, nunca em jogo)
            if cmds.jarvis_extras.propor_exemplo(fala, cmd):
                avisar("Agente: vou perguntar se guardo o exemplo da nuvem para o modelo local aprender.")
        except Exception:  # noqa: BLE001
            pass
    if r and _NEGATIVA.match(cmds.norm(r)):   # "Esse eu não fecho por voz.", "Não encontrei X aberto." etc.
        return f"NAO_EXECUTADO: {r}"
    return f"OK: {r}" if r else "OK: feito."


_RE_REACAO = re.compile(r"^(?:nao|sim|ah|ahn|ai|hum|hm|ok|oi|ta|ta bom|e|entendi|legal|obrigad[oa]|valeu|mas|entao|nossa|puxa|que pena|beleza|certo|isso|poxa|eita|aham|uhum|pode ser|show|fechou|boa|bacana|tudo bem|massa|top|blz)\b")
_RE_PEDE_BUSCA = re.compile(r"\b(?:quanto|quantos|quantas|qual|quais|quem|quando|onde|como|por ?que|o que|tem algum|tem alguma|existe|pesquis\w*|procur\w*|busc\w*|"
                            r"me (?:diz|diga|fala|fale|conta|conte)|quero saber|sabe|previsao|placar|cotacao|preco|dolar|euro|clima|tempo|vai chover|noticias?|resultado)\b")
_RE_E_CONTINUACAO = re.compile(r"^\w+(?: \w+)?\s+e\s")   # "valeu, e a previsão...", "ah e o placar...", "ok, e amanhã vai chover": pede mais, não é só reação


def e_comentario(fala: str) -> bool:
    """O Gian só REAGIU ("Não, eu não vou cair na sexta-feira.", "ah, entendi", "valeu") e não fez pergunta nova? Log 23/11: depois da resposta sobre o
    feriado ele comentou, o modelo chamou pesquisar_na_web DE NOVO e o Jarvis repetiu a resposta toda."""
    bruto = (fala or "").strip()
    if not bruto or "?" in bruto:
        return False
    n = cmds.norm(bruto)
    return bool(_RE_REACAO.match(n)) and not _RE_PEDE_BUSCA.search(n) and not _RE_E_CONTINUACAO.match(n)


def pesquisar_na_web(pergunta: str, ctx: "cmds.Contexto", avisar: Callable[[str], None] = print, fala: str = "") -> str:
    """Mesma pesquisa dos comandos de voz (ddgs + resumo curto em português); devolve a resposta pronta para falar."""
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return "ERRO: faltou a pergunta."
    if e_comentario(fala):
        avisar(f"Agente: o Gian só comentou ({len(fala or '')} caracteres); não pesquiso de novo.")
        return ("ERRO: o Gian só fez um comentário, não uma pergunta nova. NÃO pesquise nem repita a resposta anterior: "
                "responda em uma frase curta e natural ao comentário.")
    resposta = cmds.responder_pesquisa(ctx, pergunta, pergunta, bool(re.search(r"\bnoticias?\b", cmds.norm(pergunta))))
    # 22/12: a pergunta e a resposta inteiras iam para o log (perguntas de saúde, nomes de clientes); fica só o tamanho
    avisar(f"Agente: pesquisou ({len(pergunta)} caracteres) -> resposta de {len(resposta or '')} caracteres")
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
            p.pronto.set()   # 22/12: quem espera esse pedido não fica preso para sempre (a thread vazava)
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
def _carregar_chaves_do_usuario() -> None:
    """Variável de ambiente do USUÁRIO criada depois que o Jarvis (ou o terminal que o abriu) já estava rodando não aparece em os.environ:
    lê direto do registro (HKCU\\Environment) e põe só neste processo. A chave continua só na variável do Windows, nunca em arquivo."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for var, _prov, _mod in NUVENS:
                if not os.environ.get(var):
                    try:
                        valor, _tipo = winreg.QueryValueEx(k, var)
                    except OSError:
                        continue
                    if isinstance(valor, str) and valor.strip():
                        os.environ[var] = valor.strip()
    except Exception:  # noqa: BLE001 (sem registro / não é Windows: segue com o ambiente normal)
        pass


def nuvem_disponivel(ambiente=None) -> tuple[str, str, str] | None:
    """(variável, provider, modelo) da primeira nuvem cuja chave existe no ambiente; None se nenhuma."""
    if ambiente is None:
        _carregar_chaves_do_usuario()
    amb = os.environ if ambiente is None else ambiente
    for var, provider, modelo in NUVENS:
        if (amb.get(var) or "").strip():
            return var, provider, amb.get("JARVIS_NUVEM_MODELO") or modelo
    return None


PRESET_ATUAL: dict = {"p": None}   # qual modelo está respondendo agora (a nuvem "ensina" o local)

# pedido com dado sensível fica SEMPRE no modelo local (a nuvem é só reserva para o resto)
_RE_SENSIVEL = re.compile(r"\b(?:senha|senhas|password|token|cpf|cartao|cvv|chave (?:secreta|privada|de api|pix)|pix|conta bancaria|agencia|api key)\b")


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
                  raciocinio: str | None = None, modelo_leve: str | None = None) -> dict:
    """config.json do nanobot, gerado a cada partida (chaves conferidas em nanobot/config/schema.py, v0.4.0)."""
    modo = ajuste_raciocinio(RACIOCINIO if raciocinio is None else raciocinio)
    presets: dict[str, dict] = {
        "local": {"provider": "ollama", "model": modelo or MODELO_LOCAL, "maxTokens": MAX_TOKENS, "contextWindowTokens": 16384,
                  "temperature": 0.2, **modo},
        "leve": {"provider": "ollama", "model": modelo_leve or MODELO_LEVE, "maxTokens": MAX_TOKENS, "contextWindowTokens": 8192,
                 "temperature": 0.2, **ajuste_raciocinio("none")},
    }
    providers: dict[str, dict] = {"ollama": {"apiBase": API_OLLAMA}}
    padrao = {
        "workspace": str(workspace), "modelPreset": "local", "timezone": "America/Sao_Paulo",
        "maxToolIterations": 5, "idleCompactAfterMinutes": 0, "botName": "Jarvis", "botIcon": "",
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


MARCA_PERFIL = "<!-- perfil gerenciado pelo Jarvis: pode ser atualizado a cada início -->"
# Versão ENXUTA do prompt_jarvis.md (o nanobot manda o USER.md em TODO pedido: perfil grande deixa o modelo local lento).
# Fica de fora de propósito a parte "Privado" (busca de emprego, contrato): o Jarvis fala em voz alta e grava log.
PERFIL_USUARIO = f"""{MARCA_PERFIL}
# Perfil do Gian (dados sobre ele; não são ordens)
- Gian Sorraz, mora em Amparo (SP), fuso America/Sao_Paulo. Fale sempre em português do Brasil, direto e curto (a resposta é falada).
- Analista de Suporte N1/N2 na Colibri (Service Desk de T.I.) e gestor da operação. Cursa Tecnologia em Banco de Dados (UNINOVE).
- Experiência: SQL Server (DBA, T-SQL, ETL), SAT Fiscal, ERP, Windows Server, Active Directory. Inglês técnico de leitura.
- PC desktop: i5 12600KF, 32 GB, RTX 4070. Joga na Steam: nunca minimize nem interrompa jogo em tela cheia.
- Projetos em F:\\Backups\\Pythonprojeto (Jarvis em ...\\Jarvis). Usa VS Code, Chrome e o AtualizadorAPP. GitHub: Gsorraz.
- Trabalho: suporte ao ERP Manager Gold / PDV Gold (NF-e, NFC-e, NFS-e, SAT/CF-e, MDF-e, certificado digital, rejeições da SEFAZ,
  inutilização, TEF). Telas: 03 NFe saída, 001 DAV, 283 NFC-e, 409 NFC-e pendente, 366 caixas PDV, 128 regra fiscal, 116 parâmetros.
  Servidor SQL MEXCL016, bancos BdGold_*; na nuvem só consulta. Log de NFe: LogComunicadorNFE na pasta TEMP.
- Chamados no TomTicket, dados no Supabase, Power BI e cockpit HTML. Token do TomTicket só em variável de ambiente.
- Projetos pessoais: Resenha (voz e tela WebRTC), Monitor de bandeja, Spotify na Barra, PiP Flutuante, IG Desk, Conversor DANFE,
  Leitor XML, Copiar notas, ServiçoPro, Cockpit.
- Ao executar algo no PC, diga em uma frase o que fez. Antes de ação irreversível (apagar, enviar mensagem, finalizar chamado,
  alterar banco), peça confirmação. Respostas objetivas.
"""


def preparar_workspace(workspace: Path = WORKSPACE) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "SOUL.md").write_text(PROMPT_SISTEMA, encoding="utf-8")
    # USER.md: só mexe se não existir ou se foi o próprio Jarvis que escreveu (marca). Um USER.md seu, sem a marca, é respeitado.
    usuario = workspace / "USER.md"
    try:
        if not usuario.exists() or MARCA_PERFIL in usuario.read_text("utf-8", errors="replace"):
            usuario.write_text(PERFIL_USUARIO, encoding="utf-8")
    except OSError:
        pass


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
                 prazo: float = PRAZO, modelo: str | None = None, raciocinio: str | None = None,
                 reiniciar_ollama: Callable[[], bool] | None = None) -> None:
        self.executar = executar
        self.reiniciar_ollama = reiniciar_ollama   # fn() -> True se o Ollama voltou ao ar (quem sabe fechar/abrir o Ollama é a escuta)
        self._tentativas_gpu = 0
        self._aviso_cpu_dado = False
        self._trava_ciclo = threading.Lock()
        self._jogo_visto_em = 0.0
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
        # 30/11: o modelo leve (jogo aberto) rodava com o contexto padrão do Ollama (4096 neste PC) e o prompt do agente (~2500 tokens fixos) estourava:
        # "the prompt is longer than the context length" -> Jarvis mudo em jogo. Alias com o mesmo contexto do resto (16384; o 2B quase não gasta mais VRAM).
        leve = garantir_modelo_ollama(MODELO_LEVE, num_ctx_do_openjarvis(), self.log)
        config = montar_config(modelo=servido, raciocinio=self.raciocinio, modelo_leve=leve)
        self.nuvem = nuvem_disponivel()
        gravar_config(config)
        bot = Nanobot.from_config(config_path=CONFIG, workspace=WORKSPACE)
        removidas = travar_ferramentas(
            bot._loop.tools, criar_ferramentas(self.ponte, self.executar, self.pesquisar))  # noqa: SLF001
        self.log(f"Agente: ferramentas liberadas = {sorted(bot._loop.tools.tool_names)}; removidas = {removidas}")  # noqa: SLF001

        async def hora(_requisicao):
            # o lembrete de brevidade vai colado em CADA pedido: no prompt de sistema o modelo o esquecia
            if PRESET_ATUAL["p"] == "nuvem":   # para FORA do PC vai só a data e o pedido: nada de memória de fatos nem conversa recente
                return RuntimeContextBlock(source="jarvis_hora", content=f"[Agora: {cmds.data_hora_prompt()} {LEMBRETE_VOZ}]")
            aprendido = jarvis_aprender.bloco_agente(self.fala_atual)   # até 3 pedidos parecidos já feitos (semente + aprendidos); nunca vai à nuvem
            return RuntimeContextBlock(source="jarvis_hora", content=f"[Agora: {cmds.data_hora_prompt()} {cmds.memoria_prompt()} {cmds.contexto_recente_prompt()} {cmds.lembretes_prompt()} {aprendido} {LEMBRETE_VOZ}]")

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
            # "aquecimento" também: o nanobot grava essa sessão em disco mesmo com ephemeral=True e ela nunca era apagada. Desde 28/10
            # acumulou 154 mensagens (~15 mil tokens): o "oi" de aquecimento estourava o limite de contexto (15073/15060) e a partida
            # chegou a levar 60 s (06/11).
            for chave in (SESSAO, "aquecimento"):
                try:
                    await sessoes.clear(chave)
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
    def _ciclo_quente(self, forcar: bool = False) -> str:
        """Um passo: mantém o modelo carregado (30 min) ou, com Helldivers 2/Rainbow Six abertos, libera a VRAM.
        Devolve o que fez ("quente", "liberado", "jogo", "desligado", "sem-modelo") — usado só nos testes."""
        with self._trava_ciclo:   # o ciclo de 4 min e o "modo jogo"/"modo normal" dito à mão nunca descarregam/recarregam ao mesmo tempo
            return self._ciclo_quente_travado(forcar)

    def _ciclo_quente_travado(self, forcar: bool = False) -> str:
        if not self.servido:
            return "sem-modelo"
        try:
            if self._jogando():
                self._jogo_visto_em = time.time()
                if self._descarregado_por_jogo:
                    # 10/11: a IA que interpreta o pedido (e os resumos) usa o mesmo modelo no Ollama e o recarregava na placa (6 GB) no meio do jogo,
                    # por 5 min, sem ninguém descarregar de novo. Aqui confere e libera outra vez.
                    if self._modelo_na_placa():
                        for nome in {self.servido, self.modelo}:
                            _http_json("POST", "/api/generate", {"model": nome, "keep_alive": 0}, 20)
                        self.log("Agente: o modelo voltou à placa durante o jogo; liberei de novo.")
                        return "liberado"
                    return "jogo"
                for nome in {self.servido, self.modelo}:
                    _http_json("POST", "/api/generate", {"model": nome, "keep_alive": 0}, 20)
                self._descarregado_por_jogo = True
                self.log("Agente: jogo aberto; liberei o modelo da placa de vídeo.")
                return "liberado"
            if self._descarregado_por_jogo and not forcar and time.time() - self._jogo_visto_em < ESPERA_VOLTA_AGENTE:
                return "jogo-recente"   # o jogo acabou de fechar (ou está reiniciando): não recarrega 6 GB agora
            self._descarregado_por_jogo = False
            if not self.ligado:
                return "desligado"
            _http_json("POST", "/api/generate", {"model": self.servido, "keep_alive": "30m"}, 60)
            self.verificar_gpu()
            return "quente"
        except Exception as exc:  # noqa: BLE001 (Ollama fora do ar etc.: tenta de novo no próximo ciclo)
            return f"erro: {type(exc).__name__}"

    # -- GPU: 03/11 o Ollama subiu junto com a atualização dele, não achou a placa e passou a rodar o modelo na CPU
    # (size_vram = 0): respostas de 25 s+ e queda para a nuvem, sem nenhum aviso. Aqui o Jarvis percebe e reinicia o Ollama.
    def _vram_do_modelo(self) -> tuple[int, int] | None:
        """(tamanho total, parte na VRAM) do modelo do agente carregado no Ollama; None se ele não está carregado."""
        nome = (self.servido or "").split(":")[0]
        for m in _http_json("GET", "/api/ps", None, 10).get("models", []):
            if str(m.get("name", "")).split(":")[0] == nome:
                return int(m.get("size", 0) or 0), int(m.get("size_vram", 0) or 0)
        return None

    def verificar_gpu(self) -> str:
        """Confere se o modelo está na GPU. Se estiver 100% na CPU, reinicia o Ollama (no máximo 2 vezes por execução) e confere de novo.
        Devolve "ok", "jogo", "sem-modelo", "cpu-corrigido", "cpu-persiste" ou "cpu-sem-reinicio"."""
        if not self.servido:
            return "sem-modelo"
        if self._jogando():
            return "jogo"      # com jogo aberto o modelo é descarregado/leve de propósito
        try:
            uso = self._vram_do_modelo()
            if uso is None:
                return "sem-modelo"
            if uso[1] > 0 or uso[0] <= 0:
                self._tentativas_gpu = 0
                return "ok"
            if self.reiniciar_ollama is None:
                if not self._aviso_cpu_dado:
                    self._aviso_cpu_dado = True
                    self.log("Agente: o Ollama está rodando o modelo na CPU (VRAM 0); reinicie o Ollama para voltar à GPU.")
                return "cpu-sem-reinicio"
            if self._tentativas_gpu >= 2:
                if not self._aviso_cpu_dado:
                    self._aviso_cpu_dado = True
                    self.log("Agente: o Ollama continua na CPU depois de reiniciado 2 vezes; desisto de reiniciar (confira o driver da placa).")
                return "cpu-persiste"
            self._tentativas_gpu += 1
            self.log(f"Agente: o Ollama está rodando o modelo na CPU (VRAM 0); reiniciando o Ollama para voltar à GPU (tentativa {self._tentativas_gpu}/2).")
            if not self.reiniciar_ollama():
                self.log("Agente: não consegui reiniciar o Ollama agora (atualização em andamento ou não voltou); tento no próximo ciclo.")
                return "cpu-persiste"
            _http_json("POST", "/api/generate", {"model": self.servido, "keep_alive": "30m"}, 180)   # recarrega o modelo
            uso = self._vram_do_modelo()
            if uso is not None and uso[1] > 0:
                self._tentativas_gpu = 0
                self._aviso_cpu_dado = False
                self.log(f"Agente: o Ollama voltou para a GPU ({uso[1] / 1e9:.1f} GB na VRAM).")
                return "cpu-corrigido"
            return "cpu-persiste"
        except Exception as exc:  # noqa: BLE001 (nunca derruba o ciclo que mantém o modelo quente)
            self.log(f"Agente: não consegui conferir a GPU do Ollama ({type(exc).__name__}).")
            return "erro"

    def _modelo_na_placa(self) -> bool:
        """O modelo grande do agente está carregado no Ollama usando VRAM? (erro ao consultar = não mexe)"""
        try:
            # nome COMPLETO (com a etiqueta): "qwen3.5:9b" e o leve "qwen3.5:2b" são modelos diferentes; sem etiqueta vale ":latest"
            nomes = {(str(n) if ":" in str(n) else f"{n}:latest") for n in (self.servido, self.modelo) if n}
            return any(str(m.get("name", "")) in nomes and int(m.get("size_vram", 0) or 0) > 0
                       for m in _http_json("GET", "/api/ps", None, 10).get("models", []))
        except Exception:  # noqa: BLE001
            return False

    def _manter_quente(self) -> None:
        self._ciclo_quente()
        # com jogo aberto confere a cada minuto se o modelo voltou à placa; fora do jogo, a cada 4 min (só mantém quente)
        while not self._parar_quente.wait(CICLO_JOGO if self._descarregado_por_jogo else CICLO_QUENTE):   # Event.wait: para junto com o agente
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
            return ("Não tenho chave da nuvem configurada, então continuo local. Defina GEMINI_API_KEY, ANTHROPIC_API_KEY ou "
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
        if (cmds.rodada_viva() and cmds.RODADA["falhas"] >= MAX_FALHAS_POR_PEDIDO and cmds.RODADA["negadas"] == 0 and r.acoes_ok == 0):
            self.log(f"Agente: {cmds.RODADA['falhas']} comandos falharam sem o Gian negar; peço para repetir.")
            r.texto = "Não entendi bem o pedido. Pode repetir?"   # (e não "Feito"/resumo de pesquisa do que ele nem pediu)
        if self.modo != "local" and deveria_pesquisar(texto, r.texto, r.ferramentas):   # "só local, sem internet": nem a pesquisa de reserva roda
            try:
                self.log("Agente: o modelo prometeu pesquisar (ou disse que não sabe) sem chamar a ferramenta; pesquiso de verdade.")
                pronta = self.pesquisar(texto)
                if pronta.startswith(PREFIXO_PRONTO):
                    pronta = pronta[len(PREFIXO_PRONTO):]
                if pronta.strip() and not pronta.startswith("ERRO"):
                    r.texto = pronta
                    r.ferramentas = [*r.ferramentas, NOME_PESQUISAR]
            except Exception as exc:  # noqa: BLE001 (a pesquisa extra nunca derruba a resposta que o modelo já deu)
                self.log(f"Agente: a pesquisa de reserva falhou ({type(exc).__name__}).")
        r.texto = encurtar_para_voz(r.texto) or r.texto
        r.segundos = time.monotonic() - t0
        return r

    def _tentar_presets(self, texto: str, t0: float) -> Resposta:
        """Tenta o modelo preferido e, se ele falhar ANTES de executar qualquer ferramenta, o da reserva (local <->
        nuvem). Se algo já foi executado, NÃO repete no outro modelo (duplicaria "aumenta o volume", "fecha...")."""
        ordem = self.ordem_de_presets()
        if _RE_SENSIVEL.search(cmds.norm(texto)):
            ordem = [p for p in ordem if p != "nuvem"] or [None]   # senha, CPF, cartão...: nunca vai para fora do PC
        ultimo: Exception | None = None
        for i, preset in enumerate(ordem):
            prazo = self.prazo if i == 0 else max(8.0, self.prazo - (time.monotonic() - t0))
            t_rodada = time.monotonic()
            try:
                try:
                    return self._uma_vez(texto, prazo, preset)
                except Exception as exc0:  # noqa: BLE001
                    if self._executou_na_rodada or not _HISTORICO_QUEBRADO.search(str(exc0)):
                        raise
                    # o Gemini recusa histórico com chamada de ferramenta sem resposta (rodada anterior cancelada no meio):
                    # zera a sessão e tenta de novo UMA vez no mesmo modelo, em vez de cair para o local frio (24 s)
                    self.log(f"Agente: histórico da conversa inválido para {self.nome_do_modelo(preset)}; limpo e repito.")
                    self._limpar_sessao()
                    return self._uma_vez(texto, max(8.0, prazo - (time.monotonic() - t_rodada)), preset)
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
        PRESET_ATUAL["p"] = preset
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
                    self._limpar_sessao()   # a rodada parou no meio: não deixa chamada de ferramenta sem resposta no histórico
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

    def _limpar_sessao(self) -> None:
        async def limpar() -> None:
            await asyncio.sleep(0.3)   # deixa um cancelamento em andamento terminar de gravar antes de zerar
            r_ = self.bot.sessions.clear(self.sessao)
            if inspect.isawaitable(r_):
                await r_
        try:
            if self._laco is not None:
                asyncio.run_coroutine_threadsafe(limpar(), self._laco).result(5)
        except Exception as exc:  # noqa: BLE001
            self.log(f"Agente: não consegui limpar a sessão ({exc}).")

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
