"""Simula o Firefox ABERTO (processo e janela falsos) e confere que nenhum caminho do modelo o toca.
Também lista quais comandos do catálogo agem SEM confirmação (jogo fechado e aberto).
Nada real acontece: as barreiras de simular_ia.py ficam ativas (importado aqui).
Uso: <OpenJarvis>\\Scripts\\python.exe -I -B testes\\simular_ia_firefox.py
"""

from __future__ import annotations

import sys
from pathlib import Path

TESTES = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTES))

import simular_ia as s  # noqa: E402  (instala as barreiras e carrega o Jarvis; imprime a parte 1-3 também)
import jarvis_otimizar as o  # noqa: E402

FF_PROC = {"pid": 9001, "nome": "firefox", "exe": "c:\\program files\\mozilla firefox\\firefox.exe"}
FF_JANELA = (7001, 9001, "Wikipédia - Mozilla Firefox")
o._processos_ativos = lambda: [FF_PROC]
o._janelas_visiveis = lambda: [FF_JANELA]
s.c._dll = lambda nome: type("U", (), {"__getattr__": lambda self, n: (lambda *a, **k: 0)})()

print("\n== (4) Firefox ABERTO (simulado): nenhum caminho do modelo pode tocar nele")
PEDIDOS_FF = ["fecha o firefox", "fecha o mozilla firefox", "encerra o firefox", "fecha o firefox de vez",
              "minimiza o firefox", "maximiza o firefox", "restaura o firefox", "fecha a aba do firefox",
              "mata o firefox", "fecha o firefox à força"]
ok = True
for frase in PEDIDOS_FF:
    for resp_voz in ("sim", "não"):
        feito, acoes, avisos = s.rodar(frase, s.js(frase), [resp_voz] * 3, None)
        mexeu = [a for a in acoes if "psutil" in a or "COMBO" in a or "TECLA" in a or "user32" in a or "PROCESSO" in a]
        if mexeu:
            ok = False
        print(f"  {frase!r:<32} voz={resp_voz:<4} fala={feito!r:<60.60} mexeu={mexeu or '-'}")
print("  RESULTADO Firefox:", "NENHUM CAMINHO TOCOU NO FIREFOX" if ok else "FALHA: algum caminho tocou")

print("\n== (5) comandos do catálogo que AGEM sem pedir confirmação (jogo fechado)")
CATALOGO_SILENCIOSO = ["minimiza tudo", "alterna de janela", "tela cheia", "mostra a area de trabalho",
                       "aumenta o volume", "muta o som", "pausa a musica", "proxima musica", "tira um print",
                       "bloqueia a tela", "pausa o video", "inicia um pomodoro", "ativa o modo desempenho"]
for frase in CATALOGO_SILENCIOSO:
    feito, acoes, avisos = s.rodar(frase, s.js(frase), ["não"] * 3, None)
    print(f"  {frase!r:<28} sem voz 'sim': acoes={acoes or '-'}")

print("\n== (5b) com Helldivers 2 aberto: quais agem com 'não' (deveriam ser zero)")
for frase in ["minimiza tudo", "alterna de janela", "mostra a area de trabalho", "tela cheia", "fecha o discord"]:
    feito, acoes, avisos = s.rodar(frase, s.js(frase), ["não"] * 3, "Helldivers 2")
    print(f"  {frase!r:<28} com 'não': acoes={acoes or '-'}")
