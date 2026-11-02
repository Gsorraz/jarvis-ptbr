"""Teste de voz do Jarvis: mede o seu microfone e a sua voz e diz em qual nível de sensibilidade ele acorda quando você fala "Jarvis".

Rodar (com o Jarvis aberto ou fechado):   .\\calibrar-voz.ps1
Simulação sem microfone (voz sintética):  .\\calibrar-voz.ps1 --simular

O que faz:
  1. mede o ruído do ambiente (3 s de silêncio);
  2. mostra uma barra de volume ao vivo e pede para você dizer "Jarvis" (e frases com o nome) umas 8 vezes;
  3. para cada tentativa, roda o MESMO caminho do Jarvis (corte por energia + Whisper com a dica "Jarvis.") e mostra o
     nível da sua voz, o que o Whisper entendeu e se teria acordado nos níveis normal, alta e máxima;
  4. recomenda o nível, mostra a frequência média da sua voz e, se você quiser, grava o nível escolhido.

Privacidade: o áudio fica só na memória durante o teste (nada é gravado em arquivo) e nada sai do PC. O Jarvis em execução
é pausado sozinho enquanto o teste roda (arquivo jarvis-calibrando.flag, renovado a cada 20 s e apagado ao terminar).
Com Helldivers 2 / Rainbow Six abertos o teste não roda (usa a GPU).
"""

from __future__ import annotations

import atexit
import math
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import jarvis_chamada as ch  # noqa: E402

TAXA = ch.TAXA
BLOCO = ch.BLOCO
ARQ_CALIBRANDO = Path.home() / ".openjarvis" / "jarvis-calibrando.flag"
FRASES = ["Jarvis", "Jarvis", "Jarvis", "Jarvis", "Jarvis, abre o Chrome", "Jarvis, que horas são?", "Hey Jarvis", "Jarvis, pausa a música"]
NIVEIS = {"normal": (0.40, 1.0), "alta": (0.33, 2.0), "maxima": (0.27, 3.0)}   # a mesma tabela do jarvis_escuta (copiada: não importo o Jarvis inteiro à toa)
ORDEM = ["normal", "alta", "maxima"]


# ------------------------------------------------------------------ medidas (funções puras: os testes usam estas)
def dbfs(valor: float) -> float:
    """Nível em dB abaixo do máximo possível do áudio (0 dB = estourando; voz normal de headset fica em -35 a -15)."""
    return 20 * math.log10(max(valor, 1.0) / 32768.0)


def rms(bloco: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(bloco.astype(np.float32))))) if len(bloco) else 0.0


def barra(valor_rms: float, limite: float, largura: int = 44) -> str:
    """Barra de volume de -60 dB a 0 dB, com uma marca "|" onde está o limite para o Jarvis considerar que é fala."""
    def pos(v: float) -> int:
        return max(0, min(largura - 1, int((dbfs(v) + 60) / 60 * largura)))
    cheia, marca = pos(valor_rms), pos(limite)
    linha = ["█" if i <= cheia else "░" for i in range(largura)]
    linha[marca] = "|"
    return "".join(linha)


def medir_ruido(blocos: list) -> dict:
    niveis = [rms(b) for b in blocos] or [0.0]
    return {"medio": float(np.mean(niveis)), "p95": float(np.percentile(niveis, 95)), "max": float(np.max(niveis))}


def silencio_digital(ruido: dict) -> bool:
    """O microfone entregou quase zero absoluto (pico <= 10 de 32768, ~ -70 dB)? Um microfone aberto sempre tem algum chiado
    (-60 a -45 dB): zero exato quer dizer microfone MUDO ou um "noise gate" do headset cortando tudo que está abaixo de
    um volume (e engolindo o começo de falas baixas, como o "J" de "Jarvis")."""
    return ruido["max"] <= 10


AVISO_SILENCIO_DIGITAL = (
    "ATENÇÃO: o microfone entregou silêncio ABSOLUTO (nem o chiado de fundo apareceu). Isso é típico de:\n"
    "    1) microfone MUDO: em muitos headsets, levantar o braço do microfone o silencia; veja também o botão de mudo\n"
    "       no fone/cabo e o ícone de microfone cortado na barra de tarefas do Windows;\n"
    "    2) \"noise gate\" / redução de ruído do headset ou do Windows: corta qualquer som abaixo de um volume e engole o\n"
    "       começo de falas baixas (o \"J\" de Jarvis). Desligue em Configurações > Sistema > Som > Entrada > (seu microfone) >\n"
    "       \"Melhorias de áudio\" / \"Supressão de ruído\", e no software do headset (HyperX NGENUITY), se tiver.")


def estimar_f0(audio: np.ndarray, taxa: int = TAXA) -> float | None:
    """Frequência fundamental média da voz (Hz), por autocorrelação nos trechos mais altos. None = não deu para medir."""
    x = audio.astype(np.float32)
    if len(x) < 2048:
        return None
    quadros = [x[i:i + 1024] for i in range(0, len(x) - 1024, 512)]
    energias = np.array([float(np.sqrt(np.mean(q * q))) for q in quadros])
    corte = max(150.0, 0.4 * float(energias.max()))
    lmin, lmax = int(taxa / 400), int(taxa / 70)
    achados = []
    for q, e in zip(quadros, energias):
        if e < corte:
            continue
        q = q - q.mean()
        ac = np.correlate(q, q, mode="full")[len(q) - 1:]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        lag = lmin + int(np.argmax(ac[lmin:lmax]))
        if ac[lag] > 0.35:
            achados.append(taxa / lag)
    return float(np.median(achados)) if len(achados) >= 3 else None


def descrever_f0(f0: float | None) -> str:
    if f0 is None:
        return "não consegui medir (fale mais alto ou mais perto)"
    tipo = "grave" if f0 < 130 else ("média" if f0 < 200 else "aguda")
    return f"{f0:.0f} Hz (voz {tipo})"


def testar_gravacao(blocos: list, transcrever, niveis: dict | None = None, piso: float | None = None) -> dict:
    """Roda o caminho REAL do Jarvis (ouvir_chamada) sobre uma gravação, uma vez por nível de sensibilidade.
    Devolve {"texto": o que o Whisper ouviu (primeira fala), "niveis": {nivel: {"detectou": bool, "acordou": bool}},
    "rms": nível médio da fala, "pico": pico, "f0": Hz}. A transcrição é feita uma vez por trecho (guardada em cache)."""
    niveis = niveis or NIVEIS
    cache: dict = {}
    textos: list = []

    def transcrever_cache(wav: bytes) -> str:
        if wav not in cache:
            cache[wav] = transcrever(wav)
            textos.append(cache[wav])
        return cache[wav]

    saida: dict = {}
    nivel_voz = {"rms": 0.0, "pico": 0.0}
    for nome, (_lim, ganho) in niveis.items():
        eventos: list = []
        resto = ch.ouvir_chamada(iter(blocos), transcrever_cache, ganho=lambda g=ganho: g, depurar=eventos.append, info=lambda m: None,
                                 piso_inicial=piso)
        falas = [e for e in eventos if e["tipo"] == "fala"]
        if falas and not nivel_voz["rms"]:   # o nível da voz vem do primeiro nível que percebeu a fala (antes só do "alta": saía -90 dB)
            nivel_voz = {"rms": falas[0]["rms"] / ganho, "pico": falas[0]["pico"] / ganho}
        saida[nome] = {"detectou": bool(falas), "acordou": resto is not None}
    todo = np.concatenate(blocos) if blocos else np.zeros(0, dtype=np.int16)
    return {"texto": textos[0] if textos else "", "niveis": saida, "rms": nivel_voz["rms"], "pico": nivel_voz["pico"],
            "f0": estimar_f0(todo)}


def recomendar(resultados: list, ruido: dict, niveis: dict | None = None) -> dict:
    """O nível menos sensível que acordou em pelo menos 85% das tentativas (menos sensível = menos acordar sozinho).
    Se nenhum chega a 90%, o que mais acertou, com o motivo mais provável do que falhou."""
    niveis = niveis or NIVEIS
    total = len(resultados)
    placar = {n: sum(1 for r in resultados if r["niveis"][n]["acordou"]) for n in niveis}
    detectou = {n: sum(1 for r in resultados if r["niveis"][n]["detectou"]) for n in niveis}
    escolhido = next((n for n in ORDEM if n in niveis and total and placar[n] / total >= 0.85), None)
    melhor = escolhido or max((n for n in ORDEM if n in niveis), key=lambda n: (placar[n], -ORDEM.index(n)))
    motivo = ""
    if escolhido is None:
        if detectou[melhor] < total:
            motivo = ("em algumas tentativas o Jarvis nem percebeu que você falou: o microfone está baixo ou mudo. "
                      "Aumente o volume de entrada do microfone no Windows (Configurações > Sistema > Som > Entrada), chegue o headset mais perto da boca "
                      "e confira se o microfone não está mudo (braço levantado, botão do fone).")
        else:
            motivo = ("ele percebeu a fala, mas o Whisper entendeu outra coisa: fale o nome mais devagar e bem articulado, "
                      "ou me mande o que ele ouviu (nas linhas acima) para eu ajustar o reconhecimento.")
    lim, gan = niveis[melhor]
    aviso = ""
    if ruido["p95"] * gan >= 0.7 * ch.MIN_RMS:   # os picos de ruído já chegam perto do limite mínimo de "fala" neste nível
        aviso = "o ruído do seu ambiente já chega perto do limite neste nível: ele pode acordar sozinho com barulho (TV, ventilador)."
    return {"nivel": melhor, "placar": placar, "detectou": detectou, "total": total, "motivo": motivo, "aviso": aviso, "atingiu_90": escolhido is not None}


# ------------------------------------------------------------------ pausar o Jarvis em execução enquanto o teste roda
def marcar_calibrando() -> None:
    """Cria o arquivo que o Jarvis em execução vê como "pausado" e o renova a cada 20 s; apaga ao terminar."""
    def escrever() -> None:
        try:
            ARQ_CALIBRANDO.parent.mkdir(parents=True, exist_ok=True)
            ARQ_CALIBRANDO.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass

    parar = threading.Event()
    escrever()

    def renovar() -> None:
        while not parar.wait(20):
            escrever()

    threading.Thread(target=renovar, name="calibrando", daemon=True).start()

    def limpar() -> None:
        parar.set()
        try:
            ARQ_CALIBRANDO.unlink()
        except OSError:
            pass

    atexit.register(limpar)


# ------------------------------------------------------------------ microfone
def gravar(segundos: float, ao_bloco=None) -> list:
    import queue

    import sounddevice as sd  # type: ignore[import-not-found]

    fila: "queue.Queue[np.ndarray]" = queue.Queue()

    def callback(indata, frames, tempo, status):  # noqa: ARG001
        fila.put(indata[:, 0].copy())

    blocos: list = []
    with sd.InputStream(samplerate=TAXA, channels=1, dtype="int16", blocksize=BLOCO, callback=callback):
        fim = time.time() + segundos
        while time.time() < fim:
            try:
                b = fila.get(timeout=1.0)
            except queue.Empty:
                raise RuntimeError("o microfone não está entregando áudio (desconectado ou em uso exclusivo por outro programa)") from None
            blocos.append(b)
            if ao_bloco:
                ao_bloco(rms(b))
    return blocos


def _medidor(limite_alta: float):
    def mostrar(nivel: float) -> None:
        print(f"\r  volume {barra(nivel, limite_alta)} {dbfs(nivel):6.1f} dB ", end="", flush=True)
    return mostrar


# ------------------------------------------------------------------ voz sintética (--simular)
def _blocos_sinteticos(frase: str, pico: float, sem_voz: bool = False) -> list:
    from vozes import voz_kokoro  # type: ignore[import-not-found]

    rng = np.random.default_rng(1)
    antes = (rng.standard_normal(int(TAXA * 0.9)) * 40).astype(np.int16)
    depois = (rng.standard_normal(int(TAXA * 2.0)) * 40).astype(np.int16)
    if sem_voz:
        audio = np.zeros(0, dtype=np.int16)
    else:
        amostras, sr = voz_kokoro.gerar(frase)
        a = np.asarray(amostras, dtype=np.float32)
        if len(a) == 0:
            return [np.zeros(BLOCO, dtype=np.int16) for _ in range(40)]
        if sr != TAXA:
            a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * TAXA / sr)), np.arange(len(a)), a)
        audio = (a / (np.abs(a).max() or 1) * pico * 32767).astype(np.int16)
    todo = np.concatenate([antes, audio, depois])
    return [todo[i:i + BLOCO] for i in range(0, len(todo) - BLOCO, BLOCO)]


# ------------------------------------------------------------------ roteiro
def principal(argv: list[str]) -> int:
    simular = "--simular" in argv
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    import jarvis_hud
    import jarvis_stt

    jogo = jarvis_hud.jogo_aberto()
    if jogo:
        print(f"{jogo} está aberto. O teste usa a placa de vídeo; feche o jogo e rode de novo.")
        return 1
    import jarvis_escuta as je   # só para pegar o vocabulário do Whisper e gravar o nível escolhido

    print("=" * 66)
    print(" TESTE DE VOZ DO JARVIS")
    print("=" * 66)
    print(" Vou medir o ruído do ambiente e ouvir você dizer \"Jarvis\" umas 8 vezes.")
    print(" O Jarvis em execução fica pausado enquanto isso." + ("  (MODO SIMULAÇÃO: voz sintética)" if simular else ""))
    if not simular:
        marcar_calibrando()
    print("\n Carregando o reconhecimento de fala...", flush=True)
    transcritor = jarvis_stt.Transcritor(prompt=je.VOCABULARIO_STT, info=lambda m: None)
    print(" Pronto:", transcritor.carregar())

    def transcrever(wav: bytes) -> str:
        return transcritor.transcrever(wav, registrar=False, prompt=ch.PROMPT_CHAMADA)

    ganho_alta = NIVEIS["alta"][1]
    limite_alta = ch.limite_efetivo(ch.PISO_INICIAL) / ganho_alta   # marca do medidor: a voz precisa passar dela com o ganho da "alta"
    print("\n PASSO 1 — silêncio. Fique quieto por 3 segundos.")
    if not simular:
        input(" Aperte Enter para começar... ")
        ruido = medir_ruido(gravar(3.0, _medidor(limite_alta)))
        print()
        limite_alta = ch.limite_efetivo(max(5.0, ruido["medio"])) / ganho_alta   # agora a marca usa o ruído MEDIDO do seu ambiente
    else:
        ruido = medir_ruido(_blocos_sinteticos("", 0.0, sem_voz=True))
    print(f"  ruído do ambiente: médio {dbfs(ruido['medio']):.1f} dB | picos {dbfs(ruido['p95']):.1f} dB (quanto mais negativo, mais silencioso)")
    if silencio_digital(ruido) and not simular:
        print("\n " + AVISO_SILENCIO_DIGITAL)
        print("\n  Vou continuar o teste mesmo assim: se a sua voz aparecer na barra, é o noise gate; se a barra não se mexer, é microfone mudo.")

    print("\n PASSO 2 — diga o que aparecer abaixo, com a SUA voz de sempre (não force), em frente ao microfone.")
    print("  A barra mostra o volume; a marca \"|\" é onde o Jarvis passa a considerar que é fala.\n")
    resultados: list = []
    todas_as_vozes: list = []
    pico_sint = [0.25, 0.08, 0.03, 0.12, 0.05, 0.2, 0.06, 0.1]
    for i, frase in enumerate(FRASES):
        jogo = jarvis_hud.jogo_aberto()
        if jogo:   # o jogo pode abrir no meio do teste: para na hora (o teste usa a placa de vídeo)
            print(f"\n {jogo} abriu. Parei o teste para não pesar na partida; rode de novo depois.")
            return 1
        print(f" Tentativa {i + 1}/{len(FRASES)}: diga  \"{frase}\"")
        if not simular:
            input("   Enter, espere 1 segundo e fale... ")
            blocos = gravar(4.5, _medidor(limite_alta))
            print()
        else:
            blocos = _blocos_sinteticos(frase, pico_sint[i % len(pico_sint)])
        r = testar_gravacao(blocos, transcrever, piso=max(5.0, ruido["medio"]))
        resultados.append(r)
        todas_as_vozes.extend(blocos)
        marcas = "  ".join(f"{n} {'✓' if r['niveis'][n]['acordou'] else ('~' if r['niveis'][n]['detectou'] else '✗')}" for n in NIVEIS)
        ouviu = r["texto"] or "(nada)"
        print(f"   voz: nível {dbfs(r['rms']):.1f} dB, pico {dbfs(r['pico']):.1f} dB | Whisper ouviu: {ouviu!r}")
        print(f"   acordaria?  {marcas}      (✓ acordou  ~ percebeu a fala mas não entendeu \"Jarvis\"  ✗ nem percebeu)\n")

    rec = recomendar(resultados, ruido)
    print("=" * 66)
    print(" RESULTADO")
    print("=" * 66)
    for n in ORDEM:
        print(f"  {n:7} acordou {rec['placar'][n]}/{rec['total']}   (percebeu a fala em {rec['detectou'][n]}/{rec['total']})")
    f0 = estimar_f0(np.concatenate(todas_as_vozes) if todas_as_vozes else np.zeros(0, dtype=np.int16))
    print(f"\n  frequência média da sua voz: {descrever_f0(f0)}")
    print(f"  volume médio da sua voz: {dbfs(float(np.mean([r['rms'] for r in resultados]))):.1f} dB")
    print(f"\n  RECOMENDADO: {rec['nivel']}" + ("" if rec["atingiu_90"] else "  (nenhum nível chegou a 85%)"))
    if rec["motivo"]:
        print(f"  Por quê falhou: {rec['motivo']}")
    if rec["aviso"]:
        print(f"  Atenção: {rec['aviso']}")
    if not simular:
        resp = input(f"\n Gravar o nível \"{rec['nivel']}\" como padrão do Jarvis? (s/n) ").strip().lower()
        if resp.startswith("s"):
            print(" ", je.aplicar_nivel(rec["nivel"]), "Vale quando o Jarvis for aberto de novo (ou diga \"sensibilidade " + rec["nivel"] + "\").")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(principal(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\nCancelado.")
        sys.exit(130)
