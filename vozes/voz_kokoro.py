"""Voz do Jarvis com Kokoro (offline, pt-BR).

Vozes pt-BR: pf_dora (feminina), pm_alex (masculina), pm_santa (masculina grave)
A voz e a velocidade vêm de ~/.openjarvis/config_voz.json (ver config_voz.py).

Uso:
    from vozes.voz_kokoro import falar
    falar("Olá Gian, em que posso ajudar?")            # voz da config
    falar("Olá", voz="pf_dora", velocidade=1.1)        # voz explícita
Teste direto:  python voz_kokoro.py pm_alex

O modelo (~325 MB) é carregado UMA vez (carregar()) e reaproveitado; o Jarvis
chama carregar() no início para a primeira resposta não demorar.
Arquivos do modelo: kokoro-v1.0.onnx e voices-v1.0.bin (baixar_modelo_kokoro.ps1).
Procurados em: $JARVIS_VOZES, "pasta_modelos" do config_voz.json, esta pasta.
"""
import importlib.util
import os
import sys
import threading

try:
    from . import config_voz, pronuncia
except ImportError:  # rodando direto: python voz_kokoro.py
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import config_voz
    import pronuncia

PASTA = os.path.dirname(os.path.abspath(__file__))
NOME_MODELO = "kokoro-v1.0.onnx"
NOME_VOZES = "voices-v1.0.bin"
MODELO = os.path.join(PASTA, NOME_MODELO)   # caminhos padrão (compatibilidade)
VOZES = os.path.join(PASTA, NOME_VOZES)
VOZ_PADRAO = config_voz.VOZ_PADRAO

_kokoro = None
_trava = threading.Lock()


def achar_modelos():
    """(caminho do .onnx, caminho do .bin) ou None se não estiverem em lugar nenhum."""
    pastas = [os.environ.get("JARVIS_VOZES"), config_voz.carregar().get("pasta_modelos"), PASTA]
    for pasta in pastas:
        if isinstance(pasta, str) and pasta and os.path.exists(os.path.join(pasta, NOME_MODELO)) \
                and os.path.exists(os.path.join(pasta, NOME_VOZES)):
            return os.path.join(pasta, NOME_MODELO), os.path.join(pasta, NOME_VOZES)
    return None


def disponivel():
    """Dá para falar com o Kokoro? (pacote instalado e arquivos do modelo no lugar)"""
    return importlib.util.find_spec("kokoro_onnx") is not None and achar_modelos() is not None


def carregar():
    """Carrega o modelo uma única vez (as chamadas seguintes devolvem o mesmo)."""
    global _kokoro
    with _trava:
        if _kokoro is None:
            caminhos = achar_modelos()
            if caminhos is None:
                raise FileNotFoundError(
                    "Faltam kokoro-v1.0.onnx e voices-v1.0.bin. Rode vozes\\baixar_modelo_kokoro.ps1.")
            from kokoro_onnx import Kokoro  # type: ignore[import-not-found]
            _kokoro = Kokoro(*caminhos)
        return _kokoro


def aquecer():
    """Carrega e faz uma síntese curta, para a primeira fala de verdade ser rápida."""
    gerar("ok")


_estilos: dict = {}   # voz misturada -> vetor de estilo já calculado


def estilo_da_voz(kokoro, voz):
    """O que passar ao Kokoro: o nome da voz, ou (voz misturada de config_voz.MISTURAS) a média ponderada dos vetores de estilo das vozes base."""
    pesos = config_voz.MISTURAS.get(voz)
    if not pesos:
        return voz
    chave = (voz, tuple(sorted(pesos.items())))
    if chave not in _estilos:
        total = sum(pesos.values()) or 1.0
        estilo = None
        for base, peso in pesos.items():
            parte = kokoro.get_voice_style(base) * (peso / total)
            estilo = parte if estilo is None else estilo + parte
        _estilos[chave] = estilo
    return _estilos[chave]


def gerar(texto, voz=None, velocidade=None):
    """Retorna (amostras numpy float32, sample_rate). voz/velocidade vazias = config_voz.json."""
    cfg = config_voz.carregar()
    voz = voz or cfg["voz"]
    velocidade = velocidade if velocidade is not None else cfg["velocidade"]
    kokoro = carregar()
    texto = pronuncia.aplicar(texto)   # "Spotify" -> "Spotifai": só o que vai à síntese, não o texto mostrado
    with _trava:  # o onnxruntime não gosta de duas sínteses ao mesmo tempo (lembrete + resposta)
        return kokoro.create(texto, voice=estilo_da_voz(kokoro, voz), speed=velocidade, lang="pt-br")


def falar(texto, voz=None, velocidade=None):
    """Fala o texto pelos alto-falantes (bloqueia até terminar)."""
    import sounddevice as sd
    amostras, sr = gerar(texto, voz, velocidade)
    sd.play(amostras, sr)
    sd.wait()


def salvar(texto, arquivo, voz=None, velocidade=None):
    import soundfile as sf
    amostras, sr = gerar(texto, voz, velocidade)
    sf.write(arquivo, amostras, sr)


if __name__ == "__main__":
    voz = sys.argv[1] if len(sys.argv) > 1 else None
    falar("Olá Gian, eu sou o Jarvis. Em que posso ajudar hoje?", voz=voz)
