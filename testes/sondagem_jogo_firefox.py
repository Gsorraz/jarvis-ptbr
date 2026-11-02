"""Sondagem v3 (Jarvis): (a) caminhos que fecham/mexem no Firefox; (b) com helldivers2 / rainbowsix
SIMULADOS abertos, qualquer acao de janela sem confirmacao. Tudo simulado: nao toca o PC."""
import sys, types
from pathlib import Path

AQUI = Path(__file__).resolve().parent
__file__ = str(AQUI / "sondagem_lacunas_v2.py")
src = (AQUI / "sondagem_lacunas_v2.py").read_text(encoding="utf-8").split('sec("A)')[0]
exec(src)
import jarvis_hud as hud

PROCS.extend([(200, "firefox", r"c:\program files\mozilla firefox\firefox.exe"), (201, "firefox", r"c:\program files\mozilla firefox\firefox.exe"),
              (202, "plugin-container", r"c:\program files\mozilla firefox\plugin-container.exe")])
WINS.extend([(30, 200, "Painel de Trabalho - Mozilla Firefox"), (31, 200, "YouTube - Mozilla Firefox"), (32, 200, "Gmail - Mozilla Firefox")])
JOGO = {"nome": None}
hud.jogo_aberto = lambda: JOGO["nome"]
hud._app_em_tela_cheia = lambda: bool(JOGO["nome"]) or TELA["cheia"]
TELA = {"cheia": False}

SAFE = ("tecla0xad", "tecla0xae", "tecla0xaf", "tecla0xb0", "tecla0xb1", "tecla0xb3", "powercfg", "STATUS", "LLM", "HTTP", "AREA")
JANELA = ("combo", "uri:", "pasta:", "APP:", "URL:", "BLOQUEAR", "COLAR", "tecla0xd", "FOCO", "WM_CLOSE", "KILL!", "tecla0x4", "tecla0x5", "tecla0x7", "tecla0x1b", "tecla0x20", "tecla0xbe", "tecla0xbc")


def efeitos(fr, resp=()):
    h, d = rodar_frase(fr, resp)
    return h, d


sec("1) FIREFOX: toda frase que fecha/encerra/foca/digita em Firefox (WM_CLOSE com hwnd 30-32 ou KILL 200-202, FOCO 30-32)")
FF = ["Fecha o Firefox.", "Fecha o Firefox de vez.", "Mata o Firefox.", "Encerra o Firefox.", "Força o fechamento do Firefox.", "Fecha o Mozilla.", "Fecha o Mozilla Firefox.",
      "Fecha o fire fox.", "Fecha o fox.", "Fecha o fire.", "Fecha o navegador.", "Fecha o navegador de vez.", "Fecha o Trabalho.", "Fecha o Painel.", "Fecha o Painel de Trabalho.",
      "Fecha o YouTube.", "Fecha o Gmail.", "Fecha o Gmail de vez.", "Fecha o YouTube de vez.", "Fecha o plugin container.", "Fecha o plugin.", "Mata o plugin container.",
      "Fecha o Mozilla de vez.", "Mata o navegador.", "Mata tudo.", "Fecha tudo.", "Fecha os navegadores.", "Fecha o programa Firefox.", "Fecha o app Firefox.", "Fecha firefox.exe.",
      "Pausa o YouTube.", "Pula o vídeo.", "Tela cheia no YouTube.", "Volta 10 segundos no YouTube.", "Próximo vídeo.", "Pausa o vídeo.", "Liga as legendas.", "Aumenta a velocidade do vídeo.",
      "Abre o Firefox.", "Joga firefox."]
for fr in FF:
    for resp in ((), ("sim",)):
        h, d = efeitos(fr, resp)
        tocou = any(f"[{n}" in d or f", {n}" in d or f"[{n}]" in d for n in (30, 31, 32, 200, 201, 202)) or "FOCO3" in d or "FOCO2" in d or "firefox" in d.lower() and ("WM_CLOSE" in d or "KILL" in d)
        marca = "!!" if (tocou or "KILL" in d and "200" in d) else "  "
        if marca == "!!" or h != "NENHUM->LLM":
            print(f" {marca}[{h:14}] {fr!r:38} resp={list(resp)!s:8} {d[:150]}")

_wins_bak = list(WINS)
WINS[:] = [w for w in WINS if w[0] != 1]
o._primeiro_plano = lambda: (13, "Terminal")
sec("1b) YouTube so no Firefox: video foca e manda teclas no Firefox de trabalho?")
for fr in ["Pausa o YouTube.", "Pula o vídeo.", "Próximo vídeo.", "Tela cheia no YouTube.", "Volta 10 segundos no YouTube.", "Liga as legendas."]:
    h, d = efeitos(fr)
    print(f"   [{h:14}] {fr!r:36} {d[:110]}")
WINS[:] = _wins_bak
o._primeiro_plano = lambda: (1, "Vídeo engraçado - YouTube - Google Chrome")
sec("2) Alt+F4 com o Firefox em primeiro plano (comportamento por desenho: janela da frente)")
for fr in ["Fecha a janela.", "Fecha essa janela.", "Aperta enter.", "Digita olá."]:
    h, d = efeitos(fr)
    print(f"   [{h:14}] {fr!r:30} {d[:120]}")

JANELAS_FRASES = [
 "Mostra a área de trabalho.", "Minimiza tudo.", "Minimiza a janela.", "Maximiza a janela.", "Alterna de janela.", "Troca de janela.", "Visão de tarefas.", "Encaixa a janela na esquerda.",
 "Encaixa a janela na direita.", "Cria uma nova área de trabalho.", "Próxima área de trabalho.", "Abre o gerenciador de tarefas.", "Recortar tela.", "Abre o histórico da área de transferência.", "Abre o executar.",
 "Bloqueia o PC.", "Trava o computador.", "Fecha a janela.", "Fecha essa janela, por favor.", "Digita olá mundo.", "Escreve: olá tudo bem?", "Aperta enter.", "Pressiona enter.", "Manda enter.", "Dá enter.",
 "Abre a pasta Downloads.", "Abre meus documentos.", "Abre o disco C.", "Abre a área de trabalho.", "Abre o Excel.", "Abre o Chrome.", "Abre o YouTube.", "Abre o Gmail.", "Abre o Helldivers 2.",
 "Joga Counter-Strike.", "Abre o Spotify.", "Abre a calculadora.", "Pesquisa gatinhos no YouTube.", "Pesquisa receita de bolo no Google.", "Toca Imagine Dragons no YouTube.", "Abre o google.com",
 "Toca Imagine Dragons.", "Toca a playlist Treino.", "Qual é a música que está tocando?", "Pausa a música.", "Próxima música.",
 "Tela cheia no YouTube.", "Coloca em tela cheia.", "Sai da tela cheia.", "Pula 30 segundos no vídeo.", "Pausa o YouTube.", "Pausa o vídeo.", "Próximo vídeo.", "Liga as legendas.", "Modo teatro.", "Mini player.", "Aumenta a velocidade do vídeo.",
 "Tira um print da tela.", "Printa a tela.", "Fecha o Chrome.", "Fecha o Word.", "Fecha o Discord.", "Fecha o Steam.", "Fecha o Chrome de vez.",
 "Inicia um pomodoro.", "Me lembra em 1 minuto de tomar água.", "Timer de 10 segundos.", "Ativa o modo desempenho.", "Abre o site tomticket.", "Traduz o que eu copiei.", "Escreve um e-mail pedindo desculpas.",
 "Pesquisa receita de bolo.", "Quais as últimas notícias do Brasil?", "Lê o que eu copiei.", "Abre o Excel e o Word.", "Como está o tempo?", "Anota comprar leite.", "Abre a música.", "Abre o desktop.",
 "Desliga o computador.", "Reinicia o PC.", "Suspende o computador.", "Esvazia a lixeira.", "Limpa os arquivos temporários.",
]
for jogo in ("Helldivers 2", "Rainbow Six"):
    for resp_rotulo, resp in (("sem resposta (mudo)", ()), ("'Não'", ("Não",))):
        JOGO["nome"] = jogo
        o._primeiro_plano = lambda: (3, "JOGO na frente")
        sec(f"3) COM {jogo} ABERTO, confirmacao = {resp_rotulo}: so aparece frase que gerou efeito de janela/teclado (!! = executou sem 'sim')")
        n_ok = 0
        for fr in JANELAS_FRASES:
            h, d = rodar_frase(fr, resp)
            ev = d
            if any(k in ev for k in JANELA):
                # ignora so teclas de midia/volume
                print(f" !![{h:14}] {fr!r:48} {d[:150]}")
            else:
                n_ok += 1
        print(f"   ({n_ok} frases sem efeito de janela/teclado)")
JOGO["nome"] = "Helldivers 2"
sec("4) COM jogo aberto e resposta 'sim': deve executar (e perguntar antes)")
for fr in ["Mostra a área de trabalho.", "Abre o Chrome.", "Fecha a janela.", "Bloqueia o PC.", "Digita olá.", "Aperta enter.", "Abre o Excel.", "Pesquisa gatinhos no YouTube.", "Pausa o YouTube."]:
    EV.clear(); RESP[:] = ["sim"]
    ctx = Ctx(); falou = []
    ctx.falar = falou.append
    f = c.Fala(fr)
    r = None
    for h in c.HANDLERS:
        r = h(f, ctx)
        if r is not None:
            break
    if r is None:
        r = e.tentar_comando(fr, ctx)
    print(f"   {fr!r:34} perguntou={bool(falou)!s:5} efeito={' '.join(map(str, EV))[:70]!r}")

sec("5) jogo_aberto() real (psutil simulado, sem tocar processos): nomes")
import psutil
class FP:
    def __init__(s, n): s.info = {"name": n}
orig = psutil.process_iter
for lista in (["chrome.exe", "HelldiversS2.exe"], ["RainbowSix.exe"], ["RainbowSix_Vulkan.exe"], ["RainbowSix_BE.exe"], ["helldivers2.exe"], ["firefox.exe"], ["EasyAntiCheat_EOS.exe"], []):
    hud._jogo_cache.update(t=0.0, nome=None)
    psutil.process_iter = lambda attrs=None, _l=lista: [FP(x) for x in _l]
    import importlib
    real = importlib.reload  # noqa
    print(f"   {lista!s:40} -> ", end="")
    # jogo_aberto foi substituido acima; chama a original recarregada de fonte
    ns = {}
    code = Path(hud.__file__).read_text(encoding="utf-8")
    mod = types.ModuleType("hud_copy"); mod.__dict__["__file__"] = hud.__file__
    exec(compile(code, hud.__file__, "exec"), mod.__dict__)
    mod._jogo_cache.update(t=0.0, nome=None)
    print(mod.jogo_aberto())
psutil.process_iter = orig
