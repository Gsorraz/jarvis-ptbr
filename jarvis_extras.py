"""Extras de voz do Jarvis: abas do navegador, Atualizador de Apps, verificar jogo na Steam, traduzir/ler o texto
selecionado, modo do agente (online/offline) e comandos cadastrados em comandos.json.

Regras que continuam valendo (pedidas pelo Gian):
- Firefox é do trabalho: nunca recebe tecla, nunca vem para a frente. Abas só no Chrome, Edge, Brave, Opera e Vivaldi.
- Com Helldivers 2/Rainbow Six abertos, o que mexe em janela pede confirmação (guarda_jogo) e nada troca de janela
  se houver app em tela cheia na frente.
- Nada de comando livre no shell: scripts só os cadastrados em comandos.json, sem shell, com argumentos fixos e
  confirmação por voz (a menos que o próprio cadastro diga "confirmar": false).
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import jarvis_comandos as c
import jarvis_otimizar as o
from jarvis_comandos import Contexto, Fala

ATUALIZADOR_EXE = Path(os.environ.get("JARVIS_ATUALIZADOR")
                       or r"F:\Backups\Pythonprojeto\Atualização\AtualizadorApps.exe")
ARQ_COMANDOS = c.PASTA / "comandos.json"   # {"nome falado": {"tipo": "abrir"|"script", ...}} (ver CONTEXTO_JARVIS.md)

VK_T, VK_C, VK_TAB, VK_SHIFT, VK_INSERT = 0x54, 0x43, 0x09, 0x10, 0x2D
# onde Ctrl+C NÃO é "copiar" (interrompe o que estiver rodando) ou não dá para ter certeza
TERMINAIS = {"cmd", "powershell", "pwsh", "windowsterminal", "wt", "conhost", "openconsole", "bash", "mintty",
             "alacritty", "wezterm-gui", "code", "cursor", "windsurf"}
TIPOS_SCRIPT = {".ps1", ".bat", ".cmd", ".py", ".exe"}
ESQUEMAS_PERMITIDOS = {"http", "https", "steam", "spotify", "mailto", "ms-settings", "com.epicgames.launcher"}

# gancho ligado pela escuta: o agente (modo online/offline). definir(modo) -> fala; ler() -> modo atual
GANCHO_AGENTE: dict = {"definir": None, "ler": None, "sensibilidade": None, "executar": None}
ARQ_ATALHOS = c.PASTA / "comandos-voz.json"   # atalhos criados POR VOZ (o comandos.json continua só seu, escrito à mão)


# ------------------------------------------------------------------ janela da frente
def _janela_da_frente() -> tuple:
    """(hwnd, título, nome do processo em minúsculas)."""
    h, titulo = o._primeiro_plano()
    nomes = {p["pid"]: p["nome"] for p in o._processos_ativos()}
    pid = next((j[1] for j in o._janelas_visiveis() if j[0] == h), None)
    return h, titulo, nomes.get(pid, "")


# ------------------------------------------------------------------ abas do navegador
_PRE = r"(?:abr[aei]r?|abre|cri[ae]r?|faz|fazer|quero|abr[aei]r? de novo)"
_NAV = r"(?: (?:no|do|em|pro|para o) (?:google )?(?:chrome|edge|brave|navegador|opera|vivaldi))?"
_IR = r"(?:(?:ir|vai|va|passa|passar|muda|mudar|troca|trocar|pula|pular)(?: (?:para|pra))? (?:a |essa )?)?"
_ABAS = {
    "nova": (rf"^(?:{_PRE} (?:uma )?(?:nova aba|aba nova|aba)|nova aba|aba nova){_NAV}$",
             (c.VK_CONTROL, VK_T), "nova aba"),
    "proxima": (rf"^{_IR}proxima aba{_NAV}$", (c.VK_CONTROL, VK_TAB), "próxima aba"),
    "anterior": (rf"^{_IR}aba anterior{_NAV}$|^volt[ae]r? (?:para |pra )?(?:a )?aba anterior{_NAV}$",
                 (c.VK_CONTROL, VK_SHIFT, VK_TAB), "aba anterior"),
    "reabrir": (rf"^(?:reabr[aei]r?|reabre|restaur[ae]r?|volt[ae]r? com|abr[aei]r? de novo)(?: (?:a|essa))* "
                rf"(?:ultima )?aba(?: fechada)?{_NAV}$", (c.VK_CONTROL, VK_SHIFT, VK_T), "aba fechada"),
}


def executar_aba(acao: str, ctx: Contexto) -> str:
    _padrao, teclas, _nome = _ABAS[acao]
    hwnd, _titulo, nome = _janela_da_frente()
    if nome in ("firefox", "waterfox"):
        return "Eu não mexo no Firefox."
    if nome not in o.BROWSERS_ABA:
        nomes = {p["pid"]: p["nome"] for p in o._processos_ativos()}
        alvos = [j for j in o._janelas_visiveis() if nomes.get(j[1]) in o.BROWSERS_ABA]
        if not alvos:
            return "Não achei Chrome, Edge ou Brave aberto."
        if c._tela_cheia():
            return "Tem um aplicativo em tela cheia na frente. Não mexi em nada."
        if not c.guarda_jogo(ctx, "trazer o navegador para a frente"):
            return "Ok, deixei como está."
        o._focar(alvos[0][0])
        h2, _t2, n2 = _janela_da_frente()
        if h2 != alvos[0][0] or n2 not in o.BROWSERS_ABA:
            return "Não consegui trazer o navegador para a frente, então não mexi nas abas."
    # confere de novo logo antes de mandar a tecla: se a janela da frente mudou (ou virou o Firefox), não manda nada
    _h3, _t3, n3 = _janela_da_frente()
    if n3 not in o.BROWSERS_ABA:
        return "A janela da frente mudou, então não mexi nas abas."
    c._combo(*teclas)
    return ""


def _abas(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 10 or "aba" not in t:
        return None
    for acao, (padrao, _teclas, _nome) in _ABAS.items():
        if re.match(padrao, t):
            return executar_aba(acao, ctx)
    return None


# ------------------------------------------------------------------ Atualizador de Apps
def _iniciar_programa(caminho: Path, args: tuple = ()) -> None:
    subprocess.Popen([str(caminho), *args], cwd=str(caminho.parent), close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _atualizador(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    abrir = re.match(r"^(?:abr[aei]r?|abre|inici[ae]r?|execut[ae]r?|roda(?:r)?|chama(?:r)?)(?: (?:o|a))* "
                     r"atualizador(?: de (?:apps?|aplicativos|programas))?$", t)
    atualiza = re.match(r"^(?:atualiz[ae]r?|verific[ae]r?(?: se tem)? atualizac\w+ (?:d[oa]s?|n[oa]s?))(?: (?:os|as|todos os|todas as))* "
                        r"(?:programas|apps|aplicativos)(?: (?:do )?(?:pc|computador))?$|"
                        r"^atualiz[ae]r?(?: (?:o|meu))* (?:pc|computador)$", t)
    if not (abrir or atualiza):
        return None
    if not ATUALIZADOR_EXE.exists():
        return f"Não achei o Atualizador de Apps em {ATUALIZADOR_EXE.parent}."
    if not c.guarda_jogo(ctx, "abrir o Atualizador de Apps"):
        return "Ok, não abri."
    _iniciar_programa(ATUALIZADOR_EXE)
    # o Atualizador é uma janela com botões (não tem modo de linha de comando): o Jarvis abre e você clica em Atualizar
    return "Abrindo o Atualizador de Apps. Clique em Atualizar para começar." if atualiza else "Abrindo o Atualizador de Apps."


# ------------------------------------------------------------------ Steam
def _steam(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    m = re.match(r"^(?:verific[ae]r?|valid[ae]r?|repar[ae]r?|confer[ie]r?)(?: (?:os|a))* (?:arquivos|integridade)"
                 r"(?: (?:do|da|de))?(?: jogo)? (?P<j>.+?)(?: na steam)?$", t)
    if m:
        jogo = o.achar_jogo(m.group("j"))
        if not jogo:
            return f"Não achei o jogo {m.group('j')} instalado."
        if jogo["tipo"] != "steam":
            return f"{jogo['nome']} não é da Steam."
        if not c.guarda_jogo(ctx, "abrir a Steam"):
            return "Ok, não abri."
        if not c.confirmar(ctx, f"Peço à Steam para verificar os arquivos de {jogo['nome']}? Ela abre uma janela e pode baixar arquivos."):
            return "Ok, não verifiquei."
        c._abrir_uri(f"steam://validate/{jogo['id']}")
        return f"Pedi à Steam para verificar os arquivos de {jogo['nome']}. Acompanhe na janela dela."
    m = re.match(r"^(?:abr[aei]r?|abre|inici[ae]r?|jog[ae]r?|roda(?:r)?)(?: (?:o|a))* (?P<j>.+?) (?:na|pela) steam$", t)
    if m:
        jogo = o.achar_jogo(m.group("j"))
        if not jogo or jogo["tipo"] != "steam":
            return f"Não achei {m.group('j')} na sua Steam."
        if not c.guarda_jogo(ctx, f"abrir {jogo['nome']}"):
            return "Ok, não abri."
        c._abrir_uri(f"steam://rungameid/{jogo['id']}")
        return f"Abrindo {jogo['nome']} pela Steam."
    return None


# ------------------------------------------------------------------ texto selecionado
_RE_NUMERO = re.compile(r"(?<![\w.,])-?\d{1,3}(?:\.\d{3})+(?:,\d+)?(?![\d])|(?<![\w.,])-?\d+,\d+|(?<![\w.,])-?\d+\.\d+|(?<![\w.,])-?\d+")


def _numero_br(txt: str) -> str:
    """12345.5 -> '12.345,5'; inteiros sem casas."""
    s = f"{txt:,.2f}" if txt != int(txt) else f"{int(txt):,}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def calcular_valores(texto: str, pedido: str) -> str:
    """Soma/média/maior/menor dos números do texto (formato brasileiro: 1.234,56). Conta feita aqui, sem IA."""
    valores = []
    for tok in _RE_NUMERO.findall(texto):
        limpo = tok.replace(".", "").replace(",", ".") if ("," in tok or tok.count(".") > 1 or re.fullmatch(r"-?\d{1,3}\.\d{3}", tok)) else tok
        try:
            valores.append(float(limpo))
        except ValueError:
            continue
    if not valores:
        return "Não achei números no que está selecionado."
    n = len(valores)
    if "medi" in pedido:
        return f"A média de {n} valores é {_numero_br(sum(valores) / n)}."
    if "maior" in pedido:
        return f"O maior valor é {_numero_br(max(valores))}."
    if "menor" in pedido:
        return f"O menor valor é {_numero_br(min(valores))}."
    return f"A soma de {n} valores é {_numero_br(sum(valores))}."


def _selecao(f: Fala, ctx: Contexto) -> str | None:
    """"Traduz o que está selecionado para inglês", "lê o texto selecionado", "resume a seleção"."""
    t = f.t
    m = re.match(r"^(?:qual (?:e )?(?:a |o )?)?(?P<v>traduz\w*|resum\w*|le|ler|leia|explic\w*|corrig\w*|fala|diz|reescrev\w*"
                 r"|som[ae]r?|somando|calcul\w*|total|medi\w*|maior|menor)\b.*\bselec\w*\b(?P<resto>.*)$", t)
    if not m:
        # "soma esses números que estão na tela" / "soma isso": para contas, "na tela" e "esses/isso" também valem
        m = re.match(r"^(?:qual (?:e )?(?:a |o )?)?(?P<v>som[ae]r?|somando|calcul\w*|total|medi\w*|maior|menor)\b"
                     r"(?=.*\b(?:na tela|esses|essas|isso|disso|aqui|destacad\w*|marcad\w*)\b)(?P<resto>.*)$", t)
    if not m or len(t.split()) > 14:
        return None
    # "some isso da tela" / "some com o texto" é sumir, não somar; "maior preço aqui na loja" não é conta com o selecionado
    if re.match(r"^(?:qual (?:e )?(?:a |o )?)?some\b", t) and re.search(r"^(?:qual (?:e )?(?:a |o )?)?some (?:com|da|do|de)\b|\b(?:da|do|de|com) (?:tela|texto|pagina)\b", t):
        return None
    if re.match(r"^(?:qual (?:e )?(?:a |o )?)?(?:maior|menor|total|medi\w*|calcul\w*)\b", t) and not re.search(r"\b(?:valor|valores|numero|numeros|conta|isso|disso|selec\w*)\b", t):
        return None
    _h, _tit, nome = _janela_da_frente()
    # Ctrl+Insert copia como Ctrl+C, mas NUNCA interrompe um programa: por isso vale também no terminal e no VS Code
    if nome in ("firefox", "waterfox"):
        return "Eu não mexo no Firefox. Copie o texto e diga: traduz o que eu copiei."
    if not c.guarda_jogo(ctx, "copiar o texto selecionado"):
        return "Ok, não copiei."
    antigo = c.ler_area()
    marca = f"__jarvis_{time.time_ns()}__"
    c.escrever_area(marca)
    selecionado = None
    for _tentativa in range(2):   # app lento: espera mais e tenta de novo antes de desistir
        c._combo(c.VK_CONTROL, VK_INSERT)
        time.sleep(0.25 + 0.3 * _tentativa)
        selecionado = c.ler_area()
        if selecionado and selecionado != marca:
            break
    if not selecionado or selecionado == marca:
        if antigo is not None:
            c.escrever_area(antigo)
        return "Não vi nenhum texto selecionado. Selecione os números com o mouse e peça de novo."
    if nome in ("code", "cursor", "windsurf") and selecionado.endswith("\n") and selecionado.count("\n") == 1:
        # sem seleção, o editor copia a LINHA do cursor (com a quebra no fim): não é o que foi selecionado
        if antigo is not None:
            c.escrever_area(antigo)
        return "Não vi nenhum texto selecionado."
    verbo = m.group("v")
    if verbo.startswith(("som", "calcul", "total", "medi", "maior", "menor")):
        if antigo is not None:
            c.escrever_area(antigo)
        return calcular_valores(selecionado, t)
    resto = m.group("resto").strip()
    resposta = c._area(Fala(f"{verbo} o que eu copiei {resto}".strip()), ctx)
    if verbo.startswith(("le", "leia", "fala", "diz", "resum", "explic")) and antigo is not None:
        c.escrever_area(antigo)   # só leu/resumiu: devolve o que você tinha copiado antes
    return resposta


# ------------------------------------------------------------------ "valida se isso que eu selecionei é verdade": pesquisa na internet e dá o veredito
# 23/11: o Gian disse "Pesquisa isso que eu selecionei, valida se é verdadeiro ou não." e o Jarvis pesquisou a FRASE na internet (resposta: o que é
# "verdade" em filosofia). O texto selecionado nunca foi lido. Agora: lê a seleção (ou o que foi copiado), pesquisa a afirmação, e o Gemini/modelo
# local julga SÓ com os resultados: "É verdadeiro / É falso / É parcialmente verdadeiro / Não consegui confirmar" + uma explicação curta.
_RE_CHECAR_VERDADE = re.compile(r"\b(?:verdade|verdadeir[oa]s?|falso|falsa|mentira|fake(?: news)?|boato|confiavel|procede|e real|real ou)\b")   # ("certo/correto" são genéricos: "confere se o arquivo está correto" não é isto)
_RE_CHECAR_ALVO = re.compile(r"\b(?:selec\w*|copiei|copiad[oa]|isso|esse|essa|este|esta|texto|noticia|informacao|frase|afirmacao|materia|post|trecho)\b")
_RE_CHECAR_VERBO = re.compile(r"\b(?:valid\w*|confer\w*|verific\w*|check\w*|checa\w*|confirm\w*|ve se|ver se|descobr\w*|analis\w*|sera que)\b")
_RE_CHECAR_SELECAO = re.compile(r"\b(?:selec\w*|copiei|copiad[oa])\b")   # "pesquisa/procura" só valem junto de "selecionei/copiei" (senão é uma busca comum)
_INSTR_VERIFICAR = ("Você verifica fatos. Julgue a AFIRMAÇÃO do usuário usando SOMENTE os resultados da pesquisa abaixo. Comece com uma destas expressões: "
                    "\"É verdadeiro.\", \"É falso.\", \"É parcialmente verdadeiro.\" ou \"Não consegui confirmar.\" e explique em até duas frases curtas o porquê, "
                    "citando o veículo ou a data quando houver. Se os resultados forem contraditórios, ou não tratarem do assunto, diga \"Não consegui confirmar.\". "
                    "Não invente nada que não esteja nos resultados. Português do Brasil, sem markdown, sem listas e sem ler endereços de sites.")
MAX_AFIRMACAO = 500   # o que sai para a internet/nuvem: no máximo isto
MIN_AFIRMACAO = 15
_PROCESSOS_PRIVADOS = ("whatsapp", "telegram", "signal")


def consulta_da_afirmacao(texto: str, limite: int = 200) -> str:
    """O começo do texto como consulta de busca: frases inteiras até `limite` caracteres, sem links nem aspas."""
    limpo = re.sub(r"\s+", " ", re.sub(r"https?://\S+", " ", texto or "")).strip().strip("\"'“”‘’")
    saida = ""
    for fr in re.split(r"(?<=[.!?])\s+", limpo):
        if saida and len(saida) + 1 + len(fr) > limite:
            break
        saida = f"{saida} {fr}".strip()
    if len(saida) > limite:
        saida = saida[:limite].rsplit(" ", 1)[0]
    return saida


def _pede_verificar(f: Fala) -> bool:
    t = f.t
    if len(t.split()) > 20 or not _RE_CHECAR_VERDADE.search(t) or not _RE_CHECAR_ALVO.search(t):
        return False
    return bool(_RE_CHECAR_SELECAO.search(t) or _RE_CHECAR_VERBO.search(t))


def _verificar_texto(f: Fala, ctx: Contexto) -> str | None:
    """"Valida se isso que eu selecionei é verdade" / "confere se o que eu copiei é fake news": pesquisa na internet e responde com o veredito."""
    if not _pede_verificar(f):
        return None
    t = f.t
    _h, _tit, nome = _janela_da_frente()
    if any(p in (nome or "") or p in (_tit or "").lower() for p in _PROCESSOS_PRIVADOS):   # processo OU título: o WhatsApp Web é "chrome" com "WhatsApp" no título
        return "Não verifico mensagens de conversa na internet: isso mandaria o texto delas para fora."
    if re.search(r"\b(?:copiei|copiad[oa]|area de transferencia)\b", t):
        texto = c.ler_area()
    else:
        if nome in ("firefox", "waterfox"):
            return "Eu não mexo no Firefox. Copie o texto e diga: valida se o que eu copiei é verdade."
        if not c.guarda_jogo(ctx, "copiar o texto selecionado"):
            return "Ok, não copiei."
        texto = _copiar_selecionado(nome)
        if not texto:
            return "Não vi nenhum texto selecionado. Selecione o trecho com o mouse e peça de novo."
    texto = re.sub(r"\s+", " ", texto or "").strip()
    if len(texto) < MIN_AFIRMACAO:
        return "O texto é curto demais para eu verificar."
    c.marcar_privado()   # o texto do Gian (e o que eu falo sobre ele) fica fora do log
    if c._RE_DADO_SENSIVEL.search(c.norm(texto)) or c._RE_DADO_SENSIVEL.search(c.norm(_tit or "")):
        return "Esse texto parece ter dado pessoal ou sensível; não mando ele para a internet."
    try:
        import jarvis_resumo_nuvem as rn
        afirmacao = rn.limpar_trechos(texto)[:MAX_AFIRMACAO]   # CPF, e-mail, telefone... nunca saem do PC
    except Exception:  # noqa: BLE001
        afirmacao = texto[:MAX_AFIRMACAO]
    consulta = consulta_da_afirmacao(afirmacao)
    achados: list = []
    vistos: set = set()
    for noticias in (False, True):
        try:
            for r in c.pesquisar_web(consulta, noticias, 5):
                chave = r.get("href") or r.get("url") or r.get("title")
                if chave not in vistos:
                    vistos.add(chave)
                    achados.append(r)
        except ImportError:
            return "A pesquisa na internet precisa do pacote ddgs, que ainda não está instalado."
        except Exception as exc:  # noqa: BLE001
            c.log(f"Verificar texto: busca falhou (notícias={noticias}): {exc}")
    if not achados:
        return "Não achei nada na internet sobre isso, então não consigo confirmar nem negar."
    instr = f"Hoje é {c.data_extenso(dt.date.today())}. " + _INSTR_VERIFICAR
    pergunta = f"Afirmação: {afirmacao}"
    resultados = c._formatar_resultados(achados[:8])
    resposta = ""
    try:
        import jarvis_resumo_nuvem as rn
        resposta = c._limpar_llm(rn.resumir(instr, pergunta, resultados))
        if resposta:
            c.log("Verificar texto: veredito pela nuvem (Gemini).")
    except Exception:  # noqa: BLE001
        resposta = ""
    if not resposta:
        try:
            resposta = c._limpar_llm(c._com_prazo(lambda: ctx.llm(instr, f"{pergunta}\n\nResultados:\n{resultados}", False), c.PRAZO_RESUMO_PESQUISA))
        except c._SemIA as exc:
            c.log(f"Verificar texto: a IA não julgou ({exc}).")
            return c.resposta_direta(achados, 2).replace("Não consegui resumir com a IA agora, mas achei isto.",
                                                          "Não consegui julgar com a IA agora, mas achei isto.")
    if not resposta:
        return "Achei resultados, mas não consegui julgar agora."
    if len(resposta) > 480:
        resposta = resposta[:480].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return resposta


# ------------------------------------------------------------------ conta passo a passo: "Jarvis, soma." -> você seleciona e diz "esse"
_OPERACOES = {"som": "soma", "med": "media", "mul": "multiplicacao", "sub": "subtracao"}
_NOME_OP = {"soma": "Soma", "media": "Média", "multiplicacao": "Produto", "subtracao": "Resultado"}
_RE_INICIA_CONTA = (r"^(?:(?:vamos|quero|preciso|vou|bora) )?(?:(?:fazer|faz|inici\w+|comec\w+) )?(?:(?:uma|um|a|o) )?"
                    r"(?P<op>som[ae]r?|soma|media|multiplic\w+|subtra\w+)(?: (?:de|dos|das|uns|alguns|uns e outros))?(?: (?:valores|numeros))?$")
_CONTA_FIM = re.compile(r"\b(?:total|resultado|fim|terminei|terminou|acabou|acabei|so isso|e so|quanto deu|ja deu|finaliza\w*|fecha a conta|pode somar|"
                        r"qual o total)\b")
_CONTA_CANCELA = re.compile(r"\b(?:cancela\w*|deixa pra la|esquece|para tudo|chega)\b")
_CONTA_DESFAZ = re.compile(r"\b(?:desfaz\w*|errei|volta|tira o ultimo|apaga o ultimo|esse nao)\b")
_CONTA_PEGA = re.compile(r"\b(?:esse|este|isso|pega\w*|anota|adiciona|mais|proximo|vai|ok|certo|pronto|feito|selecionei|selecionado|essa)\b")
MAX_PASSOS_CONTA = 40


def _valores_do_texto(texto: str) -> list:
    out = []
    for tok in _RE_NUMERO.findall(texto):
        limpo = tok.replace(".", "").replace(",", ".") if ("," in tok or tok.count(".") > 1 or re.fullmatch(r"-?\d{1,3}\.\d{3}", tok)) else tok
        try:
            out.append(float(limpo))
        except ValueError:
            continue
    return out


def _resultado_da_conta(op: str, valores: list) -> float:
    if op == "media":
        return sum(valores) / len(valores)
    if op == "multiplicacao":
        r = 1.0
        for v in valores:
            r *= v
        return r
    if op == "subtracao":
        return valores[0] - sum(valores[1:])
    return sum(valores)


def _copiar_selecionado(nome: str) -> str | None:
    """Copia a seleção da janela da frente (Ctrl+Insert) e devolve o texto; devolve a área de transferência como estava."""
    c.barrar_celular()   # 22/12: a seleção da tela não vai para o celular
    antigo = c.ler_area()
    marca = f"__jarvis_{time.time_ns()}__"
    c.escrever_area(marca)
    texto = None
    for tentativa in range(2):
        c._combo(c.VK_CONTROL, VK_INSERT)
        time.sleep(0.25 + 0.3 * tentativa)
        texto = c.ler_area()
        if texto and texto != marca:
            break
    if antigo is not None:
        c.escrever_area(antigo)
    if not texto or texto == marca:
        return None
    if nome in ("code", "cursor", "windsurf") and texto.endswith("\n") and texto.count("\n") == 1:
        return None   # sem seleção, o editor copia a linha do cursor
    return texto


def _conta_passo_a_passo(f: Fala, ctx: Contexto) -> str | None:
    """"Jarvis, soma." -> ele pede o primeiro valor; você seleciona na tela e diz "esse"; ele diz o total até agora e pede o
    próximo; "total" encerra. Serve também para média, produto e subtração. Cada seleção pode ter vários números."""
    m = re.match(_RE_INICIA_CONTA, f.t)
    if not m:
        return None
    op = _OPERACOES[m.group("op")[:3]]
    _h, _tit, nome = _janela_da_frente()
    if nome in ("firefox", "waterfox"):
        return "Eu não mexo no Firefox. Copie os valores e diga: soma o que eu copiei."
    if not c.guarda_jogo(ctx, "copiar o texto selecionado"):
        return "Ok, não copiei."
    grupos: list = []
    ctx.falar(f"Certo. {_NOME_OP[op]} passo a passo: selecione o primeiro valor na tela e diga: esse. Para terminar, diga: total.")
    vazios = 0
    for _ in range(MAX_PASSOS_CONTA):
        fala = c.norm(ctx.ouvir() or "")
        todos = [v for g in grupos for v in g]
        if not fala:
            vazios += 1
            if vazios >= 4:
                return (f"Parei de esperar. {_NOME_OP[op]} até agora: {_numero_br(_resultado_da_conta(op, todos))}." if todos
                        else "Parei de esperar, não somei nada.")
            if vazios == 2:
                ctx.falar("Ainda estou aqui. Selecione o valor e diga: esse, ou diga: total.")
            continue
        vazios = 0
        if _CONTA_CANCELA.search(fala):
            return "Ok, cancelei a conta."
        if _CONTA_DESFAZ.search(fala):
            if grupos:
                grupos.pop()
                todos = [v for g in grupos for v in g]
                ctx.falar("Tirei o último. " + (f"{_NOME_OP[op]}: {_numero_br(_resultado_da_conta(op, todos))}. Próximo?" if todos else "Nada somado ainda. Próximo?"))
            else:
                ctx.falar("Não há nada para desfazer. Próximo?")
            continue
        if _CONTA_FIM.search(fala):
            if not todos:
                return "Não somei nenhum valor."
            return f"{_NOME_OP[op]} de {len(todos)} valor{'' if len(todos) == 1 else 'es'}: {_numero_br(_resultado_da_conta(op, todos))}."
        if _CONTA_PEGA.search(fala) or len(fala.split()) <= 2:   # o Whisper às vezes ouve "esse" como outra palavra curta
            _h, _tit, nome = _janela_da_frente()
            if nome in ("firefox", "waterfox"):
                ctx.falar("A janela da frente é o Firefox, eu não mexo nele. Troque de janela e diga: esse.")
                continue
            texto = _copiar_selecionado(nome)
            novos = _valores_do_texto(texto) if texto else []
            if not novos:
                ctx.falar("Não vi números nessa seleção. Selecione de novo e diga: esse.")
                continue
            if op == "subtracao" and not grupos and len(novos) > 1:
                novos = novos[:1]   # o primeiro valor é o de onde se tira
            grupos.append(novos)
            todos = [v for g in grupos for v in g]
            if len(todos) < 2 and op in ("media", "multiplicacao", "subtracao"):
                ctx.falar(f"Peguei {_numero_br(novos[0])}. Próximo?")
            else:
                ctx.falar(f"Peguei {', '.join(_numero_br(v) for v in novos[:5])}{' e outros' if len(novos) > 5 else ''}. "
                          f"{_NOME_OP[op]}: {_numero_br(_resultado_da_conta(op, todos))}. Próximo?")
            continue
        ctx.falar("Não entendi. Selecione o valor e diga: esse. Para terminar, diga: total.")
    todos = [v for g in grupos for v in g]
    return f"Parei por aqui. {_NOME_OP[op]}: {_numero_br(_resultado_da_conta(op, todos))}." if todos else "Parei por aqui, não somei nada."


# ------------------------------------------------------------------ converter moedas ("converta 5.590 ienes em reais")
# 2/12: o Gian pediu "Converta esse valor em reais"; o agente não sabia, pediu o valor e, com "5.590 ienes", só repetiu a cotação do dia (0,03477) sem fazer
# a conta. Agora a conta é feita AQUI, em Python (modelo pequeno erra aritmética), com a cotação de APIs gratuitas e sem chave (AwesomeAPI e, se cair,
# open.er-api.com), guardada por 15 min. Sem IA, sem custo. "esse valor/isso" lê a seleção (ou pergunta o valor e a moeda).
_MOEDAS_NOMES = {
    "BRL": ("real", "reais"), "USD": ("dólar", "dólares"), "EUR": ("euro", "euros"), "JPY": ("iene", "ienes"), "GBP": ("libra esterlina", "libras esterlinas"),
    "CNY": ("yuan", "yuans"), "ARS": ("peso argentino", "pesos argentinos"), "CLP": ("peso chileno", "pesos chilenos"), "MXN": ("peso mexicano", "pesos mexicanos"),
    "UYU": ("peso uruguaio", "pesos uruguaios"), "CAD": ("dólar canadense", "dólares canadenses"), "AUD": ("dólar australiano", "dólares australianos"),
    "CHF": ("franco suíço", "francos suíços"),
}
_MOEDAS_PALAVRAS = {
    "real": "BRL", "reais": "BRL", "brl": "BRL", "dolar": "USD", "dolares": "USD", "usd": "USD", "dolar americano": "USD", "dolares americanos": "USD",
    "euro": "EUR", "euros": "EUR", "eur": "EUR", "iene": "JPY", "ienes": "JPY", "yen": "JPY", "yens": "JPY", "jpy": "JPY",
    "libra esterlina": "GBP", "libras esterlinas": "GBP", "gbp": "GBP", "yuan": "CNY", "yuans": "CNY", "renminbi": "CNY", "cny": "CNY",
    "peso argentino": "ARS", "pesos argentinos": "ARS", "peso chileno": "CLP", "pesos chilenos": "CLP", "peso mexicano": "MXN", "pesos mexicanos": "MXN",
    "peso uruguaio": "UYU", "pesos uruguaios": "UYU", "dolar canadense": "CAD", "dolares canadenses": "CAD", "dolar australiano": "AUD",
    "dolares australianos": "AUD", "franco suico": "CHF", "francos suicos": "CHF",
}
_ALT_MOEDA = "|".join(sorted((re.escape(k) for k in _MOEDAS_PALAVRAS), key=len, reverse=True))
_RE_MOEDA_ALVO = re.compile(rf"\b(?:em|para|pra|pro)\s+(?:o |a |os |as )?(?P<m>{_ALT_MOEDA})\b")
_RE_MOEDA_VALOR = re.compile(rf"(?<![\w.,-])(?P<n>\d{{1,3}}(?:\.\d{{3}})+(?:,\d+)?|\d+(?:[.,]\d+)?)\s*(?P<mult>mil|milhao|milhoes)?\s*(?:de )?(?P<m>(?:{_ALT_MOEDA})\b)?")
_RE_MOEDA_PEDIDO = re.compile(r"^(?:jarvis )?(?:me )?(?:convert\w*|transform\w*|pass[ae]\w*|calcul\w*|quanto (?:e|sao|da|fica|vale|valem|custa|custam|seria|ficaria)|quantos? \w+ (?:e|sao|vale|valem))\b")
_RE_MOEDA_ESSE = re.compile(r"\b(?:esse|este|isso|essa|desse|valor|numero|selec\w*|copiei|copiad\w*)\b")
_COTACOES: dict = {}   # código -> (horário, quanto vale 1 unidade em reais)
VALIDADE_COTACAO_S = 900.0


def _numero_da_fala(n: str, mult: str | None) -> float | None:
    try:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", n):
            v = float(n.replace(".", "").replace(",", "."))
        else:
            v = float(n.replace(",", "."))
    except ValueError:
        return None
    return v * {"mil": 1e3, "milhao": 1e6, "milhoes": 1e6}.get(mult or "", 1)


def extrair_moeda(texto: str) -> tuple[float | None, str | None, str | None]:
    """(valor, moeda de origem, moeda de destino) do que foi dito; o que não aparece fica None. A fala já vem sem acento."""
    s = texto
    para = None
    achou = None
    for achou in _RE_MOEDA_ALVO.finditer(s):
        pass
    if achou is not None:
        para = _MOEDAS_PALAVRAS[achou.group("m")]
        s = s[:achou.start()] + " " + s[achou.end():]
    simbolo_real = bool(re.search(r"\br\$", s))
    s = re.sub(r"\br\$\s*", "", s)   # "R$ 5,00" -> "5,00" (a moeda é reais)
    valor = de = None
    for m in _RE_MOEDA_VALOR.finditer(s):
        v = _numero_da_fala(m.group("n"), m.group("mult"))
        if v is None:
            continue
        if m.group("m"):
            return v, _MOEDAS_PALAVRAS[m.group("m")], para
        if valor is None:
            valor = v
            if simbolo_real:
                return v, "BRL", para
    for m in re.finditer(rf"\b(?P<m>{_ALT_MOEDA})\b", s):
        de = _MOEDAS_PALAVRAS[m.group("m")]
        break
    return valor, de, para


def _taxa_em_reais(cod: str) -> float:
    """Quanto vale 1 unidade da moeda em reais. Levanta OSError/ValueError se nenhuma fonte responder."""
    if cod == "BRL":
        return 1.0
    agora = time.time()
    antigo = _COTACOES.get(cod)
    if antigo and agora - antigo[0] < VALIDADE_COTACAO_S:
        return antigo[1]
    taxa = None
    try:
        status, dados = c._http("GET", f"https://economia.awesomeapi.com.br/json/last/{cod}-BRL", timeout=6)
        if status == 200 and dados:
            taxa = float(dados[f"{cod}BRL"]["bid"])
    except (OSError, ValueError, KeyError, TypeError):
        taxa = None
    if not taxa:
        status, dados = c._http("GET", f"https://open.er-api.com/v6/latest/{cod}", timeout=6)
        if status != 200 or not dados or dados.get("result") != "success":
            raise OSError("sem cotação")
        taxa = float(dados["rates"]["BRL"])
    if not taxa or not math.isfinite(taxa) or not 1e-6 <= taxa <= 1e6:
        raise ValueError("cotação inválida")
    _COTACOES[cod] = (agora, taxa)
    return taxa


def _nome_moeda(cod: str, valor: float) -> str:
    sing, plur = _MOEDAS_NOMES[cod]
    return sing if abs(valor - 1) < 1e-9 else plur


def _taxa_falada(t: float) -> str:
    return (f"{t:.4f}" if t < 1 else f"{t:.2f}").rstrip("0").rstrip(".").replace(".", ",")


def converter_moeda(valor: float, de: str, para: str) -> str:
    """Frase pronta: "5.590 ienes são 194,36 reais, na cotação de agora (1 iene = 0,0348 reais)." Sem internet: devolve o aviso."""
    if de == para:
        return f"É a mesma moeda: {_numero_br(valor)} {_nome_moeda(de, valor)}."
    try:
        taxa = _taxa_em_reais(de) / _taxa_em_reais(para)
    except (OSError, ValueError):
        return "Não consegui a cotação agora, parece que estou sem internet. Tente de novo daqui a pouco."
    res = round(valor * taxa, 2) if math.isfinite(valor * taxa) and abs(valor * taxa) < 1e15 else None
    if res is None:
        return "Esse valor é grande demais para eu converter."
    if abs(valor - 1) < 1e-9:
        return f"1 {_MOEDAS_NOMES[de][0]} é {_numero_br(res)} {_nome_moeda(para, res)}, na cotação de agora."
    return (f"{_numero_br(valor)} {_nome_moeda(de, valor)} {'é' if abs(valor - 1) < 1e-9 else 'são'} {_numero_br(res)} {_nome_moeda(para, res)}, "
            f"na cotação de agora: 1 {_MOEDAS_NOMES[de][0]} é {_taxa_falada(taxa)} {_nome_moeda(para, taxa)}.")


def _converter_moeda(f: Fala, ctx: Contexto) -> str | None:
    s = o.sem_acento(f.tudo_com_digitos()).strip(" .,!?").lower()
    if not _RE_MOEDA_PEDIDO.match(s) or len(s.split()) > 16:
        return None
    valor, de, para = extrair_moeda(s)
    if de is None and valor is None and para is None:
        return None
    if para is None and de is not None and de != "BRL" and re.match(r"^(?:jarvis )?(?:me )?(?:convert\w*|quanto|quantos?)\b", s):
        para = "BRL"   # "quanto são 100 dólares?" -> em reais ("passa 5 dólares para o pai" não é conversão)
    if para is None:
        return None
    if valor is None:
        if not _RE_MOEDA_ESSE.search(s):
            return None
        _h, _tit, nome = _janela_da_frente()
        if nome in ("firefox", "waterfox"):
            return "Eu não mexo no Firefox. Copie o valor e diga o valor e a moeda, por exemplo: converte 5 mil ienes em reais."
        if not c.guarda_jogo(ctx, "copiar o texto selecionado"):
            return "Ok, não copiei."
        texto = _copiar_selecionado(nome) or c.ler_area() or ""
        if len(texto) > 80 or texto.startswith("__jarvis_"):
            texto = ""   # texto longo (ou o resto da marca do Jarvis) não é "um valor": pergunta em vez de pegar um número qualquer
        v2, d2, _p2 = extrair_moeda(o.sem_acento(texto).lower()) if texto else (None, None, None)
        valor, de = v2, (de or d2)
        if valor is None or de is None:
            ctx.falar("Qual é o valor e a moeda? Por exemplo: 5 mil ienes." if valor is None else f"Em que moeda está o valor {_numero_br(valor)}?")
            resp = o.sem_acento(Fala(ctx.ouvir() or "").tudo_com_digitos()).strip(" .,!?").lower()
            if not resp:
                return "Não ouvi o valor. Peça de novo quando quiser."
            v3, d3, _p3 = extrair_moeda(resp)
            if valor is None:
                valor = v3
            de = de or d3
            if valor is None or de is None:
                return "Não entendi o valor ou a moeda. Diga, por exemplo: converte 5 mil ienes em reais."
    if de is None:
        return None
    return converter_moeda(valor, de, para)



# ------------------------------------------------------------------ modo análise: "analisa", "pensa bem", "compara", "vale a pena", "prós e contras"
# 2/12: o agente local responde sem raciocínio (2-3 s; é o que deixa o Jarvis rápido) e por isso é fraco em análise. Aqui o Gian PEDE para pensar:
# o Gemini (plano gratuito, só a pergunta, sem dado pessoal) responde com raciocínio; se a nuvem não puder (sem chave, modo offline, pergunta
# sensível, cota), o modelo local responde pensando, com prazo. Com jogo aberto o modelo local não é usado (a placa é do jogo). Custo: zero.
PRAZO_ANALISE_LOCAL = 50.0   # prazo TOTAL do pedido (nuvem + reserva local); o local nunca fica com menos que MIN_ANALISE_LOCAL
MIN_ANALISE_LOCAL = 15.0
FOLGA_NUVEM = 3.0
_RE_ANALISE_INICIO = re.compile(
    r"^(?:jarvis )?(?:por favor )?(?:me )?(?:analis[ae]r?|pens[ae]r? (?:bem|melhor|com calma|direito)|racioc?in[ae]r?|avali[ae]r?|compar[ae]r?|"
    r"explic[ae]r? (?:passo a passo|com calma|detalhadamente|em detalhes)|ajud[ae] a (?:decidir|escolher|pensar|entender)|"
    r"(?:quais )?(?:sao )?(?:os )?(?:pros e contras|vantagens e desvantagens)|vale a pena|o que (?:voce )?acha (?:de|d[oa]|sobre)|"
    r"faz(?:er)? uma analise|qual (?:e )?a melhor (?:opcao|escolha|forma)|(?:me )?convenc[ae])\b")
_RE_ANALISE_NAO = re.compile(r"\b(?:selec\w*|copiei|copiad\w*|verdade|falso|fake|logs?|arquivos?|pasta|tela|janela|travando|volume|brilho|"
                             r"nao abre|nao funciona|nao inicia|nao liga|nao conecta|travou|trava|crashou|crasha|fecha sozinho|deu erro|com erro)\b")   # (os últimos: diagnóstico de programa, de outro comando)
# "analisa/avalia meu pc" é diagnóstico do computador (outros comandos), não análise; "vale a pena comprar um computador" é análise
_RE_ANALISE_SISTEMA = re.compile(r"^(?:jarvis )?(?:por favor )?(?:me )?(?:analis|avali)\w*\b.*\b(?:pc|computador|memoria|disco|cpu|gpu|placa de video|processos?|rede|internet|desempenho|lento)\b")
_INSTR_ANALISE = ("Você é um assistente analítico. Pense com cuidado antes de responder: considere os dois lados, os números envolvidos e as premissas. "
                  "Responda em português do Brasil, para ser FALADO: comece pela conclusão ou recomendação e dê as razões principais, em até 6 frases curtas, "
                  "sem markdown, sem listas, sem símbolos e sem ler endereços de sites. Se faltar uma informação essencial, diga qual em uma frase. "
                  "Se a resposta depender de fatos atuais ou números que você não tem certeza, diga isso em vez de inventar.")


def _analisar(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    n = len(t.split())
    if n < 4 or n > 70 or not _RE_ANALISE_INICIO.match(t) or _RE_ANALISE_NAO.search(t) or _RE_ANALISE_SISTEMA.match(t):
        return None
    pergunta = re.sub(r"\s+", " ", f.tudo_com_digitos() or f.tudo()).strip()
    c.marcar_privado(120.0)   # a análise pode ser pessoal ("vale a pena eu mudar de emprego"): não vai para o log nem para a conversa recente
    sensivel = bool(c._RE_DADO_SENSIVEL.search(t))
    jogando = bool(c._jogo_competitivo())
    inicio = time.monotonic()
    instr = f"Hoje é {c.data_extenso(dt.date.today())}. " + _INSTR_ANALISE
    ctx.falar("Deixa eu pensar com calma.")
    resposta = ""
    if not sensivel:
        try:
            import jarvis_resumo_nuvem as rn
            # prazo TOTAL (o timeout do urlopen é por operação de socket): nuvem no máximo PRAZO_ANALISE + FOLGA_NUVEM, e o local fica com o que sobrar
            resposta = c._limpar_llm(c._com_prazo(lambda: rn.analisar(instr, pergunta), rn.PRAZO_ANALISE + FOLGA_NUVEM))
            if resposta:
                c.log("Análise: resposta pela nuvem (Gemini).")
        except Exception:  # noqa: BLE001
            resposta = ""
    if not resposta and jogando:
        return "Com o jogo aberto eu não gasto a placa pensando nisso. Peça de novo depois da partida."
    if not resposta:
        try:
            resposta = c._limpar_llm(c._com_prazo(lambda: ctx.llm(instr, pergunta, True), max(MIN_ANALISE_LOCAL, PRAZO_ANALISE_LOCAL - (time.monotonic() - inicio))))
            if resposta:
                c.log("Análise: resposta pelo modelo local.")
        except c._SemIA as exc:
            c.log(f"Análise: o modelo local não respondeu ({exc}).")
    if not resposta:
        return "Não consegui pensar nisso agora. Tente de novo daqui a pouco."
    if len(resposta) > 900:   # é falado: corta numa frase inteira
        resposta = resposta[:900].rsplit(". ", 1)[0].rstrip(",;:") + "."
    return resposta


# ------------------------------------------------------------------ modo do agente (online/offline)
_MODOS_FALADOS = {"online": "nuvem", "on line": "nuvem", "nuvem": "nuvem", "offline": "local", "off line": "local",
                  "local": "local", "automatico": "auto", "auto": "auto"}


def _modo_agente(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    m = re.match(r"^(?:us[ae]r?|mud[ae]r?|coloc[ae]r?|troc[ae]r?|ativ[ae]r?|bot[ae]r?|poe)(?: (?:o|no|para o|pro|para|pra|em))* "
                 r"modo (?P<m>online|on line|offline|off line|nuvem|local|automatico|auto)(?: do agente| do jarvis)?$|"
                 r"^(?:fic[ae]r?|trabalh[ae]r?)(?: (?:em|no))? (?P<m2>online|offline|on line|off line)$", t)
    if m:
        modo = _MODOS_FALADOS[(m.group("m") or m.group("m2"))]
        if not GANCHO_AGENTE["definir"]:
            return "O agente não está carregado agora."
        return GANCHO_AGENTE["definir"](modo)
    if re.match(r"^(?:qual|que) (?:e )?(?:o )?modo (?:do )?(?:agente|jarvis)$|^em que modo (?:voce )?esta$", t):
        if not GANCHO_AGENTE["ler"]:
            return "O agente não está carregado agora."
        return GANCHO_AGENTE["ler"]()
    return None


# ------------------------------------------------------------------ sensibilidade do "Hey Jarvis"
def _sensibilidade(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    acao = None
    if re.match(r"^(?:(?:fic[ae]r?|deix[ae]r?|coloc[ae]r?|mud[ae]r?|bot[ae]r?|fa[zc]er?)(?: (?:o|a|voce|isso))* )?(?:mais|bem mais|muito mais) sensivel$|"
                r"^(?:aument[ae]r?|sob[ae]r?|elev[ae]r?)(?: (?:a|o))* sensibilidade$", t):
        acao = "mais"
    elif re.match(r"^(?:(?:fic[ae]r?|deix[ae]r?|coloc[ae]r?|mud[ae]r?|bot[ae]r?|fa[zc]er?)(?: (?:o|a|voce|isso))* )?(?:menos|bem menos|muito menos) sensivel$|"
                  r"^(?:diminu[ia]r?|abaix[ae]r?|reduz[ia]r?)(?: (?:a|o))* sensibilidade$", t):
        acao = "menos"
    else:
        m = re.match(r"^(?:(?:coloc[ae]r?|mud[ae]r?|us[ae]r?|bot[ae]r?|deix[ae]r?)(?: (?:a|na|para|pra|em))* )?sensibilidade (?:em |para |pra )?(normal|alta|maxima)$", t)
        if m:
            acao = m.group(1)
        elif re.match(r"^(?:qual|como) (?:e |esta )?(?:a )?(?:sua )?sensibilidade$", t):
            acao = "qual"
    if acao is None:
        return None
    if not GANCHO_AGENTE["sensibilidade"]:
        return "O ajuste de sensibilidade não está disponível agora."
    return GANCHO_AGENTE["sensibilidade"](acao)


# ------------------------------------------------------------------ comandos.json
def carregar_comandos() -> dict:
    """{nome normalizado: especificação}. Arquivo ausente/quebrado = nenhum comando (nunca derruba o Jarvis)."""
    saida: dict = {}
    for arq, tipos in ((ARQ_ATALHOS, ("frases",)), (ARQ_COMANDOS, ("abrir", "script"))):   # o comandos.json (seu) vale mais
        try:
            dados = json.loads(arq.read_text("utf-8-sig"))
        except Exception:  # noqa: BLE001
            continue
        if isinstance(dados, dict):
            for nome, spec in dados.items():
                if isinstance(spec, dict) and spec.get("tipo") in tipos and c.norm(str(nome)):
                    saida[c.norm(str(nome))] = {**spec, "nome": str(nome)}
    return saida


def nomes_cadastrados() -> list[str]:
    return [v["nome"] for v in carregar_comandos().values()]


def _executar_processo(argv: list, cwd: str, esperar: float | None, janela: bool) -> int | None:
    """Sem shell. esperar=None: dispara e segue; senão espera até `esperar` s e devolve o código de saída."""
    flags = 0 if janela else getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(argv, cwd=cwd, shell=False, creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    if esperar is None:
        return None
    try:
        return proc.wait(timeout=esperar)
    except subprocess.TimeoutExpired:
        return -999   # passou do prazo: segue rodando, o Jarvis não fica esperando


def montar_argv(spec: dict) -> tuple[list | None, str, Path]:
    """(argv, erro, caminho do arquivo). Só scripts de tipo conhecido, caminho absoluto e existente."""
    caminho = Path(str(spec.get("caminho") or spec.get("alvo") or ""))
    if not caminho.is_absolute() or not caminho.is_file():
        return None, f"Não achei o arquivo do comando: {caminho}", caminho
    ext = caminho.suffix.lower()
    if ext not in TIPOS_SCRIPT:
        return None, f"Tipo de arquivo não permitido: {ext}", caminho
    args = [str(a) for a in (spec.get("args") or []) if isinstance(a, (str, int, float))]
    base = {".ps1": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(caminho)],
            ".bat": ["cmd", "/c", str(caminho)], ".cmd": ["cmd", "/c", str(caminho)],
            ".py": [sys.executable, str(caminho)], ".exe": [str(caminho)]}[ext]
    return base + args, "", caminho


def executar_cadastrado(spec: dict, ctx: Contexto) -> str:
    nome = spec["nome"]
    c.barrar_celular()   # 22/12: comando cadastrado (script/exe) só pela voz no PC
    if not c.guarda_jogo(ctx, f"executar {nome}"):
        return "Ok, não executei."
    if spec["tipo"] == "frases":
        return _executar_frases(spec, ctx)
    if spec["tipo"] == "abrir":
        alvo = str(spec.get("alvo") or "")
        if not alvo:
            return f"O comando {nome} está sem destino no comandos.json."
        esquema = re.match(r"^([a-z][a-z0-9+.-]*):(?://|$)", alvo, re.I)
        if esquema and len(esquema.group(1)) > 1:   # "C:\\..." tem esquema de 1 letra: é caminho, não URL
            if esquema.group(1).lower() not in ESQUEMAS_PERMITIDOS:
                return f"O endereço de {nome} usa um tipo que eu não abro ({esquema.group(1)})."
        else:
            arquivo = Path(alvo)
            if not arquivo.is_absolute():
                return f"O destino de {nome} precisa ser um caminho completo, como C:\\Pasta\\arquivo."
            if not arquivo.exists():
                return f"Não achei {alvo}."
            if arquivo.is_file() and arquivo.suffix.lower() in TIPOS_SCRIPT | {".vbs", ".js", ".msi", ".lnk", ".com", ".scr"} \
                    and spec.get("confirmar", True) and not c.confirmar(ctx, f"Abro {arquivo.name}? Isso executa o programa."):
                return "Ok, não abri."
        c._abrir_uri(alvo)
        return f"Abrindo {nome}."
    argv, erro, arquivo = montar_argv(spec)
    if argv is None:
        return erro
    if spec.get("confirmar", True) and not c.confirmar(ctx, f"Executo {nome}? Isso roda o arquivo {arquivo.name}."):
        return "Ok, não executei."
    esperar = spec.get("esperar")
    esperar = min(float(esperar), 600.0) if isinstance(esperar, (int, float)) and esperar > 0 else None
    c.log(f"comandos.json: executando {nome!r}: {argv}")
    codigo = _executar_processo(argv, str(arquivo.parent), esperar, bool(spec.get("janela", False)))
    if codigo is None:
        return f"Executando {nome}."
    if codigo == -999:
        return f"{nome} ainda está rodando."
    return f"{nome} terminou." if codigo == 0 else f"{nome} terminou com erro, código {codigo}."


def _cadastrados(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if re.match(r"^(?:quais|que) (?:sao )?(?:os )?(?:meus )?comandos (?:cadastrados|personalizados|meus)$|^lista(?:r)? (?:os )?comandos cadastrados$", t):
        nomes = nomes_cadastrados()
        return ("Seus comandos cadastrados: " + ", ".join(nomes) + ".") if nomes else \
            "Você não tem comandos cadastrados. Crie o arquivo comandos.json na pasta .openjarvis."
    m = re.match(r"^(?:execut[ae]r?|roda(?:r)?|rode|chama(?:r)?|dispara(?:r)?|inici[ae]r?|abr[aei]r?|abre)(?: (?:o|a))*"
                 r"(?P<explicito> comando| script| atalho)? (?P<n>.+)$", t)
    if not m:
        return None
    cadastrados = carregar_comandos()
    alvo = re.sub(r"^(?:o |a )", "", m.group("n").strip())
    spec = cadastrados.get(alvo) or cadastrados.get(m.group("n").strip())
    if spec and spec.get("tipo") == "frases" and not m.group("explicito") and re.match(r"^abr", t):
        return None   # "abre gold" abre o programa; o atalho de voz roda pelo nome ou com "ativa/executa"
    if spec:
        return executar_cadastrado(spec, ctx)
    if m.group("explicito") and m.group("explicito").strip() in ("comando", "script", "atalho"):
        nomes = nomes_cadastrados()
        return f"Não conheço o comando {alvo}." + (f" Os cadastrados são: {', '.join(nomes)}." if nomes else " Você ainda não cadastrou nenhum.")
    return None


# ------------------------------------------------------------------ busca que aparece na tela (YouTube / Google)
def _busca_na_tela(f: Fala, ctx: Contexto) -> str | None:
    """"Procura no YouTube X", "busca vídeos de X", "pesquisa X e mostra na tela": abre a página de resultados.
    ("pesquisa X" sozinho continua sendo resposta falada; "pesquisa X no YouTube" a escuta já trata.)"""
    from urllib.parse import quote_plus

    t = f.t
    if len(t.split()) > 14:
        return None
    verbo = r"(?:pesquis|procur|busc)\w*"
    m = re.match(rf"^{verbo} (?:no|pelo|na) (youtube|google)(?: (?:por|sobre|o|a|os|as))* (.+)$", t)
    onde, ini, fim = (m.group(1), m.start(2), m.end(2)) if m else (None, 0, 0)
    if not m:
        m = re.match(rf"^{verbo} (?:videos?|clipes?|tutoriais?|aulas?|trailers?) (?:de |do |da |sobre |com )?(.+)$", t)
        if m:
            onde, ini, fim = "youtube", m.start(1), m.end(1)
    if not m:
        m = re.match(rf"^(?:abr\w+|inici\w+) (?:o )?(youtube|google) e {verbo} (?:por |sobre )?(.+)$", t)
        if m:
            onde, ini, fim = m.group(1), m.start(2), m.end(2)
    if not m:
        m = re.match(rf"^{verbo} (.+?) e (?:me )?(?:mostr\w*|traz\w*|apresent\w*|abr\w* (?:isso|ela|eles|os resultados|no navegador|na tela|no google))(?: isso| ela| eles| os resultados)?(?: na tela| no navegador| no google)?$", t)
        if m:
            onde, ini, fim = "google", m.start(1), m.end(1)
    if not m:
        return None
    busca = f.original(ini, fim).strip(" .,!?")
    if not busca:
        return None
    if not c.guarda_jogo(ctx, "abrir o navegador"):
        return "Ok, não abri."
    base = "https://www.youtube.com/results?search_query=" if onde == "youtube" else "https://www.google.com/search?q="
    c._abrir_uri(base + quote_plus(busca))
    return "Procurando no YouTube." if onde == "youtube" else "Pesquisando no Google."


# ------------------------------------------------------------------ "abre a notícia do X no Chrome": abre a notícia no NAVEGADOR (resumo continua só falado)
# 29/11: "Abre a notícia do Sombra do Ratinho no Chrome." virou resumo falado (a palavra "notícia" acionava a pesquisa automática antes do comando de
# abrir). Regra do Gian: PEDIU PARA ABRIR (no Chrome/navegador) = abre a notícia na tela; pediu RESUMO/"o que diz" = só o áudio, como era.
_RE_ABRIR_NOTICIA = re.compile(
    r"^(?:(?:por favor|jarvis) )?(?:abr\w+|mostr\w+|traz\w*|traga|quero ver|me mostr\w+|vai (?:para|pra)|va (?:para|pra)|ve)\s+(?:(?:a|as|uma|umas|aquela|essa|esta)\s+)?"
    r"(?:ultim\w+\s+)?(?:noticias?|materias?|reportagem|reportagens|manchetes?)(?P<resto>.*)$")
_NAVEGADORES_NOMES = {"chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge", "brave": "brave", "firefox": "firefox",
                      "opera": "opera", "vivaldi": "vivaldi"}


def _abrir_no_navegador(url: str, navegador: str = "") -> None:
    """Abre `url` no navegador pedido (chrome/msedge/brave...) ou no padrão. O 'start' acha o programa pelo nome registrado no Windows."""
    if navegador:
        subprocess.Popen(["cmd.exe", "/c", "start", "", navegador, url], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
    else:
        c._abrir_uri(url)


def _abrir_noticia(f: Fala, ctx: Contexto) -> str | None:
    from urllib.parse import quote_plus

    t = f.t
    if len(t.split()) > 16:
        return None
    m = _RE_ABRIR_NOTICIA.match(t)
    if not m:
        return None
    resto = m.group("resto") or ""
    if re.search(r"\b(?:resum\w*|le|ler|leia|fal[ae]\w*|conta\w*|diz|explic\w*|traduz\w*)\b", resto) or re.search(r"\b(?:em voz alta|so o audio|so audio)\b", resto):
        return None   # "abre e resume": o resumo falado fica com a pesquisa automática
    navegador = ""
    mn = re.search(r"\b(?:no|na|pelo|pela|em|com)\s+(?:o\s+)?(google chrome|chrome|microsoft edge|edge|brave|firefox|opera|vivaldi|navegador|google|internet)\b", resto)
    if mn:
        navegador = _NAVEGADORES_NOMES.get(mn.group(1), "")
        resto = resto[:mn.start()] + resto[mn.end():]
    # o assunto: o que vem depois de "do/da/de/sobre/que fala (de|sobre)/com" na fala original (com maiúsculas e acentos)
    ms = re.match(r"^\s*(?:(?:do|da|de|dos|das|sobre|a respeito de|que (?:fala|trata)(?: de| do| da| sobre)?|com|em relacao a)\s+)+(.+?)\s*$", resto)
    assunto = ""
    if ms:
        fim_original = f.bruto.lower()
        # acha o mesmo trecho no texto original (sem normalizar), para a busca levar nomes próprios com acento
        ini_busca = t.find(ms.group(1))
        assunto = f.original(ini_busca, ini_busca + len(ms.group(1))).strip(" .,!?") if ini_busca >= 0 else ms.group(1)
    if not c.guarda_jogo(ctx, "abrir o navegador"):
        return "Ok, não abri."
    if assunto:
        url = "https://www.google.com/search?q=" + quote_plus(assunto) + "&tbm=nws&hl=pt-BR&gl=BR"
        fala = f"Abrindo as notícias sobre {assunto}."
    else:
        url = "https://news.google.com/?hl=pt-BR&gl=BR&ceid=BR:pt-419"
        fala = "Abrindo as notícias."
    _abrir_no_navegador(url, navegador)
    return fala


# ------------------------------------------------------------------ arquivos de texto por voz (só na pasta do Jarvis)
PASTA_ARQUIVOS = Path(os.environ.get("JARVIS_ARQUIVOS") or (Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents" / "Jarvis"))
MAX_ARQUIVO = 20000        # caracteres por arquivo
MAX_LEITURA = 600          # caracteres lidos em voz alta
_NOME_ARQ = r"(?P<n>[a-z0-9][a-z0-9 _-]{0,40}?)"


def _nome_arquivo(bruto: str) -> str | None:
    """Nome seguro: só letras/números/espaço/-/_; vira .txt. Nada de caminho, ponto ou extensão escolhida pela voz."""
    limpo = re.sub(r"[^A-Za-z0-9 _-]+", "", c.norm(bruto)).strip(" _-")
    limpo = re.sub(r"\s+", "-", limpo)[:40]
    return f"{limpo}.txt" if limpo else None


def _achar_arquivo(bruto: str) -> Path | None:
    nome = _nome_arquivo(bruto)
    if not nome or not PASTA_ARQUIVOS.is_dir():
        return None
    alvo = PASTA_ARQUIVOS / nome
    if alvo.is_file():
        return alvo
    import difflib

    nomes = {p.name.lower(): p for p in PASTA_ARQUIVOS.glob("*.txt")}
    parecido = difflib.get_close_matches(nome.lower(), list(nomes), n=1, cutoff=0.7)
    return nomes[parecido[0]] if parecido else None


def _arquivos(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 60:
        return None
    # lista / abrir a pasta
    if re.match(r"^(?:quais|lista\w*|mostr\w*|le\w*) (?:sao )?(?:os |meus |as )*(?:meus )?(?:arquivos|textos|documentos) (?:do(?: jarvis)?|de texto|que voce criou|criados)$", t):   # o nome "Jarvis" no fim é cortado
        nomes = sorted(p.stem for p in PASTA_ARQUIVOS.glob("*.txt")) if PASTA_ARQUIVOS.is_dir() else []
        return ("Seus arquivos: " + ", ".join(nomes[:15]) + ".") if nomes else "Ainda não criei nenhum arquivo para você."
    if re.match(r"^abr\w+ (?:a )?pasta (?:de |dos )?(?:arquivos|textos|documentos) (?:do(?: jarvis)?|que voce criou)$", t):
        if not c.guarda_jogo(ctx, "abrir uma pasta"):
            return "Ok, não abri."
        PASTA_ARQUIVOS.mkdir(parents=True, exist_ok=True)
        c._abrir_pasta(PASTA_ARQUIVOS)
        return "Abrindo a pasta."
    # criar
    m = re.match(rf"^cri\w+ (?:um |uma |o |a )?(?:novo |nova )?(?:arquivo|documento|texto|nota)(?: de texto)?(?: (?:chamado|chamada|com o nome|de nome|com nome|nome))? "
                 rf"{_NOME_ARQ}(?: (?:com o texto|com o conteudo|com|dizendo|escrevendo|contendo|e escrev\w+)[: ]+(?P<x>.+))?$", t)
    if m:
        nome = _nome_arquivo(m.group("n"))
        if not nome:
            return "Não entendi o nome do arquivo."
        texto = f.original(m.start("x"), m.end("x")).strip(" ,.;:") if m.group("x") else ""
        alvo = PASTA_ARQUIVOS / nome
        if alvo.exists():
            return f"Já existe um arquivo {alvo.stem}. Diga: adiciona ao arquivo {alvo.stem}."
        if not c.confirmar(ctx, f"Crio o arquivo {alvo.stem} na pasta Documentos, Jarvis?"):
            return "Ok, não criei."
        PASTA_ARQUIVOS.mkdir(parents=True, exist_ok=True)
        alvo.write_text(texto[:MAX_ARQUIVO] + ("\n" if texto else ""), encoding="utf-8")
        return f"Criei o arquivo {alvo.stem}."
    # acrescentar
    verbo_add = r"(?:adicion\w+|acrescent\w+|escrev\w+|anot\w+|inclu\w+)"
    m = re.match(rf"^{verbo_add} (?:no|ao|em|para o|pro) arquivo {_NOME_ARQ}[: ]+(?P<x>.+)$", t) or \
        re.match(rf"^{verbo_add} (?P<x>.+?) (?:no|ao|em|para o|pro) arquivo {_NOME_ARQ}$", t)
    if m:
        alvo = _achar_arquivo(m.group("n"))
        texto = f.original(m.start("x"), m.end("x")).strip(" ,.;:")
        if m.start("n") < m.start("x"):   # "ao arquivo lista de compras leite": o nome pode ter até 4 palavras
            palavras = f.original(m.start("n"), m.end("x")).split()
            for k in range(1, min(4, len(palavras) - 1) + 1):
                nome_k = _nome_arquivo(" ".join(palavras[:k]))
                if nome_k and (PASTA_ARQUIVOS / nome_k).is_file():
                    alvo, texto = PASTA_ARQUIVOS / nome_k, " ".join(palavras[k:]).strip(" ,.;:")
        if alvo is None:
            return "Não achei esse arquivo. Para criar, diga: cria um arquivo chamado, e o nome."
        if not c.confirmar(ctx, f"Acrescento isso no arquivo {alvo.stem}?"):
            return "Ok, não acrescentei."
        atual = alvo.read_text("utf-8", errors="replace")
        if len(atual) + len(texto) > MAX_ARQUIVO:
            return "O arquivo ficaria grande demais. Não acrescentei."
        alvo.write_text(atual + ("" if not atual or atual.endswith("\n") else "\n") + texto + "\n", encoding="utf-8")
        return f"Acrescentei no arquivo {alvo.stem}."
    # ler
    m = re.match(rf"^(?:le|leia|ler|le para mim|mostr\w+|abr\w+) (?:o |meu )?(?:arquivo|documento|texto) {_NOME_ARQ}$", t)
    if m:
        alvo = _achar_arquivo(m.group("n"))
        if alvo is None:
            return "Não achei esse arquivo na pasta do Jarvis."
        conteudo = re.sub(r"\s+", " ", alvo.read_text("utf-8", errors="replace")).strip()
        if not conteudo:
            return f"O arquivo {alvo.stem} está vazio."
        return conteudo[:MAX_LEITURA] + (" E o texto continua." if len(conteudo) > MAX_LEITURA else "")
    return None


# ------------------------------------------------------------------ memória de fatos ("lembra que meu cliente usa o Gold")
_SEGREDO = re.compile(r"\b(?:senha|senhas|password|token|cartao|cvv|cpf|chave secreta|chave privada|chave de api)\b")
_DENTRO_DE_ATALHO = {"rodando": False}


def _memoria(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 45:
        return None
    if re.match(r"^(?:o que (?:voce )?(?:sabe (?:sobre|de) mim|lembra(?: de mim| sobre mim)?|guardou)|"
                r"quais (?:sao )?(?:as )?(?:coisas|informacoes|fatos) (?:que )?(?:voce )?(?:sabe|lembra|guardou)(?: sobre mim)?)$", t):
        fatos = c.ler_memoria()
        if not fatos:
            return "Ainda não guardei nada sobre você."
        return (f"Guardei {len(fatos)} coisa" + ("" if len(fatos) == 1 else "s") + ": " + "; ".join(fatos[-8:]) + ".")
    if re.match(r"^esquec[ae]r? (?:tudo|a memoria|toda a memoria|tudo o que (?:eu )?(?:te )?(?:falei|disse|pedi))$", t):
        if not c.ler_memoria():
            return "Não há nada na memória."
        if not c.confirmar(ctx, "Vou esquecer tudo o que você pediu para eu lembrar."):
            return "Ok, não esqueci."
        c.gravar_memoria([])
        return "Pronto, esqueci tudo."
    m = re.match(r"^(?:esquec[ae]r? que|(?:apag[ae]r?|remov[ae]r?|tir[ae]r?) (?:da|na) (?:sua )?memoria(?: que)?) (.+)$", t)
    if m:
        if _DENTRO_DE_ATALHO["rodando"]:
            return "Isso eu não faço dentro de um atalho."
        fatos = c.ler_memoria()
        alvo = m.group(1)
        normas = [c.norm(x) for x in fatos]
        idx = next((i for i, x in enumerate(normas) if alvo in x or x in alvo), None)
        if idx is None:
            achado = difflib.get_close_matches(alvo, normas, n=1, cutoff=0.5)
            idx = normas.index(achado[0]) if achado else None
        if idx is None:
            return "Não achei isso na memória."
        removido = fatos.pop(idx)
        c.gravar_memoria(fatos)
        return f"Esqueci: {removido}."
    m = (re.match(r"^(?:lembr[ae]|lembre se)(?: de)? que (.+)$", t) or re.match(r"^memoriz[ae]r?(?: que| isso)? (.+)$", t)
         or re.match(r"^(?:guard[ae]r?|grav[ae]r?|anot[ae]r?|salv[ae]r?) na (?:sua )?memoria(?: que| isso)? (.+)$", t)
         or re.match(r"^(?:saiba|fica(?:r)? sabendo|fique sabendo) que (.+)$", t))
    if not m:
        return None
    # "lembra que eu falei 5 minutos atrás?" é pergunta sobre a conversa, não um fato novo
    if f.tudo().rstrip().endswith("?") or re.match(r"^(?:eu|voce|a gente|nos) (?:falei|disse|te|ja|tinha|falamos|conversamos)\b", m.group(1)):
        return None
    if _DENTRO_DE_ATALHO["rodando"]:
        return "Isso eu não faço dentro de um atalho."
    return guardar_fato(f.original(m.start(1), m.end(1)).strip(" ,.;:!?"))


def guardar_fato(fato: str) -> str:
    if len(fato) < 3:
        return "O que devo lembrar?"
    if len(fato) > c.MAX_FATO:
        return "Isso ficou longo demais para a memória. Diga em uma frase menor."
    if _SEGREDO.search(c.norm(fato)):
        return "Não guardo senhas nem dados sensíveis."
    fatos = c.ler_memoria()
    if any(c.norm(x) == c.norm(fato) for x in fatos):
        return "Isso eu já sabia."
    if len(fatos) >= c.MAX_FATOS:
        return "A memória está cheia. Diga: esquece que, e o que não vale mais."
    fatos.append(fato)
    return f"Guardei: {fato}." if c.gravar_memoria(fatos) else "Não consegui gravar na memória."


# ------------------------------------------------------------------ atalhos criados por voz ("quando eu disser X, faz Y")
_VERBOS_PROIBIDOS_NO_NOME = re.compile(
    r"^(?:abr|fech|toc|paus|aument|diminu|mut|minimiz|maximiz|lig|deslig|pesquis|procur|cri|anot|adicion|le |ler |leia|execut|roda|"
    r"mostr|diga|fala|quanto|qual |que |quem|o que|como|volume|proxim|anterior|play|par[ae] |continu|lembr|esquec|apag|remov|traduz|"
    r"resum|some|calcul|bloque|suspend|reinici|desligu|atualiz|limp|ativ|mud|troc|us[ae] |jarvis|hey)")


def _salvar_atalhos(dados: dict) -> bool:
    try:
        ARQ_ATALHOS.parent.mkdir(parents=True, exist_ok=True)
        tmp = ARQ_ATALHOS.with_suffix(".tmp")
        tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, ARQ_ATALHOS)
        return True
    except OSError as exc:
        c.log(f"Não consegui salvar os atalhos: {exc}")
        return False


def _ler_atalhos() -> dict:
    try:
        d = json.loads(ARQ_ATALHOS.read_text("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}
    return d if isinstance(d, dict) else {}


_VERBO_PROPRIO = re.compile(r"^(?:fech|minimiz|maximiz|toc|paus|aument|diminu|mut|execut|ativ|lig|deslig|pesquis|procur|busc|abr|inici)")


def _dividir_passos(acao: str) -> list:
    """"abre o gold e o chrome" -> ["abre o gold", "abre o chrome"]; "abre o gold e fecha o chrome" fica com os dois verbos.
    "pesquisa gatos e cachorros" / "toca X e Y" NÃO se dividem: o "e" faz parte do pedido."""
    if re.match(r"^(?:pesquis|procur|busc|toc|coloc|anot|escrev|diga|fal|lembr|calcul|quanto|quem|qual|o que)", acao):
        return [acao]
    partes = [p.strip() for p in re.split(r"\s+(?:e depois|e entao|e tambem|depois|entao|e)\s+", acao) if p.strip()]
    if not partes:
        return []
    verbo = partes[0].split()[0]
    saida = [partes[0]]
    for p in partes[1:]:
        primeira = p.split()[0]
        if primeira in ("o", "a", "os", "as", "um", "uma") or (re.match(r"^(?:abr|inici)", verbo) and not _VERBO_PROPRIO.match(primeira)):
            p = f"{verbo} {p}"
        saida.append(p)
    return saida


def _chave_dos_atalhos() -> bytes:
    """Chave local (criada na primeira vez) para assinar os atalhos criados POR VOZ."""
    arq = c.PASTA / ".atalho-chave"
    try:
        return bytes.fromhex(arq.read_text("utf-8").strip())
    except Exception:  # noqa: BLE001
        chave = secrets.token_bytes(32)
        try:
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(chave.hex(), "utf-8")
        except OSError:
            pass
        return chave


def _assinar(nome: str, frases: list) -> str:
    return hmac.new(_chave_dos_atalhos(), json.dumps([nome, frases], ensure_ascii=False).encode("utf-8"), hashlib.sha256).hexdigest()


def _executar_frases(spec: dict, ctx: Contexto) -> str:
    nome = spec["nome"]
    if _DENTRO_DE_ATALHO["rodando"]:
        return "Um atalho dentro de outro eu não executo."
    executar = GANCHO_AGENTE["executar"]
    if executar is None:
        return "Não consigo executar atalhos agora."
    passos = [str(p) for p in (spec.get("frases") or []) if isinstance(p, str) and p.strip()][:5]
    if not passos:
        return f"O atalho {nome} está vazio."
    sinal = str(spec.get("sinal") or "")
    if not sinal or not hmac.compare_digest(sinal, _assinar(nome, list(spec.get("frases") or []))):
        # não foi criado por voz aqui (ou foi mexido depois): só roda com o seu "sim"
        if not c.confirmar(ctx, f"O atalho {nome} foi alterado fora do Jarvis e faria: {'; '.join(passos)}. Executo mesmo assim?"):
            return "Ok, não executei."
    falhas, respostas = [], []
    _DENTRO_DE_ATALHO["rodando"] = True
    try:
        for p in passos:
            try:
                r = executar(p, ctx)
            except Exception as exc:  # noqa: BLE001
                c.log(f"atalho {nome!r}: o passo {p!r} falhou: {exc}")
                r = None
            if r is None or re.match(r"^(?:ok, )?n[aã]o\b", r.strip().lower()):
                falhas.append(p)
            elif r:
                respostas.append(r)
    finally:
        _DENTRO_DE_ATALHO["rodando"] = False
    if falhas:
        return f"Fiz {len(passos) - len(falhas)} de {len(passos)} passos de {nome}. Não consegui: {'; '.join(falhas)}."
    if len(passos) == 1 and respostas:
        return respostas[0]
    return f"Pronto, {nome}."


def _atalhos_voz(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 40:
        return None
    if re.match(r"^(?:quais|que) (?:sao )?(?:os )?(?:meus )?(?:atalhos|apelidos)(?: de voz)?$|^lista(?:r)? (?:os )?(?:meus )?(?:atalhos|apelidos)$", t):
        nomes = [v["nome"] for v in carregar_comandos().values() if v.get("tipo") == "frases"]
        return ("Seus atalhos de voz: " + ", ".join(nomes) + ".") if nomes else "Você ainda não criou atalhos de voz."
    m = re.match(r"^(?:esquec[ae]r?|apag[ae]r?|remov[ae]r?|delet[ae]r?|exclu[ia]r?|cancel[ae]r?) (?:o |a )?(?:atalho|apelido) (?:de |do |da )?(?P<n>.+)$", t)
    if m:
        if _DENTRO_DE_ATALHO["rodando"]:
            return "Isso eu não faço dentro de um atalho."
        dados = _ler_atalhos()
        chave = next((k for k in dados if c.norm(k) == m.group("n")), None)
        if chave is None:
            return "Esse atalho não está entre os que criei por voz." if m.group("n") in carregar_comandos() else "Não achei esse atalho."
        dados.pop(chave)
        return f"Apaguei o atalho {chave}." if _salvar_atalhos(dados) else "Não consegui apagar o atalho."
    m = (re.match(r"^(?:quando|se) eu (?:disser|falar|pedir|digo|falo|mandar) (?P<n>.+?) (?:voce )?"
                  r"(?:(?:faz|faca|fazer|executa|execute|rode|roda|significa|quer dizer|e o mesmo que)(?: que)? |(?=abr[ae]r? ))(?P<a>.+)$", t)
         or re.match(r"^(?:cri[ae]r?|faz|fazer|coloc[ae]r?|monta(?:r)?) (?:um |o )?(?:atalho|apelido)(?: chamado| de nome| com o nome)? "
                     r"(?P<n>.+?) (?:para|pra|que)(?: voce)? (?P<a>.+)$", t))
    if m:
        if _DENTRO_DE_ATALHO["rodando"]:
            return "Isso eu não faço dentro de um atalho."
        nome = m.group("n").strip()
        if not nome or len(nome.split()) > 4 or len(nome) < 2:
            return "O nome do atalho precisa ter de uma a quatro palavras."
        if _VERBOS_PROIBIDOS_NO_NOME.match(nome):
            return "Esse nome se parece com um comando que eu já tenho. Escolha outro, como: modo trabalho."
        passos = _dividir_passos(m.group("a").strip())
        if not passos or len(passos) > 5 or any(len(p) > 80 for p in passos):
            return "Um atalho aceita de um a cinco passos curtos."
        existente = carregar_comandos().get(nome)
        if existente:
            return f"Já existe um atalho chamado {nome}." + (" Diga: esquece o atalho " + nome + ", e crie de novo." if existente.get("tipo") == "frases"
                                                              else " Ele está no seu comandos.json.")
        original = f.original(m.start("n"), m.end("n")).strip(" ,.;:!?").lower() or nome
        if not c.confirmar(ctx, f"Quando você disser {original}, eu faço: {'; '.join(passos)}."):
            return "Ok, não criei o atalho."
        dados = _ler_atalhos()
        dados[original] = {"tipo": "frases", "frases": passos, "sinal": _assinar(original, passos)}
        return f"Pronto. Quando você disser {original}, eu faço isso." if _salvar_atalhos(dados) else "Não consegui salvar o atalho."
    return None


def atalho_por_nome(f: Fala, ctx: Contexto) -> str | None:
    """Executa o atalho pelo nome sozinho ou por "ativa/executa/modo <nome>". Fica por ÚLTIMO na fila de comandos:
    um atalho nunca toma o lugar de um comando que o Jarvis já tem (hora, clima, spotify...)."""
    t = f.t
    if len(t.split()) > 8:
        return None
    cadastrados = carregar_comandos()
    if cadastrados:
        sem_verbo = re.sub(r"^(?:ativ[ae]r?|execut[ae]r?|roda(?:r)?|faz|fazer|inici[ae]r?|chama(?:r)?)(?: (?:o|a|atalho))* ", "", t)
        for cand in (t, sem_verbo, re.sub(r"^modo ", "", sem_verbo), re.sub(r"^(?:modo|atalho) ", "", t)):
            spec = cadastrados.get(cand)
            if spec and spec.get("tipo") == "frases":
                return executar_cadastrado(spec, ctx)
    return None


# ------------------------------------------------------------------ o modelo da nuvem "ensina" o local: frase -> comando que DEU CERTO
# Não treina pesos (isso não existe aqui): quando o modelo da nuvem (Gemini) entende uma frase que o local não entendia e o comando roda com
# sucesso, o par frase -> comando fica guardado. Nas próximas vezes ele entra como EXEMPLO no pedido ao modelo local e, repetido 2 vezes,
# vira atalho direto (sem modelo nenhum). Só comandos do catálogo permitido; máx. 80 pares.
ARQ_EXEMPLOS = c.PASTA / "jarvis-exemplos.json"
MAX_EXEMPLOS = 80


def ler_exemplos() -> list:
    try:
        d = json.loads(ARQ_EXEMPLOS.read_text("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return []
    return [x for x in d if isinstance(x, dict) and isinstance(x.get("fala"), str) and isinstance(x.get("cmd"), str)] if isinstance(d, list) else []


_RE_MENSAGEM = re.compile(r"\b(?:whatsapp|zap|zapzap|wpp|mensagem|mensagens|msg|recado|recados)\b")


def exemplo_valido(fala: str, cmd: str) -> bool:
    """Vale a pena guardar fala -> comando? (frase e comando sãos, comando permitido, sem dado sensível)"""
    import jarvis_ia

    f_n, c_n = c.norm(fala), c.norm(cmd)
    if _RE_MENSAGEM.search(f_n) or _RE_MENSAGEM.search(c_n):
        return False   # fala/comando sobre WhatsApp ou mensagens: a pergunta "guardo isso?" repetiria a frase em voz alta (pode ter conteúdo pessoal)
    # comando que pede confirmação (como "fecha X") nunca vira exemplo nem atalho; fala com dado sensível também não;
    # igual ao comando (já funciona sem ajuda), longo demais ou fora do catálogo permitido também não
    return not (not f_n or not c_n or f_n == c_n or len(f_n.split()) > 14 or len(cmd) > 120 or not jarvis_ia.validar([cmd])[0]
                or jarvis_ia._PEDE_CONFIRMACAO.match(c_n) or c._RE_DADO_SENSIVEL.search(f_n))


def registrar_exemplo(fala: str, cmd: str, confirmado: bool = True) -> bool:
    """Guarda (ou reforça) fala -> comando. False se não vale guardar. `confirmado`: o Gian disse "sim" a "guardo isso?". Só exemplos
    confirmados entram no prompt do modelo e podem rodar direto (17/11: o Whisper pequeno ouviu "Desha o vídeo de full screen" e a nuvem
    adivinhou o comando ERRADO, que ficou guardado sem ninguém conferir). Exemplos antigos, sem a marca, ficam inertes."""
    f_n, c_n = c.norm(fala), c.norm(cmd)
    if not exemplo_valido(fala, cmd):
        return False
    with _ARQ_LOCK:
        lista = ler_exemplos()
        for x in lista:
            if c.norm(x["fala"]) == f_n:
                mesmo = c.norm(x["cmd"]) == c_n
                if mesmo:
                    x["vezes"] = int(x.get("vezes", 1)) + 1
                    x["confirmado"] = bool(x.get("confirmado")) or bool(confirmado)
                else:   # o comando mudou: recomeça a contagem; só vale se o Gian confirmou o novo
                    x["cmd"], x["vezes"], x["confirmado"] = cmd, 1, bool(confirmado)
                x["ts"] = int(time.time())
                break
        else:
            lista.append({"fala": fala.strip()[:140], "cmd": cmd.strip(), "vezes": 1, "ts": int(time.time()), "confirmado": bool(confirmado)})
        lista = sorted(lista, key=lambda x: x.get("ts", 0))[-MAX_EXEMPLOS:]
        try:
            ARQ_EXEMPLOS.parent.mkdir(parents=True, exist_ok=True)
            tmp = ARQ_EXEMPLOS.with_suffix(".tmp")
            tmp.write_text(json.dumps(lista, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, ARQ_EXEMPLOS)
        except OSError:
            return False
    return True


PERGUNTA_POS: dict = {"texto": ""}   # pergunta de aprendizado a falar DEPOIS da resposta (o laço principal a pega com pergunta_pos())


def propor_exemplo(fala: str, cmd: str) -> bool:
    """A nuvem traduziu `fala` em `cmd` e deu certo. Em vez de gravar às cegas, prepara a pergunta "guardo isso?" (True = há pergunta).
    Nunca com jogo/modo jogo ligado (o Whisper pequeno ouve pior e uma pergunta falada atrapalha a partida). Exemplo que o Gian JÁ confirmou
    e que se repete só reforça a contagem, sem perguntar de novo."""
    if not exemplo_valido(fala, cmd):
        return False
    try:
        import jarvis_hud

        if jarvis_hud.jogo_aberto():
            return False
    except Exception:  # noqa: BLE001
        return False
    f_n, c_n = c.norm(fala), c.norm(cmd)
    with _ARQ_LOCK:
        if any(c.norm(x["fala"]) == f_n and c.norm(x["cmd"]) == c_n and x.get("confirmado") for x in ler_exemplos()):
            registrar_exemplo(fala, cmd, confirmado=True)   # já confirmado antes: reforça
            return False
        _PENDENTE.update(tipo="exemplo", dados=(fala.strip(), cmd.strip()), ts=time.time())
        PERGUNTA_POS["texto"] = f"Quer que eu guarde que {fala.strip(' .!?')} quer dizer {cmd.strip()}?"
    return True


def pergunta_pos() -> str:
    """A pergunta de aprendizado pendente ("" se não há); sai uma vez só e reinicia os 45 s para o Gian responder."""
    with _ARQ_LOCK:
        texto, PERGUNTA_POS["texto"] = PERGUNTA_POS["texto"], ""
        if texto and _PENDENTE["tipo"] == "exemplo":
            _PENDENTE["ts"] = time.time()
            return texto
    return ""


def exemplo_exato(fala: str) -> str:
    """Comando que a nuvem já traduziu 2 vezes para exatamente esta frase ("" se não há)."""
    f_n = c.norm(fala)
    for x in ler_exemplos():
        if c.norm(x["fala"]) == f_n and int(x.get("vezes", 1)) >= 2 and x.get("confirmado"):
            return x["cmd"]
    return ""


def exemplos_prompt(fala: str, n: int = 5) -> str:
    """Até n exemplos parecidos com a frase, para o modelo local (um por linha, no formato do prompt da IA): primeiro os que o Gian
    confirmou com "sim", depois os da semente / aprendidos com o uso (jarvis_aprender), sem repetir o mesmo comando."""
    f_n = c.norm(fala)
    pares = sorted(((difflib.SequenceMatcher(None, f_n, c.norm(x["fala"])).ratio(), x) for x in ler_exemplos() if x.get("confirmado")), key=lambda p: -p[0])
    boas = [(x["fala"], x["cmd"]) for r, x in pares if r >= 0.35][:n]
    try:
        import jarvis_aprender
        usados = {c.norm(cmd) for _, cmd in boas}
        boas += [(f, cmd) for f, cmd in jarvis_aprender.exemplos_para(fala, n) if c.norm(cmd) not in usados][:max(0, n - len(boas))]
    except Exception:  # noqa: BLE001 (o aprendizado nunca derruba o prompt)
        pass
    if not boas:
        return ""
    return "\nExemplos que o Gian já usou (frase -> comando):\n" + "\n".join(
        f'{json.dumps(f, ensure_ascii=False)} -> {{"comandos": [{json.dumps(cmd, ensure_ascii=False)}]}}' for f, cmd in boas) + "\n"


def existentes_para_aprendizado() -> set:
    """Frases que já têm tratamento (exemplos confirmados, atalhos de voz, comandos cadastrados): o aprendizado não duplica."""
    nomes = {c.norm(x["fala"]) for x in ler_exemplos() if x.get("confirmado")}
    try:
        nomes |= set(carregar_comandos().keys())
    except Exception:  # noqa: BLE001
        pass
    return nomes


def validar_para_aprendizado(fala: str, cmd: str) -> bool:
    """O par frase -> comando pode entrar no aprendizado? (mesmas regras dos exemplos: catálogo permitido, sem confirmação, sem WhatsApp)"""
    return exemplo_valido(fala, cmd)


def espelhar_persona() -> list:
    """Atualiza SOUL/USER/MEMORY.md do OpenJarvis com o que o Jarvis sabe (sem duplicar). Devolve os arquivos escritos."""
    import jarvis_agente
    import jarvis_aprender
    confirmados = [f"{x['fala']} -> {x['cmd']}" for x in ler_exemplos() if x.get("confirmado")] + jarvis_aprender.pares_aprendidos()
    return jarvis_aprender.espelhar(soul=jarvis_agente.PROMPT_SISTEMA, user=jarvis_agente.PERFIL_USUARIO.replace(jarvis_agente.MARCA_PERFIL, "").strip(),
                                    fatos=c.ler_memoria(), atalhos=nomes_cadastrados(), confirmados=confirmados)


# ------------------------------------------------------------------ aprender com o uso (sempre perguntando antes de gravar)
ARQ_CORRECOES = c.PASTA / "jarvis-correcoes.json"   # {"kromi": "chrome"}: como o Whisper ouviu -> o que você quis dizer
MAX_CORRECOES = 100
_PENDENTE: dict = {"tipo": None, "dados": None, "ts": 0.0}
ULTIMA_FALHA: dict = {"alvo": "", "ts": 0.0}
_RECUSAS = {"n": 0}


def ler_correcoes() -> dict:
    try:
        d = json.loads(ARQ_CORRECOES.read_text("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(d, dict):
        return {}
    return {c.norm(str(k)): c.norm(str(v)) for k, v in d.items() if c.norm(str(k)) and c.norm(str(v))}


def aplicar_correcao(alvo: str) -> str:
    """"kromi" -> "chrome", se você já confirmou isso antes. Só troca o nome inteiro do alvo."""
    return ler_correcoes().get(c.norm(alvo), alvo)


def gravar_correcao(origem: str, destino: str) -> str | None:
    """None = gravou; senão o motivo (falado)."""
    origem, destino = c.norm(origem), c.norm(destino)
    if not origem or not destino or origem == destino or len(origem.split()) > 3 or len(origem) > 30:
        return "Não consegui guardar isso."
    with _ARQ_LOCK:
        dados = ler_correcoes()
        if origem not in dados and len(dados) >= MAX_CORRECOES:
            return "A lista de correções está cheia."
        dados[origem] = destino
        try:
            ARQ_CORRECOES.parent.mkdir(parents=True, exist_ok=True)
            tmp = ARQ_CORRECOES.with_suffix(".tmp")
            tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, ARQ_CORRECOES)
        except OSError as exc:
            c.log(f"Não consegui salvar as correções: {exc}")
            return "Não consegui gravar a correção."
    return None


def lembrar_falha(alvo: str) -> None:
    ULTIMA_FALHA.update(alvo=c.norm(alvo), ts=time.time())


def sugerir_correcao(pedido_que_deu_certo: str) -> str:
    """Chamado quando um 'abre X' funcionou: se logo antes um 'abre Y' parecido falhou, pergunta se Y deve virar X.
    Devolve o texto a juntar na resposta ("" = nada a perguntar)."""
    falhou, ok = ULTIMA_FALHA["alvo"], c.norm(pedido_que_deu_certo)
    recente = time.time() - ULTIMA_FALHA["ts"] <= 90
    ULTIMA_FALHA.update(alvo="", ts=0.0)
    if not (recente and falhou and ok and falhou != ok and 1 <= len(falhou.split()) <= 3):
        return ""
    if difflib.SequenceMatcher(None, falhou, ok).ratio() < 0.45:   # "kromi" x "chrome" sim; "kromi" x "spotify" não
        return ""
    with _ARQ_LOCK:
        _PENDENTE.update(tipo="correcao", dados=(falhou, ok), ts=time.time())
    return f" Quer que eu entenda {falhou} como {ok} daqui pra frente?"


_SIM = re.compile(r"^(?:sim|pode|pode sim|claro|quero|isso|isso mesmo|guarda|grava|aprende|ok|certo|positivo)$")
_NAO = re.compile(r"^(?:nao|nao precisa|deixa|deixa pra la|cancela|negativo|nao quero)$")


def _aprendizado(f: Fala, ctx: Contexto) -> str | None:
    """Resposta ("sim"/"não") a uma pergunta de aprendizado feita agora há pouco. Qualquer outra fala cancela a pergunta."""
    with _ARQ_LOCK:   # ler e limpar a pergunta pendente é uma operação só (voz e agente podem chegar juntos)
        tipo, dados, ts = _PENDENTE["tipo"], _PENDENTE["dados"], _PENDENTE["ts"]
        if tipo is None:
            return None
        _PENDENTE.update(tipo=None, dados=None)
        if time.time() - ts > 45:
            return None
        t = f.t
        if _SIM.match(t):
            if tipo == "correcao":
                _RECUSAS["n"] = 0
                return gravar_correcao(*dados) or f"Anotado. Daqui pra frente, {dados[0]} é {dados[1]}."
            if tipo == "fato":
                _RECUSAS["n"] = 0
                return guardar_fato(dados)
            if tipo == "exemplo":   # "guardo que X quer dizer Y?" -> sim
                _RECUSAS["n"] = 0
                return "Guardei." if registrar_exemplo(*dados, confirmado=True) else "Não consegui guardar isso."
            if tipo == "base":   # a solução veio da internet: guarda na base do Jarvis (aprendido.md)
                import jarvis_base

                return jarvis_base.guardar_aprendido(*dados)
        if _NAO.match(t):
            _RECUSAS["n"] += 1
            return "Ok, não guardei."
        return None


def _correcoes_voz(f: Fala, ctx: Contexto) -> str | None:
    """"quais correções você aprendeu", "esquece a correção kromi", "esquece todas as correções"."""
    t = f.t
    if re.match(r"^(?:quais|que) (?:sao )?(?:as )?(?:correcoes|palavras)(?: que)?(?: voce)?(?: aprendeu| guardou)?$|^lista(?:r)? (?:as )?correcoes$", t):
        d = ler_correcoes()
        return ("Eu entendo assim: " + "; ".join(f"{k} é {v}" for k, v in list(d.items())[:10]) + ".") if d else "Ainda não aprendi nenhuma correção."
    if re.match(r"^esquec[ae]r? (?:todas )?(?:as )?correcoes$", t):
        if not ler_correcoes():
            return "Não há correções guardadas."
        if not c.confirmar(ctx, "Vou esquecer todas as correções que aprendi."):
            return "Ok, não esqueci."
        with _ARQ_LOCK:
            try:
                ARQ_CORRECOES.unlink(missing_ok=True)
            except OSError:
                return "Não consegui apagar as correções."
        return "Pronto, esqueci todas as correções."
    m = re.match(r"^esquec[ae]r? (?:a |o )?(?:correcao|palavra)(?: de| do| da)? (?P<n>.+)$", t)
    if m:
        with _ARQ_LOCK:
            d = ler_correcoes()
            if m.group("n") not in d:
                return "Não achei essa correção."
            d.pop(m.group("n"))
            try:
                tmp = ARQ_CORRECOES.with_suffix(".tmp")
                tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
                os.replace(tmp, ARQ_CORRECOES)
            except OSError:
                return "Não consegui apagar a correção."
        return f"Esqueci: {m.group('n')}."
    return None


# estreito de propósito (revisão do Tester): só assuntos que valem guardar; "eu tenho uma prova amanhã" ou "minha mãe usa o notebook" seguem para o modelo
_FATO_SOBRE_MIM = [
    r"^(?:meu|minha) (?:navegador|editor|cliente|chefe|empresa|time|equipe|computador|pc|placa de video|projeto|banco|servidor|sistema|erp|"
    r"email|site|telefone|celular|cargo|horario|sobrenome|apelido)(?: [a-z]+){0,3} (?:e|eh|usa|se chama|chama se|fica) .{2,}$",
    r"^eu (?:moro|trabalho com|trabalho na|trabalho no|trabalho como|uso o|uso a|prefiro|estudo) .{2,}$",
]
_NAO_E_FATO = re.compile(r"\b(?:me|ajuda|ajude|como|porque|pq|mas|quanto|qual|quando|quem|onde|jarvis|lembra|esquece|timer|alarme)\b")


def _fato_sobre_mim(f: Fala, ctx: Contexto) -> str | None:
    """Você conta algo sobre você e nenhum comando entendeu: pergunta se guarda na memória (em vez de ir para o modelo)."""
    t = f.t
    n = len(t.split())
    if not (4 <= n <= 22) or f.tudo().rstrip().endswith("?") or _NAO_E_FATO.search(t) or _RECUSAS["n"] >= 2:
        return None
    if _DENTRO_DE_ATALHO["rodando"] or not any(re.match(p, t) for p in _FATO_SOBRE_MIM):
        return None
    fato = f.tudo().strip(" ,.;:!?")
    if not fato or _SEGREDO.search(c.norm(fato)) or any(c.norm(x) == c.norm(fato) for x in c.ler_memoria()):
        return None
    with _ARQ_LOCK:
        _PENDENTE.update(tipo="fato", dados=fato, ts=time.time())
    return f"Entendi. Quer que eu guarde na memória: {fato}?"


_ARQ_LOCK = threading.RLock()


def _com_trava(funcao: Callable) -> Callable:
    """Ler-mudar-gravar de memória/atalhos: duas falas seguidas (voz e agente) não perdem dados uma da outra."""
    def envolvida(f: Fala, ctx: Contexto) -> str | None:
        with _ARQ_LOCK:
            return funcao(f, ctx)
    envolvida.__name__ = funcao.__name__
    return envolvida


_memoria_travada = _com_trava(_memoria)
_atalhos_voz_travada = _com_trava(_atalhos_voz)

# ------------------------------------------------------------------ "continua lendo" (texto longo lido em partes)
_RE_LER_MAIS = re.compile(r"\b(?:le|ler|lendo|leia|leitura|texto|parte|resto|conteudo|voz alta)\b")


def _continuar_leitura(f: Fala, ctx: Contexto) -> str | None:
    """"Continua lendo o texto": próxima parte do último texto longo. "continua a música" segue como antes."""
    t = f.t
    if len(t.split()) > 10:
        return None
    m = re.match(r"^(?:(?:pode|vai|so|favor) )?(?:continu\w+|segu\w+|prossig\w+|mais)\b(?P<r>.*)$", t) \
        or re.match(r"^(?:le |leia )?(?:a |o )?(?P<r>proxima parte|resto|mais um pouco|o que falta)$", t)
    if not m:
        return None
    resto = m.group("r")
    if not (_RE_LER_MAIS.search(resto) or "proxima parte" in t or t.startswith(("le ", "leia "))):
        return None
    if re.search(r"\b(?:musica|video|spotify|youtube|tocar|toca)\b", resto):
        return None
    proxima = c.continuar_leitura()
    if proxima is not None:
        return proxima
    if re.search(r"\b(?:le|ler|lendo|leia|leitura|voz alta)\b", t):
        return "Não tenho um texto para continuar lendo. Selecione o trecho e peça: lê o que está selecionado."
    return None   # "continua escrevendo o texto do email" etc. seguem para os outros comandos


# ------------------------------------------------------------------ calendário: dia da semana, feriados, "quantos dias faltam"
_MES_NUM = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
            "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
_RE_MES = "|".join(_MES_NUM)
# (padrão na frase normalizada, nome falado): para "quando é o natal", "quantos dias faltam para o carnaval"
_DATAS_NOMEADAS = [
    (r"natal", "o Natal"), (r"ano novo|confraternizacao|reveillon", "o Ano Novo"),
    (r"sexta[ -]?feira santa|sexta santa", "a Sexta-feira Santa"), (r"tiradentes", "o Dia de Tiradentes"),
    (r"dia do trabalh\w+", "o Dia do Trabalho"), (r"independencia", "a Independência do Brasil"),
    (r"aparecida|nossa senhora", "o dia de Nossa Senhora Aparecida"), (r"finados", "o Dia de Finados"),
    (r"proclamacao", "a Proclamação da República"), (r"consciencia negra", "o Dia da Consciência Negra"),
    (r"carnaval", "o Carnaval"), (r"corpus christi", "o Corpus Christi"), (r"pascoa", "a Páscoa"),
    (r"dia das maes|dia da mae", "o Dia das Mães"), (r"dia dos pais|dia do pai", "o Dia dos Pais"),
    (r"dia dos namorados", "o Dia dos Namorados"), (r"dia das criancas|dia da crianca", "o Dia das Crianças"),
]


def _hoje() -> dt.date:
    return dt.date.today()


def _pascoa(ano: int) -> dt.date:
    a, b, cc = ano % 19, ano // 100, ano % 100
    d, e, g = b // 4, b % 4, (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = cc // 4, cc % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return dt.date(ano, mes, dia + 1)


def _enesimo_domingo(ano: int, mes: int, n: int) -> dt.date:
    d = dt.date(ano, mes, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def datas_do_ano(ano: int) -> list[tuple[dt.date, str, str]]:
    """(data, nome falado, tipo) do ano. Tipo: "feriado" nacional, "facultativo" (ponto facultativo) ou "data" comemorativa."""
    p = _pascoa(ano)
    datas = [
        (dt.date(ano, 1, 1), "o Ano Novo", "feriado"), (dt.date(ano, 4, 21), "o Dia de Tiradentes", "feriado"),
        (dt.date(ano, 5, 1), "o Dia do Trabalho", "feriado"), (dt.date(ano, 9, 7), "a Independência do Brasil", "feriado"),
        (dt.date(ano, 10, 12), "o dia de Nossa Senhora Aparecida", "feriado"), (dt.date(ano, 11, 2), "o Dia de Finados", "feriado"),
        (dt.date(ano, 11, 15), "a Proclamação da República", "feriado"), (dt.date(ano, 11, 20), "o Dia da Consciência Negra", "feriado"),
        (dt.date(ano, 12, 25), "o Natal", "feriado"),
        (p - dt.timedelta(days=2), "a Sexta-feira Santa", "feriado"),
        (p - dt.timedelta(days=47), "o Carnaval", "facultativo"), (p + dt.timedelta(days=60), "o Corpus Christi", "facultativo"),
        (p, "a Páscoa", "data"), (dt.date(ano, 6, 12), "o Dia dos Namorados", "data"),
        (_enesimo_domingo(ano, 5, 2), "o Dia das Mães", "data"), (_enesimo_domingo(ano, 8, 2), "o Dia dos Pais", "data"),
        (dt.date(ano, 10, 12), "o Dia das Crianças", "data"),
    ]
    return sorted(datas, key=lambda x: x[0])


def _inicial(txt: str) -> str:
    return txt[:1].upper() + txt[1:]


def _quando(d: dt.date, hoje: dt.date, distancia: bool = True) -> str:
    n = (d - hoje).days
    sem = f"{c.DIAS[d.weekday()]}, {d.day} de {c.MESES[d.month - 1]}" + (f" de {d.year}" if d.year != hoje.year else "")
    if n == 0:
        return f"hoje, {sem}"
    if n == 1:
        return f"amanhã, {sem}"
    if n > 1:
        return f"{sem}, daqui a {n} dias" if distancia else sem
    return f"{sem}, há {-n} dias"


def _proxima_data(frase: str, hoje: dt.date) -> tuple[dt.date, str] | None:
    chave = next((nome for pad, nome in _DATAS_NOMEADAS if re.search(rf"\b(?:{pad})\b", frase)), None)
    if chave is None:
        return None
    for ano in (hoje.year, hoje.year + 1):
        for d, nome, _tipo in datas_do_ano(ano):
            if nome == chave and d >= hoje:
                return d, nome
    return None


def _calendario(f: Fala, ctx: Contexto) -> str | None:
    """Respostas exatas, sem modelo nem internet: dia da semana de uma data, próximo feriado, quantos dias faltam."""
    t = f.t
    if len(t.split()) > 14:
        return None
    hoje = _hoje()
    # 1) "15 de novembro cai em que dia da semana", "quantos dias faltam para 25 de dezembro"
    m = re.search(rf"\b(?P<d>\d{{1,2}}) de (?P<m>{_RE_MES})(?: de (?P<a>\d{{4}}))?\b", t)
    if m and re.search(r"\b(?:dia da semana|que dia|qual dia|cai|caiu|cair|foi|sera|quantos dias|quanto falta|falta)\b", t) \
            and re.match(r"^(?:\d|que|qual|em que|quando|quantos|quanto|falta|me diz|me fala|diz|fala)", t):
        mes, dia = _MES_NUM[m.group("m")], int(m.group("d"))
        ano = int(m.group("a")) if m.group("a") else hoje.year
        if (mes, dia) == (2, 29) and not m.group("a"):   # sem ano: o próximo 29 de fevereiro
            while not (ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0)) or dt.date(ano, 2, 28) < hoje:
                ano += 1
        try:
            d = dt.date(ano, mes, dia)
        except ValueError:
            return f"Essa data não existe: {dia} de {m.group('m')}."
        if not m.group("a") and d < hoje and not re.search(r"\b(?:caiu|foi)\b", t):
            d = dt.date(ano + 1, mes, dia)
        if re.search(r"\b(?:quantos dias|quanto falta|falta)\b", t):
            return f"Faltam {(d - hoje).days} dias: {_quando(d, hoje, False)}." if d > hoje else f"{_inicial(_quando(d, hoje))}."
        verbo = "caiu" if d < hoje else "cai"
        return f"{dia} de {c.MESES[mes - 1]} de {d.year} {verbo} {'num' if d.weekday() >= 5 else 'numa'} {c.DIAS[d.weekday()]}."
    # 1b) só o dia, sem mês: "qual é o feriado do dia 15", "dia 20 é feriado?", "dia 25 cai em que dia da semana"
    m = re.match(r"^(?:qual (?:e )?)?(?:o )?feriado (?:d[oae]|no|em) dia (?P<d>\d{1,2})$|^(?:o )?dia (?P<d2>\d{1,2}) (?:e|eh|vai ser|sera) feriado$|"
                 r"^(?:o )?dia (?P<d3>\d{1,2}) (?:cai|vai cair|e|eh|sera|vai ser) (?:em )?(?:que|qual) dia(?: da semana)?$|"
                 r"^(?:que|qual) dia da semana (?:e|eh|sera|cai) (?:o )?dia (?P<d4>\d{1,2})$", t)
    if m:
        dia = int(next(g for g in m.groups() if g))
        if not 1 <= dia <= 31:
            return None
        d = None
        ano, mes = hoje.year, hoje.month
        for _ in range(14):   # este mês se o dia ainda não passou, senão o próximo que tiver esse dia
            try:
                cand = dt.date(ano, mes, dia)
            except ValueError:
                cand = None
            if cand is not None and cand >= hoje:
                d = cand
                break
            ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
        if d is None:
            return None
        sem = f"{c.DIAS[d.weekday()]}, {d.day} de {c.MESES[d.month - 1]}"
        achada = next((x for x in datas_do_ano(d.year) if x[0] == d), None)
        if m.group("d3") or m.group("d4"):
            return f"Dia {dia} cai em {sem}."
        if achada and achada[2] == "feriado":
            return f"Dia {dia} é feriado nacional: {achada[1]}, {sem}."
        if achada and achada[2] == "facultativo":
            return f"Dia {dia} é {achada[1]}, ponto facultativo, {sem}."
        if achada:
            return f"Dia {dia} é {achada[1]}, mas não é feriado: {sem}."
        return f"Dia {dia} cai em {sem} e não é feriado nacional."
    # 2) próximo feriado
    if re.search(r"\bproximos? feriados?\b|\bque feriado (?:vem|e agora|tem agora)\b", t) and not re.search(r"\b(?:depois|apos)\b", t):
        lista = [x for ano in (hoje.year, hoje.year + 1) for x in datas_do_ano(ano) if x[2] == "feriado" and x[0] >= hoje]
        if len(lista) < 2:
            return None
        a, b = lista[0], lista[1]
        return f"O próximo feriado nacional é {a[1]}: {_quando(a[0], hoje)}. Depois vem {b[1]}, {_quando(b[0], hoje)}."
    # 3) data nomeada: "quando é o natal", "quantos dias faltam para o carnaval"
    if re.match(r"^(?:quando (?:e|eh|sera|cai|vai ser)|que dia (?:e|cai|vai ser|sera|vai cair)|em que dia (?:cai|vai cair|e|sera)|"
                r"qual (?:e )?(?:o )?dia (?:d\w+|que cai)|quantos dias (?:faltam|falta|para)|quanto falta|falta quanto|quanto tempo (?:falta|para))\b", t):
        achou = _proxima_data(t, hoje)
        if achou:
            d, nome = achou
            if re.search(r"\b(?:quantos dias|quanto falta|falta|quanto tempo)\b", t):
                return f"Faltam {(d - hoje).days} dias para {nome}: {_quando(d, hoje, False)}." if d > hoje else f"{_inicial(nome)} é hoje."
            return f"{_inicial(nome)} é {_quando(d, hoje)}."
    return None


# ------------------------------------------------------------------ vozes extras do Chatterbox ("usa a voz clara", "quais vozes você tem")
def _vozes_extras(f: Fala, ctx: Contexto) -> str | None:
    """Com o motor Chatterbox ligado, cada .wav em chatterbox\\vozes_ref é uma voz. Dora/Alex/Santa seguem no comando de sempre."""
    t = f.t
    lista = re.match(r"^(?:quais|que|lista\w*|mostr\w+|fal[ae]|diz|diga)(?: (?:as|de|suas|quais|todas))* vozes(?: (?:voce )?(?:tem|existem|ha|disponiveis|tem disponiveis))?$", t)
    troca = re.match(r"^(?:mud[ae]r?|troc[ae]r?|alter[ae]r?|us[ae]r?|coloc[ae]r?|bot[ae]r?|quero)(?: (?:a|de|para|pra|minha|sua|na|com))* voz(?: (?:de|do|da|para|pra))?(?: (?:a|o))? (?P<n>[a-z0-9 ]{1,30})$", t) \
        or re.match(r"^voz (?P<n>[a-z0-9 ]{1,30})$", t)
    sorteio = re.match(r"^(?:mud[ae]r?|troc[ae]r?) de voz$|^voz aleatoria$|^(?:usa|use|coloca) uma voz aleatoria$", t)
    if not (lista or troca or sorteio):
        return None
    try:
        from vozes import config_voz, voz_chatterbox as vc
    except ImportError:
        return None
    if not vc.ativado():
        return None
    ligadas = {str(v) for v in (config_voz.carregar().get("chatterbox_vozes") or {}).values()}
    extras = [v for v in vc.vozes_disponiveis() if v not in ligadas]
    bonito = lambda v: v.replace("_", " ")   # noqa: E731
    if lista:
        mais = f" E também: {', '.join(bonito(v) for v in extras)}." if extras else ""
        return f"Tenho a Dora, o Alex e o Santa.{mais}"
    if sorteio:
        import random

        atual = vc.voz_atual()
        opcoes = [("kokoro", k) for k, d_ in config_voz.VOZES.items() if d_[0] not in config_voz.MISTURAS] + [("extra", v) for v in extras]   # misturas só no Kokoro
        opcoes = [o for o in opcoes if not (o[0] == "extra" and o[1] == atual)] or opcoes
        tipo, escolhida = random.choice(opcoes)
        if tipo == "kokoro":
            cfg = config_voz.trocar_voz(escolhida) or config_voz.carregar()
            config_voz.salvar({"voz_chatterbox": ""})
            return f"Pronto, agora estou falando com a voz {config_voz.nome_da_voz(cfg['voz'])}."
        vc.escolher_voz(escolhida)
        return f"Pronto, agora estou falando com a voz {bonito(escolhida)}."
    arquivo = vc.achar_voz_extra(troca.group("n"))
    if arquivo is None:
        return None   # nome que não é voz nenhuma: segue para os outros comandos
    vc.escolher_voz(arquivo)
    return f"Pronto, agora estou falando com a voz {bonito(arquivo)}."


HANDLERS_PRIMEIROS: list[Callable] = [_aprendizado, _continuar_leitura]   # o "sim/não" a uma pergunta de aprendizado vem antes de qualquer outro comando
HANDLERS: list[Callable] = [_correcoes_voz, _abas, _atualizador, _steam, _selecao, _conta_passo_a_passo, _converter_moeda, _analisar, _modo_agente, _sensibilidade, _atalhos_voz_travada, _memoria_travada,
                            _cadastrados, _busca_na_tela, _arquivos, _calendario, _vozes_extras]
HANDLERS_FINAIS: list[Callable] = [atalho_por_nome, _fato_sobre_mim]   # entram DEPOIS de todos os comandos (ver jarvis_comandos.py)
