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

import json
import os
import re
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
GANCHO_AGENTE: dict = {"definir": None, "ler": None, "sensibilidade": None}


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
    if not m or len(t.split()) > 14:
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
        return "Não vi nenhum texto selecionado."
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
    try:
        dados = json.loads(ARQ_COMANDOS.read_text("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}
    saida: dict = {}
    if isinstance(dados, dict):
        for nome, spec in dados.items():
            if isinstance(spec, dict) and spec.get("tipo") in ("abrir", "script") and c.norm(str(nome)):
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
    if not c.guarda_jogo(ctx, f"executar {nome}"):
        return "Ok, não executei."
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


HANDLERS: list[Callable] = [_abas, _atualizador, _steam, _selecao, _modo_agente, _sensibilidade, _cadastrados, _busca_na_tela, _arquivos]
