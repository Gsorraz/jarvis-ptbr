"""Comandos extras do Jarvis para otimizar o uso do PC.

Status do computador, o que está pesando, fechar programas (com educação),
atalhos de janelas, limpeza (com confirmação), rede, plano de energia,
pomodoro, notas e listas, contas, conversões, resumo do dia e "o que você sabe
fazer". Registrado em jarvis_comandos.HANDLERS (ver o fim daquele arquivo).
"""

from __future__ import annotations

import ast
import ctypes
import datetime as dt
import difflib
import json
import operator
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path

import jarvis_comandos as c
from jarvis_comandos import Contexto, Fala

ARQ_NOTAS = c.PASTA / "notas.json"
ARQ_SITES = c.PASTA / "jarvis-sites.json"

VK_TAB, VK_SHIFT, VK_ESC = 0x09, 0x10, 0x1B
VK_ESQ, VK_CIMA, VK_DIR, VK_BAIXO = 0x25, 0x26, 0x27, 0x28
VK_S, VK_R, VK_E, VK_W = 0x53, 0x52, 0x45, 0x57
WM_CLOSE = 0x0010

# nunca fechamos estes por voz (nem o próprio Jarvis)
PROTEGIDOS = {"explorer", "python", "pythonw", "wscript", "cscript", "svchost", "system",
              "winlogon", "csrss", "dwm", "services", "lsass", "wininit", "smss", "powershell",
              "pwsh", "cmd", "conhost", "ollama", "uv", "claude", "taskmgr", "searchhost",
              "runtimebroker", "applicationframehost", "textinputhost", "windowsterminal", "sihost",
              "ctfmon", "fontdrvhost", "audiodg", "searchapp", "msmpeng", "shellexperiencehost",
              "startmenuexperiencehost", "widgets", "lockapp", "dllhost", "backgroundtaskhost",
              "taskhostw", "openconsole",
              "ollama app", "llama-server", "ollama_llama_server", "jarvis",   # 22/12: fechar o app do Ollama fechava o Jarvis junto (par)
              "firefox"}  # firefox é o navegador de trabalho do Gian: nunca fecha por voz
ARQ_PROTEGIDOS = c.PASTA / "jarvis-protegidos.json"  # opcional: ["outroprograma", ...]


def _protegidos() -> set:
    """PROTEGIDOS + nomes de processo extras do jarvis-protegidos.json."""
    try:
        extra = json.loads(ARQ_PROTEGIDOS.read_text("utf-8-sig"))
        return PROTEGIDOS | {str(x).lower().removesuffix(".exe") for x in extra}
    except Exception:
        return set(PROTEGIDOS)
APELIDOS_PROCESSOS = {"google chrome": "chrome", "navegador": "chrome", "vscode": "code",
                      "vs code": "code", "visual studio code": "code", "word": "winword",
                      "bloco de notas": "notepad", "zap": "whatsapp", "whatsapp web": "whatsapp"}


def sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def _num(x: float, casas: int = 1) -> str:
    """Número para a voz: 2,1 vira '2 vírgula 1'."""
    txt = f"{x:.{casas}f}"
    if casas and txt.endswith("0" * casas):
        txt = txt.split(".")[0]
    return txt.replace(".", " vírgula ")


# ============================================================ AJUDA
AJUDA = ("Eu controlo o Spotify, o volume e o computador, digito o que você ditar, "
         "digo hora, data e clima, crio lembretes e timers, leio, resumo e traduzo o que "
         "você copiou, abro pastas e programas, pesquiso na internet e faço contas. Para "
         "otimizar o PC, pergunte como está o computador, o que está pesando, ou peça para "
         "esvaziar a lixeira, limpar temporários, minimizar ou fechar um programa, fechar a aba de um site, mudar o plano de "
         "energia, anotar uma lista ou começar um pomodoro. Também abro e troco abas do Chrome, abro o Atualizador "
         "de Apps, verifico arquivos de jogos da Steam, traduzo o texto selecionado e rodo seus comandos cadastrados.")


def _ajuda(f: Fala, ctx: Contexto) -> str | None:
    if re.match(r"^(?:o que (?:voce|vc) (?:sabe|consegue|pode) fazer|quais (?:sao )?(?:os )?(?:seus )?comandos|"
                r"ajuda|me ajuda|o que (?:eu )?posso (?:pedir|falar|dizer)|como (?:eu )?(?:uso|te uso))$", f.t):
        return AJUDA
    return None


# ================================================== STATUS DO COMPUTADOR
def _gpu() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        uso, temp, usada, total = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        return (f"placa de vídeo em {round(float(uso))} por cento, {round(float(temp))} graus, "
                f"{_num(int(usada) / 1024)} de {_num(int(total) / 1024)} gigas de memória")
    except Exception:
        return None


def _discos(letra: str | None = None) -> list:
    import psutil

    saida = []
    for p in psutil.disk_partitions(all=False):
        if "cdrom" in p.opts or not p.fstype:
            continue
        if letra and not p.device.upper().startswith(letra.upper()):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        saida.append(f"disco {p.device[0]} com {_num(u.free / 1024**3, 0)} gigas livres de {_num(u.total / 1024**3, 0)}")
    return saida


def _uptime() -> str:
    import psutil

    seg = time.time() - psutil.boot_time()
    d, resto = divmod(int(seg), 86400)
    h, m = divmod(resto // 60, 60)
    partes = ([f"{d} dia" + ("" if d == 1 else "s")] if d else []) + \
             ([f"{h} hora" + ("" if h == 1 else "s")] if h else [])
    if not partes:
        partes = [f"{m} minuto" + ("" if m == 1 else "s")]
    return "ligado há " + " e ".join(partes)


def status_pc(topico: str | None = None, letra: str | None = None) -> str:
    import psutil

    partes = []
    if topico in (None, "cpu"):
        partes.append(f"processador em {psutil.cpu_percent(interval=0.5):.0f} por cento")
    if topico in (None, "mem"):
        vm = psutil.virtual_memory()
        partes.append(f"memória em {vm.percent:.0f} por cento, {_num(vm.used / 1024**3)} de {_num(vm.total / 1024**3, 0)} gigas")
    if topico in (None, "gpu"):
        g = _gpu()
        if g:
            partes.append(g)
        elif topico == "gpu":
            partes.append("não consegui ler a placa de vídeo")
    if topico in (None, "disco"):
        partes += _discos(letra)[: (None if letra or topico == "disco" else 2)]
    if topico in (None, "bateria"):
        b = psutil.sensors_battery()
        if b:
            partes.append(f"bateria em {b.percent:.0f} por cento" + (", carregando" if b.power_plugged else ""))
        elif topico == "bateria":
            partes.append("este computador não tem bateria")
    if topico in (None, "uptime"):
        partes.append(_uptime())
    return ("Agora: " if topico is None else "") + ", ".join(partes) + "."


_PC = r"(?:o |a |meu |minha )*(?:pc|computador|maquina)"
_DISCO = r"(?:disco|hd|unidade|drive)"
# Frases inteiras (com $): "como está o computador do João" ou "quanto custa memória RAM" não casam.
_STATUS = [
    ("geral", rf"^(?:como (?:esta|ta|anda) {_PC}|status d{_PC}|(?:me )?(?:mostra|diz|diga|fala|fale) o status(?: d{_PC})?|"
              rf"qual (?:e )?o status d{_PC}|como (?:esta|anda) o desempenho d{_PC})$"),
    ("cpu", r"^(?:qual (?:e )?(?:o )?(?:uso|consumo) (?:de |da |do )?(?:cpu|processador)|como (?:esta|ta) o uso d[oae] (?:cpu|processador)|"
            r"quanto (?:de )?(?:cpu|processador) (?:eu )?(?:estou usando|esta em uso|esta sendo usado)|"
            r"como (?:esta|ta) (?:a |o )?(?:cpu|processador))$"),
    ("mem", r"^(?:qual (?:e )?(?:o )?uso de (?:memoria|ram)|"
            r"quanta (?:memoria|ram) (?:eu )?(?:estou usando|tenho|tem livre|esta livre|esta em uso|sobrando)|"
            r"quanto de (?:memoria|ram) (?:eu )?(?:tenho|estou usando|esta livre|tem livre)(?: livre)?|"
            r"quant[ao](?: de)? (?:memoria|ram) livre(?: eu)?(?: tenho| sobrando)?|como (?:esta|ta) (?:a )?(?:memoria|ram))$"),
    ("disco", rf"^(?:(?:quanto|qual) (?:e |de )?(?:o )?espaco(?: livre)?(?: eu)?(?: tenho| tem| resta| sobrando)?(?: livre)?"
              rf"(?: (?:no|em|do|na|nos|nas))?(?: (?:o|a))*(?: {_DISCO})?(?: [a-z])?|como (?:esta|ta) (?:o |a )?{_DISCO}(?: [a-z])?)$"),
    ("gpu", r"^(?:como (?:esta|ta) (?:a )?(?:placa de video|gpu)|quanto d[ao] (?:gpu|placa de video) (?:esta )?em uso|(?:qual (?:e )?(?:o |a )?)?(?:o |a )?(?:uso|temperatura) "
            r"(?:da |de )?(?:placa de video|gpu)|quao quente esta a placa de video)$"),
    ("uptime", rf"^(?:(?:ha )?quanto tempo {_PC} (?:esta|ta) ligad[oa]|{_PC} (?:esta|ta) ligad[oa] ha quanto tempo|"
               r"qual (?:e )?o uptime)$"),
    ("bateria", r"^(?:qual (?:e )?(?:o )?(?:nivel da |a )?bateria|como (?:esta|ta) a bateria|quanto de bateria(?: tenho| tem)?)$"),
]


def _status(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if re.match(r"^(?:qual (?:e )?)?(?:a )?temperatura (?:do |da |de )?(?:processador|cpu)$", t):
        return "O Windows não informa a temperatura do processador sem um programa extra, como o HWiNFO."
    for topico, padrao in _STATUS:
        if re.match(padrao, t):
            ml = re.search(rf"\b{_DISCO} ([a-z])$", t) or re.search(r"\b(?:no|em|do|na) ([a-z])$", t)
            letra = ml.group(1) if ml and topico == "disco" else None
            return status_pc(None if topico == "geral" else topico, letra)
    return None


_PESANDO = [
    r"^(?:o que|que programa|qual programa|qual app|qual aplicativo|quem) (?:esta|ta) "
    r"(?:pesando|consumindo|usando|gastando|comendo|travando|deixando)(?: (?:mais|muito))?(?: (?:o|a))*"
    r"(?: (?:memoria|ram|cpu|processador|pc|computador|maquina))*(?: (?:lento|lenta|devagar))?$",
    r"^(?:por que|porque|pq) (?:o |meu )*(?:pc|computador|maquina) (?:esta|ta) (?:lento|travando|pesado|devagar)$",
    r"^qual (?:programa|app|processo) (?:esta )?(?:usa|usando|consome|consumindo|gasta) mais (?:memoria|ram|cpu|processador)$",
]


def _pesado(f: Fala, ctx: Contexto) -> str | None:
    if any(re.match(p, f.t) for p in _PESANDO):
        return pesando()
    return None


# ============================================ O QUE ESTÁ PESANDO / FECHAR
def _agrupar_processos() -> tuple:
    import psutil

    for p in psutil.process_iter():
        try:
            p.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(0.6)
    mem: dict = {}
    cpu: dict = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            nome = re.sub(r"\.exe$", "", p.info["name"] or "", flags=re.I).lower()
            if not nome or nome in ("system idle process", "memory compression", "memcompression", "registry"):
                continue
            mem[nome] = mem.get(nome, 0) + p.info["memory_info"].rss
            cpu[nome] = cpu.get(nome, 0.0) + p.cpu_percent(None)
        except psutil.Error:
            continue
    ncpu = psutil.cpu_count() or 1
    return mem, {k: v / ncpu for k, v in cpu.items()}


def pesando(n: int = 3) -> str:
    mem, cpu = _agrupar_processos()
    topm = sorted(mem.items(), key=lambda x: -x[1])[:n]
    topc = [x for x in sorted(cpu.items(), key=lambda x: -x[1])[:n] if x[1] >= 1]
    txt = "Mais memória: " + ", ".join(f"{k} com {_num(v / 1024**3)} gigas" for k, v in topm) + "."
    if topc:
        txt += " Mais processador: " + ", ".join(f"{k} com {v:.0f} por cento" for k, v in topc) + "."
    return txt


def _processos_ativos() -> list:
    """[{pid, nome (minúsculo, sem .exe), exe}] de todos os processos visíveis para nós."""
    import psutil

    saida = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            nome = re.sub(r"\.exe$", "", p.info["name"] or "", flags=re.I).lower()
            try:
                exe = (p.exe() or "").lower()
            except (psutil.Error, OSError):
                exe = ""
            saida.append({"pid": p.info["pid"], "nome": nome, "exe": exe})
        except psutil.Error:
            pass
    return saida


def _janelas_visiveis() -> list:
    """[(hwnd, pid, título)] das janelas visíveis com título."""
    u = c._dll("user32")
    achados: list = []
    ENUM = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _l):
        n = u.GetWindowTextLengthW(hwnd)
        if not n or not u.IsWindowVisible(hwnd):
            return 1
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        achados.append((hwnd, pid.value, buf.value))
        return 1

    u.EnumWindows.argtypes = [ENUM, ctypes.c_void_p]
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    u.EnumWindows(ENUM(cb), None)
    return achados


def _pedir_fechar(hwnds: list) -> None:
    u = c._dll("user32")
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    for h in hwnds:
        u.PostMessageW(h, WM_CLOSE, 0, 0)


def _vivos(pids: set) -> set:
    import psutil

    return {p for p in pids if psutil.pid_exists(p)}


def _encerrar(pids: set) -> int:
    """Encerra à força os PIDs (só depois de confirmação por voz)."""
    import psutil

    n = 0
    for pid in pids:
        try:
            psutil.Process(pid).terminate()
            n += 1
        except psutil.Error:
            pass
    return n


# palavras genéricas demais: "fecha o jogo" não diz qual
_GENERICOS = {"app", "apps", "programa", "programas", "aplicativo", "jogo", "jogos", "tudo", "isso",
              "esse", "essa", "porta", "janela", "janelas", "tela", "navegador de internet", "coisa"}


NAVEGADORES = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "iexplore", "waterfox"}


def achar_alvo(alvo: str) -> tuple:
    """Quem fechar para `alvo`: (pids_do_programa, janelas[(hwnd, pid, título)], bloqueio).

    1) nome do processo (exato ou o começo do nome: "helldivers" -> helldivers2) ou pasta de
       instalação do jogo (Steam): vale o programa inteiro (todas as janelas e o "de vez");
    2) senão, título de janela (palavra inteira): vale SÓ aquela janela, nunca o processo, e
       nunca navegador ou componente do sistema (fechar "o YouTube" não pode levar o Chrome todo).
    bloqueio: None, "protegido" ou "navegador" (achou, mas não pode fechar por voz)."""
    alvo = APELIDOS_PROCESSOS.get(alvo, alvo)
    prot = _protegidos()
    chave = alvo.replace(" ", "")
    procs, janelas = _processos_ativos(), _janelas_visiveis()
    nomes = {p["pid"]: p["nome"] for p in procs}
    por_nome: set = {p["pid"] for p in procs if p["nome"].replace(" ", "") == chave}
    if not por_nome and len(chave) >= 4:
        # pedaço no meio do nome ("host" em svchost/dllhost) não vale
        por_nome = {p["pid"] for p in procs if p["nome"].replace(" ", "").startswith(chave)}
        for jogo in catalogo_jogos().values():
            if jogo.get("dir") and (alvo in jogo["chave"] or jogo["chave"] in alvo):
                pref = str(jogo["dir"]).lower()
                por_nome |= {p["pid"] for p in procs if p["exe"].startswith(pref)}
    protegidos = {pid for pid in por_nome if nomes.get(pid) in prot}
    por_nome -= protegidos
    if por_nome or protegidos:
        return por_nome, [j for j in janelas if j[1] in por_nome], ("protegido" if protegidos and not por_nome else None)
    if len(chave) < 4:
        return set(), [], None
    por_titulo = [j for j in janelas if f" {alvo} " in f" {c.norm(j[2])} "]
    permitidas = [j for j in por_titulo if nomes.get(j[1]) not in prot | NAVEGADORES]
    if por_titulo and not permitidas:
        nav = any(nomes.get(j[1]) in NAVEGADORES for j in por_titulo)
        return set(), [], ("navegador" if nav else "protegido")
    return set(), permitidas, None


BROWSERS_ABA = {"chrome", "msedge", "brave", "opera", "vivaldi"}  # Firefox é do trabalho: fora da lista


def fechar_aba(alvo: str, ctx: Contexto) -> str:
    """Fecha UMA aba de navegador (Ctrl+W) achada pelo título, depois de mostrar qual é e pedir sim.
    Só vê a aba ativa de cada janela (é o que o título mostra). Nunca mexe no Firefox."""
    alvo = c.norm(alvo)
    if len(alvo) < 3 or alvo in _GENERICOS:
        return "Qual site ou aba? Diga, por exemplo: fecha a aba do YouTube."
    nomes = {p["pid"]: p["nome"] for p in _processos_ativos()}
    achadas = [j for j in _janelas_visiveis() if f" {alvo} " in f" {c.norm(j[2])} "]
    nav = [j for j in achadas if nomes.get(j[1]) in BROWSERS_ABA]
    if not nav:
        if any(nomes.get(j[1]) in ("firefox", "waterfox") for j in achadas):
            return f"A aba de {alvo} está no Firefox, e eu não mexo no Firefox. Feche por lá."
        return (f"Não achei uma aba de {alvo} aberta. Eu só enxergo a aba que está ativa "
                "em cada janela do navegador.")
    if len(nav) > 1:
        return f"Achei {len(nav)} janelas do navegador com {alvo}. Diga um nome mais específico."
    hwnd, pid, titulo = nav[0]
    navegador = nomes[pid]
    resumo = re.sub(r" - (?:Google Chrome|Microsoft.{0,3}Edge|Brave|Opera|Vivaldi).*$", "", titulo)[:70]
    if not c.guarda_jogo(ctx, f"trazer o {navegador} para a frente"):
        return "Ok, não fechei."
    if not c.confirmar(ctx, f"Fecho a aba {resumo}, no {navegador}?"):
        return "Ok, não fechei a aba."
    if _primeiro_plano()[0] != hwnd:
        _focar(hwnd)
    h2, t2 = _primeiro_plano()
    if h2 != hwnd or f" {alvo} " not in f" {c.norm(t2)} ":
        return "Não consegui trazer o navegador para a frente, então não fechei nada."
    c._combo(c.VK_CONTROL, VK_W)
    return f"Fechei a aba {resumo}."


def _mostrar_janelas(hwnds: list, codigo: int) -> None:
    """ShowWindow: 6 = minimizar, 3 = maximizar, 9 = restaurar."""
    u = c._dll("user32")
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    for h in hwnds:
        u.ShowWindow(h, codigo)


_ACOES_JANELA = {"minimiz": (6, "Minimizei", "minimizar"), "maximiz": (3, "Maximizei", "maximizar"),
                 "restaur": (9, "Restaurei", "restaurar")}


def _janela_de_app(f: Fala, ctx: Contexto) -> str | None:
    """"Minimiza o Chrome", "maximiza o Discord", "restaura o Spotify": pelo nome do programa."""
    m = re.match(r"^(?P<v>minimiz|maximiz|restaur)(?:a|e|ar)(?: (?:o|a|os|as))* (?P<alvo>.+)$", f.t)
    if not m:
        # "deixa o VS Code maximizado", "deixa eu ver esse code maximizado", "coloca o spotify minimizado"
        m = re.match(r"^(?:deix[ae]r?|coloc[ae]r?|pon[hg]a|bot[ae]r?|fic[ae]r?|quero)(?: eu)?(?: (?:ver|ter|o|a|os|as|esse|essa|este|esta|meu|minha))* "
                     r"(?P<alvo>.+?) (?P<v>minimiz|maximiz|restaur)(?:ad)[oa]s?$", f.t)
    if not m or re.search(r"\bjanela\b", f.t):
        return None
    alvo = m.group("alvo").strip()
    if alvo in _GENERICOS:
        return "Qual programa você quer? Por exemplo: minimiza o Chrome."
    codigo, verbo, infinitivo = _ACOES_JANELA[m.group("v")]
    pids, janelas, bloqueio = achar_alvo(alvo)
    if bloqueio == "protegido":
        return "Esse eu não mexo por voz."
    if bloqueio == "navegador":
        return f"{alvo} está dentro do navegador. Diga o programa, por exemplo: minimiza o Chrome."
    if not janelas:
        return f"Não encontrei {alvo} aberto."
    if not c.guarda_jogo(ctx, f"{infinitivo} {alvo}"):
        return "Ok, deixei como está."
    _mostrar_janelas([j[0] for j in janelas], codigo)
    return f"{verbo} {alvo}."


def _fechar_aba(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(?:fech[ae]r?|encerr[ae]r?) (?:(?:a|essa|esta|uma|aquela) )*aba"
                 r"(?: (?:do|da|de|dos|das|no|na|com) (?P<alvo>.+))?$", f.t)
    if not m:
        return None
    if not m.group("alvo"):
        return c._perguntar_o_que_fechar(ctx, aba=True)
    return fechar_aba(m.group("alvo"), ctx)


def _fechar_app(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    m = re.match(r"^(?:(?P<f>forc[ae]r?(?: (?:o )?(?:fechamento|encerramento) d[oa]|a saida d[oa])|mat[ae]r?|mate) |"
                 r"(?:fech[ae]r?|encerr[ae]r?) )(?:(?:o|a|os|as) )*(?:programa |app |aplicativo |jogo )?(?P<alvo>.+?)(?P<vez> de vez| a forca)?$", t)
    if not m or re.search(r"\bjanela\b", t):
        return None
    forcar = bool(m.group("f") or m.group("vez"))
    alvo = m.group("alvo").strip()
    if len(alvo) < 3 or alvo in _GENERICOS:
        return "Qual programa você quer fechar?" if alvo in _GENERICOS else None
    if re.match(r"^(?:fech\w*|encerr\w*) (?:(?:a|essa|esta|uma|aquela) )*aba\b", t):
        return None  # é "fecha a aba...": vai para _fechar_aba
    pids, janelas, bloqueio = achar_alvo(alvo)
    if bloqueio == "navegador":
        return fechar_aba(alvo, ctx)  # "fecha o youtube": é uma aba; oferece fechar só ela, com confirmação
    if bloqueio == "protegido":
        return "Esse eu não fecho por voz."
    if not pids and not janelas:
        return f"Não encontrei {alvo} aberto."
    if forcar:
        if not pids:
            return f"Para encerrar à força eu preciso do nome do programa, não só do título da janela de {alvo}."
        jogo = c._jogo_competitivo()
        aviso = f" {jogo} está aberto." if jogo else ""
        if not c.confirmar(ctx, f"Vou encerrar {alvo} à força.{aviso} O que não foi salvo se perde."):
            return "Ok, deixei aberto."
        return f"Encerrei {alvo}." if _encerrar(pids) else f"Não consegui encerrar {alvo}."
    if not janelas:
        return f"{alvo} está rodando, mas sem janela para fechar. Diga: fecha {alvo} de vez."
    if not c.guarda_jogo(ctx, f"fechar {alvo}"):
        return "Ok, deixei aberto."
    _pedir_fechar([j[0] for j in janelas])
    time.sleep(2.5)
    restantes = _vivos(pids or {j[1] for j in janelas})
    if restantes and pids:
        return f"Pedi para fechar {alvo}, mas ainda está aberto. Diga: fecha {alvo} de vez, para encerrar à força."
    if restantes:
        return f"Pedi para fechar a janela de {alvo}."
    return f"Fechei {alvo}."


# ======================================================= JOGOS INSTALADOS
ARQ_JOGOS = c.PASTA / "jarvis-jogos.json"
_JOGOS_CACHE: dict = {"t": 0.0, "dados": {}}
_IGNORAR_STEAM = ("steamworks", "proton", "steam linux runtime", "redistributable")


def _limpa_nome(s: str) -> str:
    return c.norm(re.sub(r"[™®©]", "", s))


def _steam_raiz() -> Path | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return Path(winreg.QueryValueEx(k, "SteamPath")[0])
    except OSError:
        return None


def jogos_steam() -> dict:
    raiz = _steam_raiz()
    if not raiz:
        return {}
    bibliotecas = [raiz]
    try:
        vdf = (raiz / "steamapps" / "libraryfolders.vdf").read_text("utf-8", "replace")
        bibliotecas += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf)]
    except OSError:
        pass
    saida: dict = {}
    for lib in dict.fromkeys(bibliotecas):
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            try:
                txt = acf.read_text("utf-8", "replace")
                appid = re.search(r'"appid"\s+"(\d+)"', txt).group(1)
                nome = re.search(r'"name"\s+"([^"]+)"', txt).group(1)
                pasta = re.search(r'"installdir"\s+"([^"]+)"', txt)
            except (OSError, AttributeError):
                continue
            if any(x in nome.lower() for x in _IGNORAR_STEAM):
                continue
            chave = _limpa_nome(nome)
            saida[chave] = {"nome": re.sub(r"[™®©]", "", nome), "chave": chave, "tipo": "steam", "id": appid,
                            "dir": (lib / "steamapps" / "common" / pasta.group(1)) if pasta else None}
    return saida


def jogos_epic() -> dict:
    saida: dict = {}
    pasta = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    for item in pasta.glob("*.item"):
        try:
            d = json.loads(item.read_text("utf-8", "replace"))
            nome = d["DisplayName"]
            uri = (f"com.epicgames.launcher://apps/{d['CatalogNamespace']}%3A{d['CatalogItemId']}%3A"
                   f"{d['AppName']}?action=launch&silent=true")
        except (OSError, KeyError, ValueError):
            continue
        chave = _limpa_nome(nome)
        saida[chave] = {"nome": nome, "chave": chave, "tipo": "epic", "id": uri,
                        "dir": Path(d["InstallLocation"]) if d.get("InstallLocation") else None}
    return saida


def jogos_custom() -> dict:
    """~/.openjarvis/jarvis-jogos.json: {"nome": "C:\\\\caminho\\\\jogo.exe" ou "uri://..."}"""
    try:
        dados = json.loads(ARQ_JOGOS.read_text("utf-8"))
    except Exception:
        return {}
    return {_limpa_nome(k): {"nome": k, "chave": _limpa_nome(k), "tipo": "custom", "id": str(v), "dir": None}
            for k, v in dados.items()}


def catalogo_jogos(forcar: bool = False) -> dict:
    if forcar or time.time() - _JOGOS_CACHE["t"] > 300:
        dados: dict = {}
        for fonte in (jogos_epic, jogos_steam, jogos_custom):
            try:
                dados.update(fonte())
            except Exception as exc:
                c.log(f"catálogo de jogos ({fonte.__name__}): {exc}")
        _JOGOS_CACHE.update(t=time.time(), dados=dados)
    return _JOGOS_CACHE["dados"]


APP_EXISTE = lambda alvo: False  # a escuta troca por: "esse nome é um app do Menu Iniciar?"


def achar_jogo(alvo: str) -> dict | None:
    """Jogo instalado cujo nome é o alvo ou COMEÇA com ele ("helldivers" -> HELLDIVERS 2).
    Palavra solta no meio do nome não vale ("paint" não abre "Paint the Town Red" se o Paint existe)."""
    alvo = c.norm(alvo)
    jogos = catalogo_jogos()
    if len(alvo) < 3 or not jogos:
        return None
    if alvo in jogos:
        return jogos[alvo]
    cont = [k for k in jogos if k.startswith(alvo + " ") or (len(alvo) >= 5 and k.startswith(alvo))]
    if cont:
        jogo = jogos[min(cont, key=len)]
        return None if APP_EXISTE(alvo) else jogo   # app do Menu Iniciar com esse nome tem prioridade
    perto = difflib.get_close_matches(alvo, list(jogos), n=1, cutoff=0.85)
    return jogos[perto[0]] if perto and not APP_EXISTE(alvo) else None


def _abrir_jogos(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(?:abr[aei]r?|abre|inici[ae]r?|jog[ae]r?|lanc[ae]r?|roda(?:r)?|execut[ae]r?|vamos jogar|bora jogar|"
                 r"quero jogar)(?: (?:o|a|um|uma|de)\b)* ?(?:jogo )?(.+)$", f.t)
    if not m:
        return None
    jogo = achar_jogo(m.group(1))
    if not jogo:
        return None  # não é um jogo instalado: segue para apps/sites
    if not c.guarda_jogo(ctx, f"abrir {jogo['nome']}"):
        return "Ok, não abri."
    if jogo["tipo"] == "steam":
        c._abrir_uri(f"steam://rungameid/{jogo['id']}")
        via = " pela Steam"
    elif jogo["tipo"] == "epic":
        c._abrir_uri(jogo["id"])
        via = " pela Epic"
    else:
        c._abrir_uri(jogo["id"])
        via = ""
    return f"Abrindo {jogo['nome']}{via}."


# ============================================= ATALHOS DE JANELAS E WINDOWS
_ATALHOS = [
    (r"^(?:alterna(?:r)?|troc[ae]r?|muda(?:r)?) (?:de |para a )?(?:janela|app|programa)$|^proxima janela$",
     (c.VK_MENU, VK_TAB)),
    (r"^maximiz[ae]r?(?: (?:a|essa|esta))* janela$", (c.VK_LWIN, VK_CIMA)),
    (r"^minimiz[ae]r?(?: (?:a|essa|esta))* janela$", (c.VK_LWIN, VK_BAIXO)),
    (r"^(?:encaix[ae]r?|coloc[ae]r?|mand[ae]r?|bot[ae]r?)(?: (?:a|essa|esta))*(?: janela)? (?:na |para a |pra |a )?esquerda$",
     (c.VK_LWIN, VK_ESQ)),
    (r"^(?:encaix[ae]r?|coloc[ae]r?|mand[ae]r?|bot[ae]r?)(?: (?:a|essa|esta))*(?: janela)? (?:na |para a |pra |a )?direita$",
     (c.VK_LWIN, VK_DIR)),
    (r"^(?:vis[ao]o? de tarefas|mostr[ae]r? todas as janelas)$", (c.VK_LWIN, VK_TAB)),
    (r"^(?:cri[ae]r?|nova|abr[ae]r?)(?: (?:uma|a))* (?:nova )?area de trabalho(?: virtual)?$",
     (c.VK_CONTROL, c.VK_LWIN, c.VK_D)),
    (r"^(?:proxima|ir para a proxima) area de trabalho$", (c.VK_CONTROL, c.VK_LWIN, VK_DIR)),
    (r"^area de trabalho anterior$", (c.VK_CONTROL, c.VK_LWIN, VK_ESQ)),
    (r"^(?:abr[ie]r?|abre)(?: (?:o|um))* gerenciador de tarefas$", (c.VK_CONTROL, VK_SHIFT, VK_ESC)),
    (r"^(?:recort[ae]r?|captura (?:parcial|de area)|print de (?:uma )?area|print parcial)(?: (?:da )?tela)?$",
     (c.VK_LWIN, VK_SHIFT, VK_S)),
    (r"^(?:abr[ie]r?|mostr[ae]r?) (?:o )?historico (?:da )?area de transferencia$", (c.VK_LWIN, c.VK_V)),
    (r"^(?:abr[ie]r?|abre)(?: (?:o|a))* executar$", (c.VK_LWIN, VK_R)),
]


def _janelas(f: Fala, ctx: Contexto) -> str | None:
    for padrao, teclas in _ATALHOS:
        if re.match(padrao, f.t):
            if not c.guarda_jogo(ctx, "mexer nas janelas"):
                return "Ok, deixei como está."
            c._combo(*teclas)
            return ""
    return None


# ============================================================== LIMPEZA
def esvaziar_lixeira() -> int:
    sh = c._dll("shell32")
    sh.SHEmptyRecycleBinW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
    sh.SHEmptyRecycleBinW.restype = ctypes.c_long
    return sh.SHEmptyRecycleBinW(None, None, 0x7)  # sem confirmação, progresso nem som


def limpar_temp(pasta: Path | str | None = None, dias: float = 1.0, prazo: float = 90.0) -> tuple:
    """Apaga arquivos com mais de `dias` dias na pasta temporária; (arquivos, bytes)."""
    raiz = str(pasta or tempfile.gettempdir())
    limite, fim = time.time() - dias * 86400, time.time() + prazo
    n = tot = 0
    for atual, pastas, arquivos in os.walk(raiz, topdown=False):
        if time.time() > fim:
            break
        rel = os.path.relpath(atual, raiz)
        if any(parte.upper().startswith("_MEI") for parte in rel.split(os.sep)):
            continue   # 22/12: extração de um .exe PyInstaller ABERTO (Jarvis.exe, AtualizadorApps): apagar quebra o programa em execução
        for nome in arquivos:
            p = os.path.join(atual, nome)
            try:
                if os.path.islink(p) or os.path.getmtime(p) > limite:
                    continue
                tam = os.path.getsize(p)
                os.remove(p)
                n, tot = n + 1, tot + tam
            except OSError:
                continue  # em uso ou sem permissão: segue
        for nome in pastas:
            if nome.upper().startswith("_MEI"):
                continue
            try:
                os.rmdir(os.path.join(atual, nome))  # só remove se estiver vazia
            except OSError:
                pass
    return n, tot


def _limpeza(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if re.match(r"^(?:esvazi[ae]r?|limp[ae]r?|apag[ae]r?)(?: (?:a|minha))* lixeira$", t):
        if not c.confirmar(ctx, "Isso apaga tudo da lixeira de vez."):
            return "Ok, não mexi na lixeira."
        r = esvaziar_lixeira()
        return "Lixeira esvaziada." if r == 0 else "A lixeira já estava vazia."
    if re.match(r"^(?:limp[ae]r?|apag[ae]r?)(?: (?:os|o))* (?:arquivos )?temporarios$|"
                r"^(?:limp[ae]r?|libera(?:r)?) (?:o )?(?:lixo|espaco)(?: do (?:pc|computador))?$", t):
        if not c.confirmar(ctx, "Vou apagar os arquivos temporários com mais de um dia."):
            return "Ok, não apaguei nada."
        n, tot = limpar_temp()
        return f"Pronto, apaguei {n} arquivos e liberei {_num(tot / 1024**2, 0)} megas."
    return None


# ================================================================== REDE
def _ip_local() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # UDP: não envia nada, só escolhe a interface
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _rede(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if re.match(r"^(?:(?:estou|tem|esta|ta) (?:com )?internet|testa(?:r)? (?:a )?(?:minha )?(?:internet|conexao)|"
                r"(?:a )?internet (?:esta|ta) (?:funcionando|ok|boa)|(?:a )?internet caiu)$", t):
        ini = time.time()
        try:
            st, _r = c._http("GET", "https://www.gstatic.com/generate_204", timeout=6)
        except OSError:
            return "Estou sem internet."
        ms = round((time.time() - ini) * 1000)
        return (f"A internet está funcionando, resposta em {ms} milissegundos." if st in (200, 204)
                else "A internet respondeu de um jeito estranho.")
    if re.match(r"^(?:qual (?:e )?(?:o )?(?:meu )?ip|meu ip)(?: local| na rede)?$", t):
        ip = _ip_local()
        return f"Seu IP na rede é {ip.replace('.', ' ponto ')}." if ip else "Não consegui descobrir o IP."
    return None


# =========================================================== PLANO DE ENERGIA
_PLANOS = {"desempenho": ("SCHEME_MIN", "alto desempenho"), "jogo": ("SCHEME_MIN", "alto desempenho"),
           "equilibrado": ("SCHEME_BALANCED", "equilibrado"), "economia": ("SCHEME_MAX", "economia de energia")}


def _powercfg(esquema: str) -> bool:
    r = subprocess.run(["powercfg", "/setactive", esquema], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0


def _energia(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(?:ativ[ae]r?|coloc[ae]r?|mud[ae]r?|troc[ae]r?|bot[ae]r?|volt[ae]r?)(?: (?:o|no|para o|pro|para|pra|ao))* "
                 r"(?:modo|plano)(?: de)? (?:alto )?(desempenho|jogo|equilibrado|economia)(?: de energia)?$", f.t)
    if not m:
        return None
    esquema, nome = _PLANOS[m.group(1)]
    return (f"Plano de energia em {nome}." if _powercfg(esquema)
            else "Não consegui mudar o plano de energia neste computador.")


# ============================================================== POMODORO
def _agendar(texto: str, em_seg: float) -> None:
    with c._LEMB_LOCK:
        c._LEMBRETES.append({"id": int(time.time() * 1000) + len(c._LEMBRETES), "quando": time.time() + em_seg,
                             "texto": texto, "tipo": "lembrete", "dur": int(em_seg)})
        c._salvar_lembretes()


def _pomodoro(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(?:(?:inici[ae]r?|comec[ae]r?|coloc[ae]r?|ativ[ae]r?|vamos de)(?: (?:um|o|uma))* )?"
                 r"(?:pomodoro|modo foco)(?: de (\d{1,3}) minutos)?$", f.t)
    if not m:
        return None
    foco = int(m.group(1) or 25)
    pausa = 5
    _agendar(f"Acabou o foco de {foco} minutos. Faça uma pausa de {pausa} minutos.", foco * 60)
    _agendar("A pausa acabou. Hora de voltar ao foco.", (foco + pausa) * 60)
    return f"Pomodoro iniciado: {foco} minutos de foco e depois {pausa} de pausa."


# ============================================================ NOTAS E LISTAS
_NOMES_LISTA = {"compras": "compras", "tarefas": "tarefas", "afazeres": "tarefas", "notas": "notas"}


def _ler_notas() -> dict:
    try:
        return json.loads(ARQ_NOTAS.read_text("utf-8"))
    except Exception:
        return {}


def _gravar_notas(d: dict) -> None:
    ARQ_NOTAS.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARQ_NOTAS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, ARQ_NOTAS)


def _lista(nome: str | None) -> str:
    return _NOMES_LISTA.get(nome or "tarefas", "tarefas")


def _notas(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if re.fullmatch(r"anot[ae]r?", t):  # "Anota aí": o "aí" final já foi cortado pelo Fala
        return "O que devo anotar?"
    m = re.match(r"^anot[ae]r?(?: (?:que|uma nota|a nota|nas notas))* ?(.+)$", t)
    if m and not re.search(r"\blista\b", t):
        if m.group(1) in ("ai", "isso", "isso ai", "ai isso", "tudo", "uma coisa"):
            return "O que devo anotar?"
        texto = f.original(m.start(1), m.end(1)).strip(" ,.;:")
        d = _ler_notas()
        d.setdefault("notas", []).append(f"{dt.datetime.now():%d/%m %H:%M} - {texto}")
        _gravar_notas(d)
        return "Anotado."
    m = re.match(r"^(?:adicion[ae]r?|coloc[ae]r?|bot[ae]r?|inclu[ia]r?|poe|ponh[ae]|acrescent[ae]r?|anot[ae]r?) "
                 r"(.+?) (?:na|a|em|nas|no|a minha|na minha) (?:minha |nossa )?lista(?: de (compras|tarefas|afazeres))?$", t)
    if m:
        item = f.original(m.start(1), m.end(1)).strip(" ,.;:")
        nome = _lista(m.group(2))
        d = _ler_notas()
        d.setdefault(nome, []).append(item)
        _gravar_notas(d)
        return f"Adicionei {item} à lista de {nome}."
    m = re.match(r"^(?:o que (?:tem|esta|ta) (?:na|nas) (?:minha )?lista(?: de (compras|tarefas|afazeres))?|"
                 r"(?:le|leia|ler|mostra|mostre) (?:a |as )?(?:minha |minhas )?(?:lista(?: de (compras|tarefas|afazeres))?|(notas|tarefas|compras))|"
                 r"quais (?:sao )?(?:as )?(?:minhas )?(tarefas|notas|compras))$", t)
    if m:
        nome = _lista(next((g for g in m.groups() if g), None))
        itens = _ler_notas().get(nome, [])
        if not itens:
            return f"Sua lista de {nome} está vazia."
        return f"Lista de {nome}: " + "; ".join(itens[-15:]) + "."
    m = re.match(r"^(?:remov[ae]r?|tir[ae]r?|risc[ae]r?|conclu[ia]r?|apag[ae]r?) (.+?) da (?:minha )?lista(?: de (compras|tarefas|afazeres))?$|"
                 r"^marc[ae]r? (.+?) como feit[oa]$", t)
    if m:
        alvo = m.group(1) or m.group(3)
        nome = _lista(m.group(2))
        d = _ler_notas()
        itens = d.get(nome, [])
        achado = difflib.get_close_matches(alvo, [c.norm(i) for i in itens], n=1, cutoff=0.5) or \
            [c.norm(i) for i in itens if alvo in c.norm(i)]
        if not achado:
            return f"Não achei {alvo} na lista de {nome}."
        idx = [c.norm(i) for i in itens].index(achado[0])
        removido = itens.pop(idx)
        _gravar_notas(d)
        return f"Tirei {removido} da lista de {nome}."
    m = re.match(r"^(?:limp[ae]r?|apag[ae]r?|esvazi[ae]r?|zer[ae]r?)(?: (?:a|as|minha|minhas))* "
                 r"(?:lista(?: de (compras|tarefas|afazeres))?|(notas|tarefas))$", t)
    if m:
        nome = _lista(m.group(1) or m.group(2))
        if not c.confirmar(ctx, f"Vou apagar toda a lista de {nome}."):
            return "Ok, não apaguei."
        d = _ler_notas()
        d[nome] = []
        _gravar_notas(d)
        return f"Lista de {nome} limpa."
    return None


# ============================================================ CONTAS E CONVERSÕES
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos}


def calcular(expr: str) -> float:
    """Avalia só números e + - * / ** ( ) — nada de eval solto."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 100:
                raise ValueError("expoente grande demais")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("expressão não permitida")

    return ev(ast.parse(expr.strip(), mode="eval"))


def _expr_de_fala(s: str) -> str:
    s = sem_acento(s)
    s = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", s)          # 1.000 -> 1000
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)               # 2,5 -> 2.5
    s = re.sub(r"(\d+(?:\.\d+)?) ?(?:por cento|%) de ", r"(\1/100)*", s)
    s = re.sub(r"(\d+(?:\.\d+)?) ?(?:por cento|%)", r"(\1/100)", s)
    for pal, op in ((r"multiplicado por", "*"), (r"vezes", "*"), (r"dividido por", "/"),
                    (r"dividido", "/"), (r"mais", "+"), (r"menos", "-"), (r"elevado a", "**"),
                    (r"ao quadrado", "**2"), (r"ao cubo", "**3")):
        s = re.sub(rf"\b{pal}\b", f" {op} ", s)
    s = re.sub(r"raiz quadrada de (\d+(?:\.\d+)?)", r"(\1**0.5)", s)
    s = re.sub(r"(?<=\d) ?x ?(?=\d)", " * ", s)
    return s


def _fmt_resultado(v: float) -> str:
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".").replace(".", " vírgula ")


_UNIDADES = {  # nome sem acento -> (grupo, fator para a unidade base)
    "km": ("comp", 1000), "quilometro": ("comp", 1000), "quilometros": ("comp", 1000),
    "milha": ("comp", 1609.344), "milhas": ("comp", 1609.344),
    "metro": ("comp", 1), "metros": ("comp", 1), "centimetro": ("comp", 0.01), "centimetros": ("comp", 0.01),
    "pe": ("comp", 0.3048), "pes": ("comp", 0.3048), "polegada": ("comp", 0.0254), "polegadas": ("comp", 0.0254),
    "kg": ("massa", 1), "quilo": ("massa", 1), "quilos": ("massa", 1), "quilograma": ("massa", 1),
    "quilogramas": ("massa", 1), "grama": ("massa", 0.001), "gramas": ("massa", 0.001),
    "libra": ("massa", 0.45359237), "libras": ("massa", 0.45359237),
    "celsius": ("temp", "c"), "fahrenheit": ("temp", "f"),
}


def converter(valor: float, de: str, para: str) -> float | None:
    a, b = _UNIDADES.get(de), _UNIDADES.get(para)
    if not a or not b or a[0] != b[0]:
        return None
    if a[0] == "temp":
        celsius = valor if a[1] == "c" else (valor - 32) * 5 / 9
        return celsius if b[1] == "c" else celsius * 9 / 5 + 32
    return valor * a[1] / b[1]


def _contas(f: Fala, ctx: Contexto) -> str | None:
    s = sem_acento(f.tudo_com_digitos()).strip(" .,!?")
    m = re.match(r"^(?:convert\w*|transform\w*|quanto (?:e|sao|da)|quantos?|quantas?) (?:graus? )?(\d+(?:[.,]\d+)?)\s*"
                 r"(?:graus? )?([a-z]+)\s+(?:em|para|pra)\s+(?:graus? )?([a-z]+)$", s)
    if m:
        valor = float(m.group(1).replace(",", "."))
        r = converter(valor, m.group(2), m.group(3))
        if r is None:
            return None
        return f"{_fmt_resultado(valor)} {m.group(2)} são {_fmt_resultado(round(r, 4))} {m.group(3)}."
    m = re.match(r"^(?:quanto (?:e|da|fica|sao|vale)|calcul\w*|qual (?:e )?o resultado de|me diz quanto e) (.+)$", s)
    if not m or not re.search(r"\d", m.group(1)):
        return None
    expr = _expr_de_fala(re.sub(r"^(?:o |a )", "", m.group(1)))
    if not re.fullmatch(r"[\d\s+\-*/().]+", expr):
        return None  # tem letras: não é conta (ex.: "quanto é 10 km em milhas")
    try:
        return f"O resultado é {_fmt_resultado(calcular(expr))}."
    except ZeroDivisionError:
        return "Não dá para dividir por zero."
    except (ValueError, SyntaxError, OverflowError):
        return None


# =========================================================== RESUMO DO DIA
def _bom_dia(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(bom dia|boa tarde|boa noite|resumo do dia|meu resumo|como esta meu dia|o que tenho hoje)(?: jarvis)?$", f.t)
    if not m:
        return None
    if m.group(1) in ("boa tarde", "boa noite"):
        return m.group(1).capitalize() + "! Se precisar, é só chamar."
    agora = dt.datetime.now()
    partes = [("Bom dia!" if m.group(1) == "bom dia" else "Aqui vai o resumo."),
              f"Hoje é {c.data_extenso(agora.date())}, {c.hora_falada(agora).lower().rstrip('.')}."]
    try:
        clima = c._clima(Fala("como está o tempo"), ctx)
        if clima:
            partes.append(clima)
    except Exception:
        pass
    with c._LEMB_LOCK:
        n = len([x for x in c._LEMBRETES if x["quando"] > time.time()])
    partes.append(f"Você tem {n} lembrete" + ("" if n == 1 else "s") + "." if n else "Nenhum lembrete pendente.")
    tarefas = _ler_notas().get("tarefas", [])
    if tarefas:
        partes.append(f"Na lista de tarefas: {'; '.join(tarefas[:5])}.")
    try:
        partes.append(status_pc("mem").rstrip(".") + ".")
    except Exception:
        pass
    return " ".join(partes)


# ================================================================ SITES CUSTOM
def _sites(f: Fala, ctx: Contexto) -> str | None:
    m = re.match(r"^(?:abr[aei]r?|abre) (?:(?:o|a|os|as|meu|minha) )*(?:site |pagina )?(.+)$", f.t)
    if not m:
        return None
    try:
        sites = {c.norm(k): v for k, v in json.loads(ARQ_SITES.read_text("utf-8")).items()}
    except Exception:
        return None
    url = sites.get(m.group(1))
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    if not c.guarda_jogo(ctx, "abrir o navegador"):
        return "Ok, não abri."
    c._abrir_uri(url)
    return f"Abrindo {m.group(1)}."


# ============================================= PLAYERS DE VÍDEO (YouTube, Netflix, VLC...)
VK_ESPACO, VK_F11 = 0x20, 0x7A
VK_PONTO, VK_VIRGULA = 0xBE, 0xBC
_L = {ch: 0x41 + i for i, ch in enumerate("abcdefghijklmnopqrstuvwxyz")}
# (chave, trecho do título da janela)
PLAYERS = [("youtube", "youtube"), ("netflix", "netflix"), ("twitch", "twitch"),
           ("prime video", "prime video"), ("disney", "disney+"), ("vlc", "vlc media player"),
           ("filmes e tv", "filmes e tv")]
_TECLAS = {
    "youtube": {"tela_cheia": (_L["f"],), "sair_tela_cheia": (VK_ESC,), "proximo": (VK_SHIFT, _L["n"]),
                "anterior": (VK_SHIFT, _L["p"]), "pausa": (_L["k"],), "voltar": (_L["j"],),
                "avancar": (_L["l"],), "legenda": (_L["c"],), "mudo": (_L["m"],), "teatro": (_L["t"],),
                "mini": (_L["i"],), "mais_rapido": (VK_SHIFT, VK_PONTO), "mais_lento": (VK_SHIFT, VK_VIRGULA)},
    "padrao": {"tela_cheia": (_L["f"],), "sair_tela_cheia": (VK_ESC,), "pausa": (VK_ESPACO,),
               "voltar": (VK_ESQ,), "avancar": (VK_DIR,), "mudo": (_L["m"],)},
}
_RE_VIDEO_ALVO = r"\b(youtube|netflix|twitch|prime video|disney|vlc)\b"
_ACOES_VIDEO = [
    ("proximo", r"\b(?:proximo|proxima) (?:video|episodio)\b|^(?:pul[ae]r?|pass[ae]r?|avanc[ae]r?) (?:o |para o |pro )?(?:video|episodio)\b"),
    ("anterior", r"\b(?:video|episodio) anterior\b"),
    ("pausa", r"^(?:paus[ae]r?|par[ae]r?|continu[ae]r?|retom[ae]r?|da play (?:no|em)|play (?:no|em))(?: (?:o|no|a|em))* (?:video|filme|episodio|youtube|netflix|serie)$"),
    ("legenda", r"^(?:lig[ae]r?|ativ[ae]r?|deslig[ae]r?|desativ[ae]r?|tir[ae]r?|coloc[ae]r?|mostr[ae]r?|escond[ae]r?) (?:as |a )?legendas?(?: (?:do|no) (?:video|filme|youtube))?$"),
    ("mudo", r"^(?:mut[ae]r?|desmut[ae]r?) (?:o )?(?:video|filme|youtube|player)$"),
    ("teatro", r"\bmodo teatro\b"),
    ("mini", r"\bmini ?player\b|\bmini player\b"),
    ("mais_rapido", r"^(?:aument[ae]r?|mais) (?:a )?velocidade(?: do (?:video|filme))?$|^(?:video|filme) mais rapido$"),
    ("mais_lento", r"^(?:diminu[ia]r?|reduz[ia]r?|menos) (?:a )?velocidade(?: do (?:video|filme))?$|^(?:video|filme) mais lento$"),
]
_RE_PULO = (r"^(?P<v>avanc[ae]r?|adiant[ae]r?|volt[ae]r?|retroced[ae]r?|recu[ae]r?|pul[ae]r?)"
            r"(?: (?P<n>\d+) (?P<u>segundos?|minutos?))?(?: (?:no|o|do|em))* ?(?P<alvo>video|filme|episodio|youtube|netflix)?$")


def _primeiro_plano() -> tuple:
    u = c._dll("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    h = u.GetForegroundWindow()
    n = u.GetWindowTextLengthW(h) if h else 0
    buf = ctypes.create_unicode_buffer(n + 1)
    if n:
        u.GetWindowTextW(h, buf, n + 1)
    return h, buf.value


def _focar(hwnd) -> None:
    """Traz a janela para a frente (AttachThreadInput: sem apertar tecla nenhuma)."""
    u, k = c._dll("user32"), c._dll("kernel32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    for nome, args in (("IsIconic", [ctypes.c_void_p]), ("ShowWindow", [ctypes.c_void_p, ctypes.c_int]),
                       ("BringWindowToTop", [ctypes.c_void_p]), ("SetForegroundWindow", [ctypes.c_void_p]),
                       ("AttachThreadInput", [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int]),
                       ("GetWindowThreadProcessId", [ctypes.c_void_p, ctypes.c_void_p])):
        getattr(u, nome).argtypes = args
    fg = u.GetForegroundWindow()
    t_fg = u.GetWindowThreadProcessId(fg, None) if fg else 0
    t_eu = k.GetCurrentThreadId()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    ligado = bool(t_fg and t_fg != t_eu and u.AttachThreadInput(t_eu, t_fg, 1))
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    if ligado:
        u.AttachThreadInput(t_eu, t_fg, 0)
    time.sleep(0.35)


def _processo_da_frente() -> str:
    """Nome do processo (minúsculas, sem .exe) da janela que está na frente; "" se não achar."""
    h = _primeiro_plano()[0]
    pid = next((j[1] for j in _janelas_visiveis() if j[0] == h), None)
    return next((p["nome"] for p in _processos_ativos() if p["pid"] == pid), "")


# processos que podem ser um player de vídeo: navegadores (menos o Firefox, que é do trabalho) e players de verdade.
# Só o título da janela NÃO basta: um VS Code com "youtube.py" aberto não é um player e não pode receber F, K, M...
PROCESSOS_PLAYER = (BROWSERS_ABA - {"firefox", "waterfox"}) | {"vlc", "video.ui", "microsoft.media.player", "mpv", "wmplayer",
                                                                 "potplayermini64", "potplayer", "mpc-hc64", "mpc-hc"}


def _nome_do_processo(pid) -> str:
    return next((p["nome"] for p in _processos_ativos() if p["pid"] == pid), "")


def _monitor_da_janela(hwnd):
    """(id do monitor, é o principal?) onde a janela está (o monitor com mais área dela); None se não der para saber."""
    try:
        import ctypes.wintypes as wt

        class _MI(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

        u = c._dll("user32")
        u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MI)]
        hmon = u.MonitorFromWindow(hwnd, 2)   # MONITOR_DEFAULTTONEAREST
        mi = _MI()
        mi.cbSize = ctypes.sizeof(_MI)
        if not hmon or not u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        return int(hmon), bool(mi.dwFlags & 1)   # MONITORINFOF_PRIMARY
    except Exception:  # noqa: BLE001
        return None


NOMES_TELA = {"segunda": "segunda tela", "principal": "tela principal"}


def _achar_player_na_tela(alvo: str | None, onde: str):
    """(hwnd, chave) do player que está na "segunda" tela (qualquer monitor que não seja o principal) ou na "principal"."""
    chaves = [(k, s) for k, s in PLAYERS if alvo in (None, k)]
    for hwnd, pid, titulo in _janelas_visiveis():
        tl = titulo.lower()
        if "mozilla firefox" in tl or _nome_do_processo(pid) not in PROCESSOS_PLAYER:
            continue
        mon = _monitor_da_janela(hwnd)
        if mon is None or (onde == "segunda") == mon[1]:
            continue
        for k, s in chaves:
            if s in tl:
                return hwnd, k
    return None


def _qual_tela(t: str) -> str | None:
    """"na segunda tela / no outro monitor / monitor 2" -> "segunda"; "na tela principal / monitor 1" -> "principal"; senão None. t já normalizada."""
    if re.search(r"\b(?:segunda|segundo|outra|outro|secundari[ao]|2a|2o|dois) (?:tela|monitor|display)\b|\b(?:monitor|tela|display) (?:2|dois|secundari[ao]|segunda|segundo)\b", t):
        return "segunda"
    if re.search(r"\b(?:principal|primeira|primeiro|1a|1o) (?:tela|monitor|display)\b|\b(?:monitor|tela|display) (?:1|um|principal|primeira|primeiro)\b", t):
        return "principal"
    return None


def _achar_player(alvo: str | None):
    """(hwnd, chave) do player: o da frente se já for um; senão procura pelo título. O processo da janela precisa ser
    um navegador (que não seja o Firefox) ou um player de vídeo."""
    h, tit = _primeiro_plano()
    chaves = [(k, s) for k, s in PLAYERS if alvo in (None, k)]
    tn = tit.lower()
    # Firefox é o navegador de trabalho: o Jarvis não traz para a frente nem manda tecla nele
    if "mozilla firefox" not in tn and _processo_da_frente() in PROCESSOS_PLAYER:
        for k, s in chaves:
            if s in tn:
                return h, k
    for hwnd, pid, titulo in _janelas_visiveis():
        if "mozilla firefox" in titulo.lower() or _nome_do_processo(pid) not in PROCESSOS_PLAYER:
            continue
        for k, s in chaves:
            if s in titulo.lower():
                return hwnd, k
    return None


def _executar_video(acao: str, alvo: str | None, vezes: int = 1, onde: str | None = None, ctx=None) -> str:
    if acao == "pausa" and not alvo:
        c._tecla(c.VK_PLAY_PAUSA)  # tecla de mídia: não precisa de foco nem de aba
        return ""
    player = _achar_player_na_tela(alvo, onde) if onde else _achar_player(alvo)
    em_tela_cheia = c._tela_cheia()
    if not player and onde:
        return f"Não achei {alvo or 'um player de vídeo'} aberto na {NOMES_TELA[onde]}."
    if not player:
        # vídeo em aba de fundo / janela minimizada: o título da janela mostra outra aba, mas as teclas de mídia
        # chegam ao player do mesmo jeito (sem foco, sem trazer janela, sem mexer no jogo)
        midia = {"pausa": c.VK_PLAY_PAUSA, "proximo": c.VK_PROXIMA, "anterior": c.VK_ANTERIOR}.get(acao)
        # (não vale se há um vídeo no Firefox, que é do trabalho: a tecla de mídia é global e poderia chegar nele)
        firefox_com_video = any("mozilla firefox" in tit_.lower() and any(s in tit_.lower() for _k, s in PLAYERS)
                                for _h, _p, tit_ in _janelas_visiveis())
        # com o Spotify aberto a tecla de mídia pularia a música, não o vídeo
        spotify_aberto = any(p["nome"] == "spotify" for p in _processos_ativos())
        if midia and not firefox_com_video and not spotify_aberto:
            c._tecla(midia)
            return ""
        if acao in ("tela_cheia", "sair_tela_cheia") and not alvo and not em_tela_cheia:
            # F11 só num navegador (Chrome/Edge/Brave...) que JÁ está na frente: em qualquer outro programa (VS Code, Word,
            # Firefox de trabalho...) ele liga a tela cheia onde o Gian não pediu. "Sair" sem nada em tela cheia não faz nada,
            # senão o F11 ligaria a tela cheia em vez de sair dela.
            if acao == "sair_tela_cheia":
                return "Não vi nada em tela cheia para sair."
            if _processo_da_frente() in BROWSERS_ABA:
                c._tecla(VK_F11)
                return ""
            return "Não achei um vídeo ou player aberto, e a janela da frente não é um navegador. Não mexi em nada."
        if em_tela_cheia:
            return "Tem um aplicativo em tela cheia na frente. Não mexi em nada."
        return f"Não achei {alvo or 'um player de vídeo'} aberto numa janela visível."
    hwnd, chave = player
    frente = _primeiro_plano()[0]
    devolver = None   # janela que estava na frente (o jogo): recebe o foco de volta depois da tecla
    if hwnd != frente:
        if em_tela_cheia:
            mon_player, mon_frente = _monitor_da_janela(hwnd), _monitor_da_janela(frente)
            if not (mon_player and mon_frente and mon_player[0] != mon_frente[0]):
                # mesma tela do jogo (ou não deu para saber): trazer o Chrome para a frente tiraria o jogo da tela
                return "Tem um aplicativo em tela cheia na frente. Não troquei de janela."
            # o player está em OUTRA tela: o jogo continua onde está; dá foco ao player por um instante, aperta a tecla e DEVOLVE o foco ao jogo
            # 17/11: o Gian pediu "tela cheia" com o jogo aberto: EXECUTA, sem perguntar (a pergunta fazia o pedido levar ~40 s)
            devolver = frente
    try:
        if hwnd != frente:
            _focar(hwnd)
            if _primeiro_plano()[0] != hwnd:   # o Windows pode negar o foco: sem a janela certa na frente, nenhuma tecla sai
                return "Não consegui trazer o player para a frente, então não mexi em nada."
        teclas = _TECLAS.get(chave, {}).get(acao) or _TECLAS["padrao"].get(acao)
        if not teclas:
            return "Esse player não tem atalho para isso."
        for _ in range(max(1, vezes)):
            if len(teclas) > 1:
                c._combo(*teclas)
            else:
                c._tecla(teclas[0])
            time.sleep(0.08)
        if devolver:
            time.sleep(0.4)   # o navegador precisa processar a tecla (tela cheia) antes de perder o foco
        return ""
    finally:
        if devolver:   # o foco volta ao jogo em QUALQUER saída (foco negado, player sem atalho, erro ao mandar a tecla)
            try:
                _focar(devolver)
            except Exception:  # noqa: BLE001
                pass


def _jogo_aberto_nome() -> str:
    try:
        import jarvis_hud

        return jarvis_hud.jogo_aberto() or ""
    except Exception:  # noqa: BLE001
        return ""


_VERBO_VIDEO = r"(?:deix|colo|bot|pon|poe|ativ|lig|mud|sai|tir|volt|desativ|fa[zc]|fi[zs]|abr|entr)\w*"   # "fiz um tela cheia" = o Whisper ouviu "faz" assim
_ONDE_TELA = (r"(?: (?:na|no|da|do|pra|para|pro|em)(?: (?:a|o|minha|meu))? (?:"
              r"(?:segunda|segundo|outra|outro|secundaria|secundario|principal|primeira|primeiro|2a|2o|1a|1o|dois|um|2|1) (?:tela|monitor|display)|"
              r"(?:tela|monitor|display) (?:principal|secundaria|secundario|segunda|segundo|primeira|primeiro|2|1|dois|um)))?")   # "na segunda tela", "no monitor 2": tudo ou nada
_RE_TELA_CHEIA = (rf"^(?:{_VERBO_VIDEO}(?: [a-z]+){{0,7}} (?:tela cheia|fullscreen|full screen)|"
                  r"(?:(?:o|a) )?(?:tela cheia|fullscreen|full screen)|(?:(?:o|a) )?(?:video|filme|player|youtube|netflix|vlc|twitch)(?: em)? (?:tela cheia|fullscreen|full screen))" + _ONDE_TELA + r"$")
_RE_MODO_TEATRO = rf"^(?:{_VERBO_VIDEO}(?: [a-z]+){{0,3}} )?modo teatro$"
_RE_MINI = rf"^(?:{_VERBO_VIDEO}(?: [a-z]+){{0,3}} )?(?:mini ?player|mini player)$"


def _video(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 11:
        return None
    ma = re.search(_RE_VIDEO_ALVO, t)
    alvo = ma.group(1) if ma else None
    if re.match(_RE_TELA_CHEIA, t):
        sair = re.search(r"\b(?:sai|sair|saia|tira|tirar|tire|desativa|desativar|volta|voltar|sem)\b", t)
        return _executar_video("sair_tela_cheia" if sair else "tela_cheia", alvo, onde=_qual_tela(t), ctx=ctx)
    if re.match(_RE_MODO_TEATRO, t):
        return _executar_video("teatro", alvo)
    if re.match(_RE_MINI, t):
        return _executar_video("mini", alvo)
    for acao, padrao in _ACOES_VIDEO:
        if acao in ("teatro", "mini"):
            continue
        if re.search(padrao, t):
            return _executar_video(acao, alvo)
    m = re.match(_RE_PULO, t)
    if m and (m.group("n") or m.group("alvo")):
        n = int(m.group("n") or 10)
        seg = n * 60 if (m.group("u") or "").startswith("min") else n
        acao = "avancar" if m.group("v").startswith(("avanc", "adiant", "pul")) else "voltar"
        return _executar_video(acao, alvo, max(1, round(seg / 10)))
    return None


HANDLERS = [_ajuda, _bom_dia, _status, _pesado, _abrir_jogos, _fechar_aba, _fechar_app, _janela_de_app, _video, _janelas, _limpeza,
            _rede, _energia, _pomodoro, _notas, _contas, _sites]

