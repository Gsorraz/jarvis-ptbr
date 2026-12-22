"""Testes extras (22/12) da barreira do celular, batimento, fala natural e chamada.

Sem janelas, sem mouse, sem teclado, sem desligar: as primitivas (_dll, subprocess, ler/escrever área,
_combo, _tecla) são dublês que só anotam a chamada. Com jarvis_remoto._LOCAL.ctx setado = pedido do celular;
com ctx None = pedido do PC (nada deve ser barrado).
Rodar:  "%LOCALAPPDATA%\\OpenJarvis\\runtime\\python.exe" -I testes\\testes_extras_celular_22_12.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

os.environ["JARVIS_INDICADOR"] = "0"
os.environ["JARVIS_FALA_IA"] = "0"
os.environ["JARVIS_RESUMO_NUVEM"] = "0"
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import jarvis_comandos as c  # noqa: E402
import jarvis_remoto  # noqa: E402
import jarvis_instancia as ji  # noqa: E402
import jarvis_fala_natural as fn  # noqa: E402
import jarvis_chamada as ch  # noqa: E402
import jarvis_extras as ex  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="jarvis_extras_"))
c.PASTA = TMP
c.ARQ_LEMBRETES = TMP / "lembretes.json"
c.ARQ_MEMORIA = TMP / "memoria.json"

FALHAS: list = []
TOTAL = 0


def confere(nome: str, ok: bool, detalhe: str = "") -> None:
    global TOTAL
    TOTAL += 1
    if not ok:
        FALHAS.append(f"{nome}: {detalhe}")
        print(f"  FALHOU  {nome}  {detalhe}")


CHAMADAS: list = []


def _gravador(nome):
    def f(*a, **k):
        CHAMADAS.append((nome, a))
        return "texto copiado de teste" if nome == "ler_area" else None
    return f


DLL = mock.MagicMock()
c._dll = lambda nome: DLL
c.subprocess = types.SimpleNamespace(run=mock.MagicMock(return_value=types.SimpleNamespace(returncode=0)),
                                     CREATE_NO_WINDOW=0)
c.ler_area = _gravador("ler_area")
c.escrever_area = _gravador("escrever_area")
c._combo = _gravador("combo")
c._desligamento = _gravador("desligamento")
c._abrir_janela_do_pc = lambda *a, **k: None
import jarvis_base as jb  # noqa: E402
jb._abrir_janela_do_pc = lambda *a, **k: None
c.time.sleep = lambda s: None


class Ctx(c.Contexto):
    def __init__(self):
        self.falado: list = []
        super().__init__(falar=self.falado.append, ouvir=lambda: "", llm=lambda *a, **k: "resposta",
                         bip=lambda *a, **k: None, notificar=lambda *a: None)


def celular(ligado: bool):
    jarvis_remoto._LOCAL.ctx = Ctx() if ligado else None


def barrado(fn_, *args) -> str | None:
    """Devolve 'BARRADO' se a barreira levantou, ou o nome da exceção/OK."""
    try:
        fn_(*args)
        return "OK"
    except c.BloqueadoNoCelular:
        return "BARRADO"
    except Exception as e:  # noqa: BLE001
        return f"ERRO:{type(e).__name__}:{e}"


# ----------------------------------------------------------- 1. barreira no celular (primitivas)
celular(True)
CHAMADAS.clear()
confere("celular: colar_texto barrado", barrado(c.colar_texto, "oi") == "BARRADO")
confere("celular: colar_texto nao tocou a area", not any(n in ("ler_area", "escrever_area", "combo") for n, _ in CHAMADAS), str(CHAMADAS))
confere("celular: _tecla(VK_RETURN) barrado", barrado(c._tecla, c.VK_RETURN) == "BARRADO")
confere("celular: _tecla(outra tecla) NAO barrado", barrado(c._tecla, 0x41) == "OK")
confere("celular: _suspender barrado", barrado(c._suspender) == "BARRADO")
confere("celular: _suspender nao chamou powrprof", not DLL.SetSuspendState.called)
celular(False)
confere("PC: _suspender roda (dublê)", barrado(c._suspender) == "OK" and DLL.SetSuspendState.called)
DLL.reset_mock()

# ----------------------------------------------------------- 2. _desligamento real (subprocess de mentira)
import importlib  # noqa: E402
# recarrega só a função real a partir do módulo (sem alterar o dublê global): usa o código do arquivo
ns: dict = {}
codigo = (RAIZ / "jarvis_comandos.py").read_text(encoding="utf-8")
trecho = codigo[codigo.index("def _desligamento("):codigo.index("def _suspender(")]
ns.update({"barrar_celular": c.barrar_celular, "subprocess": c.subprocess})
exec(trecho, ns)  # noqa: S102 - só a função real, isolada
rec = c.subprocess.run
celular(True)
rec.reset_mock()
confere("celular: shutdown /s barrado (sem subprocess)", barrado(ns["_desligamento"], "/s", "/t", "0") == "BARRADO" and not rec.called)
confere("celular: shutdown /a (cancelar) NAO barrado", barrado(ns["_desligamento"], "/a") == "OK" and rec.called
        and rec.call_args[0][0] == ["shutdown", "/a"])
celular(False)
rec.reset_mock()
confere("PC: shutdown /s roda (subprocess de mentira)", barrado(ns["_desligamento"], "/s") == "OK" and rec.called)

# ----------------------------------------------------------- 3. barreira em _area (ler área copiada)
celular(True)
CHAMADAS.clear()
confere("celular: 'le o texto copiado' nao le a area", not any(n == "ler_area" for n, _ in CHAMADAS), str(CHAMADAS))
try:
    ret = c._area(c.Fala("le o texto copiado"), Ctx())
except Exception as e:  # noqa: BLE001
    ret = f"ERRO {e}"
confere("celular: _area devolve MSG_SO_NO_PC", ret == c.MSG_SO_NO_PC, str(ret)[:80])
celular(False)
CHAMADAS.clear()
try:
    ret = c._area(c.Fala("le o texto copiado"), Ctx())
except Exception as e:  # noqa: BLE001
    ret = f"ERRO {e}"
confere("PC: _area le a area (nao barra)", any(n == "ler_area" for n, _ in CHAMADAS) and ret != c.MSG_SO_NO_PC, str(ret)[:80])

# ----------------------------------------------------------- 4. _agendar_acao
celular(True)
try:
    ret = c._agendar_acao(c.Fala("desliga o computador em 30 minutos"), Ctx())
except Exception as e:  # noqa: BLE001
    ret = f"ERRO {e}"
confere("celular: agendar desligar em 30 min -> MSG_SO_NO_PC", ret == c.MSG_SO_NO_PC, str(ret)[:80])
try:
    ret = c._agendar_acao(c.Fala("reinicia às 23h"), Ctx())
except Exception as e:  # noqa: BLE001
    ret = f"ERRO {e}"
confere("celular: agendar reiniciar às 23h -> MSG_SO_NO_PC", ret == c.MSG_SO_NO_PC, str(ret)[:80])
celular(False)
CHAMADAS.clear()
try:
    ret = c._agendar_acao(c.Fala("desliga o computador em 30 minutos"), Ctx())
except Exception as e:  # noqa: BLE001
    ret = f"ERRO {e}"
confere("PC: agendar desligar em 30 min NAO e barrado", ret != c.MSG_SO_NO_PC and not str(ret).startswith("ERRO"), str(ret)[:80])

# ----------------------------------------------------------- 5. variável JARVIS_REMOTO_TUDO=1 libera
os.environ["JARVIS_REMOTO_TUDO"] = "1"
celular(True)
confere("REMOTO_TUDO=1: _tecla RETURN liberado", barrado(c._tecla, c.VK_RETURN) == "OK")
os.environ.pop("JARVIS_REMOTO_TUDO", None)
celular(False)

# ----------------------------------------------------------- 6. _hora_absoluta
confere("hora 25 -> None", c._hora_absoluta("as 25 horas") is None, str(c._hora_absoluta("as 25 horas")))
confere("minuto 70 -> None", c._hora_absoluta("as 8 horas e 70 minutos") is None)
ha = c._hora_absoluta("as 8 horas e vinte e dois")
confere("minutos compostos 'vinte e dois' -> :22", bool(ha) and ha[0].minute == 22, str(ha))
hb = c._hora_absoluta("as 8 e 30")
confere("8h30 continua valendo", bool(hb) and hb[0].minute == 30, str(hb))
m = re.search(c._MN, "vinte e dois")
confere("_MN casa 'vinte e dois' inteiro", bool(m) and m.group(0) == "vinte e dois", str(m and m.group(0)))

# ----------------------------------------------------------- 7. batimento: folga após PC dormir
t0 = 1_000_000.0
DLL_SAVE = dict(ji._ESTADO)
gravados: list = []
ji_ler_orig, ji_gravar_orig = ji.ler, ji._gravar
ji._gravar = lambda d: gravados.append(dict(d))
ji.ler = lambda: {"pid": 7, "ts": t0}
ji._ESTADO.update({"apagado": False, "ultima_batida": t0, "progresso": t0 - 10 * ji.PRAZO_PROGRESSO_S, "avisou": False})
res_dormiu = ji.passo_batimento(7, {"pid": 7}, agora=lambda: t0 + 6 * ji.BATIMENTO_S + 1, aviso=lambda s: None)
confere("batimento: PC dormiu -> folga (ok, nao parado)", res_dormiu == "ok", res_dormiu)
ji._ESTADO.update({"apagado": False, "ultima_batida": t0, "progresso": t0 - 10 * ji.PRAZO_PROGRESSO_S, "avisou": False})
res_travado = ji.passo_batimento(7, {"pid": 7}, agora=lambda: t0 + ji.BATIMENTO_S, aviso=lambda s: None)
confere("batimento: sem folga e laco sem sinal -> parado", res_travado == "parado", res_travado)
ji._ESTADO.clear()
ji._ESTADO.update(DLL_SAVE)
ji.ler, ji._gravar = ji_ler_orig, ji_gravar_orig

# ----------------------------------------------------------- 8. fala natural: N/A e Zona N
for txt, esperado_sem, nome in [("Zona N", "Zona N", "Zona N"), ("N/A", "N/A", "N/A")]:
    out = fn._RE_PALAVRA.sub(fn._abreviacao, txt)
    confere(f"fala natural: '{nome}' nao expande", out == esperado_sem, out)
out = fn._RE_PALAVRA.sub(fn._abreviacao, "N vou")
confere("fala natural: 'N vou' ainda expande", "não" in out.lower(), out)

# ----------------------------------------------------------- 9. chamada: nomes que não são variante
for nome in ("jordana", "jarbas", "jordan"):
    confere(f"chamada: '{nome}' nao e variante", ch.parece_variante(nome) is False)

# ----------------------------------------------------------- 10. copiar seleção: barrado no celular antes de qualquer ação
celular(True)
CHAMADAS.clear()
DLL.reset_mock()
confere("celular: _copiar_selecionado barrado", barrado(ex._copiar_selecionado, "qualquer") == "BARRADO")
confere("celular: _copiar_selecionado sem ação no sistema", not CHAMADAS and not DLL.method_calls)
celular(False)

celular(False)
print(f"testes extras: {TOTAL - len(FALHAS)}/{TOTAL} ok")
for f_ in FALHAS:
    print("FALHA", f_)
sys.exit(1 if FALHAS else 0)
