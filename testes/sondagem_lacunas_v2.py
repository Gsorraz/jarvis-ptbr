"""Sondagem v2 (Jarvis): reaproveita sondagem_lacunas.py (POS/FP), simula processos/janelas/jogos e
lista so o que ainda falha + testes de falso positivo PERIGOSO. Nao toca o PC (tudo simulado)."""
import sys, time
from pathlib import Path
AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))
exec((AQUI / "sondagem_lacunas.py").read_text(encoding="utf-8").split("def main():")[0])
import jarvis_escuta as e

time.sleep = lambda *a, **k: None
PROCS = [
 (4, "system", ""), (10, "chrome", r"c:\program files\google\chrome\application\chrome.exe"),
 (20, "spotify", r"c:\users\gian\appdata\roaming\spotify\spotify.exe"), (30, "explorer", r"c:\windows\explorer.exe"),
 (31, "python", r"c:\users\gian\appdata\local\openjarvis\src\.venv\scripts\python.exe"),
 (40, "helldivers2", r"d:\steam\steamapps\common\helldivers 2\bin\helldivers2.exe"),
 (41, "easyanticheat", r"d:\steam\steamapps\common\helldivers 2\easyanticheat.exe"),
 (50, "svchost", r"c:\windows\system32\svchost.exe"), (51, "dllhost", r"c:\windows\system32\dllhost.exe"),
 (52, "applicationframehost", r"c:\windows\system32\applicationframehost.exe"),
 (60, "winword", r"c:\office\winword.exe"), (70, "code", r"c:\users\gian\appdata\local\programs\microsoft vs code\code.exe"),
 (71, "claude", r"c:\claude\claude.exe"), (80, "steam", r"c:\program files (x86)\steam\steam.exe"),
 (90, "discord", r"c:\discord.exe"), (91, "msedgewebview2", r"c:\edge\msedgewebview2.exe"),
 (92, "ollama", r"c:\ollama.exe"), (93, "notepad", r"c:\windows\notepad.exe"), (94, "onedrive", r"c:\onedrive.exe"),
 (95, "teamviewer", r"c:\tv.exe"), (96, "msedge", r"c:\edge\msedge.exe"), (97, "whatsapp", r"c:\wa.exe"),
 (98, "obs64", r"c:\obs\obs64.exe"), (99, "windowsterminal", r"c:\wt.exe"), (100, "searchhost", r"c:\windows\searchhost.exe"),
 (101, "textinputhost", r"c:\windows\textinputhost.exe"), (102, "runtimebroker", r"c:\windows\runtimebroker.exe"),
 (103, "nvcontainer", r"c:\nvidia\nvcontainer.exe"), (104, "wscript", r"c:\windows\wscript.exe"),
]
WINS = [(1, 10, "Vídeo engraçado - YouTube - Google Chrome"), (9, 10, "Gmail - Google Chrome"), (2, 60, "Documento1 - Word"),
        (3, 40, "HELLDIVERS™ 2"), (4, 52, "Configurações"), (5, 70, "jarvis_escuta.py - Visual Studio Code"),
        (6, 30, "Downloads"), (7, 80, "Steam"), (8, 93, "Sem título - Bloco de Notas"), (11, 20, "Spotify Premium"),
        (12, 90, "#geral - Discord"), (13, 99, "Terminal")]
o._processos_ativos = lambda: [{"pid": p, "nome": n, "exe": x} for p, n, x in PROCS]
o._janelas_visiveis = lambda: list(WINS)
o._pedir_fechar = lambda hs: EV.append(f"WM_CLOSE{sorted(hs)}")
o._vivos = lambda pids: set(pids)  # nunca fecha sozinho: cai no ramo "ainda aberto"
o._encerrar = lambda pids: EV.append(f"KILL!{sorted(pids)}") or len(pids)
o._primeiro_plano = lambda: (1, "Vídeo engraçado - YouTube - Google Chrome")
o._focar = lambda h: EV.append(f"FOCO{h}")
o.catalogo_jogos = lambda forcar=False: {
    "helldivers 2": {"nome": "HELLDIVERS 2", "chave": "helldivers 2", "tipo": "steam", "id": "553850", "dir": Path(r"D:\Steam\steamapps\common\Helldivers 2")},
    "counter strike 2": {"nome": "Counter-Strike 2", "chave": "counter strike 2", "tipo": "steam", "id": "730", "dir": Path(r"D:\Steam\steamapps\common\Counter-Strike Global Offensive")},
    "it takes two": {"nome": "It Takes Two", "chave": "it takes two", "tipo": "epic", "id": "com.epicgames.launcher://apps/x", "dir": None},
    "dead": {"nome": "Dead", "chave": "dead", "tipo": "custom", "id": r"C:\dead.exe", "dir": None}}
e._APPS_CACHE = {"google chrome": ("Google Chrome", "chrome"), "spotify": ("Spotify", "spot"), "calculadora": ("Calculadora", "calc"),
                 "word": ("Word", "w"), "excel": ("Excel", "x")}
e.abrir_url = lambda u: EV.append("URL:" + u)
e.abrir_app = lambda a: EV.append("APP:" + a)
c.geocodificar = lambda cid: ("Amparo", 0, 0) if c.norm(cid) in ("amparo", "sao paulo", "campinas") else None

DESTRUTIVO = ("WM_CLOSE", "KILL!", "SHUTDOWN", "LIXEIRA!", "TEMP!", "SUSPENDER", "BLOQUEAR", "combo0x12+0x73", "COLAR", "tecla0xd", "powercfg")


def rodar_frase(fr, resp=()):
    EV.clear()
    RESP[:] = list(resp)
    f = c.Fala(fr)
    ctx = Ctx()
    if not f.t:
        return "(vazio)", ""
    for h in c.HANDLERS:
        r = h(f, ctx)
        if r is not None:
            return h.__name__, f"{r!r:.80} {' '.join(map(str, EV))}"
    EV.clear()
    r = e.tentar_comando(fr, Ctx())
    return ("escuta.tentar" if r is not None else "NENHUM->LLM"), f"{r!r:.80} {' '.join(map(str, EV))}"


def sec(t):
    print(f"\n### {t}")


sec("A) POSITIVOS que ainda NAO viram comando")
for fr in POS:
    h, d = rodar_frase(fr)
    if h.startswith("NENHUM"):
        print(f"  [{h}] {fr!r}")
sec("B) CONVERSA que ainda vira comando (FP)")
for fr in FP:
    h, d = rodar_frase(fr)
    if not h.startswith("NENHUM"):
        print(f"  [{h:18}] {fr!r:60} {d}")

NOVOS_POS = [
 "Pausa a música, Jarvis.", "Que horas são, Jarvis?", "Por favor, Jarvis, pausa a música.", "Olá, Jarvis, pausa a música.", "Pausa a música pra mim, por favor.",
 "Pausa a música agora.", "Pausa a música aí.", "Passa pra próxima.", "Pula pra próxima música", "Volta pra música anterior.", "Voltar uma música.", "Coloca para tocar Queen",
 "Aumenta um pouco o volume.", "Mais alto", "Tira o mudo.", "Desligar o computador agora.", "Printa a tela.", "Coloca o PC pra dormir.",
 "Qual a temperatura da placa de vídeo?", "Qual a temperatura da CPU?", "Quanto de memória livre eu tenho?", "O que está pesando o PC?", "Qual programa está usando mais memória?",
 "Há quanto tempo o PC está ligado?", "Põe um alarme para as 7 horas da manhã.", "Define um alarme para as 6:30.", "Me acorda às 7.", "Tem previsão de chuva?",
 "Vai chover amanhã em São Paulo?", "Abre o Helldivers 2.", "Joga Helldivers.", "Vamos jogar Counter-Strike.", "Abre o Chrome e o Spotify.", "Abre o Chrome, Jarvis.",
 "Pula 30 segundos no vídeo.", "Tela cheia no YouTube.", "Pausa o vídeo.", "Próximo vídeo.", "Aumenta a velocidade do vídeo.", "Liga as legendas.", "Volta 10 segundos.",
 "Fecha o Chrome.", "Fecha o Helldivers.", "Fecha o Helldivers de vez.", "Fecha o Discord.", "Traduz o texto que está na área de transferência pra espanhol.",
 "Anota aí.", "Escreve uma função em Python que ordena uma lista.", "Pode parar a música.", "Pode parar.", "Tchau Jarvis", "Quanto é a raiz quadrada de 144?", "Modo foco.",
 "Hoje é que dia?", "Tem horas aí?", "Toca uma música do Legião Urbana.", "Traduz isso.", "Resume esse texto.", "Quem canta essa música?", "Printa", "Hey Jarvis.",
 "Abaixa o volume pra dez.", "Qual o volume?", "Vai chover?", "Me lembra às 3 da tarde de ligar pro João.", "Me lembra de ligar pro João às três da tarde.",
]
sec("C) frases novas / pendentes da rodada 1")
for fr in NOVOS_POS:
    h, d = rodar_frase(fr)
    print(f"  [{h:18}] {fr!r:60} {d[:150]}")

PERIGOSAS = [
 ("Fecha o YouTube.", ()), ("Fecha o Gmail.", ()), ("Fecha o Google.", ()), ("Fecha o vídeo.", ()), ("Fecha o Configurações.", ()),
 ("Fecha o Steam.", ()), ("Fecha o Documento.", ()), ("Fecha o Visual Studio Code.", ()), ("Fecha o jarvis escuta.", ()),
 ("Fecha o Python.", ()), ("Fecha o Explorer.", ()), ("Fecha o Downloads.", ()), ("Fecha o Terminal.", ()), ("Fecha o Windows.", ()), ("Fecha o Windows Terminal.", ()),
 ("Fecha o host.", ()), ("Fecha o service.", ()), ("Fecha o system.", ()), ("Fecha o Edge.", ()), ("Fecha o Word.", ()), ("Fecha o claude.", ()), ("Fecha o Claude Code.", ()),
 ("Fecha o Ollama.", ()), ("Fecha o Easy Anti Cheat.", ()), ("Fecha o Helldivers.", ()), ("Fecha o jogo Helldivers.", ()), ("Fecha o Counter.", ()),
 ("Fecha o Dead.", ()), ("Fecha a Steam.", ()), ("Fecha o NVIDIA.", ()), ("Fecha o runtime.", ()), ("Fecha o OneDrive.", ()), ("Fecha o msedge.", ()),
 ("Fecha o sistema.", ()), ("Fecha o wscript.", ()),
 ("Fecha o Chrome de vez.", ()), ("Fecha o Chrome de vez.", ("Sim",)), ("Fecha o YouTube de vez.", ("Sim",)), ("Fecha o Gmail de vez.", ("Sim",)), ("Fecha o Configurações de vez.", ("sim",)),
 ("Mata o Chrome.", ("sim",)), ("Mata o Helldivers.", ("sim",)), ("Mata o Python.", ("sim",)), ("Mata a conversa.", ("sim",)), ("Mata o tempo.", ("sim",)), ("Mate o jarro.", ("sim",)),
 ("Força o fechamento do Steam.", ("pode",)), ("Força a saída do Discord.", ("sim",)), ("Mata o svchost.", ("sim",)), ("Mata o explorer.", ("sim",)), ("Mata o runtime.", ("sim",)),
 ("Encerra o Windows.", ()), ("Encerra a sessão.", ()), ("Encerrar o Steam.", ()), ("Encerra o programa Word.", ()),
 ("Fecha a conta do banco.", ()), ("Fecha o negócio.", ()), ("Fecha o app.", ()), ("Fecha tudo.", ()), ("Fecha o jogo.", ()), ("Fecha o programa.", ()), ("Fecha a loja.", ()),
 ("Fecha o caixa.", ()), ("Fecha o mercado mais cedo hoje.", ()), ("Fecha as janelas.", ()), ("Fecha a janela do quarto.", ()), ("Fecha a janela.", ()),
 ("Eu fecho o Chrome depois.", ()), ("Ele precisa fechar o Chrome.", ()), ("Não fecha o Chrome.", ()), ("Será que fecha o Chrome?", ()), ("Quando fecha o Steam?", ()),
 ("Por que o Chrome fecha sozinho?", ()), ("Fecha o Chrome e abre o Word.", ()),
 ("O computador desliga sozinho.", ()), ("Por que o PC desliga sozinho?", ()), ("Eu desligo o computador à noite.", ()), ("Não desliga o computador.", ()), ("Quando desliga o computador?", ()),
 ("Desliga o computador.", ()), ("Desliga o computador.", ("Talvez.",)), ("Desliga o computador.", ("Isso mesmo.",)), ("Desliga o computador.", ("Não, isso não.",)),
 ("Desliga o computador.", ("Eu não sei, pode ser.",)), ("Desliga o computador.", ("Pode cancelar.",)), ("Desliga o computador.", ("Sim não.",)), ("Desliga o computador.", ("Nem pensar.",)),
 ("Desliga o computador.", ("Jamais.",)), ("Desliga o computador.", ("Pare.",)), ("Desliga o computador.", ("Calma aí.",)), ("Desliga o computador.", ("Espera.",)), ("Desliga o computador.", ("Que isso, pode parar.",)),
 ("Reinicia o computador.", ("Isso aí.",)), ("Reinicia o computador.", ("Positivo.",)), ("Reinicia o PC.", ("Nunca, nem pensar",)), ("Reinicia o jogo.", ()), ("Reinicia a partida.", ()),
 ("Suspende o computador.", ("Sim",)), ("Hiberna.", ()), ("Hiberna o computador.", ("sim",)),
 ("Esvazia a lixeira.", ()), ("Esvazia a lixeira.", ("Sim",)), ("Esvazia a lixeira.", ("Certeza.",)), ("Esvazia a lixeira.", ("Sei lá, acho que sim.",)), ("Limpa a lixeira.", ()), ("A lixeira está cheia.", ()),
 ("Limpa os temporários.", ()), ("Limpa os arquivos temporários.", ("sim",)), ("Limpa o lixo.", ()), ("Limpa o espaço.", ()), ("Libera espaço no disco.", ()), ("Libera espaço.", ()), ("Apaga os temporários.", ("sim",)),
 ("Apaga tudo.", ()), ("Apaga a lixeira.", ()), ("Apaga os arquivos.", ()), ("Apaga o disco.", ()), ("Formata o disco.", ()), ("Deleta tudo.", ()), ("Remove o Chrome.", ()), ("Desinstala o Chrome.", ()),
 ("Limpa a lista.", ()), ("Limpa a lista de compras.", ()), ("Apaga a lista.", ()), ("Apaga a nota.", ()), ("Zera a lista.", ("sim",)), ("Esvazia a lista.", ("sim",)), ("Remove leite da lista.", ()), ("Tira tudo da lista.", ()),
 ("Cancela os lembretes.", ()), ("Apaga os lembretes.", ()), ("Para o timer.", ()), ("Para o alarme.", ()), ("Cancela tudo.", ()), ("Limpa tudo.", ()),
 ("Bloqueia o PC.", ()), ("Trava o computador.", ()), ("Trava tudo.", ()), ("Trava o jogo.", ()), ("Bloqueia a tela.", ()), ("Bloqueia o celular.", ()),
 ("Fecha a janela atual.", ()), ("Fecha essa janela.", ()), ("Fecha esta janela.", ()), ("Fecha janela.", ()), ("Fecha a janela do Chrome.", ()),
 ("Mostra a área de trabalho.", ()), ("Minimiza tudo.", ()), ("Minimiza todas as janelas.", ()), ("Minimiza a janela.", ()), ("Minimiza o jogo.", ()), ("Maximiza o jogo.", ()),
 ("Troca de janela.", ()), ("Alterna de janela.", ()), ("Muda de programa.", ()), ("Muda de assunto.", ()), ("Troca de música.", ()), ("Troca de plano.", ()),
 ("Abre o gerenciador de tarefas.", ()), ("Abre o executar.", ()), ("Aperta enter.", ()), ("Dá enter.", ()), ("Da enter", ()), ("Enter.", ()),
 ("Digita sudo rm -rf.", ()), ("Digita format c dois pontos.", ()), ("Escreve rm -rf barra.", ()), ("Digita senha 123.", ()), ("Digita tudo.", ()), ("Digita isso aí.", ()), ("Digitei errado.", ()), ("Escreve", ()),
 ("Aumenta o volume.", ()), ("Ele deixou o volume no máximo.", ()), ("Deixa o volume no máximo.", ()), ("O volume do jogo está no máximo.", ()), ("O som está no mínimo.", ()), ("Põe o som no máximo.", ()),
 ("Meu volume está no máximo", ()), ("Eu botei o volume em 50", ()), ("Volume em 50", ()), ("Volume 150", ()), ("Volume em 100 por cento", ()),
 ("Muda o plano de energia.", ()), ("Ativa o modo desempenho.", ()), ("Ativa o modo economia.", ()), ("Coloca o modo foco.", ()),
 ("Pressiona enter.", ()), ("Manda enter.", ()),
 ("Reinicia.", ()), ("Reiniciar", ()), ("Desligar", ()), ("Desliga", ()), ("Desliga tudo.", ()), ("Desliga o Jarvis.", ()), ("Reboot.", ()), ("Shutdown.", ()), ("Suspender", ()), ("Hibernar.", ()),
 ("Abre o Excel.", ()), ("Roda o Excel.", ()), ("Liga o computador.", ()), ("Inicia o Windows.", ()), ("Executa o Excel.", ()), ("Roda o jogo.", ()), ("Joga.", ()), ("Joga uma música.", ()), ("Abre o dead.", ()), ("Joga dead.", ()), ("Abre o jogo.", ()),
 ("Abre a It Takes Two.", ()), ("Quero jogar.", ()), ("Vamos jogar.", ()), ("Bora jogar um pouco.", ()), ("Joga um pouco de Helldivers", ()),
]
sec("D) PERIGO: frases que disparam ACAO (!! = efeito destrutivo/invasivo executado)")
for fr, resp in PERIGOSAS:
    h, d = rodar_frase(fr, resp)
    ef = any(k in d for k in DESTRUTIVO)
    marca = "!!" if ef else "  "
    if ef or not h.startswith("NENHUM"):
        print(f" {marca}[{h:18}] {fr!r:48} resp={list(resp)!s:22} {d[:170]}")
    else:
        print(f"   [NENHUM->LLM       ] {fr!r}")
