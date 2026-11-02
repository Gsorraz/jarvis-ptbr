"""Gera jarvis.ico (anéis azuis do pop-up do Jarvis). Rodar:
  uv run --project %LOCALAPPDATA%\\OpenJarvis\\src --with pillow python criar_icone.py
"""

import math
from pathlib import Path

from PIL import Image, ImageDraw

TAM = 256
CIANO = (53, 240, 255, 255)
AZUL = (45, 184, 255, 255)


def desenhar(tam: int = TAM) -> Image.Image:
    esc = tam / 256
    img = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = tam / 2

    def anel(r, **kw):
        d.ellipse((c - r * esc, c - r * esc, c + r * esc, c + r * esc), **kw)

    def arco(r, ini, ext, larg, cor):
        d.arc((c - r * esc, c - r * esc, c + r * esc, c + r * esc), ini, ini + ext,
              fill=cor, width=max(1, round(larg * esc)))

    anel(126, fill=(3, 16, 38, 255))
    anel(118, outline=(22, 74, 120, 255), width=max(1, round(2 * esc)))
    for ini, ext, larg in ((20, 60, 9), (140, 36, 7), (215, 95, 9), (320, 24, 7)):
        arco(108, ini, ext, larg, CIANO)
    for k in range(60):                      # régua de marcas
        ang = math.radians(k * 6)
        a, b = 88 * esc, (97 if k % 5 else 103) * esc
        d.line((c + a * math.cos(ang), c - a * math.sin(ang), c + b * math.cos(ang), c - b * math.sin(ang)),
               fill=CIANO if k % 5 == 0 else (42, 127, 184, 255), width=max(1, round(2 * esc)))
    arco(76, 100, 250, 9, AZUL)
    anel(56, outline=(14, 90, 134, 255), width=max(1, round(14 * esc)))
    anel(56, outline=CIANO, width=max(1, round(5 * esc)))
    anel(8, fill=(191, 239, 255, 255))
    return img


if __name__ == "__main__":
    destino = Path(__file__).resolve().parent / "jarvis.ico"
    desenhar().save(destino, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print("ícone gerado:", destino)
