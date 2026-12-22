"""Pop-up do Jarvis: anéis azuis girando com "J.A.R.V.I.S" no centro.

Aparece no canto da tela quando ele está ouvindo, pensando ou falando (quando
fala, barras em volta dos anéis seguem o volume da voz) e some quando volta a
aguardar.

Feito para quem joga em tela cheia:
  - nasce SEM foco (WS_EX_NOACTIVATE) e sem aceitar clique (click-through),
    então não tira o jogo da frente;
  - se o Windows disser que há um app em tela cheia / apresentação, ele não
    aparece (JARVIS_HUD_SEMPRE=1 ignora isso);
  - JARVIS_HUD=0 desliga; também dá para desligar pelo ícone da bandeja.
"""

from __future__ import annotations

import ctypes
import io
import json
import shutil
import math
import os
import threading
import time
from pathlib import Path

TAM = 220                     # janela quadrada, em pixels
CHAVE = "#ff00ff"             # cor que o Windows trata como transparente
FUNDO = "#031026"
ATIVOS = {"ouvindo", "pensando", "falando"}
COR = {"ouvindo": "#2db8ff", "pensando": "#ffb02e", "falando": "#35f0ff"}
PASSO_ENV = 0.03              # segundos por amostra do envelope de voz

# ---- indicador pequeno, SEMPRE por cima (pedido do Gian: "quando estiver jogando não sei se ele está me ouvindo")
ARQ_INDICADOR = Path.home() / ".openjarvis" / "jarvis-indicador.json"
CANTOS = ("sup-dir", "sup-esq", "inf-dir", "inf-esq")
NOMES_CANTO = {"sup-dir": "canto superior direito", "sup-esq": "canto superior esquerdo",
               "inf-dir": "canto inferior direito", "inf-esq": "canto inferior esquerdo"}
TAMANHOS = {"pequeno": 30, "medio": 42, "grande": 60}
# modo: "sempre" = fixo na tela | "jogo" = só aparece enquanto Helldivers 2 / Rainbow Six estão abertos (padrão: no desktop ele
# ficava fixo e atrapalhava) | "nunca". O canto padrão é o inferior esquerdo (o superior direito cobria os botões das janelas).
MODOS_INDICADOR = ("sempre", "jogo", "nunca")
NOMES_MODO_IND = {"sempre": "Sempre visível", "jogo": "Só com jogo aberto", "nunca": "Nunca"}
PADRAO_INDICADOR = {"modo": "jogo", "canto": "inf-esq", "tamanho": "medio"}
COR_IND = {"verde": "#2ee66b", "azul": "#2db8ff", "ambar": "#ffb02e", "ciano": "#35f0ff", "cinza": "#8793a0",
           "vermelho": "#ff4b4b", "branco": "#ffffff"}


def carregar_indicador(arquivo: Path | None = None) -> dict:
    """Preferências do indicador (arquivo ausente/quebrado = padrão). JARVIS_INDICADOR=0 desliga."""
    cfg = dict(PADRAO_INDICADOR)
    try:
        dados = json.loads((arquivo or ARQ_INDICADOR).read_text("utf-8-sig"))
        if isinstance(dados, dict):
            if dados.get("modo") in MODOS_INDICADOR:
                cfg["modo"] = dados["modo"]
            elif isinstance(dados.get("ligado"), bool):   # arquivo da versão anterior: ligado/desligado
                cfg["modo"] = "sempre" if dados["ligado"] else "nunca"
            if dados.get("canto") in CANTOS:
                cfg["canto"] = dados["canto"]
            if dados.get("tamanho") in TAMANHOS:
                cfg["tamanho"] = dados["tamanho"]
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("JARVIS_INDICADOR") == "0":
        cfg["modo"] = "nunca"
    return cfg


def salvar_indicador(cfg: dict, arquivo: Path | None = None) -> None:
    try:
        destino = arquivo or ARQ_INDICADOR
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(cfg), encoding="utf-8")
    except OSError:
        pass


def posicao_indicador(canto: str, tam: int, largura: int, altura: int, margem: int = 14) -> tuple:
    x = margem if canto.endswith("esq") else largura - tam - margem
    y = margem if canto.startswith("sup") else altura - tam - margem - 40   # 40 px: acima da barra de tarefas
    return x, y


def visual_indicador(estado: str, sinal: str, idade_sinal: float, modo: str) -> dict:
    """O que o indicador mostra agora: {"cor", "anim", "letra"}. Função pura (os testes não abrem janela).
    anim: parado | pulso | gira | onda | cheio | barras.  letra: J = escuta por voz ("Jarvis"), H = detector ("Hey Jarvis")."""
    letra = "J" if modo == "voz" else "H"
    if estado.startswith("erro"):
        return {"cor": "vermelho", "anim": "pulso", "letra": "!"}
    if estado == "pausado":
        return {"cor": "cinza", "anim": "barras", "letra": ""}
    if estado == "carregando":
        return {"cor": "cinza", "anim": "pulso", "letra": letra}
    if estado == "falando":
        return {"cor": "ciano", "anim": "onda", "letra": letra}
    if estado == "pensando":
        return {"cor": "ambar", "anim": "gira", "letra": letra}
    if estado == "ouvindo":
        return {"cor": "azul", "anim": "pulso", "letra": letra}
    # aguardando: verde parado; e os sinais do microfone (só valem por um instante)
    if sinal == "acordou" and idade_sinal < 1.2:
        return {"cor": "azul", "anim": "cheio", "letra": letra}
    if sinal == "transcrevendo" and idade_sinal < 3.0:
        return {"cor": "ambar", "anim": "gira", "letra": letra}
    if sinal == "som" and idade_sinal < 10.0:   # a fala pode durar até 10 s antes de virar "transcrevendo"
        return {"cor": "branco", "anim": "pulso", "letra": letra}
    return {"cor": "verde", "anim": "parado", "letra": letra}


def envelope(wav: bytes, passo: float = PASSO_ENV) -> list:
    """Volume (0 a 1) da fala a cada `passo` segundos, para animar enquanto toca."""
    import soundfile as sf

    dados, taxa = sf.read(io.BytesIO(wav), dtype="float32")
    return envelope_amostras(dados, taxa, passo)


def envelope_amostras(dados, taxa: int, passo: float = PASSO_ENV) -> list:
    """Igual a envelope(), mas a partir das amostras (o que o Kokoro ONNX devolve)."""
    import numpy as np

    dados = np.asarray(dados, dtype="float32")
    if dados.ndim > 1:
        dados = dados.mean(axis=1)
    n = max(1, int(taxa * passo))
    quadros = len(dados) // n
    if quadros == 0:
        return [0.0]
    rms = np.sqrt((dados[:quadros * n].reshape(quadros, n) ** 2).mean(axis=1))
    teto = float(np.percentile(rms, 95)) or 1.0
    return [float(min(1.0, v / teto)) for v in rms]


# jogos competitivos: com um deles aberto o Jarvis não mexe em janelas sem perguntar
JOGOS_PROTEGIDOS = {"helldivers2", "rainbowsix", "rainbowsix_vulkan", "rainbowsix_dx11", "rainbowsixgame",
                    "cyberpunk2077"}   # 09/11: sem ele na lista o Jarvis segurava ~11 GB da placa de 12 GB e o Gian tinha de fechá-lo para jogar
_jogo_cache: dict = {"t": 0.0, "nome": None}

# ---- jogos que o Gian ENSINOU ("Jarvis, isso é um jogo" com o jogo na frente): guardados em jarvis-jogos.json ({"processo": "Nome"}).
# Reconhecer o jogo pelo processo faz o Jarvis entrar em modo jogo SOZINHO ao abrir (libera os ~9 GB de VRAM antes do jogo precisar),
# em vez de o Gian trocar no meio da partida e ficar com lag até a placa se recuperar (Zelda, 23/11).
ARQ_JOGOS = Path.home() / ".openjarvis" / "jarvis-jogos.json"
NAO_E_JOGO = frozenset({
    "explorer", "chrome", "msedge", "firefox", "brave", "opera", "operagx", "vivaldi", "waterfox", "iexplore", "code", "devenv", "pycharm64", "python",
    "pythonw", "py", "cmd", "powershell", "pwsh", "windowsterminal", "conhost", "taskmgr", "notepad", "notepad++", "spotify", "discord", "whatsapp",
    "telegram", "steam", "steamwebhelper", "epicgameslauncher", "battle.net", "galaxyclient", "ubisoftconnect", "upc", "eadesktop", "origin",
    "applicationframehost", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "lockapp", "claude", "teamviewer",
    "outlook", "winword", "excel", "powerpnt", "vlc", "mpv", "obs64", "jarvis", "wscript", "ollama", "ollama app", "dwm", "systemsettings",
    "mmc", "regedit", "msteams", "ms-teams", "slack", "zoom", "anydesk", "wmplayer", "video.ui", "microsoft.media.player",
    "mstsc", "ssms", "msaccess", "onenote", "acrobat", "acrord32", "idea64", "rider64", "postman", "onedrive", "thunderbird", "soffice", "7zfm",
    "filezilla", "putty", "winscp", "tailscale", "openvpn", "wireguard", "sqlservr", "teams", "gold", "managergold", "pdvgold"})


def jogos_do_usuario() -> dict:
    """{"processo": "Nome"} dos jogos ensinados (ausente/quebrado = nenhum)."""
    try:
        d = json.loads(ARQ_JOGOS.read_text("utf-8-sig"))
        if not isinstance(d, dict):
            return {}
        saida = {}
        for k, v in list(d.items())[:200]:   # teto: o arquivo é relido a cada 3 s
            proc = str(k).strip().lower().removesuffix(".exe").strip()
            if proc and proc not in NAO_E_JOGO:   # editado à mão com "explorer": nunca vale (senão o modo jogo ficaria ligado para sempre)
                saida[proc] = str(v)
        return saida
    except Exception:  # noqa: BLE001
        return {}


def _gravar_jogos(d: dict) -> bool:
    try:
        ARQ_JOGOS.parent.mkdir(parents=True, exist_ok=True)
        if ARQ_JOGOS.exists():   # arquivo ilegível não é apagado sem cópia
            try:
                json.loads(ARQ_JOGOS.read_text("utf-8-sig"))
            except Exception:  # noqa: BLE001
                shutil.copy2(ARQ_JOGOS, ARQ_JOGOS.with_suffix(".bak"))
        tmp = ARQ_JOGOS.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, ARQ_JOGOS)
        _jogo_cache.update(t=0.0, nome=None)
        return True
    except OSError:
        return False


def registrar_jogo(processo: str, nome: str = "") -> str:
    """Guarda o processo como jogo. Devolve "" se guardou, "ja" se já estava, "nao" se é programa comum (navegador, Explorer...), "erro" se não gravou."""
    proc = (processo or "").lower().removesuffix(".exe").strip()
    if not proc or proc in NAO_E_JOGO or proc in JOGOS_PROTEGIDOS:
        return "ja" if proc in JOGOS_PROTEGIDOS else "nao"
    d = jogos_do_usuario()
    if proc in d:
        return "ja"
    d[proc] = nome.strip() or proc
    return "" if _gravar_jogos(d) else "erro"


def esquecer_jogo(processo: str) -> bool:
    proc = (processo or "").lower().removesuffix(".exe").strip()
    d = jogos_do_usuario()
    if proc not in d:
        return False
    del d[proc]
    return _gravar_jogos(d)


# ---- modo jogo MANUAL ("Jarvis, modo jogo" / "Jarvis, modo normal"): vale como se um jogo estivesse aberto (o modelo e o Whisper saem da
# placa de vídeo, o agente usa o modelo leve, nada mexe em janela sem confirmar). Para jogos que o Jarvis não reconhece pelo processo.
NOME_MODO_JOGO = "Modo jogo"
ARQ_MODO_JOGO = Path.home() / ".openjarvis" / "jarvis-modo-jogo.json"
MODO_JOGO: dict = {"ligado": False}


MODO_JOGO_VALIDADE_S = 6 * 3600   # o modo manual salvo só vale se foi ligado há menos de 6 h (reabrir o Jarvis no meio da partida)


def carregar_modo_jogo(arquivo: Path | None = None, agora: float | None = None) -> bool:
    """Lê o estado salvo (ausente/quebrado = desligado) e o aplica. Fica salvo para o modo valer se o Jarvis reabrir no meio da partida,
    mas SÓ por 6 h: em 12/11 o modo ficou ligado de uma noite para o dia seguinte e o Jarvis passou o dia sem jogo nenhum com o Whisper
    pequeno, sem a IA local e chamando só por "Hey Jarvis" (parecia que ele "não ouvia"). Passou do prazo = volta ao modo normal e regrava."""
    destino = arquivo or ARQ_MODO_JOGO
    MODO_JOGO["expirou"] = False
    try:
        dados = json.loads(destino.read_text("utf-8-sig"))
        ligado = bool(isinstance(dados, dict) and dados.get("ligado") is True)
        if ligado and (agora if agora is not None else time.time()) - destino.stat().st_mtime > MODO_JOGO_VALIDADE_S:
            ligado = False
            MODO_JOGO["expirou"] = True
            try:
                destino.write_text(json.dumps({"ligado": False}), "utf-8")
            except OSError:
                pass
        MODO_JOGO["ligado"] = ligado
    except Exception:  # noqa: BLE001
        MODO_JOGO["ligado"] = False
    _jogo_cache.update(t=0.0, nome=None)
    return MODO_JOGO["ligado"]


def definir_modo_jogo(ligado: bool, arquivo: Path | None = None) -> None:
    MODO_JOGO["ligado"] = bool(ligado)
    _jogo_cache.update(t=0.0, nome=None)
    destino = arquivo or ARQ_MODO_JOGO
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps({"ligado": bool(ligado)}), "utf-8")
    except OSError:
        pass   # não salvar não derruba nada: o modo vale até o Jarvis fechar


def limpar_env_tcl(env=None) -> list:
    """TCL_LIBRARY / TK_LIBRARY que apontam para uma pasta que não existe mais são removidos (devolve os nomes removidos).
    21/12 (log de 05/12 e 18/12): "HUD desativado: Can't find a usable init.tcl ... _MEI...\\_tcl_data": o Jarvis.exe (PyInstaller) deixa essas variáveis
    apontando para a pasta temporária DELE, que some quando o launcher termina; o Jarvis herdava a variável e o Tk não achava o Tcl (sem indicador na
    tela naquela partida). Sem a variável o Python acha o Tcl sozinho."""
    env = os.environ if env is None else env
    tirados = []
    for nome in ("TCL_LIBRARY", "TK_LIBRARY"):
        valor = env.get(nome)
        if valor and not os.path.isdir(valor):
            env.pop(nome, None)
            tirados.append(nome)
    return tirados


def jogo_detectado() -> str | None:
    """Só o jogo de verdade (processo em execução), sem contar o modo manual."""
    return _jogo_por_processo()


def jogo_aberto() -> str | None:
    """Nome do jogo rodando agora, ou "Modo jogo" se o Gian o ligou à mão, ou None."""
    if MODO_JOGO["ligado"]:
        return NOME_MODO_JOGO
    return _jogo_por_processo()


def _jogo_por_processo() -> str | None:
    """Nome do jogo rodando agora (Helldivers 2, Rainbow Six, Cyberpunk 2077...) ou None. Cache de 3 s."""
    agora = time.time()
    if agora - _jogo_cache["t"] < 3.0:
        return _jogo_cache["nome"]
    nome = None
    try:
        import psutil

        extras = {x.strip().lower() for x in os.environ.get("JARVIS_JOGOS", "").split(",") if x.strip()}
        ensinados = jogos_do_usuario()
        procurados = JOGOS_PROTEGIDOS | extras | set(ensinados)
        for p in psutil.process_iter(["name"]):
            try:
                n = (p.info["name"] or "").lower().removesuffix(".exe")
            except psutil.Error:
                continue
            if n in procurados:
                nome = {"helldivers2": "Helldivers 2", "cyberpunk2077": "Cyberpunk 2077"}.get(n) or ensinados.get(n) or ("Rainbow Six" if n.startswith("rainbowsix") else n)
                break
    except Exception:
        pass
    _jogo_cache.update(t=agora, nome=nome)
    return nome


def _app_em_tela_cheia() -> bool:
    """Jogo competitivo rodando, ou QUNS_BUSY / D3D_FULL_SCREEN / PRESENTATION_MODE (algo ocupa a tela)."""
    if jogo_aberto():
        return True
    try:
        q = ctypes.c_int()
        if ctypes.WinDLL("shell32").SHQueryUserNotificationState(ctypes.byref(q)) == 0:
            return q.value in (2, 3, 4)
    except Exception:
        pass
    return False


class Hud:
    def __init__(self, ativo: bool = True) -> None:
        self.habilitado = ativo
        self.estado = "carregando"
        self._env: tuple | None = None   # (envelope, instante em que a fala começou)
        self._nivel = 0.0
        self._ultimo_ativo = 0.0
        self._visivel = False
        self._hwnd = None
        self._thread = None
        self.ind = carregar_indicador()          # indicador pequeno sempre por cima (independente dos anéis grandes)
        self.modo = "voz"                        # "voz" = chamado só por "Jarvis" | "detector" = "Hey Jarvis"
        self._sinal = ("", 0.0)                  # último sinal do microfone ("som", "transcrevendo", "acordou") e a hora
        self._ind_hwnd = None
        self._ind_visivel = False
        self._ind_geo = None
        self._ind_topo = 0.0
        if ativo or self.ind["modo"] != "nunca":  # com JARVIS_HUD=0 e indicador desligado nem cria a janela
            self._iniciar()

    def _iniciar(self) -> None:
        if self._thread is None and os.name == "nt":
            self._thread = threading.Thread(target=self._executar, name="jarvis-hud", daemon=True)
            self._thread.start()

    # ---- chamado pelo resto do Jarvis (qualquer thread)
    def set(self, estado: str) -> None:
        self.estado = estado
        if estado in ATIVOS:
            self._ultimo_ativo = time.time()
        if estado != "falando":
            self._env = None

    def falando(self, env: list) -> None:
        self._env = (env, time.time() + 0.05)

    def alternar(self) -> None:
        self.habilitado = not self.habilitado
        if self.habilitado:
            self._iniciar()

    def sinal(self, nome: str) -> None:
        """Sinais do microfone para o indicador (qualquer thread)."""
        self._sinal = (nome, time.time())

    def configurar_indicador(self, **mudancas) -> dict:
        """modo=..., canto=..., tamanho=...: vale na hora e fica gravado."""
        cfg = dict(self.ind)
        for k, v in mudancas.items():
            if (k == "modo" and v in MODOS_INDICADOR) or (k == "canto" and v in CANTOS) or (k == "tamanho" and v in TAMANHOS):
                cfg[k] = v
        self.ind = cfg
        salvar_indicador(cfg)
        if cfg["modo"] != "nunca":
            self._iniciar()
        return cfg

    # ---- thread do Tk
    @staticmethod
    def _foco_atual() -> int:
        u = ctypes.WinDLL("user32")
        u.GetForegroundWindow.restype = ctypes.c_void_p
        return int(u.GetForegroundWindow() or 0)

    @staticmethod
    def _devolver_foco(previo: int) -> bool:
        """Criar uma janela do Tk dá o foco a ela por um instante (medido: ~2 s se ninguém o devolve). Aqui o foco volta
        para a janela de antes, se o Windows o deu a uma janela DESTE processo. True = precisou devolver."""
        if not previo:
            return False
        u = ctypes.WinDLL("user32")
        u.GetForegroundWindow.restype = ctypes.c_void_p
        u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.IsWindow.argtypes = [ctypes.c_void_p]
        u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        devolveu = False
        for _ in range(8):
            atual = u.GetForegroundWindow()
            pid = ctypes.c_ulong()
            if atual:
                u.GetWindowThreadProcessId(atual, ctypes.byref(pid))
            if atual and pid.value == os.getpid() and u.IsWindow(previo):
                u.SetForegroundWindow(previo)
                devolveu = True
            elif devolveu:
                break
            time.sleep(0.05)
        return devolveu

    def _executar(self) -> None:
        # Nunca cria janela com Helldivers 2 / Rainbow Six abertos: criar janela tira o foco do jogo. Espera o jogo fechar
        # (o indicador aparece depois; se o Jarvis subiu antes do jogo, ele já está na tela).
        avisou = False
        livres = 0
        while livres < 2:   # duas leituras seguidas SEM jogo, 3,2 s entre elas (jogo_aberto() guarda o resultado por 3 s)
            if jogo_aberto():
                livres = 0
                if not avisou:
                    print("HUD/indicador: jogo aberto; só crio as janelas depois que ele fechar.", flush=True)
                    avisou = True
                time.sleep(5)
            else:
                livres += 1
                time.sleep(3.2)
        previo = self._foco_atual()
        try:
            import tkinter as tk

            limpar_env_tcl()   # (antes de criar o Tk: veja o motivo na função)
            root = tk.Tk()
            root.withdraw()
            # "-disabled" ANTES de a janela ser criada de verdade: o Windows não ativa janela desabilitada. Sem isso o
            # update_idletasks() abaixo dava o foco à janela "tk" por um instante (medido) e tirava o jogo da frente.
            # (o clique já passa direto: WS_EX_TRANSPARENT em _sem_foco)
            root.attributes("-disabled", True)
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-transparentcolor", CHAVE)
            root.attributes("-alpha", 0.96)
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"{TAM}x{TAM}+{sw - TAM - 24}+{sh - TAM - 70}")
            self._pos_hud = (sw - TAM - 24, sh - TAM - 70)
            canvas = tk.Canvas(root, width=TAM, height=TAM, bg=CHAVE, highlightthickness=0)
            canvas.pack()
            root.update_idletasks()
            self._hwnd = self._sem_foco(root.winfo_id())
            self._mostrar(False)
        except Exception as exc:
            print(f"HUD desativado: {exc}", flush=True)
            self._devolver_foco(previo)
            return
        ind = ind_cv = None
        try:
            ind = tk.Toplevel(root)
            ind.withdraw()   # escondida e desabilitada ANTES de existir de verdade: nasce sem pegar o foco do jogo
            ind.attributes("-disabled", True)
            ind.overrideredirect(True)
            ind.attributes("-topmost", True)
            ind.attributes("-transparentcolor", CHAVE)
            ind.attributes("-alpha", 0.93)
            ind_cv = tk.Canvas(ind, width=10, height=10, bg=CHAVE, highlightthickness=0)
            ind_cv.pack()
            ind.update_idletasks()
            self._ind_hwnd = self._sem_foco(ind.winfo_id())
        except Exception as exc:
            print(f"Indicador desativado: {exc}", flush=True)
            ind = None
        self._devolver_foco(previo)   # as janelas existem agora; o foco volta para o que o Gian estava usando

        def quadro() -> None:
            try:
                if ind is not None:
                    self._quadro_indicador(ind, ind_cv)
                querer = self.habilitado and (
                    self.estado in ATIVOS or time.time() - self._ultimo_ativo < 0.8)
                if querer and os.environ.get("JARVIS_HUD_SEMPRE") != "1" and _app_em_tela_cheia():
                    querer = False
                if querer != self._visivel:
                    self._mostrar(querer)
                if self._visivel:
                    self._desenhar(canvas, time.time())
                root.after(33 if (self._visivel or self._ind_visivel) else 150, quadro)
            except Exception as exc:
                print(f"HUD: erro num quadro ({exc}); tentando de novo.", flush=True)
                root.after(500, quadro)

        quadro()
        root.mainloop()

    def _quadro_indicador(self, ind, cv) -> None:
        cfg = self.ind
        tam = TAMANHOS[cfg["tamanho"]]
        sw, sh = ind.winfo_screenwidth(), ind.winfo_screenheight()
        geo = (cfg["canto"], tam, sw, sh)
        if geo != self._ind_geo:
            x, y = posicao_indicador(cfg["canto"], tam, sw, sh)
            ind.geometry(f"{tam}x{tam}+{x}+{y}")
            cv.config(width=tam, height=tam)
            self._posicionar(self._ind_hwnd, x, y, tam)   # o Tk só aplica geometry ao mapear; aqui mostro pelo Windows (medido: ia para 0,0)
            self._ind_geo = geo
        # "jogo": a janela JÁ existe (criada quando o HUD sobe, escondida) e só é mostrada quando um jogo abre: mostrar uma janela
        # sem ativar não é criar janela. Criar janela com jogo aberto a gente nunca faz: _executar espera o jogo fechar antes
        # de criar qualquer uma (vale também se o modo mudar pela bandeja no meio da partida).
        querer = cfg["modo"] == "sempre" or (cfg["modo"] == "jogo" and bool(jogo_aberto()))
        if querer != self._ind_visivel:
            self._mostrar_indicador(querer)
        if not self._ind_visivel:
            return
        agora = time.time()
        if agora - self._ind_topo > 2.0:   # por cima de tudo, sempre: reafirma a cada 2 s (sem foco, sem mexer na posição)
            self._ind_topo = agora
            u = ctypes.WinDLL("user32")
            u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            u.SetWindowPos(self._ind_hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        nome, hora = self._sinal
        visual = visual_indicador(self.estado, nome, agora - hora, self.modo)
        self._desenhar_indicador(cv, agora, tam, visual)

    @staticmethod
    def _posicionar(hwnd, x: int, y: int, tam: int) -> None:
        """Move/redimensiona sem ativar (e por cima de tudo)."""
        u = ctypes.WinDLL("user32")
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, y, tam, tam, 0x0010)   # SWP_NOACTIVATE

    def _mostrar_indicador(self, sim: bool) -> None:
        u = ctypes.WinDLL("user32")
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        if sim:
            u.SetWindowPos(self._ind_hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            u.ShowWindow(self._ind_hwnd, 4)   # SW_SHOWNOACTIVATE
        else:
            u.ShowWindow(self._ind_hwnd, 0)
        self._ind_visivel = sim

    def _desenhar_indicador(self, cv, t: float, tam: int, v: dict) -> None:
        cor = COR_IND[v["cor"]]
        c = tam / 2
        cv.delete("all")
        cv.create_oval(1, 1, tam - 1, tam - 1, fill=FUNDO, outline="#0e3a5c", width=1)
        anim = v["anim"]
        if anim == "pulso":
            f = 0.5 + 0.5 * math.sin(t * 6)
            ext = 3 + 3 * f
            cv.create_oval(ext, ext, tam - ext, tam - ext, outline=cor, width=2 + int(f * 2))
        elif anim == "gira":
            cv.create_oval(4, 4, tam - 4, tam - 4, outline="#1d4a6a", width=2)
            cv.create_arc(4, 4, tam - 4, tam - 4, start=(t * 260) % 360, extent=110, style="arc", outline=cor, width=4)
        elif anim == "onda":
            for k, base in enumerate((0.22, 0.34, 0.46)):
                f = 0.5 + 0.5 * math.sin(t * 9 - k * 1.2)
                r = tam * (base + 0.06 * f)
                cv.create_oval(c - r, c - r, c + r, c + r, outline=cor, width=2)
        elif anim == "cheio":
            cv.create_oval(3, 3, tam - 3, tam - 3, fill=cor, outline="#ffffff", width=2)
        elif anim == "barras":
            for dx in (-tam * 0.12, tam * 0.12):
                cv.create_rectangle(c + dx - 3, c - tam * 0.2, c + dx + 3, c + tam * 0.2, fill=cor, outline="")
        else:  # parado: aro firme
            cv.create_oval(4, 4, tam - 4, tam - 4, outline=cor, width=3)
        if v["letra"]:
            escuro = v["anim"] == "cheio"
            cv.create_text(c, c, text=v["letra"], fill="#031026" if escuro else cor,
                           font=("Segoe UI", max(8, int(tam * 0.36)), "bold"))

    def _sem_foco(self, winfo_id: int):
        """Janela que não recebe foco, não aparece no Alt+Tab e deixa o clique passar."""
        u = ctypes.WinDLL("user32")
        u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u.GetAncestor.restype = ctypes.c_void_p
        u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        hwnd = u.GetAncestor(winfo_id, 2) or winfo_id  # GA_ROOT
        estilo = u.GetWindowLongPtrW(hwnd, -20)        # GWL_EXSTYLE
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        u.SetWindowLongPtrW(hwnd, -20, estilo | 0x80000 | 0x20 | 0x80 | 0x08000000)
        return hwnd

    def _mostrar(self, sim: bool) -> None:
        u = ctypes.WinDLL("user32")
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        if sim:
            # HWND_TOPMOST, na posição certa (o Tk só a aplica ao mapear, e aqui mostro pelo Windows), sem ativar
            x, y = getattr(self, "_pos_hud", (0, 0))
            u.SetWindowPos(self._hwnd, ctypes.c_void_p(-1), x, y, TAM, TAM, 0x0010 | 0x0040)
            u.ShowWindow(self._hwnd, 4)  # SW_SHOWNOACTIVATE
        else:
            u.ShowWindow(self._hwnd, 0)
        self._visivel = sim

    def _desenhar(self, cv, t: float) -> None:
        cor = COR.get(self.estado, COR["falando"])
        cx = cy = TAM / 2
        if self.estado == "falando" and self._env:
            env, t0 = self._env
            i = int((t - t0) / PASSO_ENV)
            alvo = env[i] if 0 <= i < len(env) else 0.0
        elif self.estado == "ouvindo":
            alvo = 0.35 + 0.25 * math.sin(t * 4)
        else:
            alvo = 0.20 + 0.10 * math.sin(t * 6)
        self._nivel += (alvo - self._nivel) * 0.55
        n = self._nivel
        rapido = 2.2 if self.estado == "pensando" else 1.0

        def r(x: float) -> float:
            return x * TAM

        def anel(raio, **kw):
            cv.create_oval(cx - raio, cy - raio, cx + raio, cy + raio, **kw)

        def arco(raio, ini, ext, **kw):
            cv.create_arc(cx - raio, cy - raio, cx + raio, cy + raio, start=ini, extent=ext,
                          style="arc", **kw)

        cv.delete("all")
        anel(r(0.495), fill=FUNDO, outline="")
        anel(r(0.47), outline="#164a78", width=1)
        # arcos externos, girando em velocidades diferentes
        for ini, ext, vel, larg in ((0, 50, 40, 4), (130, 28, -55, 3), (215, 85, 25, 4), (300, 22, -70, 3)):
            arco(r(0.44), (ini + vel * t * rapido) % 360, ext, outline=cor, width=larg)
        # régua de marcas
        for k in range(60):
            ang = math.radians(k * 6 + 12 * t * rapido)
            a, b = r(0.385), r(0.405 if k % 5 else 0.42)
            cv.create_line(cx + a * math.cos(ang), cy - a * math.sin(ang),
                           cx + b * math.cos(ang), cy - b * math.sin(ang),
                           fill="#2a7fb8" if k % 5 else cor, width=1)
        # medidor segmentado que cresce com o volume
        arco(r(0.34), 90, 40 + 280 * n, outline=cor, width=7, dash=(2, 2))
        # barras em volta do anel central: o efeito de voz
        for k in range(72):
            ang = math.radians(k * 5 + 20 * t * rapido)
            onda = 0.55 + 0.45 * math.sin(k * 0.9 + t * 9)
            a = r(0.255)
            b = a + r(0.015 + 0.075 * n * onda)
            cv.create_line(cx + a * math.cos(ang), cy - a * math.sin(ang),
                           cx + b * math.cos(ang), cy - b * math.sin(ang), fill=cor, width=2)
        # anel central com brilho que pulsa
        raio = r(0.235 * (1 + 0.06 * n))
        anel(raio, outline="#0e5a86", width=7)
        anel(raio, outline=cor, width=2)
        cv.create_text(cx, cy, text="J.A.R.V.I.S", fill="#bfefff", font=("Segoe UI", 9, "bold"))
