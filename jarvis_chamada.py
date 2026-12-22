"""Ativação só por "Jarvis" (sem o "Hey"): o Whisper ouve as falas curtas e acorda quando o nome aparece no começo.

Por que existe: o detector "Hey Jarvis" (openWakeWord) só conhece o som de "hey jarvis"; não existe modelo dele só para
"Jarvis". Aqui o microfone é cortado em falas (energia da voz) e cada fala é transcrita pelo Whisper que o Jarvis já usa.

Regras (todas de propósito):
- PRIVACIDADE: o texto de uma fala que NÃO começa com "Jarvis" é jogado fora na hora: não é impresso nem vai para o
  jarvis_log.txt. Só a chamada (a frase que começou com o nome) é registrada. Nada sai do PC.
- Com Helldivers 2 / Rainbow Six abertos esta escuta pode continuar em versão LEVE (continuar_em_jogo=True, o padrão do Jarvis
  desde 18/11): só falas curtas (até ~3,5 s) são transcritas, no máximo 12 por minuto, e fala longa é jogada fora sem tocar
  na GPU. Motivo: o detector "Hey Jarvis" só conhece o som de "hey jarvis"; um "Jarvis" sozinho tirava nota 0,2-0,4 e, com o
  Whisper conferindo, 56 chamadas foram descartadas contra 73 aceitas (log de 18/11): era preciso chamar 2-3 vezes.
  Com continuar_em_jogo=False (ou JARVIS_VOZ_EM_JOGO=0) vale o comportamento antigo: devolve None e o Jarvis usa o detector.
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
INTERVALO_SOM_BAIXO_S = 900.0  # 21/12: o aviso "som baixo" saía a cada 3 min (1644 linhas em 19 dias, mediana 44 contra limite 60 = ruído de mesa/clique); agora a cada 15 min
FATOR_MINIMO = 5.0           # o limite mínimo (entre 60 e 220) sobe com o ruído de fundo: 5x o piso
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
# 30/11: o microfone sem fio do Gian (HyperX Cloud II Core Wireless) passou a entregar um chiado alto e constante (RMS ~10000, saturando; o volume do Windows
# não muda isso). O detector via "fala" o tempo todo: cortava a cada 10 s, o piso ficava preso em 800 (limite 2400 < ruído) e o Jarvis ficou SURDO e gastando o
# Whisper em pedaços de chiado, sem avisar nada. Agora: (1) depois de um corte de 10 s o piso pode subir até PISO_MAX_CORTE (o limite passa a ficar ACIMA do
# ruído); a subida lenta do dia a dia continua limitada a 800 (não deixa o limite crescer com o barulho do jogo); (2) cortes seguidos de ruído ALTO não são
# transcritos; (3) o Gian é avisado (log + balão da bandeja) a cada AVISO_RUIDO_S.
PISO_MAX_CORTE = 6000.0
RUIDO_ALTO = 1500.0
AVISO_RUIDO_S = 600.0
MAX_POR_MINUTO = 30           # (20/11-23/11: era 20/12 e o log mostrou 47 avisos "muita fala seguida": chamadas reais ignoradas porque a conversa/jogo enchia a cota)
BLOCOS_CURTA = 24             # ~1,9 s de áudio (já com 0,4 s antes e 0,64 s de silêncio depois: ~0,9 s de fala): pode ser só "Jarvis" e tem reserva de cota própria
RESERVA_CURTA = 10            # transcrições extras por minuto só para falas curtas (o "Jarvis" sozinho nunca fica sem vez)
BLOCOS_MAX_JOGO = 56          # 4,5 s de áudio (~3,5 s de fala): com jogo aberto, fala mais longa que isso não é chamada e não é transcrita
MAX_POR_MINUTO_JOGO = 20      # com jogo aberto: no máximo 20 transcrições por minuto (o Whisper pequeno na placa leva ~0,2 s cada)

SAUDACOES = {"hey", "ei", "oi", "ok", "ola", "e", "ai", "fala", "opa", "eh", "bom", "dia", "boa", "tarde", "noite", "entao"}


def limite_efetivo(piso: float) -> float:
    """Volume (já com o ganho) acima do qual um bloco conta como fala. Com ruído de fundo normal vale o mínimo de 220; se o
    microfone é silencioso de verdade (noise gate: o Gian media -88 dB e a voz dele chega em -46 a -50 dB), o mínimo desce
    até 60 para a voz baixa passar. Sempre pelo menos 3x o ruído."""
    # 2/12 (noite): era 12x o piso e, com piso de 18-25 (jogo aberto), o limite voltava a 220 enquanto a voz do Gian chegava a 115-180 ("para valer
    # como fala precisa passar de 220", 7 vezes seguidas no log): ele tinha de chamar alto. Com 5x a voz baixa passa e o ruído (3x) continua de fora.
    minimo = min(MIN_RMS, max(MIN_RMS_BAIXO, FATOR_MINIMO * piso))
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


_RE_VARIANTE = re.compile(r"^(?:dj|j|g)[aeiou]r[vbdk][a-z]{1,4}$")
_NAO_E_VARIANTE = frozenset({"gordo", "gorda", "gordos", "gordas", "gerdau", "jordao", "garden", "gorduras", "gordura", "jordana", "jordan", "jarbas",
                             "gervasio", "gordinho", "gordinha", "gardenia", "garbanzo", "jardins", "gordice", "jordania", "gerberas"})
MAX_PALAVRAS_VARIANTE = 4


def parece_variante(palavra: str) -> bool:
    """22/12 (log de 20 dias: ~42% das chamadas precisaram ser repetidas): o Whisper escreve "Jorves", "Jerves", "Jardas", "Jarkins",
    "Jarverte", "Jardim" no lugar de "Jarvis" (SequenceMatcher 0,57-0,77, abaixo do 0,78). J/G + vogal + R + V/B/D/K. Só vale em fala CURTA
    (e_chamada): "o jardim está bonito" não chama, porque o nome precisa abrir a frase."""
    p = norm(palavra).replace(" ", "")
    return 5 <= len(p) <= 8 and p not in _NAO_E_VARIANTE and bool(_RE_VARIANTE.match(p))


def e_chamada(texto: str) -> tuple[bool, str]:
    """(foi chamado?, o que veio DEPOIS do nome, com a grafia original). O nome precisa estar no começo, só precedido de
    saudações ("hey", "ei", "oi", "ok", "e aí"): "o jarvis é legal" ou "falei com o jarvis ontem" NÃO chamam."""
    palavras = list(re.finditer(r"\S+", texto or ""))
    curta = len(palavras) <= MAX_PALAVRAS_VARIANTE
    for i, m in enumerate(palavras[:4]):
        if i > 0 and norm(palavras[i - 1].group()) not in SAUDACOES:
            break
        if parece_jarvis(m.group()) or (curta and parece_variante(m.group())):
            return True, texto[m.end():].lstrip(" ,.:;!?-–—").strip()
    return False, ""


def quase_jarvis(texto: str) -> str:
    """(a palavra, ou "" se nada) O Whisper ouviu algo PARECIDO com "jarvis" nas primeiras palavras, mas que não passou em parece_jarvis ("jarvi" passa; "charvis", "já vês",
    "garbis"...). Só serve para o log (2/12: o Gian dizia ter de chamar alto/várias vezes e o log não mostrava as tentativas que falharam)."""
    for m in list(re.finditer(r"\S+", texto or ""))[:3]:
        p = norm(m.group()).replace(" ", "")
        # 21/12: 47 dos 84 avisos eram "mais"/"abri"/"aviso"/"pais" (palavras comuns que só têm letras em comum): "Jarvis" mal ouvido tem R e J/V/G
        if (3 <= len(p) <= 9 and not parece_jarvis(m.group()) and "r" in p and any(c in p for c in "jvg")
                and difflib.SequenceMatcher(None, p, "jarvis").ratio() >= 0.55):
            return m.group()
    return ""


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
                  ao_ruido: Callable[[int], None] | None = None,
                  jogo_aberto: Callable[[], object] = lambda: None, pausado: Callable[[], bool] = lambda: False,
                  ganho: Callable[[], float] = lambda: 1.0, ao_acordar: Callable[[str], None] = lambda t: None,
                  info: Callable[[str], None] = print, relogio: Callable[[], float] = time.time,
                  sinal: Callable[[str], None] = lambda nome: None,
                  depurar: Callable[[dict], None] | None = None,
                  piso_inicial: float | None = None, estado: dict | None = None, continuar_em_jogo: bool = False) -> str | None:
    """Consome blocos int16 do microfone até alguém dizer "Jarvis". Devolve o que veio depois do nome ("" = só o nome) ou
    None se um jogo abriu (quem chamou usa o detector), a não ser que continuar_em_jogo=True: aí segue ouvindo em versão leve
    (só falas curtas, limite por minuto menor). `blocos` termina = devolve None."""
    piso = PISO_INICIAL if piso_inicial is None else min(PISO_MAX_CORTE, max(5.0, piso_inicial))
    estado = estado if estado is not None else {}
    ultimo_aviso_ruido = -1e9
    pre: deque = deque(maxlen=BLOCOS_PRE)
    seg: list = []
    falando, ativos, silencio, altos = False, 0, 0, 0
    feitas: deque = deque()   # horários das últimas transcrições (limite por minuto)
    avisou_limite = False
    jogo_agora, avisou_jogo = False, False
    descartando, silencio_d, blocos_d, soma_d = False, 0, 0, 0.0   # em jogo: fala longa demais é ignorada até o próximo silêncio (sem transcrever a sobra)
    quase, pausa_quase = 0, 0   # diagnóstico: voz que chegou perto do limite e não começou uma fala
    baixo, ultimo_baixo = 0, -1e9   # 2/12: som baixo (perto do limite, sem ser fala) vai para o log normal, no máximo 1 vez a cada 3 min, sem texto
    silenciosos = 0             # blocos de silêncio já vistos (para aprender o ruído de fundo mais rápido no começo)
    for n, bloco in enumerate(blocos):
        if n % BLOCOS_JOGO == 0:
            jogo_agora = bool(jogo_aberto())
            if jogo_agora and not continuar_em_jogo:
                return None
            if jogo_agora and not avisou_jogo:
                info("Jogo aberto: sigo ouvindo \"Jarvis\" (só falas curtas, até ~3,5 s).")
            avisou_jogo = jogo_agora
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
        if not falando and not fala:
            if rms > 0.5 * limite and limite < RUIDO_ALTO:
                baixo += 1
                if baixo >= 3:
                    agora_b = relogio()
                    if agora_b - ultimo_baixo >= INTERVALO_SOM_BAIXO_S:
                        ultimo_baixo = agora_b
                        info(f"Ouvi um som baixo (nível {int(rms)}; para valer como fala precisa passar de {int(limite)}). Se era você chamando, fale um pouco mais perto do microfone.")
                    baixo = 0
            else:
                baixo = 0
        if not falando:
            if descartando:
                silencio_d = 0 if fala else silencio_d + 1
                blocos_d += 1
                soma_d += rms
                if silencio_d >= BLOCOS_FIM:
                    descartando, silencio_d, blocos_d, soma_d = False, 0, 0, 0.0
                elif blocos_d >= BLOCOS_MAX:   # som alto sem pausa (sala barulhenta): vira o novo piso, como no caminho normal; senão a escuta ficaria presa
                    piso = min(PISO_MAX_CORTE, max(piso, soma_d / blocos_d / FATOR_RUIDO * 1.2))
                    estado["piso"] = piso
                    descartando, silencio_d, blocos_d, soma_d = False, 0, 0, 0.0
                continue
            pre.append(bloco)
            if fala:
                ativos += 1
            else:
                ativos = 0
                # nos primeiros ~1,6 s aprende o ruído de fundo rápido; e, se o piso foi elevado por um chiado alto (>800) e o som caiu para menos da metade, também desce rápido
                alfa = 0.15 if (silenciosos < 20 or (piso > 800.0 and rms < piso * 0.5)) else 0.02
                silenciosos += 1
                piso = min(max(800.0, piso), max(5.0, (1 - alfa) * piso + alfa * rms))   # (só um corte de 10 s leva o piso acima de 800; aqui ele nunca sobe além disso)
                estado["piso"] = piso   # quem chama guarda para a próxima espera começar já sabendo o ruído do ambiente
            if ativos >= BLOCOS_INICIO:
                falando, seg, silencio, altos = True, list(pre), 0, ativos
                sinal("som")   # o indicador na tela mostra que o microfone ouviu fala
            continue
        seg.append(bloco)
        altos += 1 if fala else 0   # só os blocos realmente altos contam como fala (o pré-áudio é silêncio)
        silencio = 0 if fala else silencio + 1
        if jogo_agora and len(seg) >= BLOCOS_MAX_JOGO and silencio < BLOCOS_FIM:
            falando, ativos, seg, descartando, silencio_d, blocos_d, soma_d = False, 0, [], True, 0, 0, 0.0   # longa demais para ser chamada: não vale a GPU em partida
            pre.clear()
            continue
        if silencio < BLOCOS_FIM and len(seg) < BLOCOS_MAX:
            continue
        audio = np.concatenate(seg)
        cortou = len(seg) >= BLOCOS_MAX
        falas_blocos = altos
        falando, ativos, seg = False, 0, []
        pre.clear()
        nivel_corte = 0.0
        if cortou:   # 10 s seguidos "falando": é ruído constante; passa a ser o piso e a fala não é transcrita sem fim
            nivel_corte = float(np.sqrt(np.mean(np.square(audio.astype(np.float32))))) * ganho()
            piso = min(PISO_MAX_CORTE, max(piso, nivel_corte / FATOR_RUIDO * 1.2))
            estado["piso"] = piso
        if cortou and nivel_corte >= RUIDO_ALTO:
            # 10 s de ruído ALTO e constante: transcrever isso é desperdício de Whisper (e de placa em jogo); avisa o Gian (no máximo a cada 10 min)
            agora_r = relogio()
            if agora_r - ultimo_aviso_ruido >= AVISO_RUIDO_S:
                ultimo_aviso_ruido = agora_r
                info(f"Ruído alto e constante no microfone (nível {int(nivel_corte)}): não consigo ouvir \"Jarvis\". Verifique o headset (ligar/desligar, USB, bateria) e o ganho.")
                if ao_ruido is not None:
                    try:
                        ao_ruido(int(nivel_corte))
                    except Exception:  # noqa: BLE001
                        pass
            estado["ruido_alto"] = int(nivel_corte)
            silenciosos = 0   # o chiado já gastou o aprendizado rápido; quando ele parar, o piso volta a cair depressa (senão a voz some por ~5 s)
            continue
        if not cortou:
            estado.pop("ruido_alto", None)
        if depurar is not None:
            depurar({"tipo": "fala_curta" if falas_blocos < BLOCOS_MIN else "fala", "dur": len(audio) / TAXA,
                     "rms": float(np.sqrt(np.mean(np.square(audio.astype(np.float32))))) * ganho(),
                     "pico": float(np.abs(audio).max()) * ganho(), "limite": limite, "blocos_altos": falas_blocos})
        if falas_blocos < BLOCOS_MIN:
            continue
        agora = relogio()
        while feitas and agora - feitas[0] > 60:
            feitas.popleft()
        curta = len(audio) <= BLOCOS_CURTA * BLOCO
        if len(feitas) >= (MAX_POR_MINUTO_JOGO if jogo_agora else MAX_POR_MINUTO) + (RESERVA_CURTA if curta else 0):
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
        # fala que não é para o Jarvis: descartada aqui, sem imprimir nem gravar o texto (só o que parece "Jarvis" e não bateu, que é curto e serve para ajustar a escuta)
        palavra_q = quase_jarvis(texto)
        if palavra_q:
            info(f"Ouvi \"{palavra_q.strip(' ,.!?')[:20]}\" (parece \"Jarvis\", mas não bati como chamada; nível {int(np.sqrt(np.mean(np.square(audio.astype(np.float32)))) * ganho())}).")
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


def gravar_fala(blocos: Iterable[np.ndarray], *, espera_inicio: float, silencio_fim: float, max_s: float = 30.0,
                ganho: Callable[[], float] = lambda: 1.0, piso_inicial: float | None = None,
                sinal: Callable[[str], None] = lambda nome: None, descartar: int = 2) -> bytes | None:
    """Grava o que o Gian diz DEPOIS de "Jarvis", com o MESMO limite adaptativo da escuta (ruído de fundo x3, mínimo 60), em vez do
    limite fixo 500 do OpenJarvis. Motivo (log de 19/11): a voz dele (nível ~100-300) quase nunca passava de 500, o gravador achava que
    ninguém falou e esperava a espera INTEIRA (5 s; 42% das gravações; 7 s depois da mudança de 18/11) antes de seguir.
    Devolve WAV (bytes), ou None se ninguém falou em `espera_inicio` s (quem chamou NÃO transcreve: não há o que ouvir).
    A gravação termina `silencio_fim` s depois da última fala, ou em `max_s`."""
    piso = PISO_INICIAL if piso_inicial is None else min(PISO_MAX_CORTE, max(5.0, piso_inicial))
    pre: deque = deque(maxlen=BLOCOS_PRE)
    seg: list = []
    falando, ativos, silencio, vistos, altos = False, 0, 0, 0, 0
    max_espera = max(1, int(espera_inicio * TAXA / BLOCO))
    max_fim = max(1, int(silencio_fim * TAXA / BLOCO))
    max_total = max(1, int(max_s * TAXA / BLOCO))
    for bloco in blocos:
        vistos += 1
        if vistos <= descartar:   # ~0,16 s: o resto do bipe/eco da própria resposta não conta como fala
            continue
        rms = float(np.sqrt(np.mean(np.square(bloco.astype(np.float32))))) * ganho()
        fala = rms > limite_efetivo(piso)
        if not falando:
            pre.append(bloco)
            if fala:
                ativos += 1
            else:
                ativos = 0
                piso = min(max(800.0, piso), max(5.0, 0.98 * piso + 0.02 * rms))   # o ruído de fundo continua sendo aprendido enquanto espera
            if ativos >= BLOCOS_INICIO:
                falando, seg, silencio, altos = True, list(pre), 0, ativos
                sinal("som")
            elif vistos >= max_espera:
                return None
            continue
        seg.append(bloco)
        altos += 1 if fala else 0
        silencio = 0 if fala else silencio + 1
        if silencio >= max_fim or len(seg) >= max_total:
            break
    if not seg or altos < 3:   # estalo/tosse (menos de ~240 ms de som alto) não vira fala: o Whisper inventaria texto
        return None
    return wav_bytes(np.concatenate(seg))


_MEMORIA: dict = {"piso": None}   # o ruído de fundo medido na última espera (a próxima começa já sabendo)

# 23/11: depois de "Jarvis" o microfone era FECHADO, o Whisper transcrevia (0,2-0,9 s), o bipe tocava (0,5 s) e o microfone reabria: ~2 s em que
# tudo o que você dissesse se perdia ("Jarvis ... abre o chrome" com uma pausa natural: o comando sumia ou chegava sem as primeiras palavras).
# Agora o MESMO microfone continua aberto até a gravação: o que você fala logo depois do nome fica na fila; se já está falando, o bipe nem toca.
_SESSAO: dict = {"stream": None, "fila": None, "ts": 0.0}
VALIDADE_SESSAO_S = 8.0


def fechar_sessao() -> None:
    st, _SESSAO["stream"], _SESSAO["fila"] = _SESSAO["stream"], None, None
    if st is not None:
        try:
            st.stop()
            st.close()
        except Exception:  # noqa: BLE001
            pass


def sessao_aberta() -> bool:
    return _SESSAO["stream"] is not None and time.time() - _SESSAO["ts"] < VALIDADE_SESSAO_S


def ja_esta_falando(ganho: Callable[[], float] = lambda: 1.0) -> bool:
    """Já há fala (pelo menos BLOCOS_INICIO blocos seguidos acima do limite) na fila da sessão aberta? Não consome nada."""
    fila = _SESSAO["fila"]
    if fila is None:
        return False
    limite = limite_efetivo(_MEMORIA["piso"] if _MEMORIA["piso"] is not None else PISO_INICIAL)
    seguidos = 0
    for _ in range(3):   # a fila é mexida pelo callback do microfone enquanto lemos: copia de novo se mudou no meio
        try:
            blocos = list(fila.queue)
            break
        except RuntimeError:
            blocos = []
    for b in blocos:
        rms = float(np.sqrt(np.mean(np.square(b.astype(np.float32))))) * ganho()
        seguidos = seguidos + 1 if rms > limite else 0
        if seguidos >= BLOCOS_INICIO:
            return True
    return False


def esvaziar_fila() -> int:
    """Joga fora o que já está na fila (silêncio antes do bipe). Devolve quantos blocos."""
    fila, n = _SESSAO["fila"], 0
    while fila is not None:
        try:
            fila.get_nowait()
            n += 1
        except Exception:  # noqa: BLE001 (fila vazia)
            break
    return n


def tomar_sessao() -> tuple | None:
    """(fila, parar) da sessão aberta, para a gravação usar; None se não há. A gravação fecha o microfone no fim (fechar_sessao)."""
    if not sessao_aberta():
        fechar_sessao()
        return None
    return _SESSAO["fila"], _SESSAO["stream"]


VIDA = {"fn": lambda: None}   # 22/12: o jarvis_escuta liga aqui o jarvis_instancia.sinal_de_vida (o laço de espera dá sinal a cada bloco)


def esperar(transcrever: Callable[[bytes], str], *, jogo_aberto=lambda: None, pausado=lambda: False,
            ganho=lambda: 1.0, ao_acordar=lambda t: None, info=print, sinal=lambda nome: None, depurar=None,
            continuar_em_jogo: bool = False, manter_aberto: bool = False, ao_ruido: Callable[[int], None] | None = None) -> str | None:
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
                bloco = fila.get(timeout=5)
                parados = 0
                try:
                    VIDA["fn"]()
                except Exception:  # noqa: BLE001
                    pass
                yield bloco
            except queue.Empty:
                parados += 1
                info("Aviso: o microfone não está entregando áudio (desconectado ou em uso por outro programa?).")
                if parados >= 2:   # 10 s (era 30 s)
                    raise RuntimeError("microfone sem áudio por 10 s; reabrindo")

    fechar_sessao()
    stream = sd.InputStream(samplerate=TAXA, channels=1, dtype="int16", blocksize=BLOCO, callback=callback)
    stream.start()
    ficou = False
    try:
        r = ouvir_chamada(fonte(), transcrever, jogo_aberto=jogo_aberto, pausado=pausado, ganho=ganho,
                          ao_acordar=ao_acordar, info=info, sinal=sinal, depurar=depurar,
                          piso_inicial=_MEMORIA["piso"], estado=_MEMORIA, continuar_em_jogo=continuar_em_jogo, ao_ruido=ao_ruido)
        if manter_aberto and r == "":   # só o nome, sem comando junto: o microfone fica aberto para a gravação que vem logo em seguida
            _SESSAO.update(stream=stream, fila=fila, ts=time.time())
            ficou = True
        return r
    finally:
        if not ficou:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                pass
