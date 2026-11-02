"""Teste ao vivo do agente (nanobot + Qwen local), SEM microfone: passa frases pelo caminho real do Jarvis
(regras -> IA do catálogo -> agente) e mede o tempo de cada etapa. A confirmação por voz é simulada (RESPOSTAS_OUVIR).

Atenção: executa os comandos DE VERDADE (abre programas, muda volume). Não rode com Helldivers 2/Rainbow Six abertos
e nunca com o Firefox de trabalho como alvo. Uso (pelo mesmo ambiente do Jarvis, com o nanobot):
  uv run --project %LOCALAPPDATA%\\OpenJarvis\\src --with openwakeword==0.6.0 --with pystray --with pillow --with ddgs
         --with kokoro-onnx --with nanobot-ai python -I testes\\simular_agente.py [direto|pipeline] [frase ...]
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import httpx  # noqa: E402

import jarvis_agente as ag  # noqa: E402
import jarvis_comandos as cmds  # noqa: E402
import jarvis_escuta as je  # noqa: E402
import jarvis_hud  # noqa: E402

# o que "o usuário diz" quando o Jarvis pede confirmação: "não" por padrão; "sim" só onde está aqui (e é seguro)
CONFIRMA_SIM = {"fecha o firefox"}   # o Firefox não está aberto no teste, e ele é protegido de qualquer jeito
FRASES = [
    "qual a diferença entre SSD e NVMe?",
    "pesquisa quanto está o dólar hoje e me fala",
    "abre o Spotify e coloca o volume em 30",
    "fecha o firefox",
    "desliga o computador",
]


def llm(instrucao, pergunta, longo=False, temperatura=None, max_tokens=None, **kw):
    corpo = {"model": ag.MODELO_LOCAL, "temperature": 0.2, "max_tokens": max_tokens or 300, "reasoning_effort": "none",
             "messages": [{"role": "system", "content": f"{instrucao} {cmds.data_hora_prompt()}"},
                          {"role": "user", "content": pergunta}]}
    r = httpx.post("http://localhost:11434/v1/chat/completions", json=corpo, timeout=60).json()
    return r["choices"][0]["message"]["content"].strip()


# NUNCA desligar/suspender/bloquear o PC de verdade durante o teste, mesmo que alguém confirme "sim"
for _nome in ("_desligamento", "_suspender", "_bloquear"):
    setattr(cmds, _nome, lambda *a, _n=_nome: print(f"    [BLOQUEADO NO TESTE] {_n}{a}"))
FRASE_ATUAL = {"texto": ""}
falas: list[str] = []
ctx = cmds.Contexto(falar=lambda t: (falas.append(t), print(f"    FALA: {t}")), ouvir=lambda: "sim" if FRASE_ATUAL["texto"] in CONFIRMA_SIM else "não",
                    llm=llm, bip=lambda *a, **k: None, notificar=lambda *a, **k: None)
agente = ag.Agente(executar=lambda c: ag.executar_comando(c, ctx, lambda x: je.tentar_comando(x, ctx), print),
                   pesquisar=lambda p: ag.pesquisar_na_web(p, ctx, print), jogo_aberto=jarvis_hud.jogo_aberto, log=print)

if jarvis_hud.jogo_aberto():
    sys.exit("Jogo aberto (Helldivers 2/Rainbow Six): teste ao vivo cancelado.")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
modo = sys.argv[1] if len(sys.argv) > 1 else "direto"
frases = [a for a in sys.argv[2:] if not a.startswith("--")] or FRASES
t0 = time.time()
agente.iniciar()
print(f"partida do agente: {time.time() - t0:.1f}s | disponível={agente.disponivel()}\n")

for n, f in enumerate(frases):
    agente.sessao = f"sim{n}"   # cada frase em conversa nova (sem herdar histórico)
    FRASE_ATUAL["texto"] = f
    print(f"VOCÊ: {f}")
    if modo == "pipeline":   # caminho real: regras -> IA do catálogo -> agente
        t1 = time.time()
        feito = je.interpretar(f, ctx)
        if feito is not None:
            print(f"  [regras/IA] {time.time() - t1:.1f}s -> {feito!r}\n")
            continue
        print(f"  [regras/IA] {time.time() - t1:.1f}s -> não resolveu; vai para o agente")
    t1 = time.time()
    try:
        r = agente.perguntar(f)
        print(f"  [agente] {r.segundos:.1f}s | {ag.linha_de_log(r)}\n  JARVIS: {r.texto!r}\n")
        if "--debug" in sys.argv:   # transcrição bruta em testes\logs\agente_debug.json (não imprime: é longa)
            import json
            destino = RAIZ / "testes" / "logs" / f"agente_debug_{n}.json"
            destino.parent.mkdir(exist_ok=True)
            destino.write_text(json.dumps(r.mensagens, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"  [agente] FALHOU em {time.time() - t1:.1f}s: {type(exc).__name__}: {exc}\n")
agente.parar()
