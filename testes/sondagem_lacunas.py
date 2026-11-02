"""Sondagem de lacunas/falsos positivos (tudo simulado; nao toca o PC)."""
import sys, tempfile, json
from pathlib import Path

sys.path.insert(0, r"F:\Backups\Pythonprojeto\Jarvis")
import jarvis_comandos as c
import jarvis_otimizar as o

tmp = Path(tempfile.mkdtemp(prefix="jarvis_lacunas_"))
c.PASTA = o.c.PASTA = tmp
c.ARQ_SPOTIFY, c.ARQ_LEMBRETES, c.ARQ_PASTAS = tmp / "s.json", tmp / "l.json", tmp / "p.json"
o.ARQ_NOTAS, o.ARQ_SITES = tmp / "n.json", tmp / "si.json"
EV = []
c._tecla = lambda vk, vezes=1: EV.append(f"tecla{hex(vk)}x{vezes}")
c._combo = lambda *v: EV.append("combo" + "+".join(hex(x) for x in v))
c._abrir_pasta = lambda p: EV.append(f"pasta:{p}")
c._abrir_uri = lambda u: EV.append(f"uri:{u}")
c._desligamento = lambda *a: EV.append("SHUTDOWN" + str(a))
c._suspender = lambda: EV.append("SUSPENDER")
c._bloquear = lambda: EV.append("BLOQUEAR")
c._tirar_print = lambda: Path("print.png")
c.titulo_spotify = lambda: None
c.pasta_conhecida = lambda k: f"<{k}>"
o._powercfg = lambda e: EV.append("powercfg" + e) or True
AREA = {"t": "texto"}
c.ler_area = lambda: AREA["t"]
c.escrever_area = lambda t: EV.append("AREA<-")
c.colar_texto = lambda t: EV.append(f"COLAR[{t[:50]}]")
o.ler_area = c.ler_area
c.geocodificar = lambda cid: ("Amparo", 0, 0) if cid in ("amparo",) else None
c.previsao = lambda la, lo: {"current": {"temperature_2m": 20, "apparent_temperature": 20, "weather_code": 0, "precipitation": 0},
    "daily": {"temperature_2m_max": [25, 25], "temperature_2m_min": [15, 15], "precipitation_probability_max": [10, 10], "weather_code": [0, 0]}}
c.pesquisar_web = lambda q, n=False, k=5: EV.append(f"WEB[{q}]") or []
c._http = lambda *a, **k: EV.append("HTTP") or (204, None)
o._ip_local = lambda: "1.2.3.4"
o.esvaziar_lixeira = lambda: EV.append("LIXEIRA!") or 0
o.limpar_temp = lambda *a, **k: EV.append("TEMP!") or (0, 0)
o.status_pc = lambda t=None, l=None: EV.append(f"STATUS[{t},{l}]") or "status"
o.pesando = lambda n=3: "pesando"
FAKE_PROCS = {"chrome", "spotify", "applicationframehost", "explorer", "winword", "helldivers2", "msedge", "steam", "code"}
o._nomes_processos = lambda: set(FAKE_PROCS)
o._janelas_de = lambda nomes: [1]
o._pedir_fechar = lambda h: EV.append("FECHAR_JANELAS")
RESP = []


class Ctx(c.Contexto):
    def __init__(self):
        self.falado = []
        super().__init__(falar=self.falado.append, ouvir=lambda: RESP.pop(0) if RESP else "",
                         llm=lambda i, p, l=False: EV.append("LLM") or "resp", bip=lambda *a, **k: None,
                         notificar=lambda *a: None)


def quem(frase):
    EV.clear()
    f = c.Fala(frase)
    ctx = Ctx()
    if not f.t:
        return "(vazio)", ""
    for h in c.HANDLERS:
        r = h(f, ctx)
        if r is not None:
            return h.__name__, f"{r!r:.70} {' '.join(EV)}"
    return "NENHUM->LLM", f"t={f.t!r}"


def bloco(titulo, frases, esperado=None):
    print(f"\n### {titulo}")
    for fr in frases:
        try:
            h, d = quem(fr)
        except Exception as e:
            h, d = "EXC", repr(e)
        print(f"  [{h:18}] {fr!r:70} {d}")


POS = [
 "Jarvis, pause a música.", "Jarvis, pausa.", "Pausa a música, por favor.", "Para a música.", "Pare a música pra mim.",
 "Pausa a música pra mim, por favor.", "Pausa a música por favor pra mim.", "Pausa a música agora.", "Pausa a música aí.",
 "Por favor, Jarvis, pausa a música.", "Pode pausar a música, Jarvis?", "Pausa a música, Jarvis.", "Olá, Jarvis, pausa a música.",
 "Hey Jarvis, pausa a música.", "Ei, Jarvis. Pausa a música.", "Jarvis, você pode pausar a música?", "Jarvis, eu quero que você pause a música.",
 "Jarvis, será que você pode pausar a música?", "Fala, Jarvis, pausa a música", "Jarvis! Pausa!",
 "Jarvis, pula essa música.", "Próxima música.", "Passa pra próxima.", "Pula pra próxima música", "Vai para a próxima música.",
 "Avança a música", "Volta a música.", "Volta pra música anterior.", "Música anterior.", "Voltar uma música.",
 "Toca Imagine Dragons.", "Jarvis, toca Believer do Imagine Dragons.", "Toque uma música do Legião Urbana.", "Toca a playlist Treino.",
 "Coloca uma música pra tocar", "Toca uma música", "Toca algo relaxante", "Coloca para tocar Queen",
 "Qual é a música que está tocando?", "Que música é essa?", "Que música está tocando agora?", "Quem canta essa música?",
 "Aumenta o volume.", "Abaixa o volume um pouco.", "Volume em 30%.", "Coloca o volume em cinquenta por cento.", "Jarvis, volume 50.",
 "Diminui o som.", "Muda o volume pra 20.", "Aumenta um pouco o volume.", "Aumenta bastante o volume", "Mais alto", "Mais baixo",
 "Põe o som no máximo.", "Silencia.", "Muta o PC.", "Tira o mudo.", "Desmuta.", "Tira o som", "Volume máximo", "Abaixa o volume pra dez.",
 "Bloqueia o computador.", "Bloqueia a tela.", "Trava o PC.", "Bloquear o PC", "Bloqueia o pc, Jarvis.",
 "Desliga o computador.", "Desliga o PC.", "Desliga o meu computador.", "Desligar o computador agora.", "Desliga o computador em 10 minutos.",
 "Reinicia o PC.", "Suspende o computador.", "Cancela o desligamento.", "Coloca o PC pra dormir.",
 "Tira um print da tela.", "Tira print.", "Printa a tela.", "Tira um print da tela, por favor.", "Mostra a área de trabalho.", "Fecha a janela.", "Fecha essa janela, por favor.",
 "Que horas são?", "Que horas são agora?", "Me diz as horas.", "Que horas são, Jarvis?", "Jarvis, que horas são?", "Qual é a hora?", "Tem horas aí?",
 "Que dia é hoje?", "Qual é a data de hoje?", "Em que dia estamos?", "Que dia da semana é hoje?", "Que dia é amanhã?", "Qual é o dia de hoje?", "Hoje é que dia?",
 "Como está o tempo?", "Vai chover hoje?", "Vai chover amanhã em São Paulo?", "Qual a previsão do tempo?", "Está frio lá fora?",
 "Qual é a temperatura?", "Como está o clima em Campinas?", "Tá chovendo?", "Quantos graus tá fazendo?", "Qual a previsão pra amanhã?",
 "Como está o tempo hoje?", "Vai fazer calor amanhã?", "Tem previsão de chuva?",
 "Me lembra em dez minutos de tirar a pizza do forno.", "Me lembre de ligar pro João às três da tarde.", "Coloca um timer de cinco minutos.",
 "Timer de uma hora e meia.", "Põe um alarme para as 7 horas da manhã.", "Cria um lembrete amanhã às 8 para pagar a conta.",
 "Quais são meus lembretes?", "Cancela os lembretes.", "Me acorda às 7.", "Me avisa daqui a 20 minutos.", "Timer de 30 segundos.",
 "Define um alarme para as 6:30.", "Me lembra de tomar água.", "Me lembra amanhã de ligar para o médico.", "Lembrete para daqui a duas horas: reunião.",
 "Me lembra em 1 hora de desligar o forno, por favor.", "Cronômetro de dois minutos.", "Avisa em cinco minutos.", "Marca um timer de 10 minutos pra mim.",
 "Digita olá mundo.", "Escreve um e-mail pedindo desculpas pelo atraso.", "Aperta enter.", "Escreve: olá, tudo bem?",
 "Lê o que eu copiei.", "Resume o que eu copiei.", "Traduz o que eu copiei para o inglês.", "Traduz isso.", "Resume esse texto.", "Corrige o texto copiado.",
 "Lê a área de transferência.", "Traduz o texto que está na área de transferência pra espanhol.",
 "Abre a pasta Downloads.", "Abre meus documentos.", "Abre o disco D.", "Abre a pasta de downloads.", "Abre a área de trabalho.", "Abrir downloads.", "Abre as fotos.",
 "Como está o computador?", "Como está a memória?", "Quanto de memória livre eu tenho?", "Quanto espaço livre no disco C?", "O que está pesando o PC?",
 "O que está deixando o PC lento?", "Qual programa está usando mais memória?", "Qual a temperatura da placa de vídeo?", "Como está a bateria?",
 "Há quanto tempo o PC está ligado?", "Quanto de CPU eu estou usando?", "Como está o uso do processador?", "Quanto da GPU está em uso?", "Está lento?",
 "Fecha o Chrome.", "Fecha o Spotify.", "Fecha o programa Chrome.", "Fecha o Word.", "Fecha o Visual Studio Code.", "Fecha o Explorer.",
 "Esvazia a lixeira.", "Limpa os arquivos temporários.", "Limpa o lixo do PC.", "Libera espaço.", "Testa a internet.", "Tem internet?", "Qual é o meu IP?",
 "Ativa o modo desempenho.", "Coloca no modo economia de energia.", "Muda para o plano equilibrado.", "Inicia um pomodoro.", "Começa um pomodoro de 50 minutos.", "Modo foco.",
 "Anota comprar leite.", "Adiciona leite na lista de compras.", "O que tem na minha lista?", "Tira leite da lista de compras.", "Limpa a lista de compras.",
 "Anota que eu preciso ligar pro banco.", "Coloca ovos e pão na lista de compras.",
 "Quanto é 15% de 200?", "Quanto é 2 mais 2?", "Quanto é vinte e cinco vezes quatro?", "Quanto é 10 km em milhas?", "Converte 100 graus fahrenheit para celsius.",
 "Quanto é 100 dividido por 4?", "Quanto é 3 ao quadrado?", "Calcula 12 vezes 12.", "Quanto é 2,5 mais 3,5?", "Quanto é a raiz quadrada de 144?", "Quanto é 1.000 mais 500?",
 "Qual é o resultado de 7 vezes 8?", "Quanto é cem dividido por zero?",
 "Bom dia.", "Bom dia, Jarvis.", "Boa tarde!", "Boa noite, Jarvis.", "O que você sabe fazer?", "Quais são os seus comandos?", "Ajuda.",
 "Maximiza a janela.", "Alterna de janela.", "Abre o gerenciador de tarefas.", "Encaixa a janela na esquerda.", "Cria uma nova área de trabalho.",
 "Pesquisa receita de bolo.", "Quem ganhou o jogo ontem?", "Qual a cotação do dólar hoje?", "Notícias de hoje.", "Quanto está o dólar?", "Pesquisa sobre buracos negros na internet.",
 "Quais as últimas notícias do Brasil?", "Qual o placar do jogo do Palmeiras?",
]

FP = [
 "Qual é a capital da França?", "Me explica o que é fotossíntese.", "Quem foi Santos Dumont?", "Como funciona um motor a combustão?",
 "Me conta uma piada.", "Escreve uma função em Python que ordena uma lista.", "Escreve um código em Python para somar dois números.",
 "Escreve um programa que lê um arquivo.", "Escreva uma função para calcular fatorial.",
 "Para de falar.", "Para de me interromper.", "Pare de ser chato.", "Volta pra mim.", "Passa a receita do bolo.", "Passa o resultado da prova.",
 "Troca de assunto.", "Segue em frente.", "Segue o raciocínio.", "Play station é boa?", "Coloca um filme.", "Bota fé.", "Coloca o Chrome.",
 "Coloca a mesa.", "Toca aí.", "Toca o telefone.", "Toque de recolher.", "Toca no assunto.",
 "Lembra daquele filme?", "Lembra que eu falei 5 minutos atrás?", "Lembra daquela reunião de 30 minutos?", "Lembra do nome daquele ator?",
 "Lembra de mim?", "Avisa o João que eu vou atrasar.", "Me avisa quando o café ficar pronto.", "Me avisa se você souber.", "Lembra qual era o horário?",
 "Que dia foi a independência do Brasil?", "Em que ano o Brasil ganhou a Copa de 94?", "Qual o ano da Revolução Francesa?", "Que mês começa o inverno?",
 "Qual é a data do Natal?", "Qual a data da Proclamação da República?", "Que dia nasceu Einstein?", "Qual dia da semana é melhor para treinar?",
 "Qual é a temperatura de ebulição da água?", "Qual é a temperatura ideal para dormir?", "Qual o tempo de cozimento do arroz?",
 "Quantos graus tem um triângulo?", "Quantos graus tem um círculo?", "Qual é o clima da Amazônia?", "Qual o clima do deserto do Saara?",
 "Está quente o café?", "Está frio o suco?", "Tá calor demais.", "Tá frio aqui dentro.", "Faz frio na Antártida?", "Vai chover canivete.",
 "Como está o sistema solar?", "Como está o sistema político no Brasil?", "Como está a memória do meu avô?", "Como está o computador do João?",
 "Quanto custa uma memória RAM?", "Me diz a diferença entre RAM e ROM.", "Me fala sobre o computador quântico.", "Me diz como funciona o processador.",
 "Me fala da bateria do celular.", "Quanto espaço tem num HD externo de um terabyte?", "Quanto tempo dura a bateria do iPhone?", "Quantos discos o Pink Floyd lançou?",
 "Quanto de memória precisa para jogar Helldivers?", "Qual a diferença entre CPU e GPU?", "Uso de GPU em jogos.", "Tempo de bateria do notebook.",
 "Como está o meu disco?", "Quanto é o disco do Queen?",
 "Fecha o app.", "Fecha a porta.", "Fecha o jogo.", "Fecha tudo.", "Fecha o olho.", "Fecha o código.", "Fecha o programa.", "Fecha o host.",
 "Fecha a conta do banco.", "Fecha o negócio.", "Fecha o assunto.",
 "Limpa o espaço.", "Limpa a mesa.", "Libera o acesso.", "Libera a catraca.", "Apaga a luz.", "Apaga o fogo.", "Limpa a lixeira do banheiro.",
 "Quanto é a mensalidade da faculdade?", "Quanto é o frete?", "Quanto vale um bitcoin?", "Quanto é 10 reais em dólar?", "Quanto custa um iPhone 15?",
 "Calcula meu imposto de renda.", "Quanto é que eu devo?", "Quanto fica 2 anos de aluguel?", "Quanto é 5 mais ou menos?",
 "Anota aí.", "Anota isso.", "Registra minha reclamação.", "Registra o ponto.", "Anota o meu pedido.", "Coloca o leite na geladeira.", "Bota o gato na lista de adoção",
 "Põe a pizza no forno.", "Adiciona sal na receita.", "Acrescenta mais tempero.",
 "Bom dia, tudo bem?", "Boa noite, como foi seu dia?", "Bom dia a todos.",
 "Ajuda aí.", "Me ajuda a escrever uma carta.", "Me ajuda com o dever de casa.", "Ajuda a decidir.",
 "Abre o Excel.", "Abre o Chrome.", "Abre o YouTube.", "Abre o Discord.", "Abre a música.", "Abre o vídeo.", "Abre a geladeira.", "Abre o jogo.", "Abre os olhos.",
 "Abre o desktop.", "Abre as imagens do trabalho.", "Abre o arquivo de documentos.", "Abre o documento.",
 "Pesquisa isso pra mim.", "Procura meu celular.", "Busca a minha chave.", "Pesquisa de satisfação.", "Procura o João.",
 "Qual o resultado do jogo?", "Qual o preço do café?", "O resultado do exame saiu?", "O preço está alto hoje.", "Hoje eu fui ao mercado.", "Agora eu entendi.",
 "Qual o último filme do Tarantino?", "Quais foram as últimas músicas que você tocou?", "Quando foi o último eclipse?", "Quem foi o último presidente?",
 "O que aconteceu na Segunda Guerra?", "O que está acontecendo com você?", "Quem ganhou a Copa de 2002?", "Quando é o aniversário do Gian?",
 "Onde fica o Cristo Redentor?", "Qual é a notícia mais antiga do mundo?", "Quantos euros cabem em um dólar?", "Qual o euro mais caro da história?",
 "Qual é o meu ip?", "Meu IP", "Meu ip é bom?",
 "Reinicia o jogo.", "Reinicia a conversa.", "Reboot", "Reinicia a partida.", "Trava a porta.", "Trava o jogo.", "Bloqueia o número.", "Bloqueia o caminho.",
 "Desliga a luz.", "Desliga a TV.", "Desliga o fogão.", "Desliga o alarme.", "Desliga o som.", "Liga o som.", "Desliga o computador do João.",
 "Suspende o jogo.", "Hiberna o urso.", "Cancela a reunião.", "Cancela o pedido.", "Cancela o alarme.", "Cancela o timer.",
 "Mostra a tela.", "Mostra o desktop.", "Mostra as fotos da viagem.", "Ver a área de trabalho.", "Vê a área de trabalho do Zé.",
 "Muda o plano.", "Muda o modo de jogo.", "Coloca o modo jogo.", "Ativa o modo foco.", "Volta ao modo jogo.", "Coloca no modo economia.",
 "Inicia a conversa.", "Começa um jogo.", "Começa o pomodoro do João.",
 "Digita rápido.", "Escreve mais devagar.", "Escreve certo.", "Escreve pra mim uma música.", "Escreve a letra da música Imagine.", "Escreve uma redação sobre o meio ambiente.",
 "Cria uma lista de ideias.", "Cria um app de tarefas.", "Cria um timer em Python.", "Cria um alarme no Android.", "Faz um alarme para mim.",
 "Faz um resumo do filme.", "Faz um e-mail.", "Faz uma pausa.", "Faz um lembrete.", "Faz um print.", "Gera um texto.", "Monta um post.",
 "Tira a foto da tela do celular.", "Tira o lixo.", "Tira essa música daqui.", "Tira o som da TV.",
 "Resume o filme.", "Explica o que é um buraco negro.", "Traduz a palavra casa para inglês.", "Corrige esse texto para mim.", "Reescreve esse parágrafo.",
 "Lê o texto que eu copiei", "Fala o que eu copiei.", "Diz o que eu copiei.", "Melhora o que eu copiei.",
 "Volume do jogo está alto.", "O som está estranho.", "Som 5.1 é bom?", "Aumenta o brilho.", "Diminui a luz.", "Abaixa a cabeça.", "Sobe o preço.", "Baixa o preço.",
 "Aumenta a música.", "Aumenta o som do jogo.", "Menos som, por favor.", "Sem som.", "Mais som.",
 "Qual a hora do jogo?", "Que horas começa o filme?", "Que horas abre o mercado?", "Hora de dormir.", "Tem horas?", "Que horas o sol nasce?",
 "Quantos dias tem fevereiro?", "Que dia cai o Natal esse ano?", "Qual o dia mais quente do ano?", "Que ano é você?",
 "Está chovendo muito?", "Esta frio?", "Chove no deserto?", "Vai ter chuva de meteoros?", "Quantos graus tem um ângulo reto?",
 "Tempo é dinheiro.", "O tempo passa rápido.", "Qual é o tempo de um jogo de futebol?", "Que tempo faz em Marte?", "Qual a previsão de entrega do pedido?",
 "Previsão do tempo de entrega.", "Qual a previsão do meu horóscopo?", "Qual é a previsão do lucro da empresa?",
]

def main():
    bloco("POSITIVOS (deveriam virar comando; 'NENHUM->LLM' ou handler inesperado = lacuna)", POS)
    bloco("FALSOS POSITIVOS (conversa; deveria ser 'NENHUM->LLM')", FP)

main()
