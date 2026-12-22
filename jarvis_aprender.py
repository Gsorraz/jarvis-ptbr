"""Aprendizado local do Jarvis: aprende com os traces (jarvis_traces.py) e com uma semente inicial de frases.

O que ele aprende: "frase falada -> comando" (ex.: "passa esse vídeo" -> "próximo vídeo"). Esses pares vão para o modelo como
EXEMPLOS (few-shot), só os 4 mais parecidos com a frase de agora. Eles NÃO executam sozinhos: quem decide o comando continua sendo
o modelo (e a segunda camada de segurança do jarvis_ia). Exemplo que roda direto sem modelo continua exigindo o seu "sim"
(jarvis_extras.exemplo_exato).

Como aprende (tudo derivado do traces.db, então dá para reconstruir e para auditar):
- um par vira "aprendido" depois de MIN_VEZES (3) sucessos com o mesmo comando, dominando as outras traduções da mesma frase;
- se o Gian corrige ("não", "errado"...) logo depois, o trace vira falha e o par é BLOQUEADO (falhas >= metade dos sucessos);
- fala sobre WhatsApp/mensagem, senha etc. nunca entra (a ponte nem grava) e o comando tem que passar na lista permitida;
- nada duplica: o que já é exemplo confirmado, atalho seu, comando cadastrado ou igual ao próprio comando é ignorado.

A SEMENTE são ~70 jeitos naturais de pedir o que o catálogo já faz (feita uma vez, refeita só se SEMENTE_VERSAO subir).

Arquivo: ~/.openjarvis/jarvis-aprendido.json. Para ver/apagar/resetar: aprendizado.ps1 (ou python jarvis_aprender.py ver).
Sem dependência do resto do Jarvis (só stdlib + jarvis_traces), para o aprendizado.ps1 usar; as validações vêm por parâmetro.
"""
from __future__ import annotations

import difflib
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import jarvis_traces as jt

PASTA = Path.home() / ".openjarvis"
ARQ = PASTA / "jarvis-aprendido.json"
MIN_VEZES = 3
MAX_AUTO = 80
SEMENTE_VERSAO = 1
LIMIAR_PARECIDO = 0.45
MARCA_ESPELHO = "<!-- gerado pelo Jarvis: pode apagar; se você editar, apague esta linha e eu passo a respeitar o arquivo -->"

_TRAVA = threading.RLock()
_ROTINA = threading.Lock()

norm = jt.norm

# (frase natural, comando do catálogo). Todo comando daqui passa por validar() antes de entrar.
SEMENTE: list[tuple[str, str]] = [
    ("coloca em tela cheia", "tela cheia"), ("bota o vídeo em tela cheia", "tela cheia"), ("maximiza o vídeo", "tela cheia"),
    ("volta para a janela normal", "sai da tela cheia"), ("tira da tela cheia", "sai da tela cheia"),
    ("pula esse vídeo", "próximo vídeo"), ("passa o vídeo", "próximo vídeo"), ("volta o vídeo", "vídeo anterior"),
    ("para o vídeo", "pausa o vídeo"), ("dá um pause no vídeo", "pausa o vídeo"), ("liga as legendas", "liga a legenda"),
    ("para a música", "pausa a música"), ("dá um pause na música", "pausa a música"), ("volta a música", "continua a música"),
    ("pula essa música", "próxima música"), ("passa essa música", "próxima música"), ("volta a faixa anterior", "música anterior"),
    ("qual é essa música", "que música é essa"), ("que som é esse", "que música é essa"),
    ("sobe o volume", "aumenta o volume"), ("põe mais alto", "aumenta o volume"), ("dá uma aumentada no som", "aumenta o volume"),
    ("diminui o volume", "abaixa o volume"), ("baixa o som", "abaixa o volume"), ("tira um pouco do som", "abaixa o volume"),
    ("coloca o volume em 30", "volume em 30"), ("deixa o volume em 50", "volume em 50"),
    ("tira o som", "muta o som"), ("silencia o computador", "muta o som"), ("devolve o som", "volta o som"), ("desmuta o som", "volta o som"),
    ("que horas são agora", "que horas são"), ("me diz a hora", "que horas são"), ("qual a data de hoje", "que dia é hoje"),
    ("como tá o tempo lá fora", "como está o tempo"), ("preciso de guarda-chuva amanhã", "vai chover amanhã"),
    ("como tá o tempo em campinas", "como está o tempo em campinas"), ("como está o pc", "como está o computador"),
    ("o pc está lento", "o que está pesando"), ("o que está travando o computador", "o que está pesando"),
    ("quanto de espaço sobrou no c", "quanto espaço livre tem no disco c"),
    ("abre o navegador", "abre o chrome"), ("abre o youtube", "abre o site youtube"), ("abre o gmail", "abre o site gmail"),
    ("abre o github", "abre o site github"), ("abre a pasta de downloads", "abre a pasta downloads"),
    ("abre meus documentos", "abre a pasta documentos"), ("abre as fotos", "abre a pasta imagens"),
    ("abre a pasta de músicas", "abre a pasta musicas"), ("abre a pasta de vídeos", "abre a pasta videos"),
    ("vai para a área de trabalho", "mostra a área de trabalho"), ("minimiza todas as janelas", "minimiza tudo"),
    ("esconde tudo", "minimiza tudo"), ("troca de janela", "alterna de janela"), ("muda de janela", "alterna de janela"),
    ("tira uma foto da tela", "tira um print"), ("captura a tela", "tira um print"),
    ("abre uma aba nova", "abre uma nova aba"), ("vai para a próxima guia", "próxima aba"), ("volta uma guia", "aba anterior"),
    ("reabre a última aba", "reabre a aba fechada"),
    ("quais lembretes eu tenho", "quais são meus lembretes"), ("me avisa daqui a 20 minutos de tomar água", "me lembra em 20 minutos de tomar água"),
    ("cronômetro de 5 minutos", "timer de 5 minutos"), ("marca 15 minutos", "timer de 15 minutos"),
    ("o que tem na lista", "o que tem na lista de compras"),
    ("lê o que está copiado", "lê o que eu copiei"), ("resume o texto copiado", "resume o que eu copiei"),
    ("vou jogar", "modo jogo"), ("modo de jogo", "modo jogo"), ("terminei de jogar", "modo normal"),
    ("começa um pomodoro", "inicia um pomodoro"), ("atualiza as pastas", "atualiza minhas pastas"), ("que discos eu tenho", "quais discos eu tenho"),
    ("procura no google receita de bolo", "pesquisa receita de bolo no google"),
]


# ------------------------------------------------------------------ arquivo
def _vazio() -> dict:
    return {"versao": 1, "semente_versao": 0, "itens": [], "bloqueados": []}


def ler() -> dict:
    """Lê o arquivo. Leitura que falha por um instante (outro processo trocando o arquivo) é tentada de novo antes de desistir,
    para uma falha passageira não virar "vazio" e apagar o aprendido na próxima gravação."""
    for tentativa in range(3):
        try:
            d = json.loads(ARQ.read_text("utf-8-sig"))
            if isinstance(d, dict) and isinstance(d.get("itens"), list):
                d.setdefault("semente_versao", 0)
                d.setdefault("bloqueados", [])
                return d
            break
        except FileNotFoundError:
            break
        except Exception:  # noqa: BLE001 (quebrado/bloqueado: tenta de novo; no fim recomeça vazio, nunca derruba o Jarvis)
            time.sleep(0.05 * (tentativa + 1))
    return _vazio()


def gravar(d: dict) -> bool:
    with _TRAVA:
        try:
            ARQ.parent.mkdir(parents=True, exist_ok=True)
            tmp = ARQ.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, ARQ)
            return True
        except OSError:
            return False


def _chave(fala: str, cmd: str) -> str:
    return f"{norm(fala)}|{norm(cmd)}"


def _duplicada(fala: str, cmd: str, d: dict, existentes: set[str]) -> bool:
    fn = norm(fala)
    if not fn or fn == norm(cmd) or fn in existentes:
        return True
    return any(norm(x["fala"]) == fn or (norm(x["cmd"]) == norm(cmd) and difflib.SequenceMatcher(None, norm(x["fala"]), fn).ratio() >= 0.92)
               for x in d["itens"])


# ------------------------------------------------------------------ semente inicial
def semear(validar: Callable[[str, str], bool] | None = None, existentes: Callable[[], set] | None = None, forcar: bool = False) -> dict:
    """Põe a SEMENTE no arquivo (uma vez por SEMENTE_VERSAO). Sem duplicar: pula o que já existe (exemplos confirmados, atalhos, comandos
    cadastrados, frase igual ao comando). Devolve {"novos": n, "pulados": n}."""
    with _TRAVA:
        d = ler()
        if d["semente_versao"] >= SEMENTE_VERSAO and not forcar:
            return {"novos": 0, "pulados": 0, "ja_feita": True}
        ex = {norm(x) for x in (existentes() if existentes else set())}
        novos = pulados = 0
        for fala, cmd in SEMENTE:
            if _duplicada(fala, cmd, d, ex) or (validar is not None and not validar(fala, cmd)):
                pulados += 1
                continue
            d["itens"].append({"fala": fala, "cmd": cmd, "origem": "semente", "vezes": 0, "falhas": 0, "ts": time.time()})
            novos += 1
        d["semente_versao"] = SEMENTE_VERSAO
        gravar(d)
        return {"novos": novos, "pulados": pulados, "ja_feita": False}


# ------------------------------------------------------------------ aprender com os traces
def minerar(validar: Callable[[str, str], bool] | None = None, existentes: Callable[[], set] | None = None, dias: int = jt.RETENCAO_DIAS) -> dict:
    """Relê os traces e atualiza o arquivo: promove pares com MIN_VEZES sucessos, atualiza contagens e bloqueia o que o Gian corrigiu.
    Devolve {"novos": [(fala, cmd)], "bloqueados": [(fala, cmd)]}."""
    traces = jt.ler(dias)
    sucessos: dict[str, dict] = {}   # fala_norm -> {cmd_norm: [vezes, cmd, fala]}
    falhas: dict[str, int] = {}      # chave -> falhas
    for t in traces:
        cs = t["comandos"]
        if len(cs) != 1:             # só pedidos de UM comando: o par frase -> comando fica claro
            continue
        cmd = cs[0]["cmd"]
        k = _chave(t["fala"], cmd)
        if t["outcome"] == "failure" or t["feedback"] == 0.0:
            falhas[k] = falhas.get(k, 0) + 1
        elif t["outcome"] == "success":
            por_cmd = sucessos.setdefault(t["fala_norm"], {})
            reg = por_cmd.setdefault(norm(cmd), [0, cmd, t["fala"]])
            reg[0] += 1
    with _TRAVA:
        d = ler()
        ex = {norm(x) for x in (existentes() if existentes else set())}
        novos: list = []
        # contagens dos itens que já existem (semente e aprendidos)
        for it in d["itens"]:
            k = _chave(it["fala"], it["cmd"])
            it["vezes"] = (sucessos.get(norm(it["fala"]), {}).get(norm(it["cmd"])) or [0])[0]
            it["falhas"] = falhas.get(k, 0)
        # promoção
        for fn, por_cmd in sucessos.items():
            total = sum(r[0] for r in por_cmd.values())
            cn, (vezes, cmd, fala) = max(por_cmd.items(), key=lambda kv: kv[1][0])
            if vezes < MIN_VEZES or vezes < 2 * (total - vezes):   # precisa dominar as outras traduções da mesma frase
                continue
            if _chave(fala, cmd) in set(d["bloqueados"]) or _duplicada(fala, cmd, d, ex) or (validar is not None and not validar(fala, cmd)):
                continue
            d["itens"].append({"fala": fala, "cmd": cmd, "origem": "auto", "vezes": vezes, "falhas": falhas.get(_chave(fala, cmd), 0),
                               "ts": time.time()})
            novos.append((fala, cmd))
        # bloqueio: correções do Gian derrubam o par (semente ou aprendido)
        bloqueados: list = []
        for it in d["itens"]:
            k = _chave(it["fala"], it["cmd"])
            if it["falhas"] >= 1 and it["falhas"] * 2 >= it["vezes"]:
                if k not in d["bloqueados"]:
                    d["bloqueados"].append(k)
                    bloqueados.append((it["fala"], it["cmd"]))
            elif k in d["bloqueados"] and it["falhas"] == 0:
                d["bloqueados"].remove(k)   # os traces com a correção já expiraram: libera de novo
        # teto: aprendidos mais fracos saem primeiro (a semente não conta no teto)
        autos = [x for x in d["itens"] if x["origem"] == "auto"]
        if len(autos) > MAX_AUTO:
            sobra = sorted(autos, key=lambda x: (x["vezes"], x["ts"]))[:len(autos) - MAX_AUTO]
            d["itens"] = [x for x in d["itens"] if not any(x is s for s in sobra)]
        gravar(d)
        return {"novos": novos, "bloqueados": bloqueados}


def depois_da_rodada(validar=None, existentes=None, log: Callable[[str], None] | None = None) -> None:
    """Chame depois de gravar um trace: reaprende em segundo plano (uma rotina por vez; nunca atrasa nem derruba o Jarvis)."""
    def rotina() -> None:
        if not _ROTINA.acquire(blocking=False):
            return
        try:
            r = minerar(validar, existentes)
            if log:
                for fala, cmd in r["novos"]:
                    log(f"Aprendizado: aprendi {fala!r} -> {cmd!r} (3 acertos seguidos).")
                for fala, cmd in r["bloqueados"]:
                    log(f"Aprendizado: parei de usar {fala!r} -> {cmd!r} (você corrigiu).")
        except Exception:  # noqa: BLE001
            pass
        finally:
            _ROTINA.release()
    threading.Thread(target=rotina, name="jarvis-aprender", daemon=True).start()


# ------------------------------------------------------------------ uso no prompt
def exemplos_para(fala: str, n: int = 4, limiar: float = LIMIAR_PARECIDO) -> list[tuple[str, str]]:
    """Até n pares (frase, comando) parecidos com a frase de agora (semente + aprendidos, sem os bloqueados)."""
    fn = norm(fala)
    if not fn:
        return []
    d = ler()
    bloq = set(d["bloqueados"])
    pares = sorted(((difflib.SequenceMatcher(None, fn, norm(x["fala"])).ratio(), x) for x in d["itens"]
                    if _chave(x["fala"], x["cmd"]) not in bloq), key=lambda p: -p[0])
    saida, vistos = [], set()
    for r, x in pares:
        if r < limiar or len(saida) >= n:
            break
        if norm(x["cmd"]) in vistos:
            continue
        vistos.add(norm(x["cmd"]))
        saida.append((x["fala"], x["cmd"]))
    return saida


def bloco_agente(fala: str, n: int = 3) -> str:
    """Texto curto para o contexto do agente (vazio se nada parecido). Nunca chame para o modo nuvem."""
    try:
        pares = exemplos_para(fala, n)
    except Exception:  # noqa: BLE001
        return ""
    if not pares:
        return ""
    return "Pedidos parecidos que o Gian já fez (frase -> comando): " + "; ".join(f'"{f}" -> {c}' for f, c in pares) + "."


# ------------------------------------------------------------------ espelho da persona do OpenJarvis (SOUL/USER/MEMORY.md)
def _pode_escrever(p: Path) -> bool:
    try:
        return (not p.exists()) or MARCA_ESPELHO in p.read_text("utf-8", errors="replace")
    except OSError:
        return False


def espelhar(soul: str = "", user: str = "", fatos: list | None = None, atalhos: list | None = None,
             confirmados: list | None = None, pasta: Path | None = None) -> list[str]:
    """Escreve SOUL.md / USER.md / MEMORY.md em ~/.openjarvis para as ferramentas do OpenJarvis (jarvis ask/chat) conhecerem o que o
    Jarvis sabe. MEMORY.md é montado do zero a cada vez (sem duplicar). Arquivo seu (sem a marca) nunca é sobrescrito.
    O nanobot NÃO lê estes arquivos (ele usa o próprio workspace), então o prompt do Jarvis não cresce."""
    pasta = pasta or PASTA
    pasta.mkdir(parents=True, exist_ok=True)
    escritos = []
    for nome, texto in (("SOUL.md", soul), ("USER.md", user)):
        p = pasta / nome
        if texto.strip() and _pode_escrever(p):
            p.write_text(MARCA_ESPELHO + "\n" + texto.strip() + "\n", "utf-8")
            escritos.append(nome)
    linhas = [MARCA_ESPELHO, "# Memória do Jarvis (espelho; a fonte são os arquivos jarvis-*.json)", ""]
    vistos: set = set()

    def secao(titulo: str, itens: list, fmt: Callable[[object], str] = str) -> None:
        novos = []
        for x in itens:
            t = fmt(x).strip()
            if t and norm(t) not in vistos:
                vistos.add(norm(t))
                novos.append(t)
        if novos:
            linhas.extend([f"## {titulo}", *[f"- {t}" for t in novos[:40]], ""])

    secao("Fatos que o Gian pediu para lembrar", fatos or [])
    secao("Atalhos de voz do Gian (nomes)", atalhos or [])
    secao("Frases que o Jarvis aprendeu (frase -> comando)", confirmados or [])
    p = pasta / "MEMORY.md"
    if _pode_escrever(p):
        p.write_text("\n".join(linhas).rstrip() + "\n", "utf-8")
        escritos.append("MEMORY.md")
    return escritos


def pares_aprendidos(origens=("auto",)) -> list[str]:
    return [f"{x['fala']} -> {x['cmd']}" for x in ler()["itens"] if x["origem"] in origens and _chave(x["fala"], x["cmd"]) not in set(ler()["bloqueados"])]


# ------------------------------------------------------------------ ver / apagar / resetar
def resumo() -> str:
    d = ler()
    bloq = set(d["bloqueados"])
    sem = [x for x in d["itens"] if x["origem"] == "semente"]
    auto = [x for x in d["itens"] if x["origem"] == "auto"]
    ex_arq = PASTA / "jarvis-exemplos.json"
    try:
        lista_ex = json.loads(ex_arq.read_text("utf-8-sig"))
        n_ex = sum(1 for x in lista_ex if isinstance(x, dict) and x.get("confirmado"))
        n_inertes = sum(1 for x in lista_ex if isinstance(x, dict) and not x.get("confirmado"))
    except Exception:  # noqa: BLE001
        n_ex = n_inertes = 0
    linhas = [f"Traces gravados: {jt.contar()} (guardo {jt.RETENCAO_DIAS} dias) em {jt.ARQ}",
              f"Frases da semente: {len(sem)} | aprendidas com o uso: {len(auto)} | bloqueadas: {len(bloq)} ({ARQ})",
              f"Exemplos confirmados com 'sim' (jarvis-exemplos.json): {n_ex} (antigos sem confirmação, inativos: {n_inertes})"]
    if auto:
        linhas.append("Aprendidas com o uso:")
        linhas += [f"  - {x['fala']!r} -> {x['cmd']!r}  ({x['vezes']} acertos, {x['falhas']} correções)" for x in auto]
    if bloq:
        linhas.append("Bloqueadas (você corrigiu): " + "; ".join(sorted(bloq)))
    return "\n".join(linhas)


def _backup() -> Path:
    destino = PASTA / "backups-aprendizado" / time.strftime("%Y%m%d_%H%M%S")
    destino.mkdir(parents=True, exist_ok=True)
    for nome in ("traces.db", "jarvis-aprendido.json", "jarvis-exemplos.json", "jarvis-correcoes.json", "jarvis-memoria.json",
                 "SOUL.md", "USER.md", "MEMORY.md"):
        origem = PASTA / nome
        if origem.exists():
            try:
                shutil.copy2(origem, destino / nome)
            except OSError:
                pass
    return destino


def apagar(tipo: str, backup: bool = True) -> str:
    """tipo: traces | aprendido | semente | exemplos | correcoes | fatos | espelho | tudo (tudo NÃO inclui fatos: use 'fatos')."""
    tipos = {"traces", "aprendido", "semente", "exemplos", "correcoes", "fatos", "espelho", "tudo"}
    if tipo not in tipos:
        return "Tipo desconhecido: " + tipo + ". Use um de: " + ", ".join(sorted(tipos))
    destino = _backup() if backup else None
    feito = []
    if tipo in ("traces", "tudo"):
        feito.append(f"traces apagados: {jt.apagar_tudo()}")
    if tipo in ("aprendido", "semente", "tudo"):
        d = ler()
        manter = [] if tipo in ("tudo",) else [x for x in d["itens"] if x["origem"] != ("auto" if tipo == "aprendido" else "semente")]
        d["itens"] = manter
        if tipo in ("semente", "tudo"):
            d["semente_versao"] = 0
        if tipo in ("aprendido", "tudo"):
            d["bloqueados"] = []
        gravar(d)
        feito.append("aprendido.json atualizado")
    for t, nome in (("exemplos", "jarvis-exemplos.json"), ("correcoes", "jarvis-correcoes.json"), ("fatos", "jarvis-memoria.json")):
        if tipo in (t, "tudo") and not (t == "fatos" and tipo == "tudo"):
            p = PASTA / nome
            if p.exists():
                p.write_text("[]" if t != "correcoes" else "{}", "utf-8")
                feito.append(f"{nome} zerado")
    if tipo in ("espelho", "tudo"):
        for nome in ("SOUL.md", "USER.md", "MEMORY.md"):
            p = PASTA / nome
            if p.exists() and MARCA_ESPELHO in p.read_text("utf-8", errors="replace"):
                p.unlink()
                feito.append(f"{nome} removido")
    return (f"Backup em {destino}\n" if destino else "") + ("; ".join(feito) or "nada a fazer")


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "ver"
    sim = "--sim" in argv
    if cmd in ("ver", "status"):
        print(resumo())
    elif cmd == "exportar":
        destino = Path(argv[2]) if len(argv) > 2 else PASTA / "jarvis-traces.jsonl"
        linhas = jt.ler()
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in linhas), "utf-8")
        print(f"{len(linhas)} traces exportados para {destino}")
    elif cmd == "semear":
        print(semear(forcar="--forcar" in argv))
    elif cmd == "reconstruir":
        print(minerar())
    elif cmd == "apagar" and len(argv) > 2:
        if not sim:
            print("Falta --sim (confirmação). Nada foi apagado.")
            return 2
        print(apagar(argv[2]))
    elif cmd == "resetar":
        if not sim:
            print("Falta --sim (confirmação). Nada foi apagado.")
            return 2
        print(apagar("tudo"))
        if "--fatos" in argv:
            print(apagar("fatos", backup=False))
    else:
        print("Uso: jarvis_aprender.py ver | semear [--forcar] | reconstruir | apagar <tipo> --sim | resetar [--fatos] --sim")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
