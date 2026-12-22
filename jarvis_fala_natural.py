"""Leitura mais humana de mensagens (pedido do Gian em 21/12: "se ele ler o áudio/texto do meu amigo ele fala exatamente como está escrito; parece um robô").

Duas camadas, da mais barata para a mais natural:
1. `naturalizar(texto)` (sem IA, instantânea, funciona com jogo aberto): abreviações ("vc", "pq", "blz"), risadas ("kkkk"), letras repetidas
   ("simmmm"), emojis (viram o sentimento), links, horas ("14h30"), palavras em CAIXA ALTA.
2. `montar(nome, falas)`: com mensagem de mais de LIMITE_PALAVRAS palavras e SEM jogo aberto, o modelo local do Ollama (o mesmo do agente) conta a
   mensagem como uma pessoa contaria ("O João disse que chega uns vinte minutos atrasado e perguntou se dá para esperar."). Se o modelo estiver
   descarregado (o Ollama o solta depois de uns minutos parado) ele é carregado, e antes disso o Jarvis diz "Só um instante, já te conto".
   Qualquer problema (modelo indisponível, demora, resposta suspeita) volta para a camada 1: nunca fica sem ler.

Privacidade: o texto das mensagens só vai para o Ollama LOCAL (localhost), nunca para a nuvem, e não é escrito em log nenhum (só `ESTADO["ultimo"]`
guarda COMO foi lido: "regras" | "ia" | "sem_ia:<motivo>").
JARVIS_FALA_NATURAL=0 desliga tudo (volta a ler literal); JARVIS_FALA_IA=0 desliga só a camada 2.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Callable, Iterable

LIMITE_PALAVRAS = 10      # abaixo disto a mensagem é curta: só a camada 1 (não vale esperar o modelo nem arriscar mudar o sentido)
PRAZO_IA_S = 9.0          # o modelo já está carregado: normalmente 2 a 5 s
PRAZO_FRIO_S = 40.0       # modelo descarregado: carregar na placa (9-12 s) + gerar
MAX_SAIDA_CARACTERES = 700
API_LOCAL = "http://127.0.0.1:11434"

ESTADO: dict = {"ultimo": ""}
AVISAR: dict = {"fn": None}   # quem chama (jarvis_zap) põe aqui uma função que fala "só um instante" antes de uma espera longa


def ligado() -> bool:
    return os.environ.get("JARVIS_FALA_NATURAL", "1").strip().lower() not in ("0", "nao", "não", "off", "false")


def ia_ligada() -> bool:
    return os.environ.get("JARVIS_FALA_IA", "1").strip().lower() not in ("0", "nao", "não", "off", "false")


# ------------------------------------------------------------------------------------------------ camada 1: regras
ABREVIACOES = {
    "vc": "você", "vcs": "vocês", "voce": "você", "voces": "vocês", "pq": "porque", "pqe": "porque", "q": "que", "tb": "também", "tbm": "também",
    "tambem": "também", "blz": "beleza", "pfv": "por favor", "pf": "por favor", "pfvr": "por favor", "plmdds": "pelo amor de Deus", "msg": "mensagem",
    "msgs": "mensagens", "n": "não", "nao": "não", "naum": "não", "td": "tudo", "tds": "todos", "hj": "hoje", "amn": "amanhã", "amanha": "amanhã",
    "qdo": "quando", "qnd": "quando", "mt": "muito", "mto": "muito", "mts": "muitos", "mtas": "muitas", "mta": "muita", "dps": "depois", "obg": "obrigado",
    "obgd": "obrigado", "obgda": "obrigada", "vlw": "valeu", "vlww": "valeu", "flw": "falou", "ngm": "ninguém", "nd": "nada", "cmg": "comigo",
    "ctg": "contigo", "ctz": "certeza", "tmj": "tamo junto", "tdb": "tudo bem", "tdbm": "tudo bem", "bj": "beijo", "bjs": "beijos", "bjo": "beijo",
    "bjos": "beijos", "abç": "abraço", "abs": "abraços", "sdds": "saudades", "vdd": "verdade", "agr": "agora",
    "oq": "o que", "dnv": "de novo", "sq": "só que", "fds": "fim de semana", "pdc": "pode crer", "mds": "meu Deus", "kd": "cadê", "tlgd": "tá ligado",
    "rlx": "relaxa", "fmz": "firmeza", "sla": "sei lá", "eh": "é", "aq": "aqui", "sqn": "só que não", "p/": "para", "c/": "com", "s/": "sem",
    "qm": "quem", "qq": "qualquer", "qlq": "qualquer", "okk": "ok", "oks": "ok", "dms": "demais", "pdsr": "pode ser", "tbem": "também", "ñ": "não",
}
# Acentos que faltam na digitação de chat. Só palavras que NÃO existem sem acento (ou quase nunca): o resto ("e"/"é", "esta"/"está") fica a cargo do modelo.
ACENTOS = {
    "nao": "não", "ja": "já", "la": "lá", "so": "só", "ate": "até", "ai": "aí", "tambem": "também", "entao": "então", "alem": "além", "apos": "após",
    "tres": "três", "sao": "são", "mae": "mãe", "ninguem": "ninguém", "alguem": "alguém", "porem": "porém", "tecnico": "técnico", "tecnica": "técnica",
    "tecnicos": "técnicos", "numero": "número", "numeros": "números", "proximo": "próximo", "proxima": "próxima", "ultimo": "último", "ultima": "última",
    "unico": "único", "unica": "única", "medico": "médico", "rapido": "rápido", "rapida": "rápida", "facil": "fácil", "dificil": "difícil", "util": "útil",
    "possivel": "possível", "impossivel": "impossível", "serio": "sério", "cafe": "café", "ola": "olá", "ferias": "férias", "familia": "família",
    "historia": "história", "gerencia": "gerência", "experiencia": "experiência", "paciencia": "paciência", "importancia": "importância",
    "referencia": "referência", "agencia": "agência", "presenca": "presença", "diferenca": "diferença", "reuniao": "reunião", "reunioes": "reuniões",
    "situacao": "situação", "informacao": "informação", "informacoes": "informações", "solucao": "solução", "versao": "versão", "funcao": "função",
    "opiniao": "opinião", "decisao": "decisão", "atencao": "atenção", "razao": "razão", "questao": "questão", "nacao": "nação", "irmao": "irmão",
    "coracao": "coração", "mao": "mão", "pao": "pão", "chao": "chão", "verao": "verão", "orgao": "órgão", "servico": "serviço", "servicos": "serviços",
    "preco": "preço", "precos": "preços", "esforco": "esforço", "comeco": "começo", "almoco": "almoço", "voce": "você", "voces": "vocês",
    "obvio": "óbvio", "otimo": "ótimo", "otima": "ótima", "pessimo": "péssimo", "pessima": "péssima", "minimo": "mínimo", "maximo": "máximo",
    "ultimos": "últimos", "ultimas": "últimas", "publico": "público", "basico": "básico", "pratico": "prático", "logico": "lógico", "sistematico": "sistemático",
    "analise": "análise", "duvida": "dúvida", "duvidas": "dúvidas", "pagina": "página", "paginas": "páginas", "video": "vídeo", "videos": "vídeos",
    "audio": "áudio", "audios": "áudios", "musica": "música", "musicas": "músicas", "codigo": "código", "codigos": "códigos", "periodo": "período",
    "sera": "será", "estara": "estará", "fara": "fará", "tera": "terá", "podera": "poderá",
}
# 22/12 (revisor): estas existem SEM acento como verbo/interjeição e mudavam o sentido ("ele duvida" -> "ele dúvida", "eu publico" -> "eu público",
# "analise isto" -> "análise isto", "ai meu Deus" -> "aí meu Deus"): ficam para o modelo, que vê a frase inteira
for _ambigua in ("duvida", "pratico", "publico", "gerencia", "analise", "numero", "medico", "referencia", "agencia", "ai", "historia", "pagina"):
    ACENTOS.pop(_ambigua, None)
ABREVIACOES.update(ACENTOS)
ABREVIACOES.update({"ta": "tá", "tao": "tão", "ne": "né", "nss": "nossa", "fzr": "fazer", "fz": "faz", "tou": "tô", "pdc": "pode crer", "obs": "observação",
                    "att": "atenciosamente", "grt": "gratidão", "ctt": "contato", "cel": "celular", "rs": "ha"})
ABREVIACOES.pop("rs", None)   # (a risada "rs" já é tratada à parte)
# ("to" -> "tô" saiu em 22/12: "I want to go" virava "I want tô")
# Siglas em MAIÚSCULAS de até 3 letras NÃO são expandidas ("Cliente PF" é pessoa física, "MT"/"TO" são estados), só estas, que são de chat:
SIGLAS_DE_CHAT = frozenset({"vc", "vcs", "pq", "blz", "hj", "obg", "vlw", "tmj", "msg", "dps", "agr", "tbm", "n", "q", "mds", "sla", "pfv", "ctz", "vdd", "kd"})

# (de propósito ficam de fora palavras que também são outra coisa em português: "x", "pc", "cd", "ss", "vo", "mn", "e", "esta")

_RE_PALAVRA = re.compile(r"(?<![\w/-])([A-Za-zÀ-ÿ]+/?)(?![\w/-])")   # (e "N/A" não vira "Não/A")   # 22/12: "fazê-la" não vira "fazê-lá"
# 22/12: "rs" só em minúsculas ("Porto Alegre, RS" e "Caxias do Sul/RS" não são risada) e "ks" só repetido ("3 ks" não é)
_RE_RISADA = re.compile(r"(?i)\b(?:k{3,}|(?:ha){2,}h?|(?:he){2,}h?|(?:hi){2,}h?|(?-i:(?:rs){2,}|rs)|(?:ks){2,}k?|kkk+\w*|a?ha(?:ha)+|kk+)\b")
_RE_CODIGO = re.compile(r"(?i)\b(?:select|from|where|insert|update|delete|join|def|return|import|function|const|var|null|true|false)\b|[{};=]|\w\(\)")   # (sem < >: <b> de chat não é código)
_RE_LINK = re.compile(r"(?i)\b(?:https?://|www\.)[^\s,;)\]]+")   # para na vírgula/parêntese: "https://a.com,tchau" não engole o "tchau"
_RE_HORA_MIN = re.compile(r"(?i)\b(\d{1,2})\s?h\s?(\d{2})\b")
_RE_HORA = re.compile(r"(?i)\b(\d{1,2})\s?h\b(?!\w)")
_RE_MINUTOS = re.compile(r"(?i)\b(\d{1,3})\s?min\b")
_RE_REPETIDA = re.compile(r"([A-Za-zÀ-ÿ])\1{2,}")
_RE_MARCAS = re.compile(r"<[^<>\s]{1,12}>|[*~]+")   # <b> e *negrito*: não se lê
_RE_PONTUACAO = re.compile(r"([!?])\1+")
_RE_PONTOS = re.compile(r"\.{4,}")
_RE_CAIXA_ALTA = re.compile(r"\b[A-ZÀ-Ý]{5,}\b")
_RE_ESPACOS = re.compile(r"\s+")
_RE_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D\u2190-\u21FF]+")

_EMOJIS = {
    "😂": "risada", "🤣": "risada", "😆": "risada", "😅": "risada sem graça", "😁": "sorriso", "😀": "sorriso", "😃": "sorriso", "😄": "sorriso", "😊": "sorriso",
    "🙂": "sorriso", "😉": "piscadinha", "😍": "apaixonado", "🥰": "carinho", "😘": "beijo", "😭": "choro", "😢": "tristeza", "😡": "raiva", "😠": "raiva",
    "🤔": "dúvida", "🙄": "impaciência", "😴": "sono", "🤦": "vergonha", "🙏": "agradecimento", "👍": "joinha", "👏": "palmas", "🙌": "comemoração",
    "🎉": "comemoração", "❤": "coração", "💙": "coração", "💚": "coração", "💜": "coração", "😎": "joia", "😬": "aflição", "😱": "susto", "🤯": "espanto",
    "🔥": "fogo", "💪": "força", "👀": "olhando", "🤝": "combinado", "😕": "dúvida", "😞": "tristeza", "😔": "tristeza", "🥲": "emoção", "😳": "constrangimento",
}


def _emojis_para_fala(m: re.Match) -> str:
    achados: list = []
    for ch in m.group(0):
        nome = _EMOJIS.get(ch)
        if nome and (not achados or achados[-1] != nome):
            achados.append(nome)
    if not achados:
        return " "
    return " (emoji de " + " e ".join(achados[:2]) + ") "


def parece_codigo(texto: str) -> bool:
    """SQL, código ou log copiado: lido como está (o dicionário de chat transformava "where n = 1" em "where não = 1")."""
    return len(_RE_CODIGO.findall(texto or "")) >= 4


def _abreviacao(m: re.Match) -> str:
    p = m.group(1)
    if p.isupper() and len(p.rstrip("/")) <= 3 and p.lower() not in SIGLAS_DE_CHAT:
        return p
    if len(p) == 1 and p.isupper() and not re.match(r"\s+[a-zà-ÿ]", m.string[m.end():]):
        return p   # "N vou" expande; "Zona N" e "Q&A" não
    novo = ABREVIACOES.get(p.lower())
    if novo is None:
        return p
    return novo[:1].upper() + novo[1:] if p[:1].isupper() and (len(p) == 1 or p[1:].islower()) else novo


def naturalizar(texto: str) -> str:
    """Texto de mensagem -> texto para FALAR. Camada 1, sem IA. Nunca levanta exceção."""
    if not ligado():
        return texto or ""
    try:
        t = texto or ""
        if parece_codigo(t):   # 22/12: SQL/código copiado: só links e espaços
            t = _RE_LINK.sub(" um link ", t)
            return _RE_ESPACOS.sub(" ", t).strip() or (texto or "")
        t = re.sub(r"(?<=[^\s.!?,;:])[ \t]*\n+", ". ", t)   # 22/12: linha sem pontuação no fim = pausa (antes as linhas emendavam)
        t = _RE_LINK.sub(lambda m: " (link)" + (m.group(0)[-1] if m.group(0)[-1] in ".!?:" else "") + " ", t)   # o ponto final da frase fica
        t = _RE_MARCAS.sub("", t)
        t = _RE_EMOJI.sub(_emojis_para_fala, t)
        t = _RE_RISADA.sub(" ha ha ha ", t)
        t = _RE_HORA_MIN.sub(lambda m: f"{m.group(1)} e {m.group(2)}", t)
        t = _RE_HORA.sub(lambda m: f"{m.group(1)} {'hora' if m.group(1) == '1' else 'horas'}", t)
        t = _RE_MINUTOS.sub(lambda m: f"{m.group(1)} {'minuto' if m.group(1) == '1' else 'minutos'}", t)
        t = _RE_REPETIDA.sub(lambda m: m.group(1) * (2 if m.group(1).lower() in "rs" else 1), t)   # "simmmm" -> "sim", "Carrrro" -> "Carro"
        t = _RE_PONTUACAO.sub(r"\1", t)
        t = _RE_PONTOS.sub("...", t)
        t = _RE_CAIXA_ALTA.sub(lambda m: m.group(0).lower(), t)
        t = _RE_PALAVRA.sub(_abreviacao, t)
        t = _RE_ESPACOS.sub(" ", t).strip()
        t = re.sub(r"\s+([,.!?;:])", r"\1", t)
        t = re.sub(r"([,;:])(?=[A-Za-zÀ-ÿ])", r"\1 ", t)   # "link,tchau" -> "link, tchau"
        t = re.sub(r"\(link\)", "um link", t)
        return t or (texto or "").strip()
    except Exception:  # noqa: BLE001 (se algo der errado, lê o texto original)
        return texto or ""


# ------------------------------------------------------------------------------------------------ camada 2: modelo local
SISTEMA = (
    "Você lê mensagens de WhatsApp em voz alta para o Gian, como um assistente educado que conta o recado a uma pessoa. "
    "Reescreva as mensagens recebidas do jeito que uma pessoa as contaria falando, em português do Brasil, em terceira pessoa "
    "(\"O João disse que...\", \"A Maria perguntou se...\"). "
    "Regras: não acrescente NENHUMA informação, desejo ou pedido que a pessoa não escreveu; mantenha TODOS os fatos, nomes, horários, valores e pedidos; escreva os números em algarismos, como estão; não invente nada, não opine, não responda à "
    "mensagem e não dê conselhos. Troque gírias, abreviações e risadas pelo sentido (se a pessoa está brincando ou chateada, diga isso de forma curta). "
    "Quando a pessoa fala com o Gian, fale com ele diretamente: use \"você\" e \"sua\" (\"precisa da sua ajuda\", \"perguntou se você pode...\"), nunca \"dele\". "
    "Não mencione emojis nem links (diga só o sentimento, se for importante). Use no máximo três frases curtas, sem listas, sem aspas e sem formatação."
)


# dois exemplos fixos (inventados): ensinam o estilo e, principalmente, a NÃO acrescentar nada que a pessoa não disse
EXEMPLOS = [
    {"role": "user", "content": "Mensagens de Carlos:\n- você pode me esperar uns 15 minutos? estou atrasado porque o trânsito está muito pesado ha ha ha\n\nReescreva para eu falar em voz alta."},
    {"role": "assistant", "content": "O Carlos perguntou se você pode esperar uns 15 minutos, porque ele está atrasado por causa do trânsito."},
    {"role": "user", "content": "Mensagens de Bia:\n- amiga preciso muito falar com você, aconteceu uma coisa (emoji de choro)\n- me liga quando puder, valeu!\n\nReescreva para eu falar em voz alta."},
    {"role": "assistant", "content": "A Bia disse que precisa muito falar com você porque aconteceu uma coisa, e pediu para você ligar quando puder."},
]


def _http(caminho: str, corpo: dict | None, prazo: float) -> dict:
    req = urllib.request.Request(API_LOCAL + caminho, method="POST" if corpo is not None else "GET",
                                 data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=prazo) as resp:  # noqa: S310 (localhost)
        return json.loads(resp.read().decode("utf-8") or "{}")


def modelo_carregado(http: Callable = _http) -> str:
    """Nome de um modelo de conversa JÁ carregado no Ollama ("" se nenhum). Este não carrega nada."""
    try:
        for m in http("/api/ps", None, 2.0).get("models", []):
            nome = str(m.get("name") or m.get("model") or "")
            if nome and "embed" not in nome.lower():
                return nome
    except Exception:  # noqa: BLE001
        pass
    return ""


def modelo_do_agente(http: Callable = _http) -> str:
    """O modelo que o agente do Jarvis usa (o alias com o contexto dele, para o Ollama NÃO recarregar nada quando o agente voltar a trabalhar), se
    ele existir no Ollama; senão o nome base. "" se nenhum dos dois existe (não baixa nada)."""
    try:
        import jarvis_agente

        base = str(jarvis_agente.MODELO_LOCAL)
    except Exception:  # noqa: BLE001
        base = os.environ.get("JARVIS_AGENTE_MODELO", "qwen3.5:9b")
    try:
        nomes = {str(m.get("name") or m.get("model") or "") for m in http("/api/tags", None, 3.0).get("models", [])}
    except Exception:  # noqa: BLE001
        return ""
    for candidato in (f"{base.replace(':', '-')}-jarvis", f"{base.replace(':', '-')}-jarvis:latest", base, f"{base}:latest"):
        if candidato in nomes:
            return candidato
    return ""


def _jogo_aberto() -> bool:
    try:
        import jarvis_hud

        return bool(jarvis_hud.jogo_aberto())
    except Exception:  # noqa: BLE001 (22/12: na dúvida, trata como jogo aberto: nada de carregar 6 GB na placa por cima de um jogo)
        return True


_NEGACOES = ("nao", "nem", "nunca", "jamais", "sem", "nada", "ninguem", "nenhum", "nenhuma")


def mesmas_negacoes(original: str, saida: str) -> bool:
    """22/12: "não vou, nem pensar" virar "vou" passava na conferência. A saída precisa ter as mesmas negações (sem acento) que a entrada."""
    def conta(t: str) -> list:
        palavras = re.findall(r"[a-z]+", _sem_acento(t))
        return [palavras.count(n) for n in _NEGACOES]
    return conta(original) == conta(saida)


def _numeros(texto: str) -> set:
    return set(re.findall(r"\d+", texto or ""))


def resposta_valida(original: str, saida: str) -> bool:
    """A reescrita só vale se não perdeu números, não ficou enorme e não tem sujeira de formatação/raciocínio."""
    if not saida or len(saida) > MAX_SAIDA_CARACTERES or len(saida) > 3 * len(original) + 160:
        return False
    if re.search(r"[<>*#`{}\[\]]|\bthink\b", saida, re.I):
        return False
    if _numeros(original) != _numeros(saida):   # nem perdeu número nem inventou um novo
        return False
    # a reescrita em 3ª pessoa pode trocar "sem" por "não"; mas uma mensagem com negação não pode virar afirmação (nem o contrário)
    if any(c > 0 for c in _contar_negacoes(original)) != any(c > 0 for c in _contar_negacoes(saida)):
        return False
    return True


def _contar_negacoes(t: str) -> list:
    palavras = re.findall(r"[a-z]+", _sem_acento(t))
    return [palavras.count(n) for n in _NEGACOES]


def reescrever_local(nome: str, falas: list, http: Callable = _http) -> str:
    """Pede ao Ollama local a versão falada. "" se não deu (o motivo fica em ESTADO["ultimo"]). Nunca levanta exceção."""
    original = " ".join(falas)
    try:
        modelo = modelo_carregado(http)
        frio = not modelo
        if frio:
            modelo = modelo_do_agente(http)
            if not modelo:
                ESTADO["ultimo"] = "sem_ia:modelo_indisponivel"
                return ""
            try:
                if AVISAR["fn"] is not None:
                    AVISAR["fn"]()
            except Exception:  # noqa: BLE001
                pass
        lista = "\n".join(f"- {f}" for f in falas)
        corpo = {"model": modelo, "stream": False, "think": False, "keep_alive": "30m",
                 "options": {"temperature": 0.1, "num_predict": 220},
                 "messages": [{"role": "system", "content": SISTEMA}, *EXEMPLOS,
                              {"role": "user", "content": f"Mensagens de {nome}:\n{lista}\n\nReescreva para eu falar em voz alta."}]}
        r = http("/api/chat", corpo, PRAZO_FRIO_S if frio else PRAZO_IA_S)
        saida = _RE_ESPACOS.sub(" ", str((r.get("message") or {}).get("content") or "")).strip()
        saida = re.sub(r'^[\s"“”\']+|[\s"“”\']+$', "", saida)
        if not resposta_valida(original, saida):
            ESTADO["ultimo"] = "sem_ia:resposta_rejeitada"
            return ""
        ESTADO["ultimo"] = "ia"
        return saida if saida.endswith((".", "!", "?")) else saida + "."
    except Exception as exc:  # noqa: BLE001 (só o TIPO do erro; o texto das mensagens nunca vai para lugar nenhum)
        ESTADO["ultimo"] = f"sem_ia:{type(exc).__name__}"
        return ""


# ------------------------------------------------------------------------------------------------ montagem da fala
def _literal(nome: str, falas: list) -> str:
    """O formato de sempre: "Fulano disse: ..." / "Fulano mandou 3 mensagens. Primeiro: ... Depois: ..." (mídia: "Fulano mandou uma imagem.")."""
    textos = [t for t, _m in falas]
    if len(falas) == 1:
        t, midia = falas[0]
        return f"{nome} {t}." if midia else f"{nome} disse: {t}"
    return f"{nome} mandou {len(falas)} mensagens. Primeiro: " + ". Depois: ".join(textos)


def montar(nome: str, falas: Iterable, usar_ia: Callable[[], bool] | None = None, http: Callable = _http) -> str:
    """`falas`: lista de (texto, é_mídia). Devolve a frase para falar. Camada 1 sempre; camada 2 quando vale a pena e dá."""
    try:
        return _montar(nome, falas, usar_ia, http)
    finally:
        AVISAR["fn"] = None   # 22/12: o gancho vale para UMA leitura (antes ficava preso ao ctx de um pedido antigo, até do celular)


def _montar(nome: str, falas: Iterable, usar_ia: Callable[[], bool] | None, http: Callable) -> str:
    falas = [(t, m) for t, m in falas]
    if not falas:
        return ""
    if not ligado():
        ESTADO["ultimo"] = "literal"
        return _literal(nome, falas)
    naturais = [(t if m else naturalizar(t), m) for t, m in falas]
    texto = [t for t, m in naturais if not m]
    palavras = sum(len(t.split()) for t in texto)
    quer_ia = ia_ligada() and palavras >= LIMITE_PALAVRAS and bool(texto)
    if quer_ia:
        try:
            permitido = usar_ia() if usar_ia is not None else not _jogo_aberto()
        except Exception:  # noqa: BLE001
            permitido = False
        if permitido:
            # o modelo recebe também as mídias ("mandou uma imagem") para contar na ordem certa
            ia = reescrever_local(nome, [t for t, _m in naturais], http)
            if ia:
                return ia
        else:
            ESTADO["ultimo"] = "sem_ia:jogo_aberto"
    else:
        ESTADO["ultimo"] = "regras"
    return _literal(nome, naturais)


# ------------------------------------------------------------------------------------------------ texto copiado/selecionado (22/12)
# O Gian manda ler uma conversa copiada ("[10:33, 22/12/2026] Lucas Teste: hj foi o patrick") e o Jarvis lia "hj", "nao", "ach oque" como estavam.
# Aqui NÃO se resume nem se muda o sentido: o modelo só conserta o que atrapalha a voz (acentos, abreviações, risadas, letras coladas, pontuação).
LIMITE_TEXTO_IA = 3000         # texto maior que isto: só as regras (a IA levaria quase um minuto antes da primeira palavra)
TAMANHO_BLOCO_IA = 650         # caracteres por pedido ao modelo (blocos pequenos = resposta rápida e fácil de conferir)
ORCAMENTO_IA_S = 45.0          # tempo máximo somando todos os blocos; passou, o resto sai só pelas regras

SISTEMA_LEITURA = (
    "Você prepara texto de chat para ser lido em voz alta por um sintetizador de voz. "
    "Reescreva o texto mantendo EXATAMENTE as mesmas ideias, as mesmas palavras e a mesma ordem: NÃO resuma, NÃO tire nada (nem palavrão), NÃO acrescente nada, "
    "NÃO comente e NÃO censure. Só conserte o que atrapalha a voz: coloque os acentos que faltam (\"nao\" vira \"não\"; \"e\" vira \"é\" quando for o verbo; "
    "\"esta\" vira \"está\" quando for o verbo), troque abreviações e escrita de digitação por palavras completas (hj, vc, dps, mt, pra...), troque risadas "
    "como kkkk por \"ha ha\", corrija letras trocadas ou coladas óbvias (\"importnacia\" vira \"importância\", \"ach oque\" vira \"acho que\") e ponha pontuação "
    "(vírgulas e pontos) onde uma pessoa faria pausa. Mantenha os nomes, os números e as linhas na mesma ordem. Responda só com o texto corrigido."
)


def _sem_acento(t: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFD", t.lower()).encode("ascii", "ignore").decode()


def leitura_valida(original: str, saida: str) -> bool:
    """O texto corrigido tem que ser o MESMO texto: mesmos números, tamanho parecido, sem formatação, e quase só palavras que já estavam lá."""
    if not saida or len(saida) > MAX_SAIDA_LEITURA or re.search(r"[<>*#`{}\[\]]|\bthink\b", saida, re.I):
        return False
    if len(saida) < 0.75 * len(original) or len(saida) > 1.4 * len(original) + 20:
        return False
    if _numeros(original) != _numeros(saida):
        return False
    if not mesmas_negacoes(original, saida):
        return False
    pal_o = set(re.findall(r"[a-z0-9]+", _sem_acento(original)))
    pal_s = re.findall(r"[a-z0-9]+", _sem_acento(saida))
    if not pal_s:
        return False
    novas = [p for p in pal_s if p not in pal_o]
    return len(novas) <= max(2, int(0.12 * len(pal_s)))


MAX_SAIDA_LEITURA = 2200


def _blocos(texto: str, limite: int = TAMANHO_BLOCO_IA) -> list:
    """Quebra o texto em blocos de até `limite` caracteres, preferindo o fim de uma linha ou de uma frase."""
    restante = texto.strip()
    saida: list = []
    while len(restante) > limite:
        corte = max(restante.rfind("\n", 0, limite), restante.rfind(". ", 0, limite) + 1, restante.rfind("? ", 0, limite) + 1, restante.rfind("! ", 0, limite) + 1)
        if corte < limite // 3:
            corte = restante.rfind(" ", 0, limite)
        if corte <= 0:
            corte = limite
        saida.append(restante[:corte].strip())
        restante = restante[corte:].strip()
    if restante:
        saida.append(restante)
    return saida


def preparar_leitura(texto: str, usar_ia: Callable[[], bool] | None = None, http: Callable = _http) -> str:
    """Texto copiado/selecionado -> texto para FALAR. Regras sempre; modelo local por cima quando dá. Nunca levanta exceção; nunca devolve vazio se havia texto."""
    try:
        return _preparar_leitura(texto, usar_ia, http)
    finally:
        AVISAR["fn"] = None


def _preparar_leitura(texto: str, usar_ia: Callable[[], bool] | None, http: Callable) -> str:
    original = texto or ""
    if not ligado() or not original.strip():
        return original
    base = naturalizar(original)
    ESTADO["ultimo"] = "regras"
    if not ia_ligada() or not (40 <= len(base) <= LIMITE_TEXTO_IA) or parece_codigo(original):
        return base
    try:
        permitido = usar_ia() if usar_ia is not None else not _jogo_aberto()
    except Exception:  # noqa: BLE001
        permitido = False
    if not permitido:
        ESTADO["ultimo"] = "sem_ia:jogo_aberto"
        return base
    try:
        import time

        modelo = modelo_carregado(http)
        frio = not modelo
        if frio:
            modelo = modelo_do_agente(http)
            if not modelo:
                ESTADO["ultimo"] = "sem_ia:modelo_indisponivel"
                return base
            if AVISAR["fn"] is not None:
                try:
                    AVISAR["fn"]()
                except Exception:  # noqa: BLE001
                    pass
        fim = time.time() + ORCAMENTO_IA_S
        saidas: list = []
        boas = 0
        for bloco in _blocos(base):
            if time.time() > fim:
                saidas.append(bloco)
                continue
            try:
                corpo = {"model": modelo, "stream": False, "think": False, "keep_alive": "30m",
                         "options": {"temperature": 0.1, "num_predict": 600},
                         "messages": [{"role": "system", "content": SISTEMA_LEITURA}, {"role": "user", "content": bloco}]}
                r = http("/api/chat", corpo, PRAZO_FRIO_S if (frio and not saidas) else PRAZO_IA_S * 2)
                novo = re.sub(r'^[\s"“”\']+|[\s"“”\']+$', "", str((r.get("message") or {}).get("content") or "").strip())
                if leitura_valida(bloco, novo):
                    saidas.append(novo)
                    boas += 1
                else:
                    saidas.append(bloco)
            except Exception as exc:  # noqa: BLE001 (só o TIPO do erro; o texto nunca vai para lugar nenhum)
                ESTADO["ultimo"] = f"sem_ia:{type(exc).__name__}"
                saidas.append(bloco)
        if boas:
            ESTADO["ultimo"] = f"ia:{boas}/{len(saidas)}"
        return "\n".join(saidas)
    except Exception as exc:  # noqa: BLE001
        ESTADO["ultimo"] = f"sem_ia:{type(exc).__name__}"
        return base
