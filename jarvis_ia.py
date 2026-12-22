"""Interpretação de pedidos soltos pelo modelo local (Ollama): "abre o Kromi e pesquisa receita de bolo".

Quando nenhuma regra entende a frase, o modelo a traduz para uma LISTA DE COMANDOS de um catálogo fechado
(CATALOGO). Cada comando é executado pelos mesmos executores de sempre (jarvis_comandos/jarvis_otimizar),
com as mesmas proteções: Firefox, jogos, confirmações. O modelo nunca executa nada sozinho.

NÃO entram no catálogo (só valem se o Gian pedir direto, com as regras e a confirmação por voz de sempre):
desligar/reiniciar/suspender, esvaziar lixeira, limpar arquivos, digitar/colar texto, apertar Enter.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Callable

import jarvis_comandos as cmds

MAX_COMANDOS = 4
TIMEOUT_IA = 8.0          # s: o cliente do Ollama espera até 30 min; aqui o pedido não pode travar o Jarvis
PAUSA_IA = 300.0          # s sem usar a IA depois de 2 estouros seguidos (Ollama travado)
_estado = {"estouros": 0, "desligada_ate": 0.0}


def com_limite(funcao: Callable, segundos: float):
    """Roda funcao() com prazo. Estourou: levanta TimeoutError (a thread fica para trás, sem travar o laço)."""
    saida: dict = {}

    def alvo() -> None:
        try:
            saida["r"] = funcao()
        except BaseException as exc:  # noqa: BLE001
            saida["e"] = exc

    th = threading.Thread(target=alvo, name="ia-limite", daemon=True)
    th.start()
    th.join(segundos)
    if th.is_alive():
        raise TimeoutError(f"sem resposta em {segundos:.0f}s")
    if "e" in saida:
        raise saida["e"]
    return saida["r"]

CATALOGO = """\
Programas e janelas:
- abre o <programa>            (chrome, word, excel, spotify, discord, steam, calculadora...)
- abre o site <nome>           (youtube, gmail, github...)
- abre a pasta <downloads|documentos|imagens|musicas|videos|area de trabalho|capturas de tela|prints>
- abre o hd <1|2> | abre a pasta <nome de uma pasta do computador> | abre a pasta <nome> do disco <letra>
- quais discos eu tenho | atualiza minhas pastas
- fecha o <programa>
- fecha a aba do <site>
- minimiza o <programa> | maximiza o <programa> | restaura o <programa> | minimiza tudo
- alterna de janela | mostra a área de trabalho | tira um print
- abre uma nova aba | próxima aba | aba anterior | reabre a aba fechada      (só Chrome, Edge e Brave)
- abre o atualizador de apps | verifica os arquivos do <jogo da steam> | abre o <jogo> na steam
Vídeo e música:
- tela cheia | sai da tela cheia | próximo vídeo | vídeo anterior | pausa o vídeo | liga a legenda
- pausa a música | continua a música | próxima música | música anterior | que música é essa
- toca <música ou artista> | toca a playlist <nome>
Volume:
- aumenta o volume | abaixa o volume | volume em <0 a 100> | muta o som | volta o som
Informações:
- que horas são | que dia é hoje | como está o tempo | como está o tempo em <cidade> | vai chover amanhã
- como está o computador | o que está pesando | quanto espaço livre tem no disco <letra>
- pesquisa <assunto> | pesquisa <assunto> no google | pesquisa <assunto> no youtube
- quanto é <conta> | converte <número> <unidade> para <unidade>
Lembretes e notas:
- me lembra em <tempo> de <algo> | me lembra às <hora> de <algo> | timer de <tempo> | quais são meus lembretes
- anota que <texto> | adiciona <item> na lista de compras | o que tem na lista de compras
Área de transferência:
- lê o que eu copiei | resume o que eu copiei | traduz o que eu copiei para <idioma>
- abre a notícia sobre <assunto> no navegador | abre as notícias   (ABRE no navegador; para só OUVIR o resumo use: pesquisa <assunto>)
- valida se o que eu selecionei é verdade | valida se o que eu copiei é verdade (pesquisa na internet e diz se é verdadeiro ou falso, com uma explicação curta)
- traduz o que está selecionado para <idioma> | lê o que está selecionado | resume o que está selecionado
- lembra que <fato sobre o Gian> | o que você sabe sobre mim | esquece que <fato> | esquece tudo
- quando eu disser <nome> faz <comando> e <comando> (cria um atalho de voz) | <nome do atalho> | quais são meus atalhos | esquece o atalho <nome>
- soma os valores selecionados | média dos valores selecionados | maior valor selecionado
- <comando> em <tempo> / <comando> às <hora> (agenda; ex.: abre o chrome às 8h | fecha o spotify em 20 minutos | pausa a música daqui a 10 minutos)
- me mostra o script | me mostra a tabela (abre uma janela escura para copiar o que o Jarvis acabou de explicar da base)
- modo jogo (libera a placa de vídeo para jogar) | modo normal (volta ao normal)
- o que é o erro <código ou texto> | o que é o erro selecionado | como resolvo o erro <texto> | procura na base <assunto> (base de erros do Manager Gold)
- soma (começa a conta passo a passo: ele pede cada valor, o Gian seleciona e diz "esse", "total" encerra) | média | multiplica | subtrai
- procura no youtube <assunto> | pesquisa <assunto> e mostra na tela (abre a página de resultados)
- cria um arquivo chamado <nome> com o texto <texto> | adiciona ao arquivo <nome> <texto> | lê o arquivo <nome> | quais são os arquivos do jarvis
- executa o comando <nome cadastrado em comandos.json> | quais são os comandos cadastrados
- usa o modo online | usa o modo offline | usa o modo automático
Outros:
- inicia um pomodoro | bloqueia a tela
"""

PROMPT = f"""Você traduz pedidos falados em comandos do Jarvis, um assistente de voz de computador.
O texto veio de reconhecimento de voz e pode ter erros (ex.: "Kromi" ou "crompe" = Chrome, "uord" = Word,
"espotifai" = Spotify). Corrija esses erros nos comandos.

Responda SOMENTE com JSON: {{"comandos": ["...", "..."]}}
- Cada comando deve ser uma frase EXATAMENTE nos formatos da lista abaixo (troque o que está entre < >).
- Máximo {MAX_COMANDOS} comandos, na ordem em que devem acontecer.
- Se o pedido NÃO for uma ação no computador (conversa, pergunta de conhecimento, piada) ou se não houver
  comando equivalente na lista, responda {{"comandos": []}}. Nunca invente comandos fora da lista.
- Nunca gere comandos para desligar, reiniciar, apagar, limpar ou digitar texto.

COMANDOS PERMITIDOS:
{CATALOGO}
EXEMPLOS:
"abre o Kromi e pesquisa receita de bolo" -> {{"comandos": ["abre o chrome", "pesquisa receita de bolo"]}}
"deixa o som baixinho e toca Legião Urbana" -> {{"comandos": ["volume em 20", "toca Legião Urbana"]}}
"tô sem espaço no computador?" -> {{"comandos": ["quanto espaço livre tem no disco c"]}}
"fecha o discord e o spotify" -> {{"comandos": ["fecha o discord", "fecha o spotify"]}}
"coloca o vídeo em tela cheia e aumenta o volume" -> {{"comandos": ["tela cheia", "aumenta o volume"]}}
"o computador está lento, o que é?" -> {{"comandos": ["o que está pesando"]}}
"dá play no spotify" -> {{"comandos": ["continua a música"]}}
"abre o spotify e dá play" -> {{"comandos": ["abre o spotify", "continua a música"]}}
"me conta uma piada" -> {{"comandos": []}}
"abre uma nova aba no chrome" -> {{"comandos": ["abre uma nova aba"]}}
"traduz isso que eu selecionei pra inglês" -> {{"comandos": ["traduz o que está selecionado para inglês"]}}
"roda o meu backup" -> {{"comandos": ["executa o comando backup"]}}
"desliga o computador" -> {{"comandos": []}}
"""

# segunda camada de segurança: só estes começos de comando são aceitos (o modelo errar não abre brecha)
_PERMITIDOS = re.compile(
    r"^(?:soma|some|media dos|maior valor|menor valor|calcula|procura no youtube|busca videos|le o arquivo|"
    r"o que e o erro|como resolvo o erro|procura na base|"   # base de erros do Manager Gold (só leitura)   # soma/média do selecionado, YouTube, arquivo (só leitura)
    r"abre|fecha|minimiza|maximiza|restaura|alterna|mostra a area|tira um print|tela cheia|sai da tela cheia|"
    r"proximo video|video anterior|pausa|liga a legenda|continua|proxima musica|musica anterior|que musica|toca|"
    r"aumenta|abaixa|volume em|muta|volta o som|que horas|que dia|como esta|vai chover|o que esta pesando|quanto espaco|"
    r"pesquisa|valida se|quanto e|converte|me lembra|timer|quais sao|anota|adiciona|o que tem|le o que|resume o que|traduz o que|"
    r"inicia um pomodoro|bloqueia a tela|proxima aba|aba anterior|reabre a aba|verifica os arquivos|"
    r"executa o comando|usa o modo|quais discos|atualiza minhas pastas|modo jogo|modo normal)\b")
# 22/12: por radical ("desligue", "apague", "reinicie", "digite", "cole", "formate" passavam)
_PROIBIDOS = re.compile(r"\b(?:deslig\w*|reinici\w*|suspend\w*|hibern\w*|lixeira|temporarios|format\w*|apag\w*|"
                        r"digit\w*|escrev\w*|col(?:a|ar|e|em|ou)|enter|usa o modo (?:online|nuvem|hibrido))\b")   # trocar para a nuvem: só o Gian, por voz
# comandos que o modelo gerou e que fecham/bloqueiam algo: confirmo por voz antes
_PEDE_CONFIRMACAO = re.compile(r"^(?:fecha|bloqueia)\b")

# só tenta a interpretação quando a frase parece um pedido (começa por verbo de ordem)
_VERBOS_PEDIDO = (
    "play", "da play", "dar play", "reproduz", "abr", "fech", "minimiz", "maximiz", "restaur", "toc", "paus", "continu", "volt", "aument", "abaix", "diminu",
    "mut", "coloc", "pesquis", "procur", "busc", "mostr", "inici", "execut", "tir", "anot", "adicion", "lembr",
    "converte", "calcul", "traduz", "resum", "leia", "alterna", "pul", "avanc", "passa ", "bota", "deixa o ", "deixa a ", "deixa os ", "deixa as ", "quero abrir",
    "quero fechar", "quero ver", "quero ouvir", "preciso abrir", "preciso fechar", "da pra", "tem como", "consegue")


def parece_pedido(texto: str) -> bool:
    f = cmds.Fala(texto)
    t = f.t
    if not t or len(t.split()) > 25:
        return False
    if t.startswith(("me avis", "me lembr", "me mostr", "me abr", "me coloc", "me toc", "me pesquis")):
        return True
    return t.startswith(_VERBOS_PEDIDO) or bool(re.search(r"\b(?:e|depois|e tambem) (?:abre|fecha|pesquisa|toca|minimiza|aumenta|abaixa|pausa)\b", t))


def extrair_comandos(resposta: str) -> list[str] | None:
    """JSON do modelo -> lista de comandos; None se a resposta não for utilizável."""
    texto = re.sub(r"<think>.*?</think>", "", resposta or "", flags=re.S)
    m = re.search(r"\{.*\}", texto, flags=re.S)
    if not m:
        return None
    try:
        dados = json.loads(m.group(0))
    except ValueError:
        return None
    lista = dados.get("comandos") if isinstance(dados, dict) else None
    if not isinstance(lista, list):
        return None
    return [c.strip() for c in lista if isinstance(c, str) and c.strip()]


def validar(comandos: list[str]) -> tuple[list[str], list[str]]:
    """(aceitos, recusados): só entra o que está no formato permitido e não é proibido."""
    aceitos, recusados = [], []
    vistos: set = set()
    for c in comandos[:MAX_COMANDOS]:
        n = cmds.norm(c)
        if len(c) > 160 or not _PERMITIDOS.match(n) or _PROIBIDOS.search(n):
            recusados.append(c)
        elif n not in vistos:  # o mesmo comando duas vezes na mesma fala não repete a ação
            vistos.add(n)
            aceitos.append(c)
    return aceitos, recusados


def _exemplos(texto: str) -> str:
    """Exemplos de frases que a nuvem já traduziu para o Gian (jarvis_extras.exemplos_prompt). Vazio se não houver."""
    try:
        return cmds.jarvis_extras.exemplos_prompt(texto)
    except Exception:  # noqa: BLE001
        return ""


def interpretar_com_ia(texto: str, ctx: "cmds.Contexto", executar: Callable[[str], str | None],
                       avisar: Callable[[str], None] = print) -> str | None:
    """Devolve o que falar ("" = nada) ou None se não era um pedido que eu consiga traduzir
    (aí o Jarvis segue para a conversa normal)."""
    if not parece_pedido(texto):
        return None
    if time.time() < _estado["desligada_ate"]:
        return None  # Ollama travou há pouco: segue sem a IA por alguns minutos
    try:
        resposta = com_limite(lambda: ctx.llm(PROMPT + _exemplos(texto), f'"{texto.strip()}" ->', True, temperatura=0.0, max_tokens=220),
                              TIMEOUT_IA)
        _estado["estouros"] = 0
    except TimeoutError as exc:
        _estado["estouros"] += 1
        if _estado["estouros"] >= 2:
            _estado["desligada_ate"] = time.time() + PAUSA_IA
            avisar(f"IA: Ollama não respondeu 2 vezes ({exc}); desligada por {PAUSA_IA / 60:.0f} min.")
        else:
            avisar(f"IA: {exc}; sigo sem ela neste pedido.")
        return None
    except Exception as exc:  # Ollama fora do ar, etc.: não atrapalha
        avisar(f"IA: não consegui interpretar ({exc}).")
        return None
    comandos = extrair_comandos(resposta)
    if not comandos:
        return None
    aceitos, recusados = validar(comandos)
    avisar(f"IA entendeu: {aceitos}" + (f" | recusados: {recusados}" if recusados else ""))
    if recusados and not aceitos:
        return None
    falas: list[str] = []
    for cmd in aceitos:
        if _PEDE_CONFIRMACAO.match(cmds.norm(cmd)) and not cmds.confirmar(ctx, f"Entendi: {cmd}."):
            falas.append("Ok, não fiz isso.")
            break
        r = executar(cmd)
        if r is None:  # nenhum executor reconheceu o comando gerado
            falas.append(f"Não consegui fazer: {cmd}.")
            break
        if r:
            falas.append(r)
    if recusados:
        falas.append("Alguma parte do pedido eu não faço por voz.")
    return " ".join(falas)  # "" se tudo foi silencioso (o laço toca o bipe)
