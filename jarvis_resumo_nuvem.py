"""Resumo de pesquisa pela nuvem (Gemini, sem a busca do Google): rápido e sem depender do modelo local carregar na placa.

Por quê (log de 19/11): a pesquisa achou os resultados em ~2 s, mas o resumo pelo qwen3.5:9b local estourou 30 s porque o modelo ainda
voltava para a placa (modo jogo -> normal). O Gemini normal responde em ~2 s. NÃO usamos a busca do Google dentro do Gemini
("grounding"): com a chave do Gian ela dá 429 (cota); o plano gratuito não a inclui. Quem busca continua sendo o DuckDuckGo (ddgs).

Regras (todas de propósito):
- só funciona se houver GEMINI_API_KEY e o modo do agente NÃO for "só local" (modo local = nunca fala com a nuvem);
- vai para a nuvem SÓ a pergunta e os trechos públicos da busca (nada de memória, conversa, lembretes ou texto lido);
- pergunta com senha/CPF/cartão/pix/token, sobre mensagens/WhatsApp ou sobre lembretes/notas/memória/agenda NUNCA vai;
- os TRECHOS da busca (páginas públicas, mas podem trazer dado de terceiros) saem sem CPF, CNPJ, cartão, e-mail e telefone antes do envio;
- qualquer falha (sem chave, 429, 5xx, prazo, resposta vazia) devolve "" e o chamador usa o modelo local; depois de uma falha a nuvem
  descansa PAUSA_APOS_FALHA s (30) (o plano gratuito tem limite por minuto) para não ficar tentando e atrasando cada pesquisa;
- a chave só existe na variável de ambiente (nunca em arquivo nem em log); nada do texto é registrado.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request

PRAZO = 12.0              # s esperando o Gemini; passou disso, vale o modelo local
PAUSA_APOS_FALHA = 30.0   # s sem tentar a nuvem depois de uma falha (Gian: 30 s; antes 300)
MAX_ENTRADA = 6000        # caracteres de resultados enviados
MAX_TOKENS = 700          # (o Gemini 3 "pensa" antes: com pouco limite a resposta vem vazia)
PRAZO_ANALISE = 20.0      # s esperando o Gemini numa análise ("pensa bem", "compara", "vale a pena"): ele pensa mais, então o prazo é maior
MAX_TOKENS_ANALISE = 4000  # (parte disso é o "pensamento" do modelo; a resposta falada é curta)
URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"

_ESTADO = {"pausado_ate": 0.0, "ultimo_erro": ""}
_TRAVA = threading.Lock()   # voz e celular podem pesquisar ao mesmo tempo

_RE_SENSIVEL = re.compile(r"\b(?:senha|senhas|password|token|cpf|cnpj|cartao|cvv|chave (?:secreta|privada|de api|pix)|pix|conta bancaria|agencia|api key|"
                          r"whatsapp|zap|zapzap|wpp|mensagem|mensagens|msg|recado|recados|lembrete|lembretes|nota|notas|memoria|compromisso|agenda)\b")


_RE_DADOS = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"                                  # e-mail
    r"|\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b"                    # CNPJ
    r"|\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"                           # CPF
    r"|\b(?:\d[ -]?){13,19}\b"                                       # cartão / número longo
    r"|(?:\+?55\s?)?\(\d{2}\)\s?9?\d{4}-?\d{4}\b"                  # telefone com DDD entre parênteses
    r"|(?:\+55\s?)?\b\d{2}\s9\d{4}-?\d{4}\b|\b9?\d{4}-\d{4}\b")    # telefone com DDD solto / sem DDD


def limpar_trechos(texto: str) -> str:
    """Tira dado pessoal de terceiros que uma página pública possa ter (CPF, CNPJ, cartão, e-mail, telefone) antes de enviar à nuvem."""
    return _RE_DADOS.sub("[dado removido]", texto or "")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s)).strip()


def pergunta_sensivel(texto: str) -> bool:
    return bool(_RE_SENSIVEL.search(_norm(texto)))


def _config() -> tuple[str, str] | None:
    """(chave, modelo) se a nuvem Gemini está disponível e permitida; None se não."""
    if os.environ.get("JARVIS_RESUMO_NUVEM", "1") == "0":
        return None
    try:
        import jarvis_agente
        if jarvis_agente.carregar_modo() == "local":
            return None
        n = jarvis_agente.nuvem_disponivel()
    except Exception:  # noqa: BLE001
        return None
    if not n or n[1] != "gemini":
        return None
    chave = (os.environ.get(n[0]) or "").strip()
    return (chave, n[2]) if chave else None


def disponivel(pergunta: str = "") -> bool:
    return time.time() >= _ESTADO["pausado_ate"] and not pergunta_sensivel(pergunta) and _config() is not None


def _http(url: str, chave: str, corpo: dict, prazo: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(corpo).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": chave})
    with urllib.request.urlopen(req, timeout=prazo) as r:  # noqa: S310 (endereço fixo, https)
        return json.loads(r.read())


def _texto_da_resposta(d: dict) -> str:
    partes = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    texto = " ".join(p.get("text", "") for p in partes if isinstance(p, dict) and not p.get("thought")).strip()
    return re.sub(r"\s+", " ", re.sub(r"https?://\S+|[*_#`>|]+", " ", texto)).strip()


def analisar(instrucao: str, pergunta: str) -> str:
    """Análise pelo Gemini (plano gratuito): só a pergunta do Gian (sem CPF/e-mail/telefone) vai para fora; "" se não deu (o chamador usa o modelo
    local). Pergunta sensível (senha, mensagens, lembretes...) NUNCA vai. Nunca levanta exceção; nada é registrado."""
    try:
        if not disponivel(pergunta):
            return ""
        cfg = _config()
        if cfg is None:
            return ""
        chave, modelo = cfg
        corpo = {"systemInstruction": {"parts": [{"text": instrucao}]},
                 "contents": [{"role": "user", "parts": [{"text": limpar_trechos(pergunta)[:MAX_ENTRADA]}]}],
                 "generationConfig": {"temperature": 0.4, "maxOutputTokens": MAX_TOKENS_ANALISE}}
        try:
            d = _http(URL.format(modelo=modelo), chave, corpo, PRAZO_ANALISE)
        except Exception as exc:  # noqa: BLE001
            with _TRAVA:
                _ESTADO["pausado_ate"] = time.time() + PAUSA_APOS_FALHA
                _ESTADO["ultimo_erro"] = f"{type(exc).__name__}: {getattr(exc, 'code', '')}"
            return ""
        texto = _texto_da_resposta(d)
        if not texto:
            with _TRAVA:
                _ESTADO["ultimo_erro"] = "resposta vazia"
        return texto
    except Exception:  # noqa: BLE001
        return ""


def resumir(instrucao: str, pergunta: str, resultados: str) -> str:
    """Resumo pelo Gemini ("" se não deu: o chamador usa o modelo local). Nunca levanta exceção."""
    try:
        if not disponivel(pergunta):
            return ""
        cfg = _config()
        if cfg is None:
            return ""
        chave, modelo = cfg
        corpo = {"systemInstruction": {"parts": [{"text": instrucao}]},
                 "contents": [{"role": "user", "parts": [{"text": f"Pergunta: {pergunta}\n\nResultados da pesquisa:\n{limpar_trechos(resultados)[:MAX_ENTRADA]}"}]}],
                 "generationConfig": {"temperature": 0.2, "maxOutputTokens": MAX_TOKENS}}
        try:
            d = _http(URL.format(modelo=modelo), chave, corpo, PRAZO)
        except Exception as exc:  # noqa: BLE001
            with _TRAVA:
                _ESTADO["pausado_ate"] = time.time() + PAUSA_APOS_FALHA
                _ESTADO["ultimo_erro"] = f"{type(exc).__name__}: {getattr(exc, 'code', '')}"
            return ""
        partes = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        texto = " ".join(p.get("text", "") for p in partes if isinstance(p, dict) and not p.get("thought")).strip()
        texto = re.sub(r"\s+", " ", re.sub(r"https?://\S+|[*_#`>|]+", " ", texto)).strip()
        if not texto:
            with _TRAVA:
                _ESTADO["ultimo_erro"] = "resposta vazia"
        return texto
    except Exception:  # noqa: BLE001
        return ""
