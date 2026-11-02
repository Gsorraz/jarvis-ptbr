"""Roda testes_jarvis.py SEM janela, SEM áudio/microfone, SEM teclas/mouse e SEM abrir programas.

Bloqueia as primitivas perigosas antes de importar o Jarvis. Cada tentativa bloqueada vira um registro
("BLOQUEADO") e NÃO é executada. Uma verificação que dependia de uma dessas chamadas real vai falhar,
e isso aparece no relatório (não é escondido).

Uso:  <OpenJarvis>\\Scripts\\python.exe -I -B testes\\rodar_jarvis_seguro.py
"""

from __future__ import annotations

import ctypes
import os
import runpy
import subprocess
import sys
import tempfile
import time
import tkinter
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
BLOQUEIOS: list[str] = []


def bloqueia(nome: str):
    def _f(*a, **k):
        BLOQUEIOS.append(f"{nome} {str(a)[:100]}")
        raise OSError(f"bloqueado pelo tester: {nome}")
    return _f


# ---- áudio: nenhum stream, nenhuma reprodução
import sounddevice as sd  # noqa: E402

sd.play = bloqueia("sounddevice.play")
sd.InputStream = bloqueia("sounddevice.InputStream")  # o teste troca por um falso quando precisa

# ---- processos: só leitura passa
_popen_real, _run_real = subprocess.Popen, subprocess.run


def _permitido(args) -> bool:
    """nvidia-smi (leitura de GPU) e powershell só para LISTAR o Menu Iniciar (Get-StartApps: não abre nada)."""
    prog = args[0] if isinstance(args, (list, tuple)) and args else args
    nome = Path(str(prog)).name.lower().removesuffix(".exe")
    if nome == "nvidia-smi":
        return True
    texto = " ".join(map(str, args)) if isinstance(args, (list, tuple)) else str(args)
    return nome == "powershell" and "Get-StartApps" in texto and "Start-Process" not in texto


def _popen_guard(args, *a, **k):
    if _permitido(args):
        return _popen_real(args, *a, **k)
    return bloqueia(f"subprocess.Popen{args if isinstance(args, list) else [args]}"[:110])()


def _run_guard(args, *a, **k):
    if _permitido(args):
        return _run_real(args, *a, **k)
    return bloqueia(f"subprocess.run{args if isinstance(args, list) else [args]}"[:110])()


subprocess.Popen = _popen_guard
subprocess.run = _run_guard
os.startfile = bloqueia("os.startfile")  # type: ignore[attr-defined]
os.system = bloqueia("os.system")
webbrowser.open = bloqueia("webbrowser.open")  # type: ignore[assignment]

# ---- teclado / mouse / janelas do user32: viram stubs que devolvem 0 e registram
BLOQ_U32 = {"keybd_event", "mouse_event", "SetCursorPos", "SendInput", "SetForegroundWindow", "ShowWindow",
            "ShowWindowAsync", "SetWindowPos", "BringWindowToTop", "PostMessageW", "SendMessageW",
            "SetWindowLongW", "SetWindowLongPtrW", "SetLayeredWindowAttributes", "CreateWindowExW",
            "DestroyWindow", "SetCursor", "ClipCursor"}


class _Stub:
    def __init__(self, nome: str):
        self._nome = nome

    def __call__(self, *a, **k):
        BLOQUEIOS.append(f"user32.{self._nome}")
        return 0


class _User32:
    def __init__(self, real):
        self._real = real

    def __getattr__(self, nome):
        if nome in BLOQ_U32:
            return _Stub(nome)
        return getattr(self._real, nome)


_WinDLL_real = ctypes.WinDLL  # type: ignore[attr-defined]


def _WinDLL_guard(nome, *a, **k):
    real = _WinDLL_real(nome, *a, **k)
    return _User32(real) if str(nome).lower().removesuffix(".dll") == "user32" else real


ctypes.WinDLL = _WinDLL_guard  # type: ignore[attr-defined]

# ---- janela Tk (HUD): não cria nada
tkinter.Tk = bloqueia("tkinter.Tk")  # type: ignore[misc,assignment]

# ---- config isoladas: log do STT vai para pasta temporária, HUD desligado
os.environ["JARVIS_LOG"] = str(Path(tempfile.gettempdir()) / "jarvis_teste_stt_log.txt")
os.environ["JARVIS_HUD"] = "0"

sys.path.insert(0, str(RAIZ))
caminho = RAIZ / "testes_jarvis.py"
sys.argv = [str(caminho)]
print(">>> testes_jarvis.py (sem janela, sem áudio, sem teclas/mouse, sem abrir programas)", flush=True)
inicio = time.time()
codigo = 0
try:
    runpy.run_path(str(caminho), run_name="__main__")
except SystemExit as exc:
    codigo = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
except BaseException as exc:  # noqa: BLE001 - queremos ver o erro e o tempo
    codigo = 99
    print(f"ERRO FATAL no teste: {type(exc).__name__}: {exc}", flush=True)
finally:
    print(f"tempo: {time.time() - inicio:.1f}s  bloqueios: {len(BLOQUEIOS)}", flush=True)
    for b in BLOQUEIOS[:40]:
        print(f"  BLOQUEADO {b}", flush=True)
sys.exit(codigo)
