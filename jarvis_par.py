"""Jarvis e Ollama como um par (pedido de 21/12): fechar um fecha o outro; abrir um abre o outro.

- Fechar o Jarvis (ícone > Sair, "Jarvis, fecha tudo") fecha também o Ollama: `encerrar_ollama()`. Em jogo pesado o Gian precisava fechar os dois à mão.
- Fechar o Ollama (sair pelo ícone dele) fecha o Jarvis: `VigiaPar` confere o Ollama a cada poucos segundos e, quando ele some de vez, pede ao Jarvis
  para sair. Só dispara depois de ter VISTO o Ollama aberto nesta sessão, não dispara durante atualização do Ollama nem durante um reinício feito
  pelo próprio Jarvis (`pausar()`), e exige várias leituras seguidas sem Ollama (não é um soluço).
- Abrir o Jarvis abre o Ollama (`jarvis_escuta.iniciar_ollama`); abrir o Ollama pelo Menu Iniciar abre o Jarvis
  (`_RESTAURAR_PC\\modificacoes\\ollama_jarvis_par\\aplicar_par_ollama_jarvis.ps1`, que aponta o atalho do Ollama para `Jarvis.exe --par`).
- JARVIS_PAR_OLLAMA=0 desliga tudo isto (cada um fecha/abre só o seu).

Nada aqui encerra processo "pelo nome" às cegas: só o servidor do Ollama (`ollama.exe serve`/`runner`), o `llama-server.exe` QUE É DO OLLAMA
(executável numa pasta do Ollama ou pai do Ollama; o de outro programa, como o LM Studio, nunca) e o app dele (`ollama app.exe`).
Um `ollama run` aberto num terminal NÃO é alvo (mas morre junto com o servidor, claro).
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable, Iterable

INTERVALO_S = 3.0        # de quanto em quanto tempo o vigia olha o Ollama
LEITURAS_FECHADO = 4     # leituras seguidas SEM Ollama (4 x 3 s = 12 s) para considerar que ele foi fechado
ESPERA_ENCERRAR_S = 8.0

_PAUSA = {"ate": 0.0}
_ENCERRANDO = {"v": False}   # o Jarvis está saindo (Sair / "fecha tudo"): ninguém pode reabrir o Ollama que acabou de ser fechado


def marcar_encerrando() -> None:
    _ENCERRANDO["v"] = True


def encerrando() -> bool:
    return _ENCERRANDO["v"]


def ativo() -> bool:
    return os.environ.get("JARVIS_PAR_OLLAMA", "1").strip().lower() not in ("0", "nao", "não", "off", "false")


def pausar(segundos: float) -> None:
    """O próprio Jarvis vai mexer no Ollama (reiniciar para a GPU, etc.): o vigia não conta isso como "o Gian fechou o Ollama"."""
    _PAUSA["ate"] = max(_PAUSA["ate"], time.time() + segundos)


def pausado() -> bool:
    return time.time() < _PAUSA["ate"]


def _nome_e_args(p) -> tuple[str, list]:
    try:
        nome = (p.info.get("name") or "").lower()
        args = [str(a).lower() for a in (p.info.get("cmdline") or [])]
    except Exception:  # noqa: BLE001
        return "", []
    return nome, args


def classificar(p) -> str:
    """"app" (ollama app.exe) | "serve" (ollama.exe serve) | "runner" (ollama.exe runner / llama-server.exe) | "" (qualquer outro, inclusive `ollama run`)."""
    nome, args = _nome_e_args(p)
    if nome == "ollama app.exe":
        return "app"
    if nome == "ollama.exe" and "serve" in args[1:]:
        return "serve"
    if nome == "ollama.exe" and "runner" in args[1:]:
        return "runner"
    if nome == "llama-server.exe" and _e_do_ollama(p):
        return "runner"
    if nome == "ollama.exe" and not args:
        return "incerto"   # linha de comando ilegível (processo elevado): conta como "aberto", mas nunca é encerrado às cegas
    return ""


def _e_do_ollama(p) -> bool:
    """`llama-server.exe` também é do llama.cpp/LM Studio: só é do Ollama se o executável estiver numa pasta do Ollama ou se o pai for do Ollama.
    Sem conseguir confirmar, NÃO é alvo (melhor deixar um processo aberto do que matar o de outro programa)."""
    try:
        exe = (p.exe() if callable(getattr(p, "exe", None)) else "") or ""
        if "ollama" in exe.lower():
            return True
        pai = p.parent() if callable(getattr(p, "parent", None)) else None
        return bool(pai is not None and "ollama" in (pai.name() or "").lower())
    except Exception:  # noqa: BLE001
        return False


def _minimizar_janelas_do_pid(pid: int, prazo: float = 25.0) -> int:
    """Minimiza as janelas visíveis do processo `pid` (o app do Ollama abre uma janela grande ao iniciar, que atrapalhava o Gian). Só a do PRÓPRIO processo
    que o Jarvis abriu; não mexe em foco nem em outras janelas. Devolve quantas minimizou."""
    if os.name != "nt":
        return 0
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32")
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.IsIconic.argtypes = [wintypes.HWND]
    feitas = 0
    fim = time.time() + prazo
    ultima = 0.0
    while time.time() < fim:
        achadas: list = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _l):
            dono = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(dono))
            if dono.value == pid and u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0 and not u.IsIconic(hwnd):
                achadas.append(hwnd)
            return True

        u.EnumWindows(_cb, 0)
        for h in achadas:
            u.ShowWindow(h, 7)   # SW_SHOWMINNOACTIVE: minimiza sem ativar
            feitas += 1
            ultima = time.time()
        if feitas and time.time() - ultima > 3.0:
            break
        threading.Event().wait(0.4)
    return feitas


def minimizar_app_recente(idade_max: float = 75.0) -> int:
    """Um `ollama app.exe` que abriu há pouco (pelo atalho do Menu Iniciar ou da inicialização do Windows, que o abrem com a janela na frente) tem a janela
    minimizada. Só mexe em app com no máximo `idade_max` segundos de vida: uma janela que o Gian abriu de propósito antes disso não é tocada."""
    try:
        import psutil

        n = 0
        for p in psutil.process_iter(["name", "pid", "create_time"]):
            if (p.info.get("name") or "").lower() != "ollama app.exe":
                continue
            idade = time.time() - float(p.info.get("create_time") or 0)
            if 0 <= idade <= idade_max:
                threading.Thread(target=_minimizar_janelas_do_pid, args=(int(p.info["pid"]), max(8.0, idade_max - idade)), name="jarvis-ollama-minimizado", daemon=True).start()
                n += 1
        return n
    except Exception:  # noqa: BLE001
        return 0


def abrir_app(app: str, *argumentos: str, **kwargs) -> "object":
    """Abre o `ollama app.exe` MINIMIZADO (pedido de 21/12: a janela do Ollama aparecia sozinha na frente) e, se ele mesmo abrir a janela, minimiza."""
    import subprocess

    si = None
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7   # SW_SHOWMINNOACTIVE
    p = subprocess.Popen([app, *argumentos], startupinfo=si, **kwargs)
    threading.Thread(target=lambda: _minimizar_janelas_do_pid(p.pid), name="jarvis-ollama-minimizado", daemon=True).start()
    return p


def listar_processos() -> list | None:
    """Processos (psutil). A linha de comando só é lida dos `ollama.exe` (ler a de todos a cada 3 s pesa em jogo pesado).
    Devolve None se não conseguiu ler (o vigia ignora a leitura em vez de achar que o Ollama fechou)."""
    try:
        import psutil

        lista = []
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == "ollama.exe":
                try:
                    p.info["cmdline"] = p.cmdline()
                except Exception:  # noqa: BLE001
                    p.info["cmdline"] = None
            lista.append(p)
        return lista
    except Exception:  # noqa: BLE001
        return None


def _tipos(processos: Iterable | None) -> set | None:
    lista = listar_processos() if processos is None else processos
    if lista is None:
        return None
    return {classificar(p) for p in lista}


def ollama_aberto(processos: Iterable | None = None) -> bool:
    """O app ou o servidor do Ollama está rodando? (o runner sozinho, sem servidor, não conta)"""
    tipos = _tipos(processos)
    return bool(tipos and tipos & {"app", "serve", "incerto"})


def encerrar_ollama(info: Callable[[str], None] = print, processos: Iterable | None = None, espera: float = ESPERA_ENCERRAR_S) -> int:
    """Fecha o app e o servidor do Ollama (primeiro o app, para ele não reabrir o servidor). Devolve quantos processos eram alvo."""
    lista = listar_processos() if processos is None else processos
    alvos = [(classificar(p), p) for p in (lista or [])]
    alvos = [(t, p) for t, p in alvos if t in ("app", "serve", "runner")]
    if not alvos:
        return 0
    info(f"Fechando o Ollama ({len(alvos)} processo(s))...")
    for etapa in (("app",), ("serve", "runner")):
        grupo = [p for t, p in alvos if t in etapa]
        for p in grupo:
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass
        if not grupo:
            continue
        try:
            import psutil

            _, vivos = psutil.wait_procs(grupo, timeout=espera if etapa[0] == "serve" else 2.0)
        except Exception:  # noqa: BLE001
            vivos = []
        for p in vivos:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    return len(alvos)


class VigiaPar:
    """Uma leitura por `passo()`: "pausado" | "nunca_abriu" | "ok" | "espera" | "fechou". Separado do loop para ser testável."""

    def __init__(self, ler: Callable[[], Iterable] = listar_processos, ocupado: Callable[[], bool] = lambda: False,
                 leituras: int = LEITURAS_FECHADO) -> None:
        self.ler = ler
        self.ocupado = ocupado          # True = o Ollama está sendo atualizado/instalado
        self.leituras = leituras
        self.visto = False
        self.app_visto = False          # o app da bandeja do Ollama já foi visto aberto (então sumir = o Gian saiu pelo ícone dele)
        self.sem_ollama = 0

    def passo(self) -> str:
        if pausado() or self.ocupado() or encerrando():
            self.sem_ollama = 0
            return "pausado"
        lista = self.ler()
        tipos = None if lista is None else _tipos(lista)
        if tipos is None:
            return "sem_leitura"        # erro ao listar os processos: não conta como "Ollama fechado"
        if "app" in tipos:
            self.app_visto = True
        servidor = bool(tipos & {"app", "serve", "incerto"})
        # Um `serve` solto (ex.: o `ollama_oculto.vbs` da inicialização) não segura o Jarvis aberto se o app da bandeja já saiu.
        aberto = servidor and not (self.app_visto and "app" not in tipos and "incerto" not in tipos)
        if aberto:
            self.visto = True
            self.sem_ollama = 0
            return "ok"
        if not self.visto:
            return "nunca_abriu"
        self.sem_ollama += 1
        return "fechou" if self.sem_ollama >= self.leituras else "espera"


def vigiar(ao_fechar: Callable[[], None], info: Callable[[str], None] = print, ocupado: Callable[[], bool] = lambda: False,
           parar: threading.Event | None = None, intervalo: float = INTERVALO_S, ler: Callable[[], Iterable] = listar_processos) -> None:
    """Thread: quando o Ollama some de vez (depois de ter sido visto), chama `ao_fechar()` uma vez e termina."""
    parar = parar or threading.Event()
    v = VigiaPar(ler=ler, ocupado=ocupado)
    while not parar.wait(intervalo):
        try:
            if v.passo() == "fechou":
                info("O Ollama foi fechado: fechando o Jarvis também.")
                ao_fechar()
                return
        except Exception as exc:  # noqa: BLE001 (o vigia nunca morre por um erro de leitura)
            info(f"Vigia do Ollama: {type(exc).__name__}: {exc}")
