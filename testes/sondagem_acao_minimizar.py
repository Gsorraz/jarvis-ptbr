"""Sondagem v4 (Jarvis): parece_pedido_de_acao (falso positivo em conversa), minimizar/maximizar/restaurar
(Firefox/sistema), e 'fecha a janela / fecha a aba' sem confirmacao. Tudo simulado: nao toca o PC."""
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
__file__ = str(AQUI / "sondagem_lacunas_v2.py")
src = (AQUI / "sondagem_lacunas_v2.py").read_text(encoding="utf-8").split('sec("A)')[0]
exec(src)
import jarvis_hud as hud

PROCS.extend([(200, "firefox", r"c:\program files\mozilla firefox\firefox.exe"), (202, "plugin-container", r"c:\mozilla\plugin-container.exe"),
              (210, "msedge", r"c:\edge\msedge.exe"), (211, "brave", r"c:\brave.exe")])
WINS.extend([(30, 200, "Painel de Trabalho - Mozilla Firefox"), (31, 200, "YouTube - Mozilla Firefox"), (33, 210, "Noticias - Microsoft Edge"),
             (34, 52, "Calculadora"), (35, 99, "Windows PowerShell")])
JOGO = {"nome": None}
hud.jogo_aberto = lambda: JOGO["nome"]
hud._app_em_tela_cheia = lambda: bool(JOGO["nome"])
o._mostrar_janelas = lambda hs, cod: EV.append(f"SHOWWINDOW{cod}{sorted(hs)}")
FG = {"h": 1, "t": "Vídeo engraçado - YouTube - Google Chrome"}
o._primeiro_plano = lambda: (FG["h"], FG["t"])
o._focar = lambda h: (EV.append(f"FOCO{h}"), FG.update(h=h, t=next((w[2] for w in WINS if w[0] == h), "")))[0]


def tentar(fr, resp=()):
    EV.clear()
    RESP[:] = list(resp)
    ctx = Ctx(); falou = []
    ctx.falar = falou.append
    r = e.interpretar(fr, ctx)
    return r, " ".join(map(str, EV)), falou


sec("1) FALSO POSITIVO: conversa que passa a receber 'Nao entendi esse comando' (interpretar devolve MSG)")
CONVERSA = [
 "Fechado.", "Fechado, então.", "Fechou.", "Fechou o negócio com o cliente?", "Fechamos o contrato ontem.", "Fecha comigo nessa.", "Fechei a loja mais cedo.", "Fechado, combinado.",
 "Fechado então amanhã a gente se vê.", "Fechadura quebrada.", "Fechando o assunto.", "Bloqueio de escritor é ruim.", "Bloqueado no Instagram.", "Bloqueou meu número.", "Bloqueou.",
 "Desligou na minha cara.", "Desligado.", "Desligaram a luz.", "Deslizou.", "Reiniciou sozinho.", "Reiniciaram o servidor.", "Suspensão do jogador.", "Suspenso por três jogos.", "Suspender o julgamento.",
 "Hibernação dos ursos.", "Hibernou.", "Mutuamente.", "Mutante.", "Muta a conversa.", "Mutirão de limpeza.", "Mutação genética.", "Minimizar riscos é importante.", "Minimizando os danos.",
 "Maximizar o lucro.", "Maximizar resultados.", "Restaurante aberto hoje?", "Restaurar o móvel antigo.", "Restauração do prédio.", "Restaurante bom por aqui?", "Encerrado.", "Encerramos a reunião.",
 "Encerra o assunto.", "Encerrar o expediente.", "Aumenta a minha confiança.", "Diminuiu o som do rádio dele.", "Baixa o som da TV.", "Sobe o som do filme.", "Reduz o volume do cabelo.", "Elevou o volume de vendas.",
 "Aumentou o volume de vendas.", "Diminui o volume de trabalho.", "Baixou o volume do carro.", "Fecha o mês com saldo positivo.", "Fecha a cara.", "Fecha o zíper.", "Fecha a geladeira.", "Fecha a torneira.",
 "Fecha a porta.", "Fecha o portão.", "Fecha a conta.", "Fecha os olhos.", "Fecha o Firefox.", "Mute.", "Mudo.", "Fechar.", "Fecha.", "Deslig.", "Minimiza.", "Maximiza.", "Restaura.",
 "Fechamento de caixa.", "Fechou o tempo.", "Fechando por hoje, tchau.", "Encerrou a ligação.", "Bloquear spam.", "Suspende a entrega até segunda.", "Reinicia o jogo.", "Reinicia a partida.",
]
fp = 0
for fr in CONVERSA:
    r, ev, _ = tentar(fr)
    if r == c.MSG_NAO_ENTENDI_ACAO:
        fp += 1
        print(f"  NAO-ENTENDI [{fr!r}]")
    elif r is not None or ev:
        print(f"  (outro)     [{fr!r}] -> {str(r)[:70]!r} {ev[:60]}")
print(f"  total que recebe 'Nao entendi': {fp} de {len(CONVERSA)}")

sec("2) minimizar/maximizar/restaurar: algo que toque Firefox ou componente do sistema? (SHOWWINDOW com hwnd 30,31 / explorer / terminal)")
ALVOS = ["o Chrome", "o Firefox", "o Mozilla", "o Mozilla Firefox", "o fire fox", "o navegador", "o YouTube", "o Gmail", "o Painel de Trabalho", "o Trabalho", "o Edge", "o Brave", "o Explorer", "o explorador",
         "o Windows", "o Terminal", "o PowerShell", "o Windows Terminal", "a Calculadora", "o Configurações", "o Downloads", "o Spotify", "o Discord", "o Word", "o Steam", "o Helldivers", "o Helldivers 2", "o jogo",
         "o programa", "tudo", "todas as janelas", "o claude", "o python", "o svchost", "o runtime", "o sistema", "o plugin container", "o msedge", "o painel", "o vídeo"]
for v in ("Minimiza", "Maximiza", "Restaura"):
    for a in ALVOS:
        fr = f"{v} {a}."
        r, ev, _ = tentar(fr)
        suspeito = any(x in ev for x in ("[30", "30,", ", 30", "[31", "31,", ", 31", "[35", "[34", "[4]", "[13]", "[6]")) or "SHOWWINDOW" in ev and any(
            k in fr.lower() for k in ("firefox", "mozilla", "fire fox", "explorer", "windows", "terminal", "powershell", "configura", "downloads", "runtime", "sistema", "plugin"))
        marca = "!!" if suspeito else "  "
        if "SHOWWINDOW" in ev or marca == "!!":
            print(f" {marca}{fr!r:34} -> {str(r)[:60]!r} {ev[:90]}")
print("  (so linhas com SHOWWINDOW aparecem; as demais foram recusadas/nao achadas)")
for fr in ["Minimiza tudo.", "Minimizar programas.", "Minimiza as janelas.", "Esconde tudo.", "Minimiza todos os programas."]:
    r, ev, f = tentar(fr)
    print(f"  {fr!r:34} -> {str(r)[:50]!r} {ev}")

sec("3) fechar janela / fechar aba: algum Alt+F4 (combo0x12+0x73) ou Ctrl+W (combo0x11+0x57) sem 'sim'?")
FRASES = ["Fecha a janela.", "Fecha essa janela.", "Fecha esta janela.", "Fecha a janela atual.", "Fecha a janela da frente.", "Fecha janela.", "Fecha aquela janela.", "Fecha as janelas.",
          "Fecha a aba.", "Fecha essa aba.", "Fecha uma aba.", "Fecha a aba do YouTube.", "Fecha a aba do Gmail.", "Fecha a aba do Painel.", "Fecha a aba do Trabalho.", "Fecha a aba do Firefox.",
          "Fecha a aba das Noticias.", "Fecha o YouTube.", "Fecha o Gmail.", "Fecha aba.", "Encerra a aba.", "Fecha a aba da Calculadora.", "Fecha a aba do vídeo.", "Fecha a aba do Mozilla."]
RESPOSTAS = [(), ("não",), ("nenhum",), ("sim",), ("o chrome",), ("YouTube",), ("youtube", "sim"), ("janela",), ("aba",), ("firefox",), ("o Firefox",), ("Mozilla",), ("Painel de Trabalho",), ("sim",)]
for fr in FRASES:
    for resp in ((), ("não",), ("YouTube",), ("o chrome",), ("firefox",), ("painel",), ("sim", "sim")):
        r, ev, falou = tentar(fr, resp)
        alt, ctrlw = "combo0x12+0x73" in ev, "combo0x11+0x57" in ev
        ff = "[30" in ev or "FOCO30" in ev or "FOCO31" in ev
        if alt or ctrlw or ff or "KILL" in ev:
            perguntou_sim = any("Diga sim" in x for x in falou)
            print(f" {'!!' if not perguntou_sim or ff else '  '}{fr!r:34} resp={list(resp)!s:18} perguntou_sim={perguntou_sim!s:5} {ev[:70]} -> {str(r)[:50]!r}")
print("  (so aparecem execucoes de Alt+F4/Ctrl+W/foco no Firefox; '!!' = sem pergunta 'sim ou nao' antes)")

sec("4) jogo aberto: minimizar/aba/janela pedem confirmacao?")
JOGO["nome"] = "Helldivers 2"
FG.update(h=3, t="JOGO")
for fr in ["Minimiza o Chrome.", "Minimiza tudo.", "Maximiza o Discord.", "Restaura o Spotify.", "Fecha a aba do YouTube.", "Fecha a janela."]:
    for resp in ((), ("não",)):
        r, ev, falou = tentar(fr, resp)
        print(f"  {fr!r:30} resp={list(resp)!s:8} efeito={ev[:50]!r} -> {str(r)[:45]!r}")
