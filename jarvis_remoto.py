"""Jarvis no celular: o app (APK ou o navegador) conversa com o Jarvis que está rodando no PC, pela rede local.

- DESLIGADO por padrão. "Jarvis, liga o acesso pelo celular" (ou JARVIS_REMOTO=1) abre a porta; "desliga o acesso pelo celular" fecha.
- Só aceita aparelhos da rede local (192.168.x, 10.x, 172.16-31.x), e SÓ com o código (token) gravado em ~/.openjarvis/jarvis-remoto.json.
  Código errado várias vezes = bloqueio do aparelho por 5 minutos. Nada fica exposto sem o código; nada sai para a internet.
- O pedido do celular passa pelos MESMOS comandos de voz (mesmas confirmações, mesma trava de jogo): as perguntas "sim ou não"
  aparecem no app em vez de serem faladas no PC.
- A tela do app (vidro líquido, tema escuro) está em PAGINA, mais abaixo; o orbe muda de cor como o indicador do computador.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import jarvis_comandos as c
from jarvis_comandos import Contexto, Fala

ARQ_CONFIG = c.PASTA / "jarvis-remoto.json"
PORTA_PADRAO = 8765
MAX_MSGS = 200
MAX_TEXTO = 800
MAX_CORPO = 8192
MAX_IMAGEM = 8 * 1024 * 1024     # foto do celular (a página já reduz para ~2000 px)
_MAGIA_IMAGEM = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF", b"GIF8", b"BM")
ESPERA_RESPOSTA = 45.0           # segundos que o PC espera o "sim/não" do celular
BLOQUEIO_SEG, FALHAS_MAX = 300, 6

_FEED: list = []
_COND = threading.Condition()
_SEQ = [0]
ESTADO: dict = {"estado": "carregando", "pausado": False}
_PERGUNTA: dict = {"id": 0, "texto": None, "valor": None, "evento": threading.Event()}
_LOCAL = threading.local()
_LOCK_PEDIDO = threading.Lock()
LOCK_AGENTE = threading.RLock()   # voz e celular não falam com o agente ao mesmo tempo
PROCESSADOR: dict = {"fn": None, "parar": None, "pausar": None}   # ligados pela escuta
_SERVIDOR: dict = {"srv": None, "thread": None, "porta": 0}
_FALHAS: dict = {}               # ip -> [contagem, bloqueado_ate]


# ------------------------------------------------------------------ configuração (código de acesso)
def ler_config() -> dict:
    try:
        d = json.loads(ARQ_CONFIG.read_text("utf-8-sig"))
        if not isinstance(d, dict):
            d = {}
    except Exception:  # noqa: BLE001
        d = {}
    mudou = False
    if not isinstance(d.get("token"), str) or len(d["token"]) < 16:
        d["token"], mudou = secrets.token_urlsafe(18), True
    if not isinstance(d.get("porta"), int) or not (1024 <= d["porta"] <= 65535):
        d["porta"], mudou = PORTA_PADRAO, True
    if not isinstance(d.get("ligado"), bool):
        d["ligado"], mudou = False, True
    if mudou:
        gravar_config(d)
    return d


def gravar_config(d: dict) -> None:
    try:
        ARQ_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = ARQ_CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), "utf-8")
        os.replace(tmp, ARQ_CONFIG)
    except OSError as exc:
        c.log(f"remoto: não consegui salvar a configuração: {exc}")


def ip_da_rede() -> str:
    """Endereço do PC na rede local (o que o celular digita). Não envia nada: o UDP só escolhe a placa de rede."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def endereco(com_codigo: bool = True, de_fora: bool = False) -> str:
    cfg = ler_config()
    ip = (ip_tailscale() or ip_da_rede()) if de_fora else ip_da_rede()
    return f"http://{ip}:{cfg['porta']}/" + (f"?t={cfg['token']}" if com_codigo else "")


_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")   # faixa que o Tailscale (VPN privada ponto a ponto) usa; NÃO é a internet aberta


def ip_permitido(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    return a.is_loopback or a.is_private or a in _TAILSCALE


def ip_tailscale() -> str:
    """Endereço do PC dentro do Tailscale ("" se não estiver instalado/conectado)."""
    try:
        import psutil

        for nome, enderecos in psutil.net_if_addrs().items():
            for e in enderecos:
                if e.family == socket.AF_INET and ipaddress.ip_address(e.address) in _TAILSCALE:
                    return e.address
    except Exception:  # noqa: BLE001
        pass
    return ""


# ------------------------------------------------------------------ mensagens e estado (o que o app mostra)
def registrar(quem: str, texto: str, tipo: str = "texto", extra: str = "", origem: str = "") -> int:
    """quem: "voce" | "jarvis" | "sistema". tipo "codigo": texto para o painel de copiar (extra = título)."""
    texto = (texto or "").strip()
    if not texto:
        return _SEQ[0]
    with _COND:
        _SEQ[0] += 1
        _FEED.append({"id": _SEQ[0], "quem": quem, "texto": texto[:20000 if tipo == "codigo" else MAX_TEXTO], "tipo": tipo, "extra": extra[:80],
                      "origem": origem, "ts": int(time.time())})
        del _FEED[:-MAX_MSGS]
        _COND.notify_all()
        return _SEQ[0]


def definir_estado(rotulo: str) -> None:
    """Chamado pela bandeja do Jarvis (a cada mudança: aguardando, ouvindo, pensando, falando, pausado, erro...)."""
    base = (rotulo or "").split(" ")[0].lower()
    novo = base if base in ("aguardando", "ouvindo", "pensando", "falando", "pausado", "erro", "carregando") else ESTADO["estado"]
    if novo != ESTADO["estado"]:
        with _COND:
            ESTADO["estado"] = novo
            ESTADO["pausado"] = novo == "pausado"
            _SEQ[0] += 1
            _COND.notify_all()


def _atalhos() -> list:
    """Nomes dos atalhos de voz que você criou (viram botões no app)."""
    try:
        import jarvis_extras as ex

        return [v["nome"] for v in ex.carregar_comandos().values() if v.get("tipo") == "frases"][:12]
    except Exception:  # noqa: BLE001
        return []


def mostrar_codigo(titulo: str, texto: str) -> bool:
    """Gancho do "me mostra o script": quando o pedido veio do celular, o texto vai para o painel do app (True); do PC, False."""
    if getattr(_LOCAL, "ctx", None) is None:
        return False
    registrar("jarvis", texto, tipo="codigo", extra=titulo)
    return True


# ------------------------------------------------------------------ contexto do celular (falar = aparece no app; ouvir = botões sim/não)
def ctx_do_celular(base: Contexto) -> Contexto:
    def falar(t: str) -> None:
        registrar("jarvis", t)

    def ouvir() -> str:
        with _COND:
            _PERGUNTA["id"] += 1
            _PERGUNTA["valor"] = None
            _PERGUNTA["texto"] = next((m["texto"] for m in reversed(_FEED) if m["quem"] == "jarvis"), "Posso continuar?")
            _PERGUNTA["evento"].clear()
            _SEQ[0] += 1
            _COND.notify_all()
        _PERGUNTA["evento"].wait(ESPERA_RESPOSTA)
        with _COND:
            valor = _PERGUNTA["valor"] or ""
            _PERGUNTA["texto"] = None
            _SEQ[0] += 1
            _COND.notify_all()
        return valor

    return Contexto(falar=falar, ouvir=ouvir, llm=base.llm, bip=lambda *a, **k: None, notificar=lambda *a, **k: None)


def ctx_da_vez(ctx_pc: Contexto) -> Contexto:
    """Dentro de um pedido do celular, quem pergunta/fala é o app; no resto, é o PC."""
    return getattr(_LOCAL, "ctx", None) or ctx_pc


def responder_pergunta(valor: str) -> bool:
    v = c.norm(valor)
    sim = v in ("sim", "s", "pode", "claro", "confirma", "ok")
    with _COND:
        if _PERGUNTA["texto"] is None:
            return False
        _PERGUNTA["valor"] = "sim" if sim else "não"
    _PERGUNTA["evento"].set()
    return True


def tratar_imagem(dados: bytes, ctx_pc: Contexto) -> None:
    """Foto/print do celular: lê o texto (OCR no PC), procura na base e na internet e responde no app. Nada vai para o disco."""
    registrar("voce", "📷 Imagem do erro enviada", origem="celular")

    def trabalho() -> None:
        if not _LOCK_PEDIDO.acquire(blocking=False):
            registrar("sistema", "Ainda estou resolvendo o pedido anterior.")
            return
        try:
            import jarvis_base

            _LOCAL.ctx = ctx_do_celular(ctx_pc)
            definir_estado("pensando")
            registrar("jarvis", jarvis_base.analisar_imagem_bytes(_LOCAL.ctx, dados))
        except Exception as exc:  # noqa: BLE001
            c.log(f"remoto: imagem falhou: {type(exc).__name__}")
            registrar("sistema", "Não consegui analisar a imagem.")
        finally:
            _LOCAL.ctx = None
            definir_estado("aguardando")
            _LOCK_PEDIDO.release()

    threading.Thread(target=trabalho, name="imagem-celular", daemon=True).start()


def tratar_pedido(texto: str, ctx_pc: Contexto) -> None:
    """Executa o pedido do celular numa thread, com o contexto do app."""
    texto = re.sub(r"\s+", " ", texto or "").strip()[:MAX_TEXTO]
    if not texto:
        return
    if _PERGUNTA["texto"] is not None:   # há um "sim ou não" esperando: a frase digitada é a resposta
        registrar("voce", texto, origem="celular")
        responder_pergunta(texto)
        return
    registrar("voce", texto, origem="celular")

    def trabalho() -> None:
        if not _LOCK_PEDIDO.acquire(blocking=False):
            registrar("sistema", "Ainda estou resolvendo o pedido anterior.")
            return
        try:
            _LOCAL.ctx = ctx_do_celular(ctx_pc)
            definir_estado("pensando")
            fn = PROCESSADOR["fn"]
            resposta = fn(texto, _LOCAL.ctx) if fn else "O Jarvis ainda está carregando."
            # a resposta (mesmo a de mensagens do WhatsApp) volta ao celular que PEDIU, autenticado pelo código: é o pedido dele. O que o PC fala
            # em voz alta por conta própria nunca entra neste feed (falar() confere a marca de privado).
            registrar("jarvis", resposta) if resposta else registrar("sistema", "Feito.")
        except Exception as exc:  # noqa: BLE001
            c.log(f"remoto: pedido falhou: {exc}")
            registrar("sistema", "Não consegui fazer isso agora.")
        finally:
            _LOCAL.ctx = None
            definir_estado("aguardando")
            _LOCK_PEDIDO.release()

    threading.Thread(target=trabalho, name="pedido-celular", daemon=True).start()


# ------------------------------------------------------------------ servidor HTTP
class _Atendente(BaseHTTPRequestHandler):
    server_version = "Jarvis"
    sys_version = ""
    timeout = 30
    ctx_pc: Contexto | None = None

    def log_message(self, *a) -> None:   # sem log de cada pedido (o endereço do celular não vai para o arquivo)
        pass

    # --- respostas
    def _enviar(self, codigo: int, corpo: bytes, tipo: str = "application/json; charset=utf-8") -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if tipo.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                                        "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, codigo: int, dado: dict) -> None:
        self._enviar(codigo, json.dumps(dado, ensure_ascii=False).encode("utf-8"))

    # --- autenticação
    def _autorizado(self, consulta: dict) -> bool:
        ip = self.client_address[0]
        agora = time.time()
        falhas = _FALHAS.get(ip, [0, 0.0])
        if not ip_permitido(ip):
            return False
        if falhas[1] > agora:
            return False
        recebido = self.headers.get("X-Token") or (consulta.get("t") or [""])[0]
        esperado = ler_config()["token"]
        if recebido and hmac.compare_digest(recebido.encode("utf-8"), esperado.encode("utf-8")):
            _FALHAS.pop(ip, None)
            return True
        falhas[0] += 1
        if falhas[0] >= FALHAS_MAX:
            falhas = [0, agora + BLOQUEIO_SEG]
            c.log("remoto: aparelho bloqueado por 5 min (código errado várias vezes)")
        _FALHAS[ip] = falhas
        return False

    def _negar(self) -> None:
        self._enviar(403, b'{"erro":"acesso negado"}')

    # --- GET
    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/icone.svg":
            return self._enviar(200, _ICONE.encode("utf-8"), "image/svg+xml")
        if not self._autorizado(q):
            return self._negar()
        if u.path == "/":
            return self._enviar(200, PAGINA.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/manifest.webmanifest":
            t = (q.get("t") or [""])[0]
            return self._enviar(200, json.dumps({"name": "Jarvis", "short_name": "Jarvis", "start_url": f"/?t={t}", "display": "standalone",
                                                 "background_color": "#05070d", "theme_color": "#05070d",
                                                 "icons": [{"src": "/icone.svg", "sizes": "any", "type": "image/svg+xml"}]}).encode("utf-8"),
                                "application/manifest+json")
        if u.path == "/api/estado":
            try:
                desde = int((q.get("desde") or ["0"])[0])
                espera = min(20.0, max(0.0, float((q.get("espera") or ["0"])[0])))
            except ValueError:
                return self._json(400, {"erro": "parâmetro inválido"})
            with _COND:
                if _SEQ[0] <= desde and espera:
                    _COND.wait(espera)
                novas = [m for m in _FEED if m["id"] > desde]
                pergunta = _PERGUNTA["texto"]
                return self._json(200, {"seq": _SEQ[0], "estado": ESTADO["estado"], "pausado": ESTADO["pausado"], "msgs": novas, "atalhos": _atalhos(),
                                        "pergunta": ({"id": _PERGUNTA["id"], "texto": pergunta} if pergunta else None)})
        self._json(404, {"erro": "não existe"})

    # --- POST
    def do_POST(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        if not self._autorizado(parse_qs(u.query)):
            return self._negar()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if u.path == "/api/imagem":   # corpo binário (foto): limite próprio, conferido ANTES de ler
            if n <= 0 or n > MAX_IMAGEM:
                return self._json(413, {"erro": "imagem grande demais (máx. 8 MB)"})
            dados = b""
            prazo = time.time() + 60   # cliente que "pinga" devagar não segura a conexão para sempre
            while len(dados) < n and time.time() < prazo:
                parte = self.rfile.read(min(65536, n - len(dados)))
                if not parte:
                    break
                dados += parte
            if len(dados) != n or not dados.startswith(_MAGIA_IMAGEM):
                return self._json(400, {"erro": "não é uma imagem"})
            tratar_imagem(dados, self.ctx_pc or Contexto())
            return self._json(202, {"ok": True})
        if n < 0 or n > MAX_CORPO:
            return self._json(413, {"erro": "pedido grande demais"})
        try:
            corpo = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"erro": "JSON inválido"})
        if not isinstance(corpo, dict):
            return self._json(400, {"erro": "JSON inválido"})
        if u.path == "/api/comando":
            texto = str(corpo.get("texto") or "")
            if not texto.strip():
                return self._json(400, {"erro": "texto vazio"})
            tratar_pedido(texto, self.ctx_pc or Contexto())
            return self._json(202, {"ok": True})
        if u.path == "/api/resposta":
            return self._json(200, {"ok": responder_pergunta(str(corpo.get("valor") or ""))})
        if u.path == "/api/acao":
            acao = str(corpo.get("acao") or "")
            fn = {"parar": PROCESSADOR.get("parar"), "pausar": PROCESSADOR.get("pausar")}.get(acao)
            if fn:
                fn()
                return self._json(200, {"ok": True})
            return self._json(400, {"erro": "ação desconhecida"})
        self._json(404, {"erro": "não existe"})


class _Servidor(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16
    MAX_CONEXOES = 24   # um aparelho abrindo conexões sem parar não esgota as threads do Jarvis

    def __init__(self, *a, **k):
        self._vagas = threading.BoundedSemaphore(self.MAX_CONEXOES)
        super().__init__(*a, **k)

    def process_request(self, request, client_address) -> None:
        if not self._vagas.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._vagas.release()

    def handle_error(self, request, client_address) -> None:
        """O celular fecha a conexão o tempo todo (tela apagada, troca de Wi-Fi/4G): é normal, não é erro. Só uma linha no log, nunca a pilha."""
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError, BrokenPipeError)):
            return
        c.log(f"remoto: erro no pedido: {type(exc).__name__}")


def ligado() -> bool:
    return _SERVIDOR["srv"] is not None


def ligar(ctx_pc: Contexto, porta: int | None = None, host: str = "0.0.0.0") -> str:
    """Abre o acesso pelo celular. Devolve "" se deu certo, ou o motivo. (host "127.0.0.1" só nos testes: não aciona o firewall.)"""
    if ligado():
        return ""
    cfg = ler_config()
    porta = cfg["porta"] if porta is None else porta
    _Atendente.ctx_pc = ctx_pc
    try:
        srv = _Servidor((host, porta), _Atendente)
    except OSError as exc:
        c.log(f"remoto: não consegui abrir a porta {porta}: {exc}")
        return f"Não consegui abrir a porta {porta}. Outro programa pode estar usando."
    porta = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, name="celular", daemon=True)
    t.start()
    _SERVIDOR.update(srv=srv, thread=t, porta=porta)
    cfg["ligado"] = True
    gravar_config(cfg)
    c.log(f"remoto: acesso pelo celular LIGADO na porta {porta}")
    return ""


def desligar() -> None:
    srv = _SERVIDOR["srv"]
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass
        _SERVIDOR.update(srv=None, thread=None, porta=0)
    cfg = ler_config()
    cfg["ligado"] = False
    gravar_config(cfg)
    c.log("remoto: acesso pelo celular DESLIGADO")


def iniciar(ctx_pc: Contexto) -> None:
    """Na partida do Jarvis: liga se você deixou ligado (ou com JARVIS_REMOTO=1)."""
    if os.environ.get("JARVIS_REMOTO") == "1" or ler_config()["ligado"]:
        erro = ligar(ctx_pc)
        if erro:
            c.log(f"remoto: {erro}")


# ------------------------------------------------------------------ comandos de voz
def _celular(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 12:
        return None
    if re.match(r"^(?:lig\w*|ativ\w*|habilit\w*|abr\w*|liber\w*)(?: (?:o|a|um))* (?:acesso |servidor |conexao )?(?:pelo|do|no|para o|pro|de) celular$|^(?:lig\w*|ativ\w*) o celular$|^acesso (?:pelo|do) celular$|^(?:lig\w*|ativ\w*|habilit\w*|abr\w*|liber\w*)(?: (?:o|a))* (?:acesso|servidor)(?: remoto| externo| de fora| do jarvis| pelo app| no app)?$|^(?:lig\w*|ativ\w*)(?: (?:o|a))* (?:app|aplicativo)(?: do)? (?:jarvis|celular)$", t):
        erro = ligar(ctx)
        if erro:
            return erro
        _mostrar_pareamento(ctx)
        return "Acesso pelo celular ligado. Mostrei o endereço e o código na tela."
    if re.match(r"^(?:deslig\w*|desativ\w*|fech\w*|bloque\w*)(?: (?:o|a))* (?:acesso |servidor |conexao )?(?:pelo|do|no|para o|pro|de) celular$|^deslig\w* o celular$", t):
        desligar()
        return "Acesso pelo celular desligado."
    if re.match(r"^(?:qual (?:e )?(?:o )?|mostr[ae]r? (?:o )?)(?:endereco|codigo|link)(?: d[oe])? (?:celular|app)$|^(?:codigo|endereco) do celular$", t):
        if not ligado():
            return "O acesso pelo celular está desligado. Diga: liga o acesso pelo celular."
        _mostrar_pareamento(ctx)
        return "Mostrei o endereço e o código na tela."
    if re.match(r"^(?:ger[ae]r?|cri[ae]r?|troc[ae]r?|mud[ae]r?)(?: (?:um|o))* (?:novo )?codigo(?: novo)?(?: d[oe])?(?: (?:celular|acesso))?$", t):
        cfg = ler_config()
        cfg["token"] = secrets.token_urlsafe(18)
        gravar_config(cfg)
        _FALHAS.clear()
        return "Gerei um código novo. O celular antigo perdeu o acesso." + (" Mostrei o novo na tela." if ligado() and _mostrar_pareamento(ctx) else "")
    return None


def _mostrar_pareamento(ctx: Contexto) -> bool:
    """Endereço e código numa janela escura (copiáveis). Com jogo aberto só vai para a área de transferência e a notificação."""
    cfg = ler_config()
    url = endereco(True)
    ts = ip_tailscale()
    fora = (f"\nFORA DE CASA (4G / outro Wi-Fi), com o Tailscale\nligado no PC e no celular:\n  Endereço:  {ts}:{cfg['porta']}\n"
            if ts else "\nFora de casa: instale o Tailscale no PC e no celular\n(mesma conta) e use o endereço 100.x do PC.\n")
    texto = (f"JARVIS NO CELULAR\n\nNo app, digite:\n  Endereço:  {ip_da_rede()}:{cfg['porta']}\n  Código:    {cfg['token']}\n\n"
             f"Ou abra no navegador do celular (mesmo Wi-Fi):\n  {url}\n{fora}\n"
             f"Se o celular não conectar: rode UMA vez o\nliberar-porta-celular.ps1 (libera a porta no firewall só para\n"
             f"a rede local e o Tailscale).\n\nNunca compartilhe o código. Para trocar, diga:\n\"gera um código novo do celular\".\n")
    try:
        ctx.notificar("Jarvis no celular", f"{ip_da_rede()}:{cfg['porta']}  código {cfg['token']}")
    except Exception:  # noqa: BLE001
        pass
    try:
        import jarvis_hud

        if jarvis_hud.jogo_aberto():
            return False
        import jarvis_base

        jarvis_base._abrir_janela_do_pc("Celular", texto)
        return True
    except Exception as exc:  # noqa: BLE001
        c.log(f"remoto: não abri a janela do código: {exc}")
        return False


HANDLERS: list[Callable] = [_celular]

_ICONE = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><defs><radialGradient id='g' cx='35%' cy='30%'>"
          "<stop offset='0' stop-color='#bcd8ff'/><stop offset='.55' stop-color='#3b7bff'/><stop offset='1' stop-color='#0b1b4d'/></radialGradient></defs>"
          "<rect width='100' height='100' rx='24' fill='#05070d'/><circle cx='50' cy='50' r='30' fill='url(#g)'/></svg>")

PAGINA = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#05070d">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<title>Jarvis</title>
<link rel="icon" href="/icone.svg">
<style>
:root{
  --bg:#05070d; --texto:#eef2fb; --suave:rgba(238,242,251,.62); --cor:#8a93a6; --cor2:#5a6275;
  --vidro:linear-gradient(135deg,rgba(255,255,255,.16),rgba(255,255,255,.045));
  --borda:rgba(255,255,255,.17); --sombra:0 14px 44px rgba(0,0,0,.5);
  --fonte:-apple-system,BlinkMacSystemFont,"SF Pro Display","Segoe UI",Roboto,system-ui,sans-serif;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0;background:var(--bg);color:var(--texto);font-family:var(--fonte);overflow:hidden}
body{display:flex;flex-direction:column;padding:env(safe-area-inset-top) 0 0 0}
/* fundo: manchas de cor desfocadas que o vidro refrata */
.fundo{position:fixed;inset:0;z-index:0;overflow:hidden;background:radial-gradient(120% 80% at 50% -10%,#0f1a3a 0%,#070a14 55%,#04060b 100%)}
.mancha{position:absolute;border-radius:50%;filter:blur(70px);opacity:.55;animation:flutua 22s ease-in-out infinite}
.m1{width:340px;height:340px;background:#2f6bff;left:-90px;top:6%}
.m2{width:300px;height:300px;background:#8b5cf6;right:-100px;top:34%;animation-delay:-7s}
.m3{width:280px;height:280px;background:#14b8a6;left:12%;bottom:-90px;animation-delay:-13s;opacity:.4}
@keyframes flutua{0%,100%{transform:translate(0,0) scale(1)}33%{transform:translate(40px,-30px) scale(1.12)}66%{transform:translate(-30px,34px) scale(.94)}}
.vidro{position:relative;background:var(--vidro);border:1px solid var(--borda);-webkit-backdrop-filter:blur(26px) saturate(185%);backdrop-filter:blur(26px) saturate(185%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.38),inset 0 -1px 0 rgba(255,255,255,.07),var(--sombra);border-radius:26px;overflow:hidden}
.vidro::before{content:"";position:absolute;inset:0;pointer-events:none;border-radius:inherit;
  background:radial-gradient(120% 90% at 8% -10%,rgba(255,255,255,.26),transparent 46%),linear-gradient(180deg,rgba(255,255,255,.06),transparent 30%)}
.app{position:relative;z-index:1;display:flex;flex-direction:column;height:100%;max-width:760px;width:100%;margin:0 auto;padding:10px 14px calc(12px + env(safe-area-inset-bottom));gap:10px}
.topo{display:flex;align-items:center;justify-content:space-between;padding:10px 16px;border-radius:999px}
.topo b{font-weight:650;letter-spacing:.3px}
.status{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--suave)}
.ponto{width:9px;height:9px;border-radius:50%;background:var(--cor);box-shadow:0 0 10px var(--cor);transition:background .4s,box-shadow .4s}
.palco{display:flex;flex-direction:column;align-items:center;padding:6px 0 0}
.orbe{position:relative;width:132px;height:132px;transition:transform .4s}
.orbe .nucleo{position:absolute;inset:14px;border-radius:50%;
  background:radial-gradient(circle at 34% 28%,rgba(255,255,255,.95) 0,rgba(255,255,255,.35) 14%,var(--cor) 46%,var(--cor2) 100%);
  box-shadow:0 0 38px var(--cor),inset 0 -10px 24px rgba(0,0,0,.35),inset 0 6px 14px rgba(255,255,255,.55);transition:background .6s,box-shadow .6s}
.orbe .anel{position:absolute;inset:6px;border-radius:50%;border:1.5px solid var(--cor);opacity:0}
.legenda{margin-top:6px;font-size:13px;color:var(--suave);min-height:18px;letter-spacing:.2px}
/* estados (mesmas cores do indicador do computador) */
body[data-estado=aguardando]{--cor:#34d27b;--cor2:#0f6b3a}
body[data-estado=ouvindo]{--cor:#3b8bff;--cor2:#123f94}
body[data-estado=pensando]{--cor:#ff9d2e;--cor2:#8a4a07}
body[data-estado=falando]{--cor:#a974ff;--cor2:#4a1f93}
body[data-estado=erro]{--cor:#ff4d5e;--cor2:#7a1220}
body[data-estado=pausado],body[data-estado=carregando],body[data-estado=offline]{--cor:#8a93a6;--cor2:#454b5c}
body[data-estado=aguardando] .nucleo{animation:respira 4.2s ease-in-out infinite}
body[data-estado=ouvindo] .anel{animation:onda 1.5s ease-out infinite}
body[data-estado=ouvindo] .anel:nth-child(2){animation-delay:.5s}
body[data-estado=ouvindo] .anel:nth-child(3){animation-delay:1s}
body[data-estado=pensando] .orbe{animation:gira 2.2s linear infinite}
body[data-estado=pensando] .anel:first-child{opacity:.9;border-color:transparent;border-top-color:var(--cor);border-right-color:var(--cor)}
body[data-estado=falando] .nucleo{animation:fala .55s ease-in-out infinite}
body[data-estado=falando] .anel{animation:onda 1.1s ease-out infinite}
body[data-estado=falando] .anel:nth-child(2){animation-delay:.35s}
body[data-estado=erro] .nucleo{animation:pisca .8s steps(2) infinite}
@keyframes respira{0%,100%{transform:scale(1);opacity:.92}50%{transform:scale(1.07);opacity:1}}
@keyframes onda{0%{transform:scale(.8);opacity:.75}100%{transform:scale(1.55);opacity:0}}
@keyframes gira{to{transform:rotate(360deg)}}
@keyframes fala{0%,100%{transform:scale(1)}30%{transform:scale(1.1)}60%{transform:scale(.96)}}
@keyframes pisca{50%{opacity:.35}}
.chat{flex:1;min-height:0;overflow-y:auto;display:flex;flex-direction:column;gap:9px;padding:14px;scroll-behavior:smooth;-webkit-overflow-scrolling:touch}
.chat::-webkit-scrollbar{width:0}
.bolha{max-width:86%;padding:10px 14px;border-radius:20px;font-size:15.5px;line-height:1.38;white-space:pre-wrap;word-wrap:break-word;
  border:1px solid rgba(255,255,255,.14);animation:entra .28s ease-out both;position:relative}
.bolha.jarvis{align-self:flex-start;background:linear-gradient(135deg,rgba(255,255,255,.15),rgba(255,255,255,.05));border-bottom-left-radius:7px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.3)}
.bolha.voce{align-self:flex-end;background:linear-gradient(135deg,rgba(59,139,255,.5),rgba(59,139,255,.22));border-color:rgba(120,170,255,.4);border-bottom-right-radius:7px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.35)}
.bolha.sistema{align-self:center;font-size:12.5px;color:var(--suave);background:rgba(255,255,255,.06);padding:5px 12px;border-radius:999px}
.bolha small{display:block;font-size:11px;color:var(--suave);margin-top:3px}
.bolha button{margin-top:8px}
@keyframes entra{from{opacity:0;transform:translateY(8px) scale(.98)}to{opacity:1;transform:none}}
.fichas{display:flex;gap:8px;overflow-x:auto;padding:2px 2px 4px;scrollbar-width:none}
.fichas::-webkit-scrollbar{display:none}
.ficha{flex:none;padding:8px 14px;border-radius:999px;font-size:13.5px;color:var(--texto);cursor:pointer;border:1px solid var(--borda);
  background:var(--vidro);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);box-shadow:inset 0 1px 0 rgba(255,255,255,.3);font-family:inherit}
.ficha:active{transform:scale(.96);background:rgba(255,255,255,.2)}
.barra{display:flex;align-items:flex-end;gap:8px;padding:8px 8px 8px 14px;border-radius:30px}
.barra textarea{flex:1;resize:none;border:0;outline:0;background:transparent;color:var(--texto);font:inherit;font-size:16px;line-height:1.35;max-height:120px;padding:8px 0}
.barra textarea::placeholder{color:var(--suave)}
.redondo{flex:none;width:44px;height:44px;border-radius:50%;border:1px solid var(--borda);color:#fff;display:grid;place-items:center;cursor:pointer;font-family:inherit;
  background:linear-gradient(135deg,rgba(255,255,255,.2),rgba(255,255,255,.06));box-shadow:inset 0 1px 0 rgba(255,255,255,.4)}
.redondo.azul{background:linear-gradient(135deg,#4d94ff,#2f6bff);border-color:rgba(160,200,255,.6)}
.redondo:active{transform:scale(.92)}
.redondo svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.folha{position:fixed;left:0;right:0;bottom:0;z-index:5;display:flex;justify-content:center;padding:0 14px calc(16px + env(safe-area-inset-bottom));
  transform:translateY(120%);transition:transform .42s cubic-bezier(.2,.9,.25,1);pointer-events:none}
.folha.aberta{transform:none;pointer-events:auto}
.folha .vidro{width:100%;max-width:520px;padding:18px}
.folha p{margin:0 0 14px;font-size:16px;line-height:1.4}
.duplo{display:flex;gap:10px}
.btn{flex:1;padding:13px;border-radius:18px;border:1px solid var(--borda);font:inherit;font-weight:600;font-size:16px;color:#fff;cursor:pointer;
  background:linear-gradient(135deg,rgba(255,255,255,.2),rgba(255,255,255,.06));box-shadow:inset 0 1px 0 rgba(255,255,255,.4)}
.btn.sim{background:linear-gradient(135deg,#3ddc88,#14a35b);border-color:rgba(170,255,210,.55)}
.btn.nao{background:linear-gradient(135deg,rgba(255,90,105,.65),rgba(190,40,60,.55));border-color:rgba(255,160,170,.5)}
.btn:active{transform:scale(.97)}
/* painel de código: ao lado do chat em tela larga, folha por cima no celular */
.codigo{position:fixed;z-index:6;inset:auto 0 0 0;height:72%;transform:translateY(105%);transition:transform .45s cubic-bezier(.2,.9,.25,1);padding:0 10px calc(10px + env(safe-area-inset-bottom))}
.codigo.aberto{transform:none}
.codigo .vidro{height:100%;display:flex;flex-direction:column;background:linear-gradient(135deg,rgba(18,22,34,.82),rgba(10,13,22,.78))}
.codigo header{display:flex;align-items:center;justify-content:space-between;padding:14px 16px 8px;gap:8px}
.codigo header b{font-size:15px}
.codigo pre{flex:1;margin:0 12px 10px;padding:14px;overflow:auto;border-radius:16px;background:rgba(0,0,0,.45);border:1px solid rgba(255,255,255,.1);
  font:13px/1.5 "Cascadia Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#dfe6f5;white-space:pre;user-select:text;-webkit-user-select:text}
.codigo .duplo{padding:0 12px 12px}
@media (min-width:900px){
  .app{max-width:1060px;display:grid;grid-template-columns:minmax(0,1fr) 0;column-gap:0;transition:grid-template-columns .4s}
  .app.com-codigo{grid-template-columns:minmax(0,1fr) minmax(360px,46%);column-gap:12px}
  .codigo{position:relative;inset:auto;height:auto;transform:none;padding:0;display:none;grid-column:2;grid-row:1 / span 5}
  .codigo.aberto{display:block}
}
.aviso{position:fixed;left:50%;top:calc(14px + env(safe-area-inset-top));transform:translate(-50%,-140%);z-index:9;padding:9px 16px;border-radius:999px;font-size:13.5px;transition:transform .35s}
.aviso.on{transform:translate(-50%,0)}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body data-estado="carregando">
<div class="fundo"><div class="mancha m1"></div><div class="mancha m2"></div><div class="mancha m3"></div></div>
<div class="aviso vidro" id="aviso"></div>
<main class="app" id="app">
  <div class="topo vidro"><b>Jarvis</b><div class="status"><span id="rotulo">conectando…</span><span class="ponto"></span></div></div>
  <section class="palco">
    <div class="orbe"><div class="anel"></div><div class="anel"></div><div class="anel"></div><div class="nucleo"></div></div>
    <div class="legenda" id="legenda"></div>
  </section>
  <section class="chat vidro" id="chat"></section>
  <nav class="fichas" id="fichas"></nav>
  <form class="barra vidro" id="form" autocomplete="off">
    <textarea id="texto" rows="1" placeholder="Fale ou escreva um comando…" enterkeyhint="send"></textarea>
    <input type="file" id="foto" accept="image/*" hidden>
    <button type="button" class="redondo" id="cam" aria-label="Enviar foto do erro"><svg viewBox="0 0 24 24"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg></button>
    <button type="button" class="redondo" id="mic" aria-label="Falar"><svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg></button>
    <button type="submit" class="redondo azul" aria-label="Enviar"><svg viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg></button>
  </form>
</main>
<div class="folha" id="folha"><div class="vidro"><p id="pergunta"></p><div class="duplo"><button class="btn nao" id="nao">Não</button><button class="btn sim" id="sim">Sim</button></div></div></div>
<aside class="codigo" id="codigo"><div class="vidro">
  <header><b id="codTitulo">Script</b><span class="status" id="codMsg"></span></header>
  <pre id="codTexto"></pre>
  <div class="duplo"><button class="btn" id="codCopiar">Copiar tudo</button><button class="btn" id="codFechar">Fechar</button></div>
</div></aside>
<script>
(function(){
  "use strict";
  var q=new URLSearchParams(location.search), TOKEN=q.get("t")||sessionStorage.getItem("jt")||"";
  if(q.get("t")){try{sessionStorage.setItem("jt",q.get("t"))}catch(e){} history.replaceState(null,"","/");}
  var $=function(i){return document.getElementById(i)}, seq=0, parado=false, falhas=0, perguntaId=0, ultimoEstado="";
  var ROTULOS={aguardando:"aguardando",ouvindo:"ouvindo…",pensando:"pensando…",falando:"falando",pausado:"pausado",erro:"erro",carregando:"carregando",offline:"sem conexão"};
  var FICHAS=["⏯ Pausa","⏭ Próxima","⏮ Anterior","🔉 Volume −","🔊 Volume +","🔇 Mudo","🔒 Bloquear","🖥 Status do PC","🕒 Hora","⏰ Lembretes","🌤 Clima","🗂 Área de trabalho","📊 O que está pesado","💬 WhatsApp","❓ Ajuda"];
  var COMANDOS={"⏯ Pausa":"pausa a música","⏭ Próxima":"próxima música","⏮ Anterior":"música anterior","🔉 Volume −":"abaixa o volume","🔊 Volume +":"aumenta o volume","🔇 Mudo":"muta",
    "🔒 Bloquear":"bloqueia a tela","🖥 Status do PC":"como está o pc","🕒 Hora":"que horas são","⏰ Lembretes":"quais são meus lembretes","🌤 Clima":"como está o tempo",
    "🗂 Área de trabalho":"mostra a área de trabalho","📊 O que está pesado":"o que está pesando o pc","💬 WhatsApp":"quem mandou mensagem","❓ Ajuda":"o que você sabe fazer"};
  var ponte=window.Jarvis||null;
  FICHAS.forEach(function(t){var b=document.createElement("button");b.className="ficha";b.type="button";b.textContent=t;b.onclick=function(){enviar(COMANDOS[t]||t)};$("fichas").appendChild(b)});
  var atalhosAtuais="";
  function atalhos(lista){
    var chave=(lista||[]).join("|"); if(chave===atalhosAtuais)return; atalhosAtuais=chave;
    var velhos=document.querySelectorAll(".ficha.atalho"); for(var i=0;i<velhos.length;i++)velhos[i].remove();
    (lista||[]).forEach(function(n){var b=document.createElement("button");b.className="ficha atalho";b.type="button";b.textContent="⚡ "+n;b.onclick=function(){enviar(n)};$("fichas").insertBefore(b,$("fichas").firstChild)});
  }
  if(ponte&&ponte.desconectar){var tp=document.createElement("button");tp.className="ficha";tp.type="button";tp.textContent="Trocar de PC";tp.onclick=function(){ponte.desconectar()};$("fichas").appendChild(tp)}
  function vibrar(ms){try{navigator.vibrate&&navigator.vibrate(ms)}catch(e){}}
  function aviso(t){var a=$("aviso");a.textContent=t;a.classList.add("on");setTimeout(function(){a.classList.remove("on")},2400)}
  function api(caminho,corpo,sinal){
    var o={method:corpo?"POST":"GET",headers:{"X-Token":TOKEN},cache:"no-store"};
    if(corpo){o.headers["Content-Type"]="application/json";o.body=JSON.stringify(corpo)}
    if(sinal)o.signal=sinal;
    return fetch(caminho,o).then(function(r){if(r.status===403){throw new Error("acesso")}return r.json()});
  }
  function estado(e){
    if(e===ultimoEstado)return; ultimoEstado=e; document.body.dataset.estado=e;
    $("rotulo").textContent=ROTULOS[e]||e;
    $("legenda").textContent=e==="ouvindo"?"Estou ouvindo no PC":e==="pensando"?"Pensando…":e==="falando"?"Falando no PC":"";
  }
  function bolha(m){
    if(m.tipo==="codigo"){abrirCodigo(m.extra||"Script",m.texto);m={quem:"jarvis",texto:"Abri o "+(m.extra||"script").toLowerCase()+" no painel. Toque para ver de novo.",tipo:"texto",_codigo:m}}
    var d=document.createElement("div");d.className="bolha "+m.quem;d.textContent=m.texto;
    if(m._codigo){var b=document.createElement("button");b.className="ficha";b.type="button";b.textContent="Ver "+(m._codigo.extra||"script");b.onclick=function(){abrirCodigo(m._codigo.extra,m._codigo.texto)};d.appendChild(b)}
    if(m.origem==="pc"){var s=document.createElement("small");s.textContent="no computador";d.appendChild(s)}
    var c=$("chat"), fim=c.scrollHeight-c.scrollTop-c.clientHeight<140; c.appendChild(d);
    while(c.children.length>150)c.removeChild(c.firstChild);
    if(fim)c.scrollTop=c.scrollHeight;
    if(m.quem==="jarvis")vibrar(18);
  }
  function abrirCodigo(titulo,texto){$("codTitulo").textContent=titulo;$("codTexto").textContent=texto;$("codigo").classList.add("aberto");$("app").classList.add("com-codigo");$("codMsg").textContent=""}
  $("codFechar").onclick=function(){$("codigo").classList.remove("aberto");$("app").classList.remove("com-codigo")};
  $("codCopiar").onclick=function(){
    var t=$("codTexto").textContent, ok=false;
    try{if(ponte&&ponte.copiar){ponte.copiar(t);ok=true}}catch(e){}
    function fim(){$("codMsg").textContent=ok?"Copiado ✓":"Não consegui copiar";vibrar(30)}
    if(!ok&&navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(function(){ok=true;fim()},function(){fim()});return}
    if(!ok){var a=document.createElement("textarea");a.value=t;a.style.position="fixed";a.style.opacity="0";document.body.appendChild(a);a.select();try{ok=document.execCommand("copy")}catch(e){}document.body.removeChild(a)}
    fim();
  };
  function pergunta(p){
    var f=$("folha");
    if(p&&p.id!==perguntaId){perguntaId=p.id;$("pergunta").textContent=p.texto;f.classList.add("aberta");vibrar([40,60,40])}
    else if(!p){f.classList.remove("aberta");perguntaId=0}
  }
  $("sim").onclick=function(){responder("sim")}; $("nao").onclick=function(){responder("não")};
  function responder(v){$("folha").classList.remove("aberta");vibrar(20);api("/api/resposta",{valor:v}).catch(function(){})}
  function enviar(t){
    t=(t||"").trim(); if(!t)return; vibrar(12);
    api("/api/comando",{texto:t}).catch(function(e){aviso(e.message==="acesso"?"Código inválido":"Não consegui enviar")});
  }
  $("form").onsubmit=function(ev){ev.preventDefault();var t=$("texto").value;$("texto").value="";cresce();enviar(t)};
  $("texto").addEventListener("keydown",function(e){if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();$("form").requestSubmit()}});
  function cresce(){var t=$("texto");t.style.height="auto";t.style.height=Math.min(120,t.scrollHeight)+"px"}
  $("texto").addEventListener("input",cresce);
  $("mic").onclick=function(){
    if(ponte&&ponte.ouvir){vibrar(15);ponte.ouvir()}
    else{$("texto").focus();aviso("Use o microfone do teclado")}
  };
  $("cam").onclick=function(){$("foto").click()};
  $("foto").onchange=function(){
    var a=this.files&&this.files[0]; this.value=""; if(!a)return;
    aviso("Enviando a imagem…");
    createImageBitmap(a).then(function(bm){
      var k=Math.min(1,2000/Math.max(bm.width,bm.height)), cv=document.createElement("canvas");
      cv.width=Math.round(bm.width*k); cv.height=Math.round(bm.height*k); cv.getContext("2d").drawImage(bm,0,0,cv.width,cv.height);
      cv.toBlob(function(b){
        if(!b){aviso("Não consegui preparar a imagem");return}
        fetch("/api/imagem",{method:"POST",headers:{"X-Token":TOKEN,"Content-Type":"image/jpeg"},body:b}).then(function(r){
          if(r.status===202)vibrar(25);else aviso(r.status===413?"Imagem grande demais":"Não consegui enviar")
        }).catch(function(){aviso("Não consegui enviar")});
      },"image/jpeg",0.85);
    }).catch(function(){aviso("Não consegui abrir essa imagem")});
  };
  window.aoOuvir=function(t){if(t){$("texto").value=t;$("form").requestSubmit()}};
  function ciclo(){
    if(parado)return;
    var ctl=new AbortController(), t=setTimeout(function(){ctl.abort()},26000);
    api("/api/estado?desde="+seq+"&espera=15",null,ctl.signal).then(function(r){
      clearTimeout(t);falhas=0;
      if(r.seq<seq){seq=0;$("chat").textContent=""}
      r.msgs.forEach(bolha);seq=r.seq;estado(r.estado);pergunta(r.pergunta);atalhos(r.atalhos);setTimeout(ciclo,60);
    }).catch(function(e){
      clearTimeout(t);
      if(e&&e.message==="acesso"){parado=true;estado("erro");$("legenda").textContent="Código inválido ou aparelho bloqueado";return}
      falhas++;estado("offline");setTimeout(ciclo,Math.min(8000,700*falhas));
    });
  }
  document.addEventListener("visibilitychange",function(){if(!document.hidden&&falhas)ciclo()});
  if(!TOKEN){estado("erro");$("legenda").textContent="Abra pelo endereço com o código"}else ciclo();
  try{var l=document.createElement("link");l.rel="manifest";l.href="/manifest.webmanifest?t="+encodeURIComponent(TOKEN);document.head.appendChild(l)}catch(e){}
})();
</script>
</body>
</html>
"""
