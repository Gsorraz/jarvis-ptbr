"""Servidor local de voz do Jarvis: Chatterbox Multilingual PT-BR (Resemble AI, MIT) na GPU.

Roda no venv próprio desta pasta (.venv), separado do venv do OpenJarvis, porque o
Chatterbox fixa versões de torch/transformers que quebrariam o OpenJarvis.
O Jarvis conversa com ele por HTTP em 127.0.0.1 (vozes/voz_chatterbox.py liga o
servidor sozinho, sem janela, e cai no Kokoro se ele não responder).

    GET  /status  -> {"pronto": bool, "erro": str|null, "dispositivo": "cuda", "vozes": [...], ...}
    POST /falar   {"texto": "...", "voz": "pt_br_f2", "velocidade": 1.0,
                   "exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.8}  -> audio/wav (mono, int16)
    POST /sair    -> encerra o servidor

Vozes: arquivos .wav/.flac/.mp3 em vozes_ref\\ (10-15 s de fala limpa, sem música).
Para adicionar uma voz nova é só soltar o arquivo lá (o nome do arquivo vira o nome da voz).

Teste:  .venv\\Scripts\\python.exe servidor_chatterbox.py --teste
        (baixa o modelo na 1ª vez, gera testes\\teste_<voz>.wav e mostra tempo e memória de vídeo)
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PASTA = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(PASTA / "hf_cache"))          # modelo no F:, não no C:
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(PASTA / "space"))   # código oficial do Space PT-BR (chatterbox/src/chatterbox)

PORTA = int(os.environ.get("JARVIS_CHATTERBOX_PORTA", "59125"))
PASTA_VOZES = PASTA / "vozes_ref"
EXTENSOES = (".wav", ".flac", ".mp3", ".ogg")
IDIOMA = "pt"
MAX_TRECHO = 220          # caracteres por trecho gerado (frases longas viram vários trechos)
PAUSA_ENTRE_TRECHOS = 0.12

log = logging.getLogger("chatterbox")


def configurar_log() -> None:
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    arq = logging.FileHandler(PASTA / "servidor_chatterbox.log", encoding="utf-8")
    arq.setFormatter(fmt)
    log.addHandler(arq)
    if sys.stdout is not None:   # pythonw (sem janela) não tem stdout
        tela = logging.StreamHandler(sys.stdout)
        tela.setFormatter(fmt)
        log.addHandler(tela)


# ---------------------------------------------------------------- texto
def dividir_texto(texto: str, limite: int = MAX_TRECHO) -> list[str]:
    """Quebra em frases e junta frases curtas até o limite; frase longa demais é cortada nas vírgulas."""
    texto = " ".join((texto or "").split())
    if not texto:
        return []
    frases = re.split(r"(?<=[.!?…])\s+", texto)
    pedacos: list[str] = []
    for frase in frases:
        if len(frase) <= limite:
            pedacos.append(frase)
            continue
        atual = ""
        for parte in re.split(r"(?<=[,;:])\s+", frase):
            while len(parte) > limite:  # sem vírgula nenhuma: corta no último espaço
                corte = parte.rfind(" ", 0, limite)
                corte = corte if corte > 0 else limite
                if atual:
                    pedacos.append(atual)
                    atual = ""
                pedacos.append(parte[:corte])
                parte = parte[corte:].strip()
            if atual and len(atual) + 1 + len(parte) > limite:
                pedacos.append(atual)
                atual = parte
            else:
                atual = f"{atual} {parte}".strip()
        if atual:
            pedacos.append(atual)
    trechos: list[str] = []
    for p in pedacos:
        if trechos and len(trechos[-1]) + 1 + len(p) <= limite:
            trechos[-1] = f"{trechos[-1]} {p}"
        else:
            trechos.append(p)
    return [t for t in trechos if t.strip()]


def para_wav(amostras, sr: int) -> bytes:
    import numpy as np

    pcm = (np.clip(amostras, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


# ---------------------------------------------------------------- modelo
class Voz:
    def __init__(self) -> None:
        self.modelo = None
        self.pronto = False
        self.erro: str | None = None
        self.dispositivo = "?"
        self.carga_s = 0.0
        self._trava = threading.Lock()
        self._conds: dict = {}      # voz -> Conditionals já preparadas (preparar custa ~0,5 s)
        self._conds_padrao = None
        self._dtype = None          # torch.float16/bfloat16 quando JARVIS_CHATTERBOX_FP16 está ligado

    def vozes(self) -> list[str]:
        if not PASTA_VOZES.exists():
            return []
        return sorted(p.stem for p in PASTA_VOZES.iterdir() if p.suffix.lower() in EXTENSOES)

    def _arquivo_da_voz(self, nome: str | None) -> Path | None:
        if not nome or not PASTA_VOZES.exists():
            return None
        for p in PASTA_VOZES.iterdir():
            if p.stem.lower() == nome.lower() and p.suffix.lower() in EXTENSOES:
                return p
        return None

    def carregar(self) -> None:
        inicio = time.time()
        try:
            import torch
            from chatterbox.src.chatterbox.tts import ChatterboxTTS  # código do Space PT-BR

            self.dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
            log.info(f"Carregando Chatterbox PT-BR em {self.dispositivo} (1ª vez baixa ~3 GB para {os.environ['HF_HOME']})...")
            self.modelo = ChatterboxTTS.from_pretrained(self.dispositivo)
            self._conds_padrao = self.modelo.conds
            self._meia_precisao()
            self.carga_s = time.time() - inicio
            self.pronto = True
            log.info(f"Pronto em {self.carga_s:.1f}s. Vozes: {', '.join(self.vozes()) or '(só a padrão)'}")
        except Exception as exc:  # noqa: BLE001
            self.erro = f"{type(exc).__name__}: {exc}"
            log.error("Falha ao carregar o Chatterbox:\n" + traceback.format_exc())

    def _meia_precisao(self) -> None:
        """JARVIS_CHATTERBOX_FP16=1 (ou fp16) / bf16: pesos do T3 e do fluxo do S3Gen em meia precisão (~metade da VRAM).
        Ficam em fp32: voice encoder, tokenizador, codificador de locutor e o HiFT (vocoder usa STFT)."""
        modo = os.environ.get("JARVIS_CHATTERBOX_FP16", "").strip().lower()
        if modo in ("", "0", "no", "nao", "false"):
            return
        import torch

        if self.dispositivo != "cuda":
            log.info("Meia precisão ignorada: só vale na GPU.")
            return
        dtype = torch.bfloat16 if modo == "bf16" else torch.float16
        t3, flow = self.modelo.t3, self.modelo.s3gen.flow
        t3_original, flow_original = t3.inference, flow.inference
        try:
            t3.to(dtype)
            flow.to(dtype)

            def t3_meia(*a, **k):
                if k.get("t3_cond") is not None:
                    k["t3_cond"] = k["t3_cond"].to(dtype=dtype)
                return t3_original(*a, **k)

            def flow_meia(*a, **k):
                k = {n: (v.to(dtype) if torch.is_tensor(v) and v.is_floating_point() else v) for n, v in k.items()}
                saida = flow_original(*a, **k)
                return (saida[0].float(), *saida[1:])

            t3.inference, flow.inference = t3_meia, flow_meia
            self._dtype = dtype
            torch.cuda.empty_cache()
            log.info(f"Meia precisão ativa ({str(dtype).replace('torch.', '')}): T3 e fluxo do S3Gen.")
        except Exception:  # noqa: BLE001
            log.error("Meia precisão falhou; voltando para fp32:\n" + traceback.format_exc())
            t3.float()
            flow.float()
            t3.inference, flow.inference = t3_original, flow_original
            self._dtype = None

    def _usar_voz(self, nome: str | None, exaggeration: float) -> str:
        """Deixa self.modelo.conds com a voz pedida. Devolve o nome da voz realmente usada."""
        import torch

        arquivo = self._arquivo_da_voz(nome)
        if arquivo is None:
            disponiveis = self.vozes()
            arquivo = self._arquivo_da_voz(disponiveis[0]) if disponiveis else None
        if arquivo is None:
            if self._conds_padrao is None:
                raise RuntimeError("sem voz de referência em vozes_ref e sem voz padrão no modelo")
            self.modelo.conds = self._conds_padrao
            return "padrao"
        chave = f"{arquivo.stem}|{round(float(exaggeration), 2)}"   # mudar o exaggeration no config vale na hora
        if chave not in self._conds:
            with torch.no_grad():
                self.modelo.prepare_conditionals(str(arquivo), exaggeration=exaggeration)
            self._conds[chave] = self.modelo.conds
        self.modelo.conds = self._conds[chave]
        return arquivo.stem

    def gerar(self, texto: str, voz: str | None = None, velocidade: float = 1.0,
              exaggeration: float = 0.5, cfg_weight: float = 0.5, temperature: float = 0.8):
        import numpy as np

        if not self.pronto:
            raise RuntimeError(self.erro or "modelo ainda carregando")
        trechos = dividir_texto(texto)
        sr = self.modelo.sr
        if not trechos:
            return np.zeros(int(sr * 0.1), dtype="float32"), sr, "-"
        partes = []
        pausa = np.zeros(int(sr * PAUSA_ENTRE_TRECHOS), dtype="float32")
        with self._trava:  # a GPU gera um trecho por vez
            usada = self._usar_voz(voz, exaggeration)
            for i, t in enumerate(trechos):
                wav = self.modelo.generate(t, language_id=IDIOMA, exaggeration=exaggeration,
                                           cfg_weight=cfg_weight, temperature=temperature)
                partes.append(wav.squeeze(0).detach().cpu().numpy().astype("float32"))
                if i < len(trechos) - 1:
                    partes.append(pausa)
        amostras = np.concatenate(partes)
        if velocidade and abs(float(velocidade) - 1.0) > 0.01:
            import librosa

            amostras = librosa.effects.time_stretch(amostras, rate=float(velocidade)).astype("float32")
        return amostras, sr, usada

    def status(self) -> dict:
        info = {"pronto": self.pronto, "erro": self.erro, "dispositivo": self.dispositivo,
                "vozes": self.vozes(), "carga_s": round(self.carga_s, 1), "porta": PORTA}
        try:
            import torch

            if torch.cuda.is_available():
                info["vram_mb"] = round(torch.cuda.memory_allocated() / 2**20)
                info["vram_reservada_mb"] = round(torch.cuda.memory_reserved() / 2**20)
        except Exception:  # noqa: BLE001
            pass
        return info


VOZ = Voz()


class Tratador(BaseHTTPRequestHandler):
    server_version = "JarvisChatterbox/1.0"

    def log_message(self, *args):  # silencia o log padrão por requisição
        pass

    def _json(self, codigo: int, dados: dict) -> None:
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/status"):
            self._json(200, VOZ.status())
        else:
            self._json(404, {"erro": "caminho desconhecido"})

    def do_POST(self):  # noqa: N802
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            self._json(403, {"erro": "só local"})
            return
        if self.path.startswith("/sair"):
            self._json(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if not self.path.startswith("/falar"):
            self._json(404, {"erro": "caminho desconhecido"})
            return
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
            pedido = json.loads(self.rfile.read(tamanho).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"erro": "JSON inválido"})
            return
        if not VOZ.pronto:
            self._json(503, {"erro": VOZ.erro or "modelo ainda carregando"})
            return
        try:
            inicio = time.time()
            amostras, sr, usada = VOZ.gerar(
                str(pedido.get("texto", "")), voz=pedido.get("voz"),
                velocidade=float(pedido.get("velocidade", 1.0)),
                exaggeration=float(pedido.get("exaggeration", 0.5)),
                cfg_weight=float(pedido.get("cfg_weight", 0.5)),
                temperature=float(pedido.get("temperature", 0.8)))
            corpo = para_wav(amostras, sr)
            dur = len(amostras) / sr
            log.info(f"falar ({usada}): {dur:.1f}s de áudio em {time.time() - inicio:.1f}s")
        except Exception as exc:  # noqa: BLE001
            log.error("Erro ao gerar:\n" + traceback.format_exc())
            self._json(500, {"erro": f"{type(exc).__name__}: {exc}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Voz", usada)
        self.end_headers()
        self.wfile.write(corpo)


def porta_ocupada() -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", PORTA)) == 0


def servir() -> int:
    if porta_ocupada():
        log.info(f"Já existe um servidor na porta {PORTA}; saindo.")
        return 0
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Tratador)
    threading.Thread(target=VOZ.carregar, daemon=True).start()
    log.info(f"Servidor de voz Chatterbox ouvindo em http://127.0.0.1:{PORTA}")
    try:
        servidor.serve_forever()
    finally:
        servidor.server_close()
    return 0


def teste() -> int:
    import soundfile as sf

    VOZ.carregar()
    if not VOZ.pronto:
        print("FALHOU ao carregar o modelo:", VOZ.erro)
        return 1
    pasta = PASTA / "testes"
    if getattr(VOZ, "_dtype", None) is not None:
        pasta = pasta / ("fp16" if "float16" in str(VOZ._dtype) else "bf16")
    pasta.mkdir(parents=True, exist_ok=True)
    frase = ("Olá Gian, eu sou o Jarvis. Agora estou falando com a voz nova, em português do Brasil. "
             "Encontrei três chamados abertos no TomTicket e o backup do servidor terminou às duas e quinze.")
    vozes = VOZ.vozes() or [None]
    ok = True
    for voz in vozes:
        try:
            inicio = time.time()
            amostras, sr, usada = VOZ.gerar(frase, voz=voz)
            gasto = time.time() - inicio
            dur = len(amostras) / sr
            sf.write(pasta / f"teste_{usada}.wav", amostras, sr)
            print(f"  voz {usada}: {dur:.1f}s de áudio em {gasto:.1f}s (fator {gasto / max(dur, 0.01):.2f})")
        except Exception:  # noqa: BLE001
            ok = False
            traceback.print_exc()
    st = VOZ.status()
    print(f"  dispositivo: {st['dispositivo']}  carga: {st['carga_s']}s  "
          f"VRAM usada: {st.get('vram_mb', '?')} MB (reservada {st.get('vram_reservada_mb', '?')} MB)")
    print(f"  arquivos de teste em: {pasta}")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--teste", action="store_true", help="carrega, gera um áudio por voz e sai")
    args = ap.parse_args()
    configurar_log()
    sys.exit(teste() if args.teste else servir())
