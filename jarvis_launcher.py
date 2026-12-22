"""Jarvis.exe: abre o Jarvis ("Jarvis") em segundo plano, sem janela de terminal.

Faz a mesma coisa que o atalho "Jarvis (Hey Jarvis)" do Menu Iniciar: roda o jarvis-escuta-oculto.vbs que o instalar-hey-jarvis.ps1 deixa em
%LOCALAPPDATA%\\OpenJarvis\\bin. Desde a v1.1.0:
- mostra um cartão escuro com progresso real (jarvis_abertura.py) em vez da caixa de aviso cinza do Windows;
- uma instância só (jarvis_instancia.py): se já está aberto e saudável, avisa (com botão "Reiniciar o Jarvis"); se o anterior travou, fecha o
  antigo e reabre sozinho;
- NUNCA abre janela com jogo ou app em tela cheia (só inicia em silêncio): uma janela nova minimiza o jogo.

Gerar o .exe:  gerar_exe_launcher.ps1
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

APP_VERSAO = "1.2.1"   # maior.menor.correção; aumente a cada .exe novo (gerar_exe_launcher.ps1 recusa número repetido)
                       # 1.2.1 (21/12): --par reabre o Jarvis quando o dono morreu (antes ficava "travado" e não abria)
                       # 1.2.0 (21/12): cartão de abertura no canto inferior; não passa mais TCL_LIBRARY/_MEIPASS2 ao Jarvis (indicador sumia); --par (Ollama abre o Jarvis)
MUTEX_JARVIS = "Global\\JarvisEscutaOpenJarvis"  # o mesmo que o jarvis_escuta.py cria ao abrir
SYNCHRONIZE = 0x00100000
CREATE_NO_WINDOW = 0x08000000
JOGOS_FIXOS = frozenset({"helldivers2", "rainbowsix", "rainbowsix_vulkan", "rainbowsix_dx11", "rainbowsixgame", "cyberpunk2077"})
MODO_JOGO_VALIDADE_S = 6 * 3600

MSG_JA_ABERTO = ("O Jarvis já está aberto.\n\nProcure o ícone redondo perto do relógio (clique na setinha ^). "
                 "Clique com o botão direito nele para pausar, trocar a voz ou sair.\n\n"
                 "Para falar com ele, diga: Jarvis.")
MSG_ABRINDO = ("Abrindo o Jarvis em segundo plano...\n\nEm 20 a 40 segundos aparece um ícone redondo perto do "
               "relógio (setinha ^) e ele diz: \"Pronto. É só me chamar.\"")
MSG_NAO_INSTALADO = ("O Jarvis ainda não está instalado neste computador.\n\n"
                     "Rode o instalar-hey-jarvis.ps1 (botão direito > Executar com o PowerShell).")


def pasta_bin() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OpenJarvis" / "bin"


def pasta_dados() -> Path:
    return Path.home() / ".openjarvis"


def ja_aberto(nome_mutex: str = MUTEX_JARVIS) -> bool:
    """True se já existe um Jarvis rodando (o Jarvis segura esse mutex enquanto está aberto)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    k32.OpenMutexW.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenMutexW(SYNCHRONIZE, 0, nome_mutex)
    if h:
        k32.CloseHandle(h)
        return True
    return False


def aviso(texto: str, titulo: str = "", segundos: int = 8) -> None:
    """Caixa de aviso que some sozinha (MessageBoxTimeoutW); se não existir, usa a comum. O título leva a versão do .exe.
    (Agora só é usada quando o cartão novo não puder abrir: sem tkinter/Pillow ou erro.)"""
    titulo = titulo or f"Jarvis v{APP_VERSAO}"
    u32 = ctypes.WinDLL("user32")
    try:
        u32.MessageBoxTimeoutW(None, texto, titulo, 0x40, 0, segundos * 1000)  # 0x40 = ícone de informação
    except AttributeError:
        u32.MessageBoxW(None, texto, titulo, 0x40)


# O PyInstaller deixa estas variáveis apontando para a pasta temporária DESTE .exe (que some quando ele termina). Quem herda TCL_LIBRARY/TK_LIBRARY
# velhos não acha o Tcl: 05/12 e 18/12 o Jarvis abriu sem o indicador na tela ("Can't find a usable init.tcl ... _MEI...").
VARIAVEIS_DO_PYINSTALLER = ("TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "_MEIPASS2")


def ambiente_limpo(env: dict | None = None) -> dict:
    """Cópia do ambiente SEM as variáveis do PyInstaller (_PYI_*, _MEIPASS2, TCL_LIBRARY, TK_LIBRARY, TCLLIBPATH)."""
    base = dict(os.environ if env is None else env)
    for k in list(base):
        if k.upper() in VARIAVEIS_DO_PYINSTALLER or k.upper().startswith("_PYI_"):
            base.pop(k, None)
    return base


def iniciar(vbs: Path) -> None:
    """Roda o lançador oculto do Jarvis (sem janela), com o ambiente limpo das variáveis do PyInstaller."""
    wscript = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "wscript.exe"
    subprocess.Popen([str(wscript), str(vbs)], creationflags=CREATE_NO_WINDOW, close_fds=True, env=ambiente_limpo())


# ------------------------------------------------------------------ jogo / tela cheia: nada de janela
def _nomes_de_processos() -> set:
    try:
        import psutil  # type: ignore[import-not-found]
        return {(p.info.get("name") or "").lower().removesuffix(".exe") for p in psutil.process_iter(["name"])}
    except Exception:  # noqa: BLE001
        return set()


def _tela_cheia_ou_ocupada() -> bool:
    """QUNS_BUSY / D3D_FULL_SCREEN / PRESENTATION_MODE (algo ocupa a tela)."""
    try:
        q = ctypes.c_int()
        if ctypes.WinDLL("shell32").SHQueryUserNotificationState(ctypes.byref(q)) == 0:
            return q.value in (2, 3, 4)
    except Exception:  # noqa: BLE001
        pass
    return False


def _modo_jogo_ligado() -> bool:
    arq = pasta_dados() / "jarvis-modo-jogo.json"
    try:
        d = json.loads(arq.read_text("utf-8-sig"))
        return bool(isinstance(d, dict) and d.get("ligado") is True and time.time() - arq.stat().st_mtime <= MODO_JOGO_VALIDADE_S)
    except Exception:  # noqa: BLE001
        return False


def jogos_conhecidos() -> set:
    try:
        d = json.loads((pasta_dados() / "jarvis-jogos.json").read_text("utf-8-sig"))
        extra = {str(k).lower().removesuffix(".exe") for k in d} if isinstance(d, dict) else set()
    except Exception:  # noqa: BLE001
        extra = set()
    return set(JOGOS_FIXOS) | extra


def jogo_ou_tela_cheia() -> bool:
    """Há jogo (conhecido ou ensinado), modo jogo manual ou app em tela cheia? Então NENHUMA janela é aberta."""
    return bool(_nomes_de_processos() & jogos_conhecidos()) or _modo_jogo_ligado() or _tela_cheia_ou_ocupada()


# ------------------------------------------------------------------ instância
def _instancia():
    import jarvis_instancia
    return jarvis_instancia


def situacao_instancia() -> tuple[str, dict]:
    """("livre" | "saudavel" | "travado", dados do dono). Usa o mutex (ja_aberto) e o arquivo de batimento do jarvis_instancia."""
    try:
        return _instancia().situacao(mutex=ja_aberto)
    except Exception:  # noqa: BLE001
        return ("saudavel" if ja_aberto() else "livre"), {}


def decidir(sit: str, jogo: bool, par: bool = False, dono_vivo: bool = True) -> str:
    """"ja_aberto_silencioso" | "cartao_ja_aberto" | "reabrir_travado" | "abrir" (função pura).
    par=True (Jarvis.exe --par: aberto pelo atalho do Ollama): se o Jarvis já está aberto, não mostra cartão nenhum, e um Jarvis "travado" NÃO é
    morto por causa do Ollama (isso fica para o clique do Gian no Jarvis.exe; o batimento pode atrasar com a CPU lotada de jogo)."""
    if sit == "saudavel":
        return "ja_aberto_silencioso" if (jogo or par) else "cartao_ja_aberto"
    if sit == "travado":
        # --par: só deixa quieto um Jarvis que AINDA RODA (batimento atrasado). Dono morto (ficou o arquivo do último "Sair") = reabre de verdade.
        return "ja_aberto_silencioso" if (par and dono_vivo) else "reabrir_travado"
    return "abrir"


def _dono_vivo(d: dict) -> bool:
    """O processo gravado como dono do Jarvis ainda roda (e é o mesmo)? Qualquer dúvida = True (não mexe em nada)."""
    try:
        i = _instancia()
        return bool(i.processo_vivo(i._pid_de(d), d.get("criacao")))
    except Exception:  # noqa: BLE001
        return True


def descricao_dono(d: dict) -> str:
    try:
        return "Aberto às " + time.strftime("%H:%M", time.localtime(float(d["inicio"]))) + " · ícone redondo perto do relógio (^)" if d.get("inicio") else ""
    except Exception:  # noqa: BLE001
        return ""


def encerrar_anterior(d: dict) -> None:
    try:
        inst = _instancia()
        inst.encerrar_dono(d, lambda _m: None)
        inst.esperar_mutex_livre()
        inst.apagar_arquivo_de(d)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ cartões (com a caixa de aviso antiga como reserva)
def mostrar_ja_aberto(d: dict) -> str:
    try:
        import jarvis_abertura
        return jarvis_abertura.mostrar_ja_aberto(descricao_dono(d), APP_VERSAO)
    except Exception:  # noqa: BLE001
        aviso(MSG_JA_ABERTO)
        return "ok"


def mostrar_abertura(desde: float, modo_inicial: str = "abrindo") -> None:
    try:
        import jarvis_abertura
        jarvis_abertura.mostrar_abertura(pasta_dados() / "jarvis-escuta.log", desde, APP_VERSAO, modo_inicial)
    except Exception:  # noqa: BLE001
        aviso(MSG_ABRINDO)


def avisar_silencioso() -> None:
    """Com jogo/tela cheia: só um som curto (nada de janela)."""
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    t0 = time.time()
    vbs = pasta_bin() / "jarvis-escuta-oculto.vbs"
    jogo = jogo_ou_tela_cheia()
    sit, dono = situacao_instancia()
    par = "--par" in sys.argv[1:]   # aberto pelo atalho do Ollama (aplicar_par_ollama_jarvis.ps1): Ollama e Jarvis abrem juntos
    acao = decidir(sit, jogo, par, _dono_vivo(dono))
    modo_inicial = "abrindo"
    if acao == "ja_aberto_silencioso":
        if not par:
            avisar_silencioso()
        return 0
    if acao == "cartao_ja_aberto":
        if mostrar_ja_aberto(dono) != "reiniciar":
            return 0
        encerrar_anterior(dono)
        modo_inicial = "travado"
    elif acao == "reabrir_travado":
        encerrar_anterior(dono)
        modo_inicial = "travado"
    else:
        try:
            _instancia().limpar_orfaos(lambda _m: None)   # cadeia presa de um Jarvis que morreu
        except Exception:  # noqa: BLE001
            pass
    if not vbs.exists():
        aviso(MSG_NAO_INSTALADO, segundos=15)
        return 1
    try:
        iniciar(vbs)
    except OSError as exc:
        aviso(f"Não consegui abrir o Jarvis: {exc}", segundos=15)
        return 1
    if jogo:
        if not par:
            avisar_silencioso()
    else:
        mostrar_abertura(t0, modo_inicial)
    return 0


if __name__ == "__main__":
    sys.exit(main())
