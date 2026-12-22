"""Uma instância só do Jarvis: avisa se já está aberto e, se o aberto estiver TRAVADO, fecha o antigo e assume.

Por quê (26/11): o Whisper abortou na placa (12:10) e o Jarvis ficou 1 h 30 sem ícone e sem responder; o processo morrera, mas a cadeia do launcher
(cmd -> uv -> python) continuou esperando para sempre e a reabertura automática nunca veio. Abrir o Jarvis de novo só dizia "já está aberto" (o
mutex do Windows) ou deixava processos velhos para trás.

Como funciona:
- ao abrir, o Jarvis grava ~/.openjarvis/jarvis-instancia.json (pid, hora de criação, cadeia de processos pais) e atualiza "ts" a cada 10 s (batimento);
- quem tenta abrir um segundo Jarvis olha esse arquivo:
    * "saudavel": processo vivo e batimento recente (< 45 s)  -> só AVISA que já está aberto (não mexe em nada);
    * "travado": processo morto ou sem batimento há 90 s ou mais -> FECHA o antigo (e o launcher preso dele) e assume;
    * "livre": nada gravado e sem mutex -> abre normalmente;
- só encerra processos pelo PID gravado e só se a hora de criação bater (nunca por nome) e só dos nomes python/uv/cmd/wscript cuja linha de comando
  fala de jarvis; nunca o próprio processo nem os próprios pais.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

ARQ = Path.home() / ".openjarvis" / "jarvis-instancia.json"
MUTEX = "Global\\JarvisEscutaOpenJarvis"
BATIMENTO_S = 10.0
FRESCO_S = 45.0
TRAVADO_S = 90.0
NOMES_CADEIA = frozenset({"python.exe", "pythonw.exe", "uv.exe", "cmd.exe", "wscript.exe"})
PEDACOS_JARVIS = ("jarvis_escuta.py", "jarvis-escuta.cmd", "jarvis-escuta-oculto.vbs")   # a linha de comando precisa ter o ARQUIVO do Jarvis, não só parte do nome
_TRAVA = threading.Lock()
_ESTADO = {"thread": None, "parar": threading.Event(), "progresso": time.time(), "apagado": False, "avisou": False, "ultima_batida": 0.0}
PRAZO_PROGRESSO_S = 360.0   # 22/12: o laço principal sem dar sinal de vida por mais que isto = o batimento para de renovar o "ts"


def sinal_de_vida(agora: Callable[[], float] = time.time) -> None:
    """O laço principal (escuta, gravação, fala) chama isto a cada volta. Antes o batimento vinha de uma thread própria e dizia
    "saudável" mesmo com o laço principal travado (o atalho então só mostrava o cartão "já está aberto" e nada reabria)."""
    _ESTADO["progresso"] = agora()


# ------------------------------------------------------------------ arquivo
def ler() -> dict:
    try:
        d = json.loads(ARQ.read_text("utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001 (ausente/quebrado = sem dono conhecido)
        return {}


def _gravar(d: dict) -> bool:
    with _TRAVA:
        try:
            ARQ.parent.mkdir(parents=True, exist_ok=True)
            tmp = ARQ.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
            os.replace(tmp, ARQ)
            return True
        except OSError:
            return False


def apagar() -> None:
    """Chamado ao sair: só apaga se o arquivo ainda é DESTE processo (outro Jarvis pode ter assumido)."""
    _ESTADO["apagado"] = True   # o batimento não regrava o arquivo depois disto
    try:
        if ler().get("pid") == os.getpid():
            ARQ.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------------ processos
def _psutil():
    try:
        import psutil  # type: ignore[import-not-found]
        return psutil
    except Exception:  # noqa: BLE001
        return None


def criacao_do_processo(pid: int) -> float | None:
    ps = _psutil()
    if ps is None:
        return None
    try:
        return float(ps.Process(pid).create_time())
    except Exception:  # noqa: BLE001
        return None


def _pid_de(d) -> int:
    """PID de um dict do arquivo (0 se vier lixo: texto, booleano, negativo...)."""
    try:
        v = d.get("pid")
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return 0
        n = int(v)
        return n if n > 0 else 0
    except Exception:  # noqa: BLE001
        return 0


def processo_vivo(pid: int, criacao: float | None) -> bool:
    """O processo `pid` ainda roda E é o mesmo que foi gravado (o Windows reaproveita PIDs)? Zumbi (encerrado, com handle aberto) = False."""
    ps = _psutil()
    if ps is None or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        if not ps.pid_exists(pid):
            return False
        c = float(ps.Process(pid).create_time())
    except Exception:  # noqa: BLE001
        return False
    try:
        return criacao is None or abs(c - float(criacao)) < 3.0
    except (TypeError, ValueError):
        return False


def cadeia_do_processo() -> list:
    """Pais deste processo (shim do uv, uv, cmd, wscript) que valem a pena registrar: [{"pid", "criacao", "nome"}]."""
    ps = _psutil()
    saida: list = []
    if ps is None:
        return saida
    try:
        for p in ps.Process().parents()[:5]:
            try:
                nome = (p.name() or "").lower()
                if nome in NOMES_CADEIA:
                    saida.append({"pid": p.pid, "criacao": float(p.create_time()), "nome": nome})
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return saida


def registrar(agora: Callable[[], float] = time.time) -> dict:
    """Grava este Jarvis como o dono e liga o batimento (a cada 10 s). Devolve o que gravou."""
    pid = os.getpid()
    d = {"pid": pid, "criacao": criacao_do_processo(pid), "inicio": agora(), "ts": agora(), "cadeia": cadeia_do_processo()}
    _gravar(d)
    _ESTADO["parar"].clear()
    _ESTADO["apagado"] = False
    _ESTADO["progresso"] = agora()
    if _ESTADO["thread"] is None or not _ESTADO["thread"].is_alive():
        def laco() -> None:
            while not _ESTADO["parar"].wait(BATIMENTO_S):
                if passo_batimento(pid, d, agora) in ("outro", "apagado"):
                    return
        th = threading.Thread(target=laco, name="jarvis-batimento", daemon=True)
        _ESTADO["thread"] = th
        th.start()
        atexit.register(apagar)
    return d


def passo_batimento(pid: int, original: dict, agora: Callable[[], float] = time.time, aviso: Callable[[str], None] | None = None) -> str:
    """Uma batida. Devolve "outro" (outro Jarvis assumiu: a thread para), "apagado", "parado" (laço principal sem sinal: NÃO renova
    o ts, o atalho passa a ver "travado" e reabre), "regravado" (arquivo sumiu/quebrou e foi regravado) ou "ok"."""
    if _ESTADO["apagado"]:
        return "apagado"
    agora_v = agora()
    anterior = float(_ESTADO.get("ultima_batida") or 0.0)
    _ESTADO["ultima_batida"] = agora_v
    if anterior and agora_v - anterior > 6 * BATIMENTO_S:   # o PC dormiu/hibernou: o laço ainda não teve chance de dar sinal
        _ESTADO["progresso"] = agora_v
    atual = ler()
    if atual and atual.get("pid") != pid:   # outro Jarvis assumiu: este para de bater (e de se dizer dono)
        return "outro"
    parado = agora_v - float(_ESTADO.get("progresso") or 0.0)
    if parado > PRAZO_PROGRESSO_S:
        if not _ESTADO["avisou"]:
            _ESTADO["avisou"] = True
            try:
                (aviso or print)(f"Batimento: o laço principal não dá sinal há {parado:.0f} s; deixo de me dizer saudável.")
            except Exception:  # noqa: BLE001
                pass
        return "parado"
    _ESTADO["avisou"] = False
    if not atual:   # 22/12: leitura vazia (antivírus segurou o arquivo, apagaram por fora) NÃO mata mais o batimento: regrava
        novo = dict(original)
        novo["ts"] = agora_v
        _gravar(novo)
        return "regravado"
    atual["ts"] = agora_v
    _gravar(atual)
    return "ok"


def parar_batimento() -> None:
    _ESTADO["parar"].set()


# ------------------------------------------------------------------ decisão
def mutex_existe(nome: str = MUTEX) -> bool:
    if os.name != "nt":
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    k32.OpenMutexW.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenMutexW(0x00100000, 0, nome)   # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
        return True
    return False


def classificar(d: dict, agora: float, vivo: bool, mutex: bool) -> str:
    """"livre" | "saudavel" | "travado" (função pura: fácil de testar)."""
    if not d:
        return "saudavel" if mutex else "livre"   # sem arquivo mas com mutex: um Jarvis de versão antiga; só avisa
    try:
        ts = float(d.get("ts") or 0.0)
    except (TypeError, ValueError):
        ts = 0.0   # batimento ilegível = como se nunca tivesse batido
    idade = agora - ts
    if not vivo:
        return "travado" if (mutex or d.get("cadeia")) else "livre"
    if idade >= TRAVADO_S:
        return "travado"
    return "saudavel"


def situacao(agora: Callable[[], float] = time.time, mutex: Callable[[], bool] | None = None, dormir: Callable[[float], None] = time.sleep,
             espera: float | None = None) -> tuple[str, dict]:
    """("livre" | "saudavel" | "travado", dados do dono). Um "travado" com o processo VIVO e batimento velho é conferido de novo por alguns
    segundos: depois de o PC dormir/hibernar o batimento fica velho até a thread acordar (10 s), e isso NÃO é travamento."""
    existe = mutex or mutex_existe
    d = ler()
    if d and _psutil() is None:
        vivo = True   # sem psutil não dá para provar que morreu: não mexe em nada
    else:
        vivo = processo_vivo(_pid_de(d), d.get("criacao")) if d else False
    sit = classificar(d, agora(), vivo, existe())
    if sit == "travado" and vivo:
        fim = time.time() + (BATIMENTO_S + 4.0 if espera is None else espera)
        while time.time() < fim:
            dormir(1.0)
            d2 = ler()
            if d2.get("pid") == d.get("pid") and d2.get("ts") != d.get("ts"):
                return "saudavel", d2   # o batimento voltou: estava só acordando
    return sit, d


def _linha_de_comando(p) -> str:
    try:
        return " ".join(p.cmdline()).lower()
    except Exception:  # noqa: BLE001
        return ""


def _encerrar(ps, pid: int, criacao: float | None, exigir_jarvis: bool, log: Callable[[str], None]) -> bool:
    """Encerra UM processo, só se ainda é o gravado (hora de criação), se o nome é da cadeia do Jarvis e (para os pais) se fala de jarvis."""
    try:
        if isinstance(criacao, bool) or not isinstance(criacao, (int, float)) or criacao <= 0:
            return False   # SEM a hora de criação gravada nunca encerra (arquivo adulterado/incompleto: o PID pode ser de qualquer programa)
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 4:
            return False
        p = ps.Process(pid)
        if abs(float(p.create_time()) - float(criacao)) >= 3.0:
            return False
        if (p.name() or "").lower() not in NOMES_CADEIA:
            return False
        linha = _linha_de_comando(p)
        if not any(t in linha for t in PEDACOS_JARVIS):
            return False   # o PID do dono também precisa falar de jarvis (nome E linha de comando E hora de criação batem)
        if exigir_jarvis and "openjarvis" not in linha and "jarvis-escuta" not in linha:
            return False   # pais (cmd/uv/python): a linha de comando tem que ser a do Jarvis de verdade, não só mencionar o nome
        log(f"Instância única: encerrando o processo antigo {pid} ({p.name()}).")
        p.terminate()
        try:
            p.wait(4)
        except Exception:  # noqa: BLE001
            p.kill()
        return True
    except Exception:  # noqa: BLE001 (já morreu / sem acesso)
        return False


def encerrar_dono(d: dict, log: Callable[[str], None] = print) -> int:
    """Encerra o Jarvis gravado em `d` e a cadeia do launcher dele. Devolve quantos processos encerrou. Nunca o próprio processo nem os próprios pais."""
    ps = _psutil()
    if ps is None or not d:
        return 0
    meus = {os.getpid()}
    try:
        meus |= {p.pid for p in ps.Process().parents()}
    except Exception:  # noqa: BLE001
        pass
    n = 0
    pid = _pid_de(d)
    if pid and pid not in meus and _encerrar(ps, pid, d.get("criacao"), False, log):
        n += 1
    for item in (d.get("cadeia") if isinstance(d.get("cadeia"), list) else [])[:8]:
        if not isinstance(item, dict):
            continue
        pid_p = _pid_de(item)
        if pid_p and pid_p not in meus and _encerrar(ps, pid_p, item.get("criacao"), True, log):
            n += 1
    return n


def esperar_mutex_livre(segundos: float = 10.0, existe: Callable[[], bool] = mutex_existe, dormir: Callable[[float], None] = time.sleep) -> bool:
    fim = time.time() + segundos
    while time.time() < fim:
        if not existe():
            return True
        dormir(0.25)
    return not existe()


def limpar_orfaos(log: Callable[[str], None] = print) -> int:
    """Chamado ao ABRIR (antes de pegar o mutex): se o Jarvis gravado já morreu mas a cadeia do launcher dele (cmd/uv/python) ficou presa, encerra a
    cadeia (26/11: ficou 1 h 30 esperando para sempre). Dono vivo = não mexe (quem decide é `resolver`). Devolve quantos processos encerrou."""
    d = ler()
    if not d:
        return 0
    pid = _pid_de(d)
    if pid == os.getpid() or processo_vivo(pid, d.get("criacao")):
        return 0
    n = encerrar_dono(d, log)
    apagar_arquivo_de(d)
    return n


def resolver(log: Callable[[str], None] = print, agora: Callable[[], float] = time.time) -> tuple[str, dict]:
    """Chamado por quem encontrou o mutex ocupado. Devolve ("avisou", dono) se o Jarvis aberto está bem; ("assumiu", dono) depois de fechar um travado."""
    sit, d = situacao(agora)
    if sit == "travado":
        encerrar_dono(d, log)
        esperar_mutex_livre()
        apagar_arquivo_de(d)
        return "assumiu", d
    if sit == "livre":
        return "assumiu", d
    return "avisou", d


def apagar_arquivo_de(d: dict) -> None:
    try:
        if ler().get("pid") == d.get("pid"):
            ARQ.unlink(missing_ok=True)
    except OSError:
        pass


def descricao(d: dict) -> str:
    """"aberto às 08:11 (PID 11080)" para o aviso."""
    try:
        quando = time.strftime("%H:%M", time.localtime(float(d.get("inicio") or 0)))
        return f"aberto às {quando} (PID {d.get('pid')})" if d.get("inicio") else f"PID {d.get('pid')}"
    except Exception:  # noqa: BLE001
        return ""
