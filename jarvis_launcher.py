"""Jarvis.exe: abre o Jarvis ("Hey Jarvis") em segundo plano, sem janela de terminal.

Faz a mesma coisa que o atalho "Jarvis (Hey Jarvis)" do Menu Iniciar: roda o
jarvis-escuta-oculto.vbs que o instalar-hey-jarvis.ps1 deixa em
%LOCALAPPDATA%\\OpenJarvis\\bin. Se o Jarvis já estiver aberto, só avisa (não abre outro).

Gerar o .exe:  gerar_exe_launcher.ps1
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

APP_VERSAO = "1.0.0"   # maior.menor.correção; aumente a cada .exe novo (gerar_exe_launcher.ps1 recusa número repetido)
MUTEX_JARVIS = "Global\\JarvisEscutaOpenJarvis"  # o mesmo que o jarvis_escuta.py cria ao abrir
SYNCHRONIZE = 0x00100000
CREATE_NO_WINDOW = 0x08000000

MSG_JA_ABERTO = ("O Jarvis já está aberto.\n\nProcure o ícone redondo perto do relógio (clique na setinha ^). "
                 "Clique com o botão direito nele para pausar, trocar a voz ou sair.\n\n"
                 "Para falar com ele, diga: Hey Jarvis.")
MSG_ABRINDO = ("Abrindo o Jarvis em segundo plano...\n\nEm 20 a 40 segundos aparece um ícone redondo perto do "
               "relógio (setinha ^) e ele diz: \"Pronto. É só me chamar.\"")
MSG_NAO_INSTALADO = ("O Jarvis ainda não está instalado neste computador.\n\n"
                     "Rode o instalar-hey-jarvis.ps1 (botão direito > Executar com o PowerShell).")


def pasta_bin() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OpenJarvis" / "bin"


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
    """Caixa de aviso que some sozinha (MessageBoxTimeoutW); se não existir, usa a comum. O título leva a versão do .exe."""
    titulo = titulo or f"Jarvis v{APP_VERSAO}"
    u32 = ctypes.WinDLL("user32")
    try:
        u32.MessageBoxTimeoutW(None, texto, titulo, 0x40, 0, segundos * 1000)  # 0x40 = ícone de informação
    except AttributeError:
        u32.MessageBoxW(None, texto, titulo, 0x40)


def iniciar(vbs: Path) -> None:
    """Roda o lançador oculto do Jarvis (sem janela)."""
    wscript = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "wscript.exe"
    subprocess.Popen([str(wscript), str(vbs)], creationflags=CREATE_NO_WINDOW, close_fds=True)


def main() -> int:
    vbs = pasta_bin() / "jarvis-escuta-oculto.vbs"
    if ja_aberto():
        aviso(MSG_JA_ABERTO)
        return 0
    if not vbs.exists():
        aviso(MSG_NAO_INSTALADO, segundos=15)
        return 1
    try:
        iniciar(vbs)
    except OSError as exc:
        aviso(f"Não consegui abrir o Jarvis: {exc}", segundos=15)
        return 1
    aviso(MSG_ABRINDO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
