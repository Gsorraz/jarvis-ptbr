"""Voz do Jarvis com Chatterbox Multilingual PT-BR (servidor local na GPU), com o Kokoro de reserva.

Mesma interface do voz_kokoro (disponivel / aquecer / gerar / falar), para o
jarvis_escuta usar um ou outro sem mudar o resto.

- Só entra em ação se o config_voz.json tiver  "motor": "chatterbox"  (o instalador
  chatterbox\\instalar-chatterbox.ps1 grava isso). Com "motor": "kokoro" volta tudo como era.
- O modelo roda em outro processo (chatterbox\\servidor_chatterbox.py, venv próprio),
  porque o Chatterbox precisa de versões de torch/transformers diferentes das do OpenJarvis.
  Este módulo liga o servidor sozinho, sem janela, e fala com ele por HTTP em 127.0.0.1.
- Se o servidor não responder (carregando, erro, GPU ocupada), a fala sai pelo Kokoro.
- Os comandos de voz continuam valendo: "mudar voz para Dora/Alex/Santa" escolhe a voz do
  Chatterbox pelo mapa "chatterbox_vozes" do config (ex.: pf_dora -> pt_br_f2).
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

try:
    from . import config_voz, pronuncia, voz_kokoro
except ImportError:  # rodando direto: python voz_chatterbox.py
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import config_voz  # type: ignore[no-redef]
    import pronuncia  # type: ignore[no-redef]
    import voz_kokoro  # type: ignore[no-redef]

PORTA = int(os.environ.get("JARVIS_CHATTERBOX_PORTA", "59125"))
URL = f"http://127.0.0.1:{PORTA}"
ESPERA_AQUECER = float(os.environ.get("JARVIS_CHATTERBOX_ESPERA", "150"))  # s esperando o modelo no início
TIMEOUT_FALAR = 120.0

_trava_ligar = threading.Lock()
_ultimo_erro: list = [""]


# ---------------------------------------------------------------- onde está
def pasta() -> Path | None:
    """Pasta do chatterbox (com .venv e servidor_chatterbox.py) ou None."""
    cfg = config_voz.carregar()
    candidatos = [os.environ.get("JARVIS_CHATTERBOX"), cfg.get("pasta_chatterbox")]
    if isinstance(cfg.get("pasta_modelos"), str) and cfg["pasta_modelos"]:
        candidatos.append(str(Path(cfg["pasta_modelos"]).parent / "chatterbox"))
    for c in candidatos:
        if isinstance(c, str) and c and (Path(c) / "servidor_chatterbox.py").exists():
            return Path(c)
    return None


def _python(p: Path) -> Path | None:
    for nome in ("pythonw.exe", "python.exe"):
        exe = p / ".venv" / "Scripts" / nome
        if exe.exists():
            return exe
    exe = p / ".venv" / "bin" / "python"
    return exe if exe.exists() else None


def jogo_aberto() -> str | None:
    """Nome do jogo competitivo aberto (Helldivers 2, Rainbow Six) ou None. Sem jarvis_hud (uso avulso) = sem jogo."""
    try:
        import jarvis_hud

        return jarvis_hud.jogo_aberto()
    except Exception:  # noqa: BLE001
        return None


def ativado() -> bool:
    return config_voz.carregar().get("motor") == "chatterbox"


def instalado() -> bool:
    p = pasta()
    return p is not None and _python(p) is not None and (p / "space").exists()


def disponivel() -> bool:
    """Usar o Chatterbox? (escolhido no config e instalado)"""
    return ativado() and instalado()


# ---------------------------------------------------------------- servidor
def status(timeout: float = 0.6) -> dict | None:
    try:
        with urllib.request.urlopen(URL + "/status", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def ligar_servidor() -> bool:
    """Liga o servidor (sem janela) se ainda não estiver no ar. True = já estava ou foi ligado."""
    with _trava_ligar:
        if status() is not None:
            return True
        if jogo_aberto():
            return False   # a VRAM é do jogo
        p = pasta()
        exe = _python(p) if p else None
        if exe is None:
            return False
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        # ambiente limpo: o Jarvis roda dentro do "uv run" do OpenJarvis, e herdar PYTHONPATH/VIRTUAL_ENV
        # faria o servidor importar o torch/transformers errados
        env = {k: v for k, v in os.environ.items()
               if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX") and not k.upper().startswith("UV_")}
        env.update(PYTHONUTF8="1", HF_HOME=str(p / "hf_cache"), HF_HUB_DISABLE_SYMLINKS_WARNING="1")
        env.setdefault("JARVIS_CHATTERBOX_FP16", "1")   # meia precisão: ~1,9 GB a menos de VRAM, mesma inteligibilidade ("0" desliga)
        subprocess.Popen([str(exe), str(p / "servidor_chatterbox.py")], cwd=str(p), env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
        return True


def esperar_pronto(espera: float = ESPERA_AQUECER) -> bool:
    fim = time.time() + espera
    while time.time() < fim:
        st = status()
        if st and st.get("pronto"):
            return True
        if st and st.get("erro"):
            _ultimo_erro[0] = st["erro"]
            return False
        time.sleep(1.0)
    return False


def desligar_servidor() -> None:
    try:
        urllib.request.urlopen(urllib.request.Request(URL + "/sair", data=b"{}", method="POST"), timeout=2)
    except OSError:
        pass


def voz_atual() -> str:
    cfg = config_voz.carregar()
    mapa = cfg.get("chatterbox_vozes") or {}
    return cfg.get("voz_chatterbox") or mapa.get(cfg["voz"]) or "pt_br_f2"   # "voz_chatterbox" = escolha por nome (voz extra)


def vozes_disponiveis() -> list[str]:
    """Nomes (arquivos de referência) em chatterbox\vozes_ref. Soltar um .wav lá cria uma voz nova."""
    p = pasta()
    pasta_vozes = (p / "vozes_ref") if p else None
    if pasta_vozes is None or not pasta_vozes.exists():
        return []
    return sorted(x.stem for x in pasta_vozes.iterdir() if x.suffix.lower() in (".wav", ".flac", ".mp3", ".ogg"))


def _chave(txt: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", (txt or "").lower())
    return " ".join("".join(ch for ch in t if not unicodedata.combining(ch)).replace("_", " ").replace("-", " ").split())


def achar_voz_extra(nome: str) -> str | None:
    """"clara" / "Pt M1" / apelido do config ("chatterbox_apelidos") -> nome do arquivo em vozes_ref, ou None."""
    alvo = _chave(nome)
    if not alvo:
        return None
    apelidos = config_voz.carregar().get("chatterbox_apelidos") or {}
    for apelido, arquivo in apelidos.items():
        if _chave(apelido) == alvo:
            alvo = _chave(arquivo)
            break
    return next((v for v in vozes_disponiveis() if _chave(v) == alvo), None)


def escolher_voz(arquivo: str) -> dict:
    return config_voz.salvar({"voz_chatterbox": arquivo})


def ultimo_erro() -> str:
    return _ultimo_erro[0]


# ---------------------------------------------------------------- mesma interface do voz_kokoro
def aquecer() -> bool:
    """Liga o servidor e espera o modelo; deixa o Kokoro carregado para a reserva.
    True = Chatterbox pronto; False = ainda não (as falas saem pelo Kokoro até ele ficar pronto)."""
    if voz_kokoro.disponivel():
        try:
            voz_kokoro.aquecer()
        except Exception:  # noqa: BLE001
            pass
    if jogo_aberto():
        _ultimo_erro[0] = "jogo aberto: Chatterbox fora da GPU"
        return False
    if not ligar_servidor():
        _ultimo_erro[0] = "servidor do Chatterbox não encontrado"
        return False
    if not esperar_pronto():
        return False
    try:
        _gerar_chatterbox("Ok.")
    except Exception as exc:  # noqa: BLE001
        _ultimo_erro[0] = str(exc)
        return False
    return True


def _decodificar_wav(dados: bytes):
    import numpy as np

    with wave.open(io.BytesIO(dados), "rb") as w:
        sr = w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return (pcm.astype("float32") / 32768.0), sr


def _gerar_chatterbox(texto: str, voz: str | None = None, velocidade: float | None = None):
    cfg = config_voz.carregar()
    voz_final = voz or voz_atual()
    ajustes = {**(cfg.get("chatterbox_ajustes") or {}), **((cfg.get("chatterbox_ajustes_por_voz") or {}).get(voz_final) or {})}
    pedido = {
        "texto": pronuncia.aplicar(texto),   # só no caminho do Chatterbox; a reserva (Kokoro) aplica a sua própria
        "voz": voz_final,
        "velocidade": velocidade if velocidade is not None else cfg["velocidade"],
        "exaggeration": float(ajustes.get("exaggeration", 0.5)),
        "cfg_weight": float(ajustes.get("cfg_weight", 0.5)),
        "temperature": float(ajustes.get("temperature", 0.8)),
    }
    req = urllib.request.Request(URL + "/falar", data=json.dumps(pedido).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_FALAR) as r:
            return _decodificar_wav(r.read())
    except urllib.error.HTTPError as exc:
        try:
            motivo = json.loads(exc.read().decode("utf-8")).get("erro")
        except (OSError, ValueError):
            motivo = None
        raise RuntimeError(f"Chatterbox respondeu {exc.code}: {motivo or exc.reason}") from None


def gerar(texto, voz=None, velocidade=None):
    """Retorna (amostras numpy float32, sample_rate). Chatterbox; se falhar, Kokoro."""
    if ativado() and jogo_aberto():
        # a VRAM é do jogo: derruba o servidor (libera os ~2-3 GB) e fala pelo Kokoro; ao fechar o jogo, a próxima fala o religa
        if status() is not None:
            desligar_servidor()
        _ultimo_erro[0] = "jogo aberto: falando pelo Kokoro"
    elif ativado():
        try:
            mapa = config_voz.carregar().get("chatterbox_vozes") or {}
            return _gerar_chatterbox(texto, mapa.get(voz) if voz else None, velocidade)
        except Exception as exc:  # noqa: BLE001
            _ultimo_erro[0] = str(exc)
            if status() is None:  # servidor caiu: tenta subir de novo para a próxima fala
                threading.Thread(target=ligar_servidor, daemon=True).start()
            if not voz_kokoro.disponivel():
                raise
    return voz_kokoro.gerar(texto, voz, velocidade)


def falar(texto, voz=None, velocidade=None):
    import sounddevice as sd

    amostras, sr = gerar(texto, voz, velocidade)
    sd.play(amostras, sr)
    sd.wait()


if __name__ == "__main__":
    ligar_servidor()
    print("esperando o modelo...", esperar_pronto())
    falar("Olá Gian, eu sou o Jarvis, agora com a voz nova.")
