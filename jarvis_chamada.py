"""Ativação só por "Jarvis" (sem o "Hey"): o Whisper ouve as falas curtas e acorda quando o nome aparece no começo.

Por que existe: o detector "Hey Jarvis" (openWakeWord) só conhece o som de "hey jarvis"; não existe modelo dele só para
"Jarvis". Aqui o microfone é cortado em falas (energia da voz) e cada fala é transcrita pelo Whisper que o Jarvis já usa.

Regras (todas de propósito):
- PRIVACIDADE: o texto de uma fala que NÃO começa com "Jarvis" é jogado fora na hora: não é impresso nem vai para o
  jarvis_log.txt. Só a chamada (a frase que começou com o nome) é registrada. Nada sai do PC.
- Com Helldivers 2 / Rainbow Six abertos esta escuta PARA (devolve None) e o Jarvis usa o detector "Hey Jarvis", que não
  usa a GPU nem a CPU: transcrever o microfone durante a partida pesaria nela.
- Trava de uso: no máximo 20 falas transcritas por minuto (TV ligada ou conversa não podem prender a GPU); ruído
  constante (um chiado que parece fala por mais de 10 s) vira o novo "silêncio" em vez de ser transcrito sem parar.
- "Jarvis, abre o chrome" dito de uma vez: o que vem depois do nome é devolvido para virar o comando sem pedir de novo.
"""

from __future__ import annotations

import difflib
import io
import re
import time
import unicodedata
import wave
from collections import deque
from typing import Callable, Iterable

import numpy as np

TAXA = 16000
BLOCO = 1280                  # 80 ms (o mesmo do detector)
MIN_RMS = 220.0               # abaixo disso nunca é fala (int16); era 300 e uma voz baixa de headset não passava
FATOR_RUIDO = 3.0             # fala = 3x o nível do ruído de fundo
MIN_RMS_BAIXO = 60.0          # limite mínimo quando o microfone é MUITO silencioso (headset com noise gate: ruído em ~0)
PISO_INICIAL = 8.0            # ruído de fundo assumido ao abrir o microfone, ANTES de medir (era 150 e depois 50: com o headset do Gian,
                              # ruído ~0 e voz em -46 a -52 dB, só 4 de 12 chamadas a frio passavam; com 8 passam). Se o ambiente for
                              # mais ruidoso, o custo é uma transcrição vazia no começo; o limite por minuto e o aprendizado cuidam do resto.
BLOCOS_INICIO = 2             # 160 ms seguidos acima do limite começam uma fala
BLOCOS_PRE = 5                # 400 ms de áudio antes do começo (a primeira sílaba)
BLOCOS_FIM = 8                # 640 ms de silêncio terminam a fala
BLOCOS_MIN = 4                # falas com menos de 320 ms (estalos, tosse curta) são ignoradas
BLOCOS_MAX = 125              # 10 s: corta (e trata como ruído constante)
BLOCOS_JOGO = 62              # confere se um jogo abriu a cada ~5 s
BLOCOS_INICIAIS = 6           # descarta 0,5 s (eco da última resposta); com 1 s, um "Jarvis" logo depois de uma resposta se perdia
PROMPT_CHAMADA = "Jarvis."    # dica só para estas falas: com a dica geral o Whisper ouvia "Já vês que horas são?" em voz baixa
MAX_POR_MINUTO = 20

SAUDACOES = {"hey", "ei", "oi", "ok", "ola", "e", "ai", "fala", "opa", "eh", "bom", "dia", "boa", "tarde", "noite", "entao"}


def limite_efetivo(piso: float) -> float:
    """Volume (já com o ganho) acima do qual um bloco conta como fala. Com ruído de fundo normal vale o mínimo de 220; se o
    microfone é silencioso de verdade (noise gate: o Gian media -88 dB e a voz dele chega em -46 a -50 dB), o mínimo desce
    até 60 para a voz baixa passar. Sempre pelo menos 3x o ruído."""
    minimo = min(MIN_RMS, max(MIN_RMS_BAIXO, 12.0 * piso))
    return max(minimo, FATOR_RUIDO * piso)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def parece_jarvis(palavra: str) -> bool:
    """"jarvis" e o que o Whisper costuma escrever no lugar (jarvi, garvis, djarvis, jarves...)."""
    p = norm(palavra).replace(" ", "")
    if not 4 <= len(p) <= 8:
        return False
    return p == "jarvis" or difflib.SequenceMatcher(None, p, "jarvis").ratio() >= 0.78


def e_chamada(texto: str) -> tuple[bool, str]:
    """(foi chamado?, o que veio DEPOIS do nome, com a grafia original). O nome precisa estar no começo, só precedido de
    saudações ("hey", "ei", "oi", "ok", "e aí"): "o jarvis é legal" ou "falei com o jarvis ontem" NÃO chamam."""
    palavras = list(re.finditer(r"\S+", texto or ""))
    for i, m in enumerate(palavras[:4]):
        if i > 0 and norm(palavras[i - 1].group()) not in SAUDACOES:
            break
        if parece_jarvis(m.group()):
            return True, texto[m.end():].lstrip(" ,.:;!?-–—").strip()
    return False, ""


def contem_jarvis(texto: str) -> bool:
    """O nome aparece nas primeiras palavras? (confirma uma chamada do detector "Hey Jarvis"; mais folgado que e_chamada,
    porque aqui a fala é um trecho cortado: "...ei jarvis")."""
    return any(parece_jarvis(m.group()) for m in list(re.finditer(r"\S+", texto or ""))[:6])


def wav_bytes(audio: np.ndarray, taxa: int = TAXA) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(np.asarray(audio, dtype=np.int16).tobytes())
    return buf.getvalue()


def ouvir_chamada(blocos: Iterable[np.ndarray], transcrever: Callable[[bytes], str], *,
                  jogo_aberto: Callable[[], object] = lambda: None, pausado: Callable[[], bool] = lambda: False,
                  ganho: Callable[[], float] = lambda: 1.0, ao_acordar: Callable[[str], None] = lambda t: None,
                  info: Callable[[str], None] = print, relogio: Callable[[], float] = time.time,
                  sinal: Callable[[str], None] = lambda nome: None,
                  depurar: Callable[[dict], None] | None = None,
                  piso_inicial: float | None = None, estado: dict | None = None) -> str | None:
    """Consome blocos int16 do microfone até alguém dizer "Jarvis". Devolve o que veio depois do nome ("" = só o nome) ou
    None se um jogo abriu (quem chamou usa o detector). `blocos` termina = devolve None."""
    piso = PISO_INICIAL if piso_inicial is None else min(800.0, max(5.0, piso_inicial))
    estado = estado if estado is not None else {}
    pre: deque = deque(maxlen=BLOCOS_PRE)
    seg: list = []
    falando, ativos, silencio, altos = False, 0, 0, 0
    feitas: deque = deque()   # horários das últimas transcrições (limite por minuto)
    avisou_limite = False
    quase, pausa_quase = 0, 0   # diagnóstico: voz que chegou perto do limite e não começou uma fala
    silenciosos = 0             # blocos de silêncio já vistos (para aprender o ruído de fundo mais rápido no começo)
    for n, bloco in enumerate(blocos):
        if n % BLOCOS_JOGO == 0 and jogo_aberto():
            return None
        if pausado():
            pre.clear(); seg = []; falando, ativos, silencio = False, 0, 0
            continue
        if n < BLOCOS_INICIAIS:
            continue
        rms = float(np.sqrt(np.mean(np.square(bloco.astype(np.float32))))) * ganho()
        limite = limite_efetivo(piso)
        fala = rms > limite
        if depurar is not None and not falando and not fala:
            if rms > 0.4 * limite:
                quase += 1
                if quase >= 3 and n >= pausa_quase:
                    depurar({"tipo": "quase", "rms": rms, "limite": limite})
                    quase, pausa_quase = 0, n + 37   # no máximo 1 aviso a cada ~3 s
            else:
                quase = 0
        if not falando:
            pre.append(bloco)
            if fala:
                ativos += 1
            else:
                ativos = 0
                alfa = 0.15 if silenciosos < 20 else 0.02   # nos primeiros ~1,6 s aprende o ruído de fundo rápido
                silenciosos += 1
                piso = min(800.0, max(5.0, (1 - alfa) * piso + alfa * rms))
                estado["piso"] = piso   # quem chama guarda para a próxima espera começar já sabendo o ruído do ambiente
            if ativos >= BLOCOS_INICIO:
                falando, seg, silencio, altos = True, list(pre), 0, ativos
                sinal("som")   # o indicador na tela mostra que o microfone ouviu fala
            continue
        seg.append(bloco)
        altos += 1 if fala else 0   # só os blocos realmente altos contam como fala (o pré-áudio é silêncio)
        silencio = 0 if fala else silencio + 1
        if silencio < BLOCOS_FIM and len(seg) < BLOCOS_MAX:
            continue
        audio = np.concatenate(seg)
        cortou = len(seg) >= BLOCOS_MAX
        falas_blocos = altos
        falando, ativos, seg = False, 0, []
        pre.clear()
        if cortou:   # 10 s seguidos "falando": é ruído constante; passa a ser o piso e a fala não é transcrita sem fim
            piso = min(800.0, max(piso, float(np.sqrt(np.mean(np.square(audio.astype(np.float32))))) * ganho() / FATOR_RUIDO * 1.2))
            estado["piso"] = piso
        if depurar is not None:
            depurar({"tipo": "fala_curta" if falas_blocos < BLOCOS_MIN else "fala", "dur": len(audio) / TAXA,
                     "rms": float(np.sqrt(np.mean(np.square(audio.astype(np.float32))))) * ganho(),
                     "pico": float(np.abs(audio).max()) * ganho(), "limite": limite, "blocos_altos": falas_blocos})
        if falas_blocos < BLOCOS_MIN:
            continue
        agora = relogio()
        while feitas and agora - feitas[0] > 60:
            feitas.popleft()
        if len(feitas) >= MAX_POR_MINUTO:
            if not avisou_limite:
                info("Escuta por voz: muita fala seguida; ignorando algumas até a próxima pausa.")
                avisou_limite = True
            continue
        avisou_limite = False
        feitas.append(agora)
        sinal("transcrevendo")
        try:
            texto = transcrever(wav_bytes(audio))
        except Exception as exc:  # noqa: BLE001 (o texto não é mostrado; só o erro)
            info(f"Escuta por voz: não consegui transcrever uma fala ({type(exc).__name__}).")
            continue
        chamado, resto = e_chamada(texto)
        if depurar is not None:
            depurar({"tipo": "texto", "texto": texto, "acordou": chamado})
        if chamado:
            sinal("acordou")
            ao_acordar(texto)
            info("Chamado por voz: \"Jarvis\".")
            return resto
        # fala que não é para o Jarvis: descartada aqui, sem imprimir nem gravar o texto
    return None


def formatar_depuracao(ev: dict) -> str:
    """Uma linha do arquivo de diagnóstico (só existe quando o Gian liga o diagnóstico; ver jarvis_escuta)."""
    t = ev.get("tipo", "?")
    if t == "quase":
        return f"quase: voz abaixo do limite (nivel {ev['rms']:.0f}, precisava de {ev['limite']:.0f})"
    if t in ("fala", "fala_curta"):
        return (f"{t}: {ev['dur']:.1f}s nivel {ev['rms']:.0f} pico {ev['pico']:.0f} limite {ev['limite']:.0f} "
                f"blocos altos {ev['blocos_altos']}" + (" (curta demais, ignorada)" if t == "fala_curta" else ""))
    if t == "texto":
        return f"  Whisper ouviu: {ev['texto']!r} -> " + ("ACORDOU" if ev["acordou"] else "não era o Jarvis")
    return str(ev)


_MEMORIA: dict = {"piso": None}   # o ruído de fundo medido na última espera (a próxima começa já sabendo)


def esperar(transcrever: Callable[[bytes], str], *, jogo_aberto=lambda: None, pausado=lambda: False,
            ganho=lambda: 1.0, ao_acordar=lambda t: None, info=print, sinal=lambda nome: None, depurar=None) -> str | None:
    """Abre o microfone e espera o "Jarvis". Mesmos retornos de ouvir_chamada. Fecha o microfone ao sair."""
    import queue

    import sounddevice as sd  # type: ignore[import-not-found]

    fila: "queue.Queue[np.ndarray]" = queue.Queue()

    def callback(indata, frames, tempo, status):  # noqa: ARG001
        fila.put(indata[:, 0].copy())

    def fonte():
        parados = 0
        while True:
            try:
                yield fila.get(timeout=10)
                parados = 0
            except queue.Empty:
                parados += 1
                info("Aviso: o microfone não está entregando áudio (desconectado ou em uso por outro programa?).")
                if parados >= 3:
                    raise RuntimeError("microfone sem áudio por 30 s; reabrindo")

    with sd.InputStream(samplerate=TAXA, channels=1, dtype="int16", blocksize=BLOCO, callback=callback):
        return ouvir_chamada(fonte(), transcrever, jogo_aberto=jogo_aberto, pausado=pausado, ganho=ganho,
                             ao_acordar=ao_acordar, info=info, sinal=sinal, depurar=depurar,
                             piso_inicial=_MEMORIA["piso"], estado=_MEMORIA)
