"""Ícone da bandeja do Jarvis com um menu que não trava (21/12).

Queixa do Gian: "o menu às vezes abre para baixo, escondido, e preciso clicar fora e abrir de novo para poder fechar o Jarvis; com jogo pesado
tenho que fechar tudo". Causas no pystray 0.19.5 (Windows) e o que muda aqui:
1. `update_menu()` destruía o menu (DestroyMenu) em QUALQUER thread, inclusive enquanto ele estava aberto: o Jarvis chama isso a cada mudança de
   estado (ouvindo/pensando/falando). Agora o menu é refeito SÓ ao abrir e `update_menu()` não faz nada.
2. O pystray dava o primeiro plano a uma janela (SetForegroundWindow(_hwnd)) mas abria o menu com OUTRA janela como dona (_menu_hwnd): sem o
   primeiro plano na dona o clique fora não fecha o menu. Agora é a mesma janela (a do menu, _menu_hwnd, e NÃO a _hwnd: esta responde 0 a toda
   mensagem desconhecida e, em primeiro plano, deixava o menu sem texto no Windows 11 atual), e depois do menu se manda WM_NULL (KB135788).
3. O menu abria no ponto do cursor (em cima da barra de tarefas) e o Windows o empurrava para cima ou para baixo. Agora o ponto é limitado à área
   útil do monitor do cursor (sem a barra de tarefas) e o menu sobe a partir dali.
4. O clique ESQUERDO no ícone também abre o menu (antes não fazia nada).
5. A escolha do item roda em outra thread: o laço de mensagens do ícone nunca fica preso (um "Sair" que fecha o Ollama leva alguns segundos).
Sem o pystray do Windows (ou se a versão mudar), `criar_icone` devolve o ícone normal do pystray.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
TPM_RIGHTALIGN = 0x0008
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
FLAGS_MENU = TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON
MONITOR_DEFAULTTONEAREST = 2
MARGEM_PX = 4
INTERVALO_REABRIR_S = 0.35   # depois de fechar, um novo clique no ícone dentro deste tempo é o MESMO clique que fechou o menu


def ponto_do_menu(cx: int, cy: int, area: tuple, margem: int = MARGEM_PX) -> tuple[int, int]:
    """Ponto onde o menu "ancora" (canto inferior direito dele, por TPM_RIGHTALIGN|TPM_BOTTOMALIGN): o do cursor, limitado à área útil
    (esquerda, topo, direita, base) do monitor. Com a barra de tarefas embaixo o menu sobe a partir de cima dela."""
    esq, topo, dir_, base = area
    return max(esq + margem, min(cx, dir_ - margem)), max(topo + margem, min(cy, base - margem))


class _Api:
    """user32 com protótipos explícitos (64 bits: handles são ponteiros). Troque em testes."""

    def __init__(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.TrackPopupMenuEx.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        u.TrackPopupMenuEx.restype = wintypes.UINT
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromPoint.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        u.GetMonitorInfoW.restype = wintypes.BOOL
        self.u = u

    def cursor(self) -> tuple[int, int]:
        p = wintypes.POINT()
        self.u.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def area_util(self, x: int, y: int) -> tuple:
        """Área útil (sem a barra de tarefas) do monitor que contém o ponto; (0, 0, 0, 0) se o Windows não responder."""
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        try:
            mon = self.u.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONEAREST)
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if mon and self.u.GetMonitorInfoW(mon, ctypes.byref(info)):
                w = info.rcWork
                return (w.left, w.top, w.right, w.bottom)
        except Exception:  # noqa: BLE001
            pass
        return (0, 0, 0, 0)

    def mostrar(self, hmenu, dono, x: int, y: int) -> int:
        return int(self.u.TrackPopupMenuEx(hmenu, FLAGS_MENU, x, y, dono, None))

    def primeiro_plano(self, hwnd) -> None:
        self.u.SetForegroundWindow(hwnd)

    def postar_nulo(self, hwnd) -> None:
        self.u.PostMessageW(hwnd, WM_NULL, 0, 0)


try:
    from pystray import _win32 as _pw   # type: ignore[import-not-found]

    _BASE = _pw.Icon
except Exception:  # noqa: BLE001 (Linux/macOS, ou pystray de outra versão)
    _BASE = None


if _BASE is not None:

    class IconeJarvis(_BASE):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self._api = _Api()
            self._menu_handle = None   # (o pystray só cria isto em _update_menu; sem esta linha, fechar o ícone sem nunca ter aberto o menu dava AttributeError)
            self._menu_aberto = False
            self._trava_menu = threading.Lock()
            self.menus_abertos = 0
            self._fechou_em = float("-inf")     # quando o último menu fechou (time.monotonic): o clique que fecha o menu não pode reabri-lo
            self.registrar = None        # função(texto) para o log do Jarvis; só o TIPO do erro vai para lá (nada de texto de conversa)
            self.acao_sair = None        # ação do menu de emergência (se o menu normal não puder ser montado)

        def update_menu(self) -> None:
            """Não refaz o menu aqui: ele é refeito ao ser aberto (ver o motivo no topo do arquivo)."""
            return None

        def _on_notify(self, wparam, lparam):
            if lparam in (WM_RBUTTONUP, WM_LBUTTONUP) and self.menu is not None:
                self._mostrar_menu()
                return None
            return super()._on_notify(wparam, lparam)

        def _registrar_log(self, texto: str) -> None:
            try:
                if self.registrar is not None:
                    self.registrar(texto)
            except Exception:  # noqa: BLE001
                pass

        def _preparar_menu(self) -> bool:
            """Refaz o menu de agora. Se algum texto/marca do menu levantar erro, registra o tipo e abre um menu de emergência só com "Sair"
            (antes o menu simplesmente não abria, sem nenhum aviso: igual à queixa "clico e não abre")."""
            try:
                _BASE._update_menu(self)
                return bool(self._menu_handle)
            except Exception as exc:  # noqa: BLE001
                self._menu_handle = None   # o anterior já foi destruído pelo _update_menu
                self._registrar_log(f"Menu da bandeja: não consegui montar o menu normal ({type(exc).__name__}); abrindo o de emergência.")
            if self.acao_sair is None:
                return False
            original = self.menu
            try:
                import pystray

                self.menu = pystray.Menu(pystray.MenuItem("Sair (fecha o Jarvis e o Ollama)", self.acao_sair))
                _BASE._update_menu(self)
                return bool(self._menu_handle)
            except Exception as exc:  # noqa: BLE001
                self._menu_handle = None
                self._registrar_log(f"Menu da bandeja: nem o menu de emergência abriu ({type(exc).__name__}).")
                return False
            finally:
                self.menu = original

        def _mostrar_menu(self) -> int:
            """Abre o menu e devolve o índice escolhido (0 = nenhum). Nunca levanta exceção."""
            if time.monotonic() - self._fechou_em < INTERVALO_REABRIR_S:
                return 0   # o mesmo clique que fechou o menu chegando de novo ao ícone: não reabre
            if not self._trava_menu.acquire(blocking=False):
                return 0   # já tem um menu aberto (clique duplo no ícone)
            escolhido = 0
            try:
                self._menu_aberto = True
                self.menus_abertos += 1
                if not self._preparar_menu():
                    return 0
                hmenu, descritores = self._menu_handle
                # A janela principal do ícone (self._hwnd) responde 0 a toda mensagem que o pystray não trata; como janela de primeiro plano do menu
                # o Windows deixava o menu SEM TEXTO (visto em 21/12). A janela do menu (_menu_hwnd) passa o resto ao Windows: dona E primeiro plano.
                hwnd = self._menu_hwnd or self._hwnd
                self._api.primeiro_plano(hwnd)
                cx, cy = self._api.cursor()
                area = self._api.area_util(cx, cy)
                x, y = ponto_do_menu(cx, cy, area) if area[2] > area[0] and area[3] > area[1] else (cx, cy)
                escolhido = self._api.mostrar(hmenu, hwnd, x, y)   # a MESMA janela que recebeu o primeiro plano é a dona do menu
                self._api.postar_nulo(hwnd)
                if escolhido > 0:
                    acao = descritores[escolhido - 1]
                    threading.Thread(target=self._executar, args=(acao,), name="jarvis-menu-acao", daemon=True).start()
            except Exception as exc:  # noqa: BLE001
                escolhido = 0
                self._registrar_log(f"Menu da bandeja: erro ao abrir/escolher ({type(exc).__name__}).")
            finally:
                self._menu_aberto = False
                self._fechou_em = time.monotonic()
                self._trava_menu.release()
            return escolhido

        def _executar(self, acao) -> None:
            try:
                acao(self)
            except Exception as exc:  # noqa: BLE001 (um erro numa ação do menu não derruba o ícone)
                self._registrar_log(f"Menu da bandeja: a ação escolhida falhou ({type(exc).__name__}).")


def criar_icone(pystray, nome: str, imagem, titulo: str, menu, registrar=None, acao_sair=None):
    """O ícone do Jarvis (com o menu corrigido) ou, se não der, o ícone normal do pystray."""
    if _BASE is not None and getattr(pystray, "Icon", None) is _BASE:
        icone = IconeJarvis(nome, imagem, titulo, menu)
        icone.registrar = registrar
        icone.acao_sair = acao_sair
        return icone
    return pystray.Icon(nome, imagem, titulo, menu)
