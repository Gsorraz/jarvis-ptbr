"""Prepara uma voz nova para o Jarvis (Chatterbox) a partir de qualquer áudio ou vídeo com a fala dela.

    chatterbox\\.venv\\Scripts\\python.exe chatterbox\\adicionar_voz.py ARQUIVO NOME [--inicio 12.5] [--duracao 12] [--apelido clara]

- Converte para mono 24 kHz, escolhe sozinho a janela de ~12 s com fala mais limpa (ou use --inicio),
  normaliza o volume e grava  vozes_ref\\NOME.wav . Nenhuma reinicialização: a voz é lida na primeira fala.
- --apelido grava no config_voz.json  "chatterbox_apelidos": {apelido: NOME}  (o nome falado: "usa a voz clara").
- Só use gravações suas, de quem autorizou ou de domínio público/licença livre: a voz clonada soa como a pessoa.
- Não usa a GPU (só CPU, alguns segundos).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

PASTA = Path(__file__).resolve().parent
SR = 24000


def melhor_janela(audio: np.ndarray, duracao: float) -> float:
    """Início (s) da janela com mais fala contínua e menos ruído de fundo."""
    passo = int(SR * 0.5)
    quadros = max(1, len(audio) // passo)
    rms = np.array([np.sqrt(np.mean(audio[i * passo:(i + 1) * passo] ** 2) + 1e-12) for i in range(quadros)])
    piso = np.percentile(rms, 10)
    fala = rms > max(piso * 4, 0.01)
    n = int(round(duracao / 0.5))
    if quadros <= n:
        return 0.0
    melhor, inicio = -1.0, 0
    for i in range(0, quadros - n + 1):
        janela = fala[i:i + n]
        # fala ocupando a janela toda, sem picos de volume (música/risada/estalo)
        pontos = janela.mean() - 0.3 * (np.std(rms[i:i + n]) / (np.mean(rms[i:i + n]) + 1e-9)) - 0.5 * (piso / (np.mean(rms[i:i + n]) + 1e-9))
        if pontos > melhor:
            melhor, inicio = pontos, i
    return inicio * 0.5


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("arquivo")
    ap.add_argument("nome")
    ap.add_argument("--inicio", type=float, default=None)
    ap.add_argument("--duracao", type=float, default=12.0)
    ap.add_argument("--apelido", default=None)
    ap.add_argument("--forcar", action="store_true", help="troca uma voz que já existe")
    args = ap.parse_args()

    nome = re.sub(r"[^A-Za-z0-9_-]+", "_", args.nome).strip("_")
    if not nome:
        print("Nome inválido (use letras, números, _ ou -).")
        return 1
    destino = PASTA / "vozes_ref" / f"{nome}.wav"
    if any(destino.parent.glob(f"{nome}.*")) and not args.forcar:
        print(f"Já existe uma voz chamada '{nome}'. Escolha outro nome ou use --forcar para trocar.")
        return 1
    cfg_arq = Path.home() / ".openjarvis" / "config_voz.json"
    cfg: dict = {}
    if args.apelido and cfg_arq.exists():
        try:
            cfg = json.loads(cfg_arq.read_text("utf-8-sig"))
        except ValueError:
            print("O config_voz.json está quebrado; não mexo nele. Conserte ou apague o arquivo e rode de novo.")
            return 1
    try:
        import librosa
        import soundfile as sf
    except ImportError:
        print("Rode com o Python do chatterbox:  chatterbox\\.venv\\Scripts\\python.exe chatterbox\\adicionar_voz.py ...")
        return 1
    try:
        audio, _ = librosa.load(args.arquivo, sr=SR, mono=True)
    except Exception as exc:  # noqa: BLE001
        print(f"Não consegui ler o áudio ({type(exc).__name__}). Use um arquivo de áudio comum (wav, mp3, flac, ogg, m4a).")
        return 1
    if len(audio) < SR * 5:
        print("O áudio tem menos de 5 s: preciso de pelo menos 8 a 10 s de fala.")
        return 1
    ini = args.inicio if args.inicio is not None else melhor_janela(audio, args.duracao)
    trecho = audio[int(ini * SR):int((ini + args.duracao) * SR)]
    if len(trecho) < SR * 5:
        print(f"Só há {len(trecho) / SR:.1f}s de áudio a partir de {ini:.1f}s; use um --inicio menor.")
        return 1
    pico = float(np.abs(trecho).max()) or 1.0
    trecho = (trecho / pico * 0.9).astype("float32")
    destino.parent.mkdir(exist_ok=True)
    sf.write(destino, trecho, SR)
    print(f"Voz '{nome}' criada: {destino}  (trecho de {ini:.1f}s a {ini + len(trecho) / SR:.1f}s)")
    if args.apelido:
        cfg.setdefault("chatterbox_apelidos", {})[args.apelido.lower()] = nome
        cfg_arq.parent.mkdir(parents=True, exist_ok=True)
        cfg_arq.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
        print(f"Apelido gravado: diga \"Jarvis, usa a voz {args.apelido}\".")
    else:
        print(f"Diga \"Jarvis, usa a voz {nome.replace('_', ' ')}\".")
    print("Ouça o resultado abrindo o arquivo; se o trecho ficou ruim, rode de novo com --inicio SEGUNDOS.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
