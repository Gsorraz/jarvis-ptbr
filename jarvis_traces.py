"""Ponte de traces: grava cada rodada do agente do Jarvis no traces.db do OpenJarvis (formato oficial: Trace/TraceStep).

Por quê: o Learning do OpenJarvis só aprende com "traces", e o Jarvis conversa pelo nanobot (não por um agente do
OpenJarvis), então nada era gravado. Esta ponte registra, LOCALMENTE, o que foi pedido, quais comandos rodaram e se deram
certo. É a matéria-prima do aprendizado (jarvis_aprender.py) e, no futuro, de um fine-tuning.

Regras de privacidade (valem sempre):
- nunca grava com jogo aberto / modo jogo, nem o que foi marcado como privado (texto lido, WhatsApp, selecionado/copiado);
- nunca grava falas sobre senha/CPF/cartão/pix nem sobre mensagens/WhatsApp;
- o resultado dos comandos e a RESPOSTA do agente NÃO são gravados (só o status: OK, NAO_EXECUTADO, RECUSADO, ERRO, e o tamanho da resposta);
- nada vai para a nuvem; traces com mais de RETENCAO_DIAS dias são apagados;
- qualquer erro aqui é engolido: a ponte NUNCA derruba nem atrasa o Jarvis.

Sem dependência do resto do Jarvis (importa só stdlib e, na hora de gravar, o OpenJarvis), para o aprendizado.ps1 poder usá-la.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

PASTA = Path.home() / ".openjarvis"
ARQ = PASTA / "traces.db"
RETENCAO_DIAS = 30
AGENTE = "jarvis-nanobot"
MAX_FALA = 300          # fala maior que isso (ditado, texto lido) não vira trace
JANELA_SINAL_S = 30.0   # "não, errado" até 30 s depois da resposta vale como correção da rodada anterior
PURGA_A_CADA = 50       # roda a limpeza de traces velhos a cada N gravações

_TRAVA = threading.RLock()
_LOJA = {"obj": None, "falhou_em": 0.0}
_RODADA = {"comandos": []}
_ULTIMO = {"id": None, "ts": 0.0, "fala_norm": "", "pergunta": False, "comandos": 0}
_CONTA = {"n": 0}

_RE_SENSIVEL = re.compile(r"\b(?:senha|senhas|password|token|cpf|cnpj|cartao|cvv|chave (?:secreta|privada|de api|pix)|pix|"
                          r"conta bancaria|agencia|api key)\b")
_RE_MENSAGEM = re.compile(r"\b(?:whatsapp|zap|zapzap|wpp|mensagem|mensagens|msg|recado|recados)\b")
# a frase INTEIRA tem que ser uma correção ("não, abre o youtube" é um pedido novo, não uma correção)
_RE_CORRECAO = re.compile(r"^(?:nao(?: nao)*|nao (?:e|foi|era|pedi) isso|nao errado|errado|errou|esse nao|cancela|cancele|desfaz|desfazer|"
                          r"para com isso|pare com isso)$")
_RE_ELOGIO = re.compile(r"^(?:valeu|obrigad[oa]|perfeito|isso mesmo|isso ai|show|boa|muito bom|era isso|certo)\b")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s)).strip()


def pode_registrar(fala: str, privado: bool = False, jogo: bool = False) -> bool:
    """A fala pode virar trace? (privacidade: ver o topo do arquivo)"""
    if privado or jogo:
        return False
    f = (fala or "").strip()
    if not f or len(f) > MAX_FALA:
        return False
    n = norm(f)
    return not (_RE_SENSIVEL.search(n) or _RE_MENSAGEM.search(n))


def _loja():
    """TraceStore do OpenJarvis (criado sob demanda). None se o OpenJarvis não estiver disponível; tenta de novo depois de 60 s."""
    with _TRAVA:
        if _LOJA["obj"] is not None:
            return _LOJA["obj"]
        if _LOJA["falhou_em"] and time.time() - _LOJA["falhou_em"] < 60:
            return None
        try:
            from openjarvis.traces.store import TraceStore  # type: ignore[import-not-found]
            ARQ.parent.mkdir(parents=True, exist_ok=True)
            _LOJA["obj"] = TraceStore(ARQ)
        except Exception:  # noqa: BLE001
            _LOJA["obj"] = None
            _LOJA["falhou_em"] = time.time()
        return _LOJA["obj"]


def fechar_loja() -> None:
    with _TRAVA:
        try:
            if _LOJA["obj"] is not None:
                _LOJA["obj"].close()
        except Exception:  # noqa: BLE001
            pass
        _LOJA["obj"] = None
        _LOJA["falhou_em"] = 0.0


def _conexao() -> sqlite3.Connection | None:
    try:
        if not ARQ.exists():
            return None
        return sqlite3.connect(str(ARQ), timeout=5)
    except sqlite3.Error:
        return None


# ------------------------------------------------------------------ rodada do agente
def iniciar_rodada() -> None:
    """Chame antes de agente.perguntar: zera a lista de comandos que a rodada vai executar."""
    with _TRAVA:
        _RODADA["comandos"] = []


def nota_comando(cmd: str, resultado: str) -> None:
    """Chamada por executar_comando a cada comando do catálogo. Guarda só o comando e o STATUS (nunca o texto do resultado)."""
    try:
        r = (resultado or "").lstrip()
        status = next((s for s in ("NAO_EXECUTADO", "RECUSADO", "ERRO", "OK") if r.startswith(s)), "OK" if r else "OK")
        with _TRAVA:
            if len(_RODADA["comandos"]) < 8:
                _RODADA["comandos"].append({"cmd": (cmd or "").strip()[:160], "status": status})
    except Exception:  # noqa: BLE001
        pass


def fechar_rodada(fala: str, resposta: str = "", *, acoes_ok: int = 0, negativa: str = "", preset: str | None = None,
                  modelo: str = "", segundos: float = 0.0, privado: bool = False, jogo: bool = False) -> str | None:
    """Grava a rodada como Trace. Devolve o trace_id (ou None se não gravou). Nunca levanta erro."""
    try:
        with _TRAVA:
            comandos = list(_RODADA["comandos"])
            _RODADA["comandos"] = []
        if not pode_registrar(fala, privado, jogo):
            return None
        loja = _loja()
        if loja is None:
            return None
        from openjarvis.core.types import StepType, Trace, TraceStep  # type: ignore[import-not-found]
        agora = time.time()
        passos = [TraceStep(step_type=StepType.TOOL_CALL, timestamp=agora, input={"comando": c["cmd"]}, output={"status": c["status"]})
                  for c in comandos]
        passos.append(TraceStep(step_type=StepType.RESPOND, timestamp=agora, output={"tamanho": len(resposta or "")}))
        if comandos:
            resultado = "success" if (acoes_ok > 0 and not negativa) else "failure"
        else:
            resultado = None   # só conversa: não dá para saber se foi bom
        tr = Trace(query=fala.strip(), agent=AGENTE, model=modelo or "", engine="nuvem" if preset == "nuvem" else "ollama",
                   steps=passos, result="", outcome=resultado, started_at=agora - max(0.0, segundos),
                   ended_at=agora, total_latency_seconds=float(segundos or 0.0),
                   metadata={"fala_norm": norm(fala), "comandos": comandos, "preset": preset or "local", "origem": "voz", "resposta_tamanho": len(resposta or "")})
        loja.save(tr)
        with _TRAVA:
            _ULTIMO.update(id=tr.trace_id, ts=agora, fala_norm=norm(fala), comandos=len(comandos),
                           pergunta="?" in (resposta or "")[-160:])   # o agente perguntou algo: o próximo "não" responde a ELE, não corrige o comando
            _CONTA["n"] += 1
            purgar_agora = _CONTA["n"] % PURGA_A_CADA == 0
        if purgar_agora:
            purgar()
        return tr.trace_id
    except Exception:  # noqa: BLE001
        return None


def sinal_do_usuario(texto: str, agora: float | None = None) -> str:
    """O que o Gian acabou de dizer corrige ou elogia a rodada anterior? Devolve "correcao", "elogio" ou "".
    Só vale até JANELA_SINAL_S depois da resposta. Correção = outcome "failure" + feedback 0.0; elogio = feedback 1.0."""
    try:
        agora = agora if agora is not None else time.time()
        with _TRAVA:
            tid, ts, perguntou, n_cmds = _ULTIMO["id"], _ULTIMO["ts"], _ULTIMO["pergunta"], _ULTIMO["comandos"]
        if not tid or agora - ts > JANELA_SINAL_S or perguntou or not n_cmds:
            return ""   # sem comando na rodada (só conversa) ou com pergunta do agente no ar: "não/errado" não é correção de comando
        n = norm(texto)
        if _RE_CORRECAO.match(n):
            tipo, sql = "correcao", "UPDATE traces SET outcome='failure', feedback=0.0 WHERE trace_id=?"
        elif _RE_ELOGIO.match(n):
            tipo, sql = "elogio", "UPDATE traces SET feedback=1.0 WHERE trace_id=?"
        else:
            return ""
        con = _conexao()
        if con is None:
            return ""
        try:
            with con:
                con.execute(sql, (tid,))
        finally:
            con.close()
        with _TRAVA:
            _ULTIMO.update(id=None)   # um sinal só por rodada
        return tipo
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ leitura e limpeza
def purgar(dias: int = RETENCAO_DIAS) -> int:
    """Apaga traces mais velhos que `dias`. Devolve quantos."""
    con = _conexao()
    if con is None:
        return 0
    try:
        corte = time.time() - dias * 86400
        with con:
            ids = [r[0] for r in con.execute("SELECT trace_id FROM traces WHERE started_at < ?", (corte,))]
            for i in ids:
                con.execute("DELETE FROM trace_steps WHERE trace_id=?", (i,))
                con.execute("DELETE FROM traces WHERE trace_id=?", (i,))
        return len(ids)
    except sqlite3.Error:
        return 0
    finally:
        con.close()


def ler(dias: int = RETENCAO_DIAS, limite: int = 5000) -> list[dict]:
    """Traces recentes (mais novos primeiro) como dicts simples: fala, fala_norm, comandos, outcome, feedback, ts."""
    import json
    con = _conexao()
    if con is None:
        return []
    try:
        corte = time.time() - dias * 86400
        linhas = con.execute("SELECT trace_id, query, outcome, feedback, started_at, metadata, model FROM traces "
                             "WHERE agent=? AND started_at >= ? ORDER BY started_at DESC LIMIT ?", (AGENTE, corte, limite)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    saida = []
    for tid, q, outcome, fb, ts, meta, modelo in linhas:
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            m = {}
        saida.append({"id": tid, "fala": q, "fala_norm": m.get("fala_norm") or norm(q), "comandos": m.get("comandos") or [],
                      "outcome": outcome, "feedback": fb, "ts": ts, "modelo": modelo, "preset": m.get("preset", "")})
    return saida


def contar() -> int:
    con = _conexao()
    if con is None:
        return 0
    try:
        return int(con.execute("SELECT COUNT(*) FROM traces").fetchone()[0])
    except sqlite3.Error:
        return 0
    finally:
        con.close()


def apagar_tudo() -> int:
    """Apaga todos os traces (o aprendizado.ps1 só chama isto depois de um backup e da sua confirmação)."""
    fechar_loja()
    con = _conexao()
    if con is None:
        return 0
    try:
        with con:
            n = int(con.execute("SELECT COUNT(*) FROM traces").fetchone()[0])
            con.execute("DELETE FROM trace_steps")
            con.execute("DELETE FROM traces")
        return n
    except sqlite3.Error:
        return 0
    finally:
        con.close()
