"""WhatsApp por voz: "Jarvis, quem mandou mensagem?" / "qual é a mensagem?" / "alguém me ligou?".

Lê as notificações que o próprio Windows guardou na central de notificações (o WhatsApp Desktop, e o Phone Link quando o celular está
ligado a ele). SÓ LEITURA e só no seu PC: copia o banco de notificações para uma pasta temporária, lê, e apaga a cópia. Não entra no
WhatsApp, não responde, não marca como lida, não envia nada para fora. O texto das mensagens não vai para o log, não entra na conversa
recente (que pode ir para a nuvem no modo online) e só é falado quando você pede ("qual é a mensagem"): "quem mandou" diz só os nomes.
Se nunca aparece nada: ative as notificações do WhatsApp em Configurações > Sistema > Notificações.
"""
from __future__ import annotations

import datetime as dt
import html
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Callable

import jarvis_comandos as c
import jarvis_fala_natural as fn
from jarvis_comandos import Contexto, Fala

PASTA_WPN = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Microsoft" / "Windows" / "Notifications"
ARQ_DB = PASTA_WPN / "wpndatabase.db"
HORAS = 48
MAX_TEXTO = 350
MAX_LISTA = 6
MAX_PESSOAS = 3      # quantas conversas ele lê de uma vez
MAX_NO_BLOCO = 8     # quantas mensagens de cada pessoa (as últimas, em ordem)
ULTIMA: dict = {"itens": [], "ts": 0.0}   # o que foi listado por último ("qual é a mensagem?" lê daí)

_RE_CHAMADA = re.compile(r"(?i)\b(?:chamada|liga[çc][ãa]o|call|calling|ligando|missed|perdida)\b")
_RE_PERDIDA = re.compile(r"(?i)\b(?:perdid[ao]|missed|n[ãa]o atendid[ao])\b")


def _texto(payload) -> str:
    if isinstance(payload, bytes):
        for cod in ("utf-8", "utf-16"):
            try:
                return payload.decode(cod)
            except UnicodeDecodeError:
                continue
        return payload.decode("utf-8", "replace")
    return str(payload or "")


def _filetime(ticks) -> dt.datetime | None:
    try:
        return dt.datetime(1601, 1, 1) + dt.timedelta(microseconds=int(ticks) / 10)
    except (OverflowError, ValueError, TypeError):
        return None


def ler_notificacoes(db: Path | None = None, horas: int = HORAS) -> dict:
    """{"itens": [{"quando", "app", "titulo", "corpo", "chamada", "perdida"}], "nao_lidas": int|None}. Vazio se algo falhar."""
    db = db or ARQ_DB
    saida: dict = {"itens": [], "nao_lidas": None}
    pasta = Path(tempfile.mkdtemp(prefix="jarvis_wpn_"))
    try:
        for sufixo in ("", "-wal", "-shm"):
            origem = Path(str(db) + sufixo)
            if origem.exists():
                try:
                    shutil.copy2(origem, pasta / (db.name + sufixo))
                except OSError:
                    if not sufixo:
                        return saida
        con = sqlite3.connect(str(pasta / db.name))
        try:
            limite = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(hours=horas)
            linhas = con.execute("select h.PrimaryId, n.Type, n.Payload, n.ArrivalTime from Notification n join NotificationHandler h "
                                 "on n.HandlerId = h.RecordId order by n.ArrivalTime asc").fetchall()
        finally:
            con.close()
    except (sqlite3.Error, OSError) as exc:
        c.log(f"zap: não consegui ler as notificações: {type(exc).__name__}")
        return saida
    finally:
        shutil.rmtree(pasta, ignore_errors=True)   # a cópia tem mensagens: nunca fica no disco
    for app, tipo, payload, chegada in linhas:
        corpo_xml = _texto(payload)
        eh_zap = "whatsapp" in str(app).lower()
        eh_phone = "yourphone" in str(app).lower() or "phone" in str(app).lower()
        if tipo == "badge" and eh_zap:
            m = re.search(r'value="(\d+)"', corpo_xml)
            if m:
                saida["nao_lidas"] = int(m.group(1))
            continue
        if tipo != "toast" or not (eh_zap or (eh_phone and "whatsapp" in corpo_xml.lower())):
            continue
        quando = _filetime(chegada)
        if quando is not None and quando < limite:
            continue
        textos = [html.unescape(re.sub(r"\s+", " ", x)).strip() for x in re.findall(r"<text[^>]*>(.*?)</text>", corpo_xml, re.S)]
        textos = [x for x in textos if x and x.lower() != "whatsapp"]
        if not textos:
            continue
        titulo, corpo = textos[0], " ".join(textos[1:])
        junto = f"{titulo} {corpo}"
        saida["itens"].append({"quando": quando, "app": "whatsapp", "titulo": titulo[:80], "corpo": corpo[:MAX_TEXTO],
                               "chamada": bool(_RE_CHAMADA.search(junto)) and len(corpo) < 80, "perdida": bool(_RE_PERDIDA.search(junto))})
    return saida


# mensagem que não é texto: a notificação traz só um rótulo ("Foto", "Sticker", "Mensagem de voz"...). Em vez de ler o rótulo, diz o que foi.
_MIDIAS = [
    (re.compile(r"(?i)\b(?:sticker|figurinha|adesivo)\b"), "uma figurinha"),
    (re.compile(r"(?i)\b(?:gif)\b"), "um GIF"),
    (re.compile(r"(?i)\b(?:mensagem de voz|voice message|[áa]udio|audio|ptt)\b|^\W*\d{1,2}:\d{2}\W*$"), "um áudio"),
    (re.compile(r"(?i)\b(?:v[ií]deo|video)\b"), "um vídeo"),
    (re.compile(r"(?i)\b(?:foto|photo|imagem|image|picture)\b"), "uma imagem"),
    (re.compile(r"(?i)\b(?:documento|document|pdf|arquivo|planilha)\b"), "um documento"),
    (re.compile(r"(?i)\b(?:localiza[çc][ãa]o|location)\b"), "uma localização"),
    (re.compile(r"(?i)\b(?:contato|contact)\b"), "um contato"),
]
_SO_EMOJI = re.compile(r"^[\W_]{1,6}$")


_HORA_NO_FIM = re.compile(r"(?i)(?P<antes>\S+\s+)?\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?[\s✓✔✕v]*(?:editada)?\s*$")
_HORA_NO_COMECO = re.compile(r"(?i)^\s*\[\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?(?:,\s*\d{1,2}/\d{1,2}/\d{2,4})?\]\s*(?=\S)")   # só entre colchetes: "14:30 é a reunião" fica
_ANTES_DE_HORA_REAL = {"as", "às", "ate", "até", "das", "de", "desde", "pra", "para", "por", "volta", "em", "entre", "e", "a", "ao", "depois", "antes", "umas"}


def sem_horario(texto: str, ocr: bool = True) -> str:
    """Tira os horários que NÃO fazem parte da mensagem: o "[11:05, 04/11/2026]" do WhatsApp e a hora da bolha que o OCR cola no fim
    ("Oi, tudo bem? 11:05"). Mantém a hora de quem escreveu ("reunião às 14:30", "até 18:00") e o tempo de um áudio ("0:12", sozinho)."""
    t = c.limpar_conversa(texto or "")
    if re.fullmatch(r"\W*\d{1,2}:\d{2}\W*", t):
        return t.strip()   # só o tempo do áudio: descrever_corpo trata
    t = _HORA_NO_COMECO.sub("", t)
    # 22/12: a hora colada no fim só existe no OCR da janela (bolha). Na notificação ela é de quem escreveu ("Reunião amanhã 14:30") e fica.
    m = _HORA_NO_FIM.search(t) if ocr else None
    if m:
        antes = (m.group("antes") or "").strip(" ,.;:!?").lower()
        if antes not in _ANTES_DE_HORA_REAL:
            t = t[:m.start()] + (m.group("antes") or "")
    return re.sub(r"\s+", " ", t).strip()


def _rotulo(corpo: str) -> str:
    """O "rótulo" de uma notificação de mídia, sem ícone, duração e legenda: "📷 Foto: olha" -> "Foto"; "Mensagem de voz (0:12)" -> "Mensagem de voz"."""
    if re.fullmatch(r"\W*\d{1,2}:\d{2}\W*", corpo):   # só a duração de um áudio ("🎤 0:12")
        return re.sub(r"^[^\d]+|[^\d]+$", "", corpo)
    cabeca = re.sub(r"\(?\b\d{1,2}:\d{2}\b\)?", "", corpo).split(":", 1)[0]
    return re.sub(r"^[\W_]+|[\W_]+$", "", cabeca)


def descrever_corpo(corpo: str, ocr: bool = True) -> tuple[str, bool]:
    """(texto para falar, é_midia). Rótulo curto de mídia vira "mandou uma figurinha/imagem/áudio..."; texto normal fica como está.
    Nunca fala o horário da bolha (sem_horario; ocr=False na notificação, onde a hora no fim é de quem escreveu).
    22/12: só é mídia se a mensagem FOR o rótulo ("Foto", "📷 Foto: legenda"); "Manda a foto" e "Vc viu o video?" são texto."""
    corpo = sem_horario((corpo or "").strip(), ocr=ocr)
    if not corpo:
        return "mandou algo sem texto, talvez uma imagem, áudio ou figurinha", True
    if len(corpo) <= 40:
        rotulo = _rotulo(corpo)
        for rgx, nome in _MIDIAS:
            if rgx.fullmatch(rotulo):
                resto = re.sub(r"[^\w\s,.!?áéíóúâêôãõç-]", "", corpo, flags=re.I).strip()
                legenda = ""
                if nome in ("uma imagem", "um vídeo", "um documento") and ":" in corpo:
                    legenda = corpo.split(":", 1)[1].strip()
                return (f"mandou {nome}" + (f" com a legenda: {legenda}" if legenda else "")), True
    if _SO_EMOJI.match(corpo):
        return "mandou um emoji", True
    return corpo, False


def _quem(it: dict) -> str:
    """Quem mandou: o título da notificação (em grupo vem "Grupo" e o corpo "Fulano: texto")."""
    return it["titulo"]


def _resumo(itens: list) -> str:
    msgs = [i for i in itens if not i["chamada"]]
    chamadas = [i for i in itens if i["chamada"]]
    partes = []
    if msgs:
        cont: dict = {}
        for i in msgs:
            cont[_quem(i)] = cont.get(_quem(i), 0) + 1
        nomes = [f"{n}" + (f" ({q} mensagens)" if q > 1 else "") for n, q in list(cont.items())[::-1][:MAX_LISTA]]
        partes.append(f"Você tem {len(msgs)} {'mensagens' if len(msgs) > 1 else 'mensagem'} no WhatsApp, de: " + ", ".join(nomes) + ".")
    if chamadas:
        perdidas = [i for i in chamadas if i["perdida"]] or chamadas
        nomes = ", ".join(dict.fromkeys(_quem(i) for i in perdidas[::-1]))
        partes.append(f"E {'chamada perdida' if len(perdidas) == 1 else 'chamadas perdidas'} de {nomes}.")
    return " ".join(partes)


def _sem_nada(dados: dict) -> str:
    n = dados.get("nao_lidas")
    if n:
        return (f"O WhatsApp mostra {n} não lida{'s' if n > 1 else ''}, mas não achei o texto na central de notificações. "
                "Confira se as notificações do WhatsApp estão ativas no Windows.")
    return "Não vejo mensagens novas do WhatsApp na central de notificações."


def _sinal_privado() -> None:
    c.marcar_privado(15.0)   # o texto lido não entra na "conversa recente" (que pode ir à nuvem), nem no log, nem no histórico do agente


RE_QUEM = re.compile(r"^(?:(?:quem|alguem)(?: (?:me|nos|la|que))? (?:mandou|enviou|escreveu|chamou|falou|mando|mandaram|mandam|escreveram|esta me chamando)"
                     r"(?: (?:uma |alguma |nova |nenhuma )*(?:mensagem|msg|mensagens))?(?: (?:agora|a pouco|hoje|ai))?(?: (?:no|pelo|do|la no) (?:whatsapp|zap|zapzap|wpp))?|"
                     r"(?:tenho|tem|teve|chegou|chegaram|apareceu)(?: (?:alguma|algo|uma|nenhuma))? (?:mensagem|mensagens|msg|notificacao|notificacoes|novidade)(?: nova| novas)?"
                     r"(?: (?:no|pelo|do|la no) (?:whatsapp|zap|zapzap|wpp))?(?: (?:pra|para) mim)?|"
                     r"(?:algo|alguma coisa|novidade) (?:novo|nova)? ?(?:no|pelo|do) (?:whatsapp|zap|zapzap|wpp)|"
                     r"(?:le|ler|leia|mostra|mostre|ve|ver)(?: (?:as|minhas))? (?:notificacoes|mensagens) (?:do|no|pelo) (?:whatsapp|zap|zapzap|wpp)|"
                     r"(?:quais|que) (?:sao )?(?:as )?(?:minhas )?(?:mensagens|notificacoes)(?: (?:do|no) (?:whatsapp|zap|zapzap|wpp))?)$")
# 10/11: o Gian dizia "Quem MANDA mensagem no WhatsApp?" / "Alguém manda mensagem?" (presente) e nenhuma regra pegava. Aqui as formas que faltavam;
# as de verbo no presente exigem a palavra "mensagem" (sem ela, "quem manda aqui?" não é sobre o WhatsApp).
_ZAP = r"(?:whatsapp|zap|zapzap|wpp)"
_ONDE = rf"(?: (?:no|pelo|do|la no|la pelo) {_ZAP})?"
_PRA_MIM = r"(?: (?:pra|para) mim)?"
RE_QUEM_EXTRA = re.compile(
    rf"^(?:(?:quem|alguem)(?: (?:me|nos))? (?:manda|mandando|envia|enviando|escreve|escrevendo|esta mandando|esta enviando|esta escrevendo|ta mandando)"
    rf"(?: (?:uma |alguma |nova |nenhuma |essa )*)(?:mensagem|msg|mensagens){_ONDE}(?: (?:agora|hoje|ai))?{_PRA_MIM}|"
    rf"(?:quem|alguem)(?: (?:me|nos))? (?:mandou|enviou|escreveu) (?:uma |alguma |nova )*(?:mensagem|msg|mensagens){_ONDE}{_PRA_MIM}|"
    rf"(?:quem|alguem) (?:falou|fala|esta falando|ta falando|esta chamando|ta chamando) comigo{_ONDE}|"
    rf"(?:recebi|recebemos)(?: (?:alguma|uma|nenhuma|alguma))? (?:mensagem|mensagens|msg|notificacao|notificacoes)(?: nova| novas)?{_ONDE}|"
    rf"(?:o que|alguma coisa) (?:chegou|apareceu|tem de novo)(?: de novo)? (?:no|pelo|do) {_ZAP}|"
    rf"(?:me )?(?:veja|ve|olha|olhe|confere|confira|mostra|mostre)(?: (?:as|minhas))? (?:mensagens|notificacoes) (?:do|no|pelo) {_ZAP}|"
    # 13/11: "Alguma notificação no WhatsApp?" (sem verbo) não era entendida e ia para a IA, que respondia "não consigo acessar"
    rf"(?:alguma |alguma coisa |nenhuma )?(?:notificacao|notificacoes|mensagem|mensagens|novidade|novidades)(?: nova| novas)? (?:no|pelo|do|la no|la pelo) {_ZAP}(?: (?:pra|para) mim)?)$")
RE_LIGACAO = re.compile(r"^(?:(?:alguem|quem)(?: (?:me|nos))? (?:ligou|chamou|telefonou)(?: (?:pra|para) mim)?(?: (?:no|pelo|do) (?:whatsapp|zap|zapzap|wpp))?|"
                        r"(?:teve|tive|tenho|chegou|perdi|perdemos)(?: (?:alguma|uma|nenhuma|alguma))? (?:ligacao|ligacoes|chamada|chamadas)(?: (?:perdida|perdidas|nova|novas))?"
                        r"(?: (?:no|pelo|do) (?:whatsapp|zap|zapzap|wpp))?|(?:foi|era) (?:uma )?ligacao|"
                        r"(?:chamadas|ligacoes) perdidas(?: (?:no|do) (?:whatsapp|zap|zapzap|wpp))?)$")
RE_MENSAGEM = re.compile(r"^(?:(?:e )?qual (?:e |foi )?(?:a )?(?:mensagem|msg)(?: (?:dele|dela|deles|disso|que chegou|nova))?|"
                         r"(?:transcrev\w*|le|ler|leia|fala|diz)(?: (?:pra|para) mim)?(?: (?:a|as|uma|essa|essas|esta|minha|minhas))? (?:mensagem|mensagens|msg|notificacao|notificacoes)(?: (?:nova|novas|do whatsapp|do zap))?|"
                         r"(?:e )?o que (?:ele|ela|eles|elas) (?:disse|falou|escreveu|mandou|quer)|"
                         r"(?:le|ler|leia|fala|diz)(?: (?:pra|para) mim)?(?: (?:a|as|essa|essas|esta))? (?:mensagem|mensagens|msg)(?: (?:dele|dela|nova|novas))?|"
                         r"(?:me )?(?:le|ler|leia|fala|diz) (?:o )?(?:que )?(?:chegou|ele disse|ela disse))$")
RE_DE_ALGUEM = re.compile(r"^(?:(?:e )?qual (?:e |foi )?(?:a )?(?:mensagem|msg)|(?:me )?(?:le|ler|leia|fala|diz)(?: (?:a|as))? (?:mensagem|mensagens|msg))"
                          r"(?: (?:de|do|da|dos|das)) (?P<n>[a-z0-9 ]{2,40})$|^(?:e )?o que (?:o |a )?(?P<n2>[a-z0-9 ]{2,40}?) (?:disse|falou|escreveu|mandou|quer)$")


RE_CONVERSA = re.compile(r"^(?:(?:le|ler|leia|fala|diz|transcrev\w*|resum\w*)(?: (?:pra|para) mim)?(?: (?:a|essa|esta|toda a|a minha))? conversa(?: (?:aberta|atual|do whatsapp|do zap|inteira|toda))?|"
                         r"o que (?:esta|tem) (?:escrito )?(?:na|nessa|nesta) conversa|o que (?:ele|ela|eles) (?:falou|disse|mandou) (?:por ultimo|agora|na conversa))$")
VISUAL: dict = {"ligado": os.environ.get("JARVIS_ZAP_VISUAL", "1") != "0"}   # JARVIS_ZAP_VISUAL=0 desliga a leitura pela janela


def _procurar_por_nome(itens: list, nome: str) -> list:
    n = c.norm(nome)
    return [i for i in itens if n in c.norm(i["titulo"]) or c.norm(i["titulo"]) in n]


def _zap(f: Fala, ctx: Contexto) -> str | None:
    t = f.t
    if len(t.split()) > 14:
        return None
    quer_quem, quer_lig, quer_msg = RE_QUEM.match(t) or RE_QUEM_EXTRA.match(t), RE_LIGACAO.match(t), RE_MENSAGEM.match(t)
    de_alguem = RE_DE_ALGUEM.match(t)
    quer_conversa = RE_CONVERSA.match(t)
    if not (quer_quem or quer_lig or quer_msg or de_alguem or quer_conversa):
        return None
    recente = time.time() - ULTIMA["ts"] < 1800 and ULTIMA["itens"]
    # 22/12 (revisor): "o que ele disse?" sobre um vídeo/reunião ia para o WhatsApp. Sem leitura recente, essa forma precisa falar do WhatsApp.
    if (quer_msg and not (quer_quem or quer_lig or de_alguem or quer_conversa) and not recente
            and re.match(r"^(?:e )?o que (?:ele|ela|eles|elas) ", t) and not re.search(r"\b(?:whatsapp|zap|zapzap|wpp|mensagem|msg)\b", t)):
        return None
    fn.AVISAR["fn"] = lambda: ctx.falar("Só um instante, já te conto.")   # modelo frio: avisa antes de esperar (o gancho é limpo pelo montar)
    dados = ler_notificacoes()
    if quer_conversa or not dados["itens"]:
        if quer_msg and not quer_quem and not recente and not VISUAL["ligado"]:
            return None
        if VISUAL["ligado"]:
            return _zap_visual(ctx, quer_quem, quer_lig, quer_msg, de_alguem, quer_conversa)
        if quer_conversa:
            return None
    itens = dados["itens"]
    if quer_lig and not quer_quem:
        chamadas = [i for i in itens if i["chamada"]]
        if not chamadas:
            return "Não vi chamadas do WhatsApp na central de notificações." if itens or dados["nao_lidas"] is not None else _sem_nada(dados)
        ULTIMA.update(itens=chamadas, ts=time.time())
        perdidas = [i for i in chamadas if i["perdida"]] or chamadas
        nomes = ", ".join(dict.fromkeys(_quem(i) for i in perdidas[::-1]))
        return f"{'Chamada perdida' if len(perdidas) == 1 else 'Chamadas perdidas'} de {nomes}."
    if quer_quem:
        if not itens:
            return _sem_nada(dados)
        ULTIMA.update(itens=itens, ts=time.time())
        return _resumo(itens) + " Para ouvir, diga: qual é a mensagem."
    # ler: o bloco de cada pessoa (tudo o que ela mandou e você ainda não respondeu, em ordem), como na conversa.
    # O Windows só guarda o que CHEGOU: quando você abre/responde a conversa o WhatsApp apaga a notificação, então o bloco começa
    # depois da sua última resposta.
    base = itens or ULTIMA["itens"]
    msgs = [i for i in base if not i["chamada"]]
    if de_alguem:
        nome = de_alguem.group("n") or de_alguem.group("n2") or ""
        achadas = _procurar_por_nome(msgs, nome)
        if not achadas:
            # "qual a mensagem do erro 31" / "da nota" / "do sistema" não é pessoa: segue para os outros comandos
            if re.search(r"\d|\b(?:erro|rejeicao|falha|sistema|nota|tela|gold|windows|programa|aviso|alerta|email|e mail)\b", c.norm(nome)):
                return None
            return None if (not itens and not recente) else f"Não achei mensagem de {nome.strip()} nas notificações."
        msgs = achadas
    if not msgs:
        return "Não há mensagens para ler agora."
    ULTIMA.update(itens=base, ts=time.time())
    _sinal_privado()
    blocos: dict = {}
    for i in msgs:
        blocos.setdefault(_quem(i), []).append(i)
    ordem = sorted(blocos.items(), key=lambda kv: kv[1][-1]["quando"] or dt.datetime.min)[-MAX_PESSOAS:]
    partes = []
    for nome, lista in ordem:
        lista = lista[-MAX_NO_BLOCO:]
        falas = [descrever_corpo(i["corpo"], ocr=False) for i in lista]
        partes.append(fn.montar(nome, falas))   # 21/12: abreviações, risadas e emojis viram fala; mensagem longa é recontada pelo modelo local
    antes = len(blocos) - len(ordem)
    mais = f" E há conversas mais antigas de {antes} pessoa{'s' if antes > 1 else ''}." if antes > 0 else ""
    return " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in partes) + mais


# ====================================================================================================================
# LEITURA PELA JANELA DO WHATSAPP (quando a central de notificações não tem nada: o WhatsApp Desktop novo não guarda as notificações lá)
# Tira uma "foto" da janela do WhatsApp com PrintWindow (funciona com a janela atrás de outras ou fora da tela; NÃO traz para a frente, NÃO
# clica, NÃO digita), lê o texto com o OCR do Windows (offline) e entende a lista de conversas e a conversa aberta. A imagem nunca vai para o
# disco além de um arquivo temporário apagado na hora; o texto lido não vai para o log nem para a conversa recente.
# ====================================================================================================================
_OCR_LINHAS_PS1 = r"""param([string]$Caminho)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Esperar($op, $tipo) { $t = $asTask.MakeGenericMethod($tipo).Invoke($null, @($op)); $null = $t.Wait(30000); $t.Result }
$arq = Esperar ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Caminho)) ([Windows.Storage.StorageFile])
$fluxo = Esperar ($arq.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Esperar ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($fluxo)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Esperar ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$motor = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $motor) { Write-Output '[]'; exit 0 }
$r = Esperar ($motor.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$saida = @()
foreach ($l in $r.Lines) {
  $ws = @($l.Words); if ($ws.Count -eq 0) { continue }
  $x0 = ($ws | ForEach-Object { $_.BoundingRect.X } | Measure-Object -Minimum).Minimum
  $y0 = ($ws | ForEach-Object { $_.BoundingRect.Y } | Measure-Object -Minimum).Minimum
  $x1 = ($ws | ForEach-Object { $_.BoundingRect.X + $_.BoundingRect.Width } | Measure-Object -Maximum).Maximum
  $y1 = ($ws | ForEach-Object { $_.BoundingRect.Y + $_.BoundingRect.Height } | Measure-Object -Maximum).Maximum
  $saida += [pscustomobject]@{ t = $l.Text; x = [int]$x0; y = [int]$y0; w = [int]($x1 - $x0); h = [int]($y1 - $y0) }
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::Out.Write((ConvertTo-Json -InputObject @($saida) -Compress))   # Write direto: o host sem janela quebrava a linha longa e invalidava o JSON
"""
ARQ_OCR_LINHAS = c.PASTA / "ocr-linhas.ps1"
_HORA = re.compile(r"^\W*\d{1,2}:\d{2}\W*(?:\w{0,3})?\W*$")
_PREV_LIGACAO = re.compile(r"(?i)\b(?:liga[çc][ãa]o|chamada|videochamada|voice call|missed)\b")
_PREV_PERDIDA = re.compile(r"(?i)\b(?:perdid[ao]|n[ãa]o atendid[ao]|missed)\b")


SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 4, 7
RESTAURAR: dict = {"ligado": os.environ.get("JARVIS_ZAP_RESTAURAR", "1") != "0"}   # JARVIS_ZAP_RESTAURAR=0: nunca mexe numa janela minimizada


def motivo_para_nao_restaurar() -> str | None:
    """Pode mostrar a janela do WhatsApp por um instante (ela está minimizada)? None = pode. Senão, o que dizer ao Gian.
    Com jogo aberto, modo jogo ligado ou algo em tela cheia NÃO: qualquer janela nova tira o jogo da tela."""
    if not RESTAURAR["ligado"]:
        return "O WhatsApp está minimizado. Deixe a janela aberta, mesmo atrás das outras, para eu conseguir ler."
    try:
        import jarvis_hud

        if jarvis_hud._app_em_tela_cheia():   # noqa: SLF001 (jogo detectado, "Modo jogo" ligado, ou um programa em tela cheia)
            return ("O WhatsApp está minimizado e há um jogo, o modo jogo ou algo em tela cheia, então não vou abrir a janela para não te tirar dali. "
                    "Deixe o WhatsApp aberto atrás das outras janelas e peça de novo.")
    except Exception:  # noqa: BLE001 (sem como saber: melhor não abrir nada)
        return "O WhatsApp está minimizado. Deixe a janela aberta, mesmo atrás das outras, para eu conseguir ler."
    return None


def restaurar_sem_foco(u, h, espera: float = 2.0, relogio=time.time, dorme=time.sleep) -> bool:
    """Tira a janela da barra de tarefas SEM ativá-la (não pega o foco, não digita nada). True = ficou visível e pronta para a foto."""
    u.ShowWindow(h, SW_SHOWNOACTIVATE)
    fim = relogio() + espera
    while u.IsIconic(h) and relogio() < fim:
        dorme(0.05)
    if u.IsIconic(h):
        return False
    dorme(0.9)   # o WhatsApp precisa desenhar o conteúdo antes da foto
    return True


def minimizar_sem_foco(u, h) -> None:
    u.ShowWindow(h, SW_SHOWMINNOACTIVE)


def capturar_janela() -> tuple:
    """(imagem PIL, escala de DPI relativa a 144) da janela do WhatsApp; (None, motivo) se não der. Não muda foco nem posição.
    Se ela estiver minimizada e não houver jogo/tela cheia, mostra por ~1 s sem ativar, tira a foto e minimiza de novo."""
    try:
        import ctypes
        from ctypes import wintypes as w

        import psutil
        from PIL import Image
    except ImportError:
        return None, "Falta o pacote de imagem para ler a janela do WhatsApp."
    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    antigo = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # só nesta thread: o tamanho real da janela, sem mexer no resto do Jarvis
    u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    u.IsIconic.argtypes = [w.HWND]
    reminimizar = None   # janela que EU tirei da barra de tarefas: volta para lá em QUALQUER caminho de saída
    try:
        alvos: list = []
        enum = ctypes.WINFUNCTYPE(ctypes.c_int, w.HWND, w.LPARAM)

        def cb(h, _l):
            if u.GetWindowTextLengthW(h) and u.IsWindowVisible(h):
                pid = w.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                try:
                    if "whatsapp" in psutil.Process(pid.value).name().lower():
                        alvos.append(h)
                except psutil.Error:
                    pass
            return 1

        u.EnumWindows(enum(cb), 0)
        if not alvos:
            return None, "Não achei a janela do WhatsApp. Deixe o WhatsApp aberto."
        h = alvos[0]
        if u.IsIconic(h):
            motivo = motivo_para_nao_restaurar()
            if motivo:
                return None, motivo
            reminimizar = h
            if not restaurar_sem_foco(u, h):
                return None, "O WhatsApp está minimizado e não consegui mostrar a janela para ler."
        r = w.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        largura, altura = r.right - r.left, r.bottom - r.top
        if largura < 300 or altura < 300 or largura * altura > 40_000_000:
            return None, "Não consegui medir a janela do WhatsApp."
        dpi = u.GetDpiForWindow(h) or 144

        class BI(ctypes.Structure):
            _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD), ("biBitCount", w.WORD),
                        ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("x", w.LONG), ("y", w.LONG), ("c", w.DWORD), ("i", w.DWORD)]

        hdc = mdc = bmp = 0
        try:
            hdc = u.GetWindowDC(h)
            mdc = g.CreateCompatibleDC(hdc) if hdc else 0
            bmp = g.CreateCompatibleBitmap(hdc, largura, altura) if mdc else 0
            if not (hdc and mdc and bmp):
                return None, "O Windows não deixou eu ver a janela do WhatsApp."
            g.SelectObject(mdc, bmp)
            ok = u.PrintWindow(h, mdc, 2)   # PW_RENDERFULLCONTENT
            buf = ctypes.create_string_buffer(largura * altura * 4)
            bi = BI(ctypes.sizeof(BI), largura, -altura, 1, 32, 0, 0, 0, 0, 0, 0)
            g.GetDIBits(mdc, bmp, 0, altura, buf, ctypes.byref(bi), 0)
        finally:   # os handles do GDI são liberados em QUALQUER caminho (erro de memória, janela sumiu...)
            if bmp:
                g.DeleteObject(bmp)
            if mdc:
                g.DeleteDC(mdc)
            if hdc:
                u.ReleaseDC(h, hdc)
        if not ok:
            return None, "O Windows não deixou eu ver a janela do WhatsApp."
        return Image.frombuffer("RGBA", (largura, altura), buf, "raw", "BGRA", 0, 1).convert("RGB"), dpi / 144.0
    finally:
        if reminimizar is not None:
            try:
                minimizar_sem_foco(u, reminimizar)
            except Exception:  # noqa: BLE001
                pass
        u.SetThreadDpiAwarenessContext(antigo)


def ocr_linhas(imagem) -> list:
    """[{"t", "x", "y", "w", "h"}] do OCR do Windows (offline). [] se algo falhar. A imagem vai para um temporário apagado na hora."""
    import json
    import subprocess
    import tempfile

    try:
        ARQ_OCR_LINHAS.parent.mkdir(parents=True, exist_ok=True)
        if not ARQ_OCR_LINHAS.exists() or ARQ_OCR_LINHAS.read_text("utf-8-sig") != _OCR_LINHAS_PS1:
            ARQ_OCR_LINHAS.write_text(_OCR_LINHAS_PS1, "utf-8-sig")
    except OSError:
        return []
    fd, caminho = tempfile.mkstemp(prefix="jarvis_zap_", suffix=".png")
    os.close(fd)
    try:
        imagem.save(caminho)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ARQ_OCR_LINHAS), "-Caminho", caminho],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=50, shell=False,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dados = json.loads(r.stdout.strip() or "[]")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        c.log(f"zap: o OCR da janela falhou: {type(exc).__name__}")
        return []
    finally:
        try:
            os.remove(caminho)
        except OSError:
            pass
    return [d for d in dados if isinstance(d, dict) and str(d.get("t", "")).strip()] if isinstance(dados, list) else []


def _verde(rgb) -> bool:
    r, g, b = rgb[:3]
    return g >= 150 and r <= 90 and b <= 150 and g - r >= 80   # o verde do WhatsApp (33,192,99)


def analisar_lista(linhas: list, cor: Callable, s: float = 1.0) -> dict:
    """Lista de conversas (painel da esquerda): {"nao_lidas": int|None, "conversas": [{nome, hora, previa, nao_lida, ligacao, perdida}]}."""
    saida: dict = {"nao_lidas": None, "conversas": []}
    for l in linhas:
        m = re.search(r"(?i)n[ãa]o lidas?\s*(\d+)", l["t"])
        if m and l["x"] < 520 * s:
            saida["nao_lidas"] = int(m.group(1))
    zona = sorted((l for l in linhas if 215 * s <= l["x"] <= 500 * s and l["y"] >= 300 * s), key=lambda l: l["y"])
    horas = [l for l in linhas if 380 * s <= l["x"] <= 500 * s and l["y"] >= 300 * s and _HORA.match(l["t"])]
    linhas_rows: list = []
    for l in zona:
        if _HORA.match(l["t"]) and l["x"] >= 380 * s:
            continue
        if not linhas_rows or l["y"] - linhas_rows[-1][0]["y"] > 80 * s:
            linhas_rows.append([l])
        else:
            linhas_rows[-1].append(l)
    for grupo in linhas_rows:
        nome = grupo[0]
        previa = " ".join(x["t"] for x in grupo[1:] if not (re.fullmatch(r"\d{1,3}", x["t"].strip()) and x["x"] >= 400 * s))
        hora = next((hh["t"] for hh in horas if abs(hh["y"] - nome["y"]) < 22 * s), "")
        y0, y1 = int(nome["y"] + 14 * s), int(nome["y"] + 80 * s)
        verdes = sum(1 for xx in range(int(415 * s), int(480 * s), 3) for yy in range(y0, y1, 3) if _verde(cor(xx, yy)))
        previa = previa.strip()
        saida["conversas"].append({"nome": nome["t"].strip(" ."), "hora": hora, "previa": previa, "nao_lida": verdes >= 12,
                                   "ligacao": bool(_PREV_LIGACAO.search(previa)), "perdida": bool(_PREV_PERDIDA.search(previa))})
    return saida


def _lado(rgb) -> str:
    r, g, b = rgb[:3]
    if g - r >= 30 and g >= 60:
        return "eu"        # balão enviado (verde)
    if (28 <= r <= 60 and abs(r - g) <= 6 and abs(g - b) <= 6) or (r >= 240 and g >= 240 and b >= 240):
        return "ele"       # balão recebido (cinza escuro / branco)
    return ""


def analisar_conversa(linhas: list, cor: Callable, altura: int, s: float = 1.0) -> dict:
    """Conversa aberta (painel da direita): {"com": nome, "mensagens": [{"lado": "eu"|"ele", "texto"}]} em ordem de cima para baixo."""
    cab = [l for l in linhas if l["x"] >= 560 * s and l["y"] <= 140 * s]
    com = sorted(cab, key=lambda l: l["x"])[0]["t"].strip() if cab else ""
    corpo = sorted((l for l in linhas if l["x"] >= 515 * s and 150 * s <= l["y"] <= altura - 110 * s and not _HORA.match(l["t"])
                    and not re.search(r"(?i)digite uma mensagem|type a message|mensagem criptografada", l["t"])), key=lambda l: l["y"])
    mensagens: list = []
    ult = None
    for l in corpo:
        lado = _lado(cor(max(0, int(l["x"] - 9 * s)), int(l["y"] + l["h"] / 2)))
        if not lado:
            ult = None
            continue
        if ult is not None and ult["lado"] == lado and 0 <= l["y"] - ult["y_fim"] <= 0.75 * max(l["h"], 14 * s):
            ult["texto"] += " " + l["t"]
            ult["y_fim"] = l["y"] + l["h"]
        else:
            ult = {"lado": lado, "texto": l["t"], "y_fim": l["y"] + l["h"]}
            mensagens.append(ult)
    for m in mensagens:
        m.pop("y_fim", None)
    return {"com": com, "mensagens": mensagens}


def _novas_da_conversa(conv: dict) -> list:
    """O que ele mandou DEPOIS da sua última mensagem (do "Blz" até o seu "Ok"); sem mensagem sua à vista: as últimas dele."""
    msgs = conv["mensagens"]
    ultimo_meu = max((i for i, m in enumerate(msgs) if m["lado"] == "eu"), default=-1)
    return [m["texto"] for m in msgs[ultimo_meu + 1:] if m["lado"] == "ele"][-MAX_NO_BLOCO:]


ULTIMA_VISUAL: dict = {"ts": 0.0, "lista": None}


def ler_janela(avisar: Callable | None = None) -> tuple:
    """(lista, conversa, erro). Faz a captura e o OCR (2 a 4 s). `avisar()` é chamado DEPOIS de achar a janela (com o WhatsApp fechado não
    se diz "vou olhar" para depois dizer que não achou)."""
    imagem, escala = capturar_janela()
    if imagem is None:
        return None, None, escala
    if avisar is not None:
        try:
            avisar()
        except Exception:  # noqa: BLE001
            pass
    linhas = ocr_linhas(imagem)
    if not linhas:
        return None, None, "Não consegui ler o texto da janela do WhatsApp."
    px = imagem.load()
    largura, altura = imagem.size
    cor = lambda x, y: px[min(max(0, int(x)), largura - 1), min(max(0, int(y)), altura - 1)]
    return analisar_lista(linhas, cor, escala), analisar_conversa(linhas, cor, altura, escala), ""


def _fala_conversa(com: str, textos: list) -> str:
    return fn.montar(com, [descrever_corpo(x) for x in textos])


def _zap_visual(ctx: Contexto, quer_quem, quer_lig, quer_msg, de_alguem, quer_conversa) -> str | None:
    lista, conv, erro = ler_janela(lambda: ctx.falar("Vou olhar a janela do WhatsApp."))
    if erro:
        return erro
    _sinal_privado()
    ULTIMA_VISUAL.update(ts=time.time(), lista=lista)
    convs = lista["conversas"]
    nao_lidas = [x for x in convs if x["nao_lida"] and not x["ligacao"]]
    if quer_lig and not quer_quem:
        lig = [x for x in convs if x["ligacao"]]
        if not lig:
            return "Não vi ligações nem chamadas na lista do WhatsApp."
        perdidas = [x for x in lig if x["perdida"]] or lig
        return f"{'Chamada perdida' if len(perdidas) == 1 else 'Chamadas perdidas'} de " + ", ".join(x["nome"] for x in perdidas) + "."
    if quer_quem:
        partes = []
        if nao_lidas:
            partes.append("Mensagem nova de: " + ", ".join(x["nome"] for x in nao_lidas[:MAX_LISTA]) + ".")
        lig = [x for x in convs if x["ligacao"] and (x["perdida"] or x["nao_lida"])]
        if lig:
            partes.append("E chamada de " + ", ".join(x["nome"] for x in lig[:3]) + ".")
        if not partes:
            total = lista["nao_lidas"]
            return (f"O WhatsApp mostra {total} não lida{'s' if total > 1 else ''}, mas não achei qual conversa na parte visível da lista."
                    if total else "Não vejo mensagens não lidas na janela do WhatsApp.")
        return " ".join(partes) + " Para ouvir, diga: qual é a mensagem."
    novas = _novas_da_conversa(conv)
    if quer_conversa or (not de_alguem and novas):
        if not novas:
            return (f"Na conversa com {conv['com']}, a última mensagem é sua." if conv["mensagens"] and conv["mensagens"][-1]["lado"] == "eu"
                    else "Não consegui ler mensagens na conversa aberta.")
        return _fala_conversa(conv["com"] or "A conversa aberta", novas)
    if de_alguem:
        nome = c.norm(de_alguem.group("n") or de_alguem.group("n2") or "")
        if conv["com"] and (nome in c.norm(conv["com"]) or c.norm(conv["com"]) in nome) and novas:
            return _fala_conversa(conv["com"], novas)
        achadas = [x for x in convs if nome and (nome in c.norm(x["nome"]) or c.norm(x["nome"]) in nome)]
        if not achadas:
            return None if re.search(r"\d|\b(?:erro|rejeicao|falha|sistema|nota|tela|gold|windows|programa|aviso|alerta|email)\b", nome) else \
                f"Não achei {nome} na lista visível do WhatsApp."
        x = achadas[0]
        return f"{x['nome']}, última mensagem: {x['previa']}. Para ler tudo, abra a conversa e diga: leia a conversa." if x["previa"] else f"Não consegui ler a prévia de {x['nome']}."
    if not nao_lidas:
        return "Não vejo mensagens novas na lista do WhatsApp."
    prev = [f"{x['nome']}: {x['previa']}" for x in nao_lidas[:MAX_PESSOAS] if x["previa"]]
    return (". ".join(prev) + ". Essas são as prévias; para ler tudo, abra a conversa e diga: leia a conversa.") if prev else "Não consegui ler as prévias."


HANDLERS: list[Callable] = [_zap]
