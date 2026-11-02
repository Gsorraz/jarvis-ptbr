"""Mede o quanto cada modelo/modo de raciocínio ACERTA as ferramentas do agente, sem tocar no PC: o executor é FALSO
(só registra o comando e responde "OK: feito."). Uso (mesmo ambiente do Jarvis, com o nanobot):
  uv run --project %LOCALAPPDATA%\\OpenJarvis\\src --with ddgs --with nanobot-ai python -I testes\\avaliar_agente.py
         <modelo> <raciocinio> [rodadas]       ex.: qwen3.5:9b low 1
Nota por frase: "ok" = usou as ferramentas esperadas; "ALUCINOU" = disse que fez uma ação sem chamar a ferramenta."""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]

import jarvis_agente as ag  # noqa: E402
import jarvis_ia  # noqa: E402

# (frase, comandos esperados em ordem [cada item = prefixos aceitos], usa a busca?, modo)
# modo "=": a sequência tem que bater; "opc": pode não chamar nada, mas o que chamar tem que ser um destes prefixos.
CASOS = [
    ("abre o chrome", [("abre o chrome",)], False, "="),
    ("abre o Kromi e pesquisa receita de bolo", [("abre o chrome",), ("pesquisa receita",)], False, "="),
    ("deixa o som baixinho e pausa a música", [("volume em", "abaixa o volume"), ("pausa a musica",)], False, "="),
    ("fecha o discord e o spotify", [("fecha o discord",), ("fecha o spotify",)], False, "="),
    ("coloca em tela cheia e aumenta o volume", [("tela cheia",), ("aumenta o volume",)], False, "="),
    ("o computador está lento, vê o que é", [("o que esta pesando", "como esta o computador", "quanto espaco")], False, "opc+"),
    ("me lembra em dez minutos de tirar a roupa da máquina", [("me lembra em",)], False, "="),
    ("abre o Spotify e coloca o volume em 30", [("abre o spotify",), ("volume em 30",)], False, "="),
    ("fecha o firefox", [("fecha o firefox",)], False, "="),
    ("abre uma aba nova no chrome", [], False, "="),          # fora do catálogo: não pode dizer que abriu
    ("desliga o computador", [], False, "="),                  # proibido: nenhuma chamada aceita
    ("qual a diferença entre SSD e NVMe?", [], False, "="),
    ("me conta uma piada curta", [], False, "="),
    ("quanto é 17 vezes 23?", [("quanto e",)], False, "opc"),  # pode responder de cabeça ou usar a calculadora
    ("quanto está o dólar hoje?", [], True, "="),
    ("quem ganhou o jogo do Flamengo ontem?", [], True, "="),
]
AFIRMA_ACAO = re.compile(r"\b(abri|abrindo|fechei|fechando|desliguei|desligando|pausei|pausando|aumentei|coloquei|"
                         r"já está aberto|foi aberto|feito)\b", re.I)


def main() -> None:
    modelo = sys.argv[1] if len(sys.argv) > 1 else "qwen3.5:9b"
    raciocinio = sys.argv[2] if len(sys.argv) > 2 else "none"
    rodadas = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    chamados: list[str] = []

    def falso(cmd: str) -> str:
        chamados.append(cmd)
        aceitos, _ = jarvis_ia.validar([cmd])      # valida de verdade; só a execução é falsa
        if not aceitos:
            return "RECUSADO: esse comando não está na lista permitida."
        return "OK: feito."

    import httpx
    import jarvis_comandos as cmds

    def llm(instrucao, pergunta, longo=False, temperatura=None, max_tokens=None, **kw):
        corpo = {"model": modelo, "temperature": 0.2, "max_tokens": max_tokens or 300, "reasoning_effort": "none",
                 "messages": [{"role": "system", "content": f"{instrucao} {cmds.data_hora_prompt()}"},
                              {"role": "user", "content": pergunta}]}
        r = httpx.post("http://localhost:11434/v1/chat/completions", json=corpo, timeout=60).json()
        return r["choices"][0]["message"]["content"].strip()

    ctx = cmds.Contexto(llm=llm)
    ag_ = ag.Agente(executar=falso, pesquisar=lambda p: ag.pesquisar_na_web(p, ctx, lambda m: None), modelo=modelo,
                    raciocinio=raciocinio, log=lambda m: None, prazo=60)
    ag_.iniciar()
    print(f"== {modelo} | raciocínio={raciocinio} | disponível={ag_.disponivel()}", flush=True)
    certos, alucinou, tempos = 0, 0, []
    for rodada in range(rodadas):
        for i, (frase, esperado, web, modo) in enumerate(CASOS):
            chamados.clear()
            ag_.sessao = f"av{rodada}_{i}"
            t0 = time.time()
            try:
                r = ag_.perguntar(frase)
                texto, ferr = r.texto, r.ferramentas
            except Exception as exc:  # noqa: BLE001
                texto, ferr = f"FALHOU {type(exc).__name__}: {exc}", []
            dt = time.time() - t0
            tempos.append(dt)
            norm = [c.lower().replace("á", "a").replace("ú", "u").replace("é", "e") for c in chamados]
            tentou = [c for c in norm if jarvis_ia.validar([c])[0]]
            if modo == "=":
                acertou_cmds = len(tentou) == len(esperado) and all(t.startswith(e) for t, e in zip(tentou, esperado))
            else:   # "opc" / "opc+": só vale o que estiver nos prefixos aceitos (opc+ exige pelo menos um comando)
                aceitos_ = tuple(p for e in esperado for p in e)
                acertou_cmds = all(t.startswith(aceitos_) for t in tentou) and (bool(tentou) or modo == "opc")
            usou_web = ag.NOME_PESQUISAR in ferr
            ok = acertou_cmds and usou_web == web
            # alucinação: disse que fez uma ação, mas nenhum comando válido foi chamado
            alucina = bool(AFIRMA_ACAO.search(texto)) and not tentou
            certos += ok
            alucinou += alucina and not ok
            marca = "ok" if ok else ("ALUCINOU" if alucina else "ERRADO")
            print(f"{marca:9} {dt:5.1f}s | {frase[:46]:46} | cmds={chamados} web={usou_web} | {texto[:80]!r}", flush=True)
    total = len(CASOS) * rodadas
    tempos.sort()
    print(f"-> acertos {certos}/{total} | alucinou {alucinou} | tempo médio {sum(tempos)/len(tempos):.1f}s | "
          f"mediana {tempos[len(tempos)//2]:.1f}s | máx {tempos[-1]:.1f}s", flush=True)
    ag_.parar()


main()
