import sys
sys.path.insert(0, r"F:\Backups\Pythonprojeto\Jarvis")
exec(open(sys.argv[1], encoding="utf-8").read().split("def main():")[0])  # reaproveita simulacoes
import jarvis_escuta as e
c.geocodificar = lambda cid: ("Amparo", 0, 0) if c.norm(cid) == "amparo" else None
EV2 = []
e.abrir_url = lambda u: EV2.append("URL:" + u)
e.abrir_app = lambda a: EV2.append("APP:" + a)
e._APPS_CACHE = {"google chrome": ("Google Chrome", "chrome"), "spotify": ("Spotify", "spot"), "calculadora": ("Calculadora", "calc"), "helldivers 2": ("Helldivers 2", "hd2")}
print("== quer_sair")
for fr in ["Pode parar.", "Jarvis, pode parar a música.", "Pode parar a música, por favor.", "Pode parar de falar", "Tchau Jarvis", "Tchau, Jarvis!", "Desligar.", "Encerrar", "Desligar o Jarvis", "Desliga o Jarvis", "Encerra o Jarvis", "Até logo, Jarvis", "Pode parar com isso", "Jarvis, pode parar o timer"]:
    print(f"  {fr!r:45} sair={e.quer_sair(fr)}")
print("== tentar_comando (cai no resto: abrir apps, sites, youtube, google)")
def tc(fr):
    EV.clear(); EV2.clear()
    r = e.tentar_comando(fr, Ctx())
    print(f"  {fr!r:60} -> {r!r:.60} {' '.join(EV2)} {' '.join(EV)}")
for fr in ["Abre o Chrome.", "Jarvis, abre o YouTube.", "Abre o Spotify pra mim.", "Abre a calculadora.", "Abre o Helldivers 2.", "Liga a luz.", "Liga a TV.",
  "Roda o programa.", "Executa o teste.", "Inicia a conversa.", "Inicia o jogo.", "Carrega a bateria.", "Liga pro João.", "Liga para minha mãe.", "Abre a porta.", "Abre o Instagram.",
  "Pesquisa gatinhos no YouTube.", "Pesquisa receita de bolo no Google.", "Toca Imagine Dragons no YouTube.", "Abre o google.com", "Abre o meu email", "Abre o Gmail agora",
  "Abre o site da Netflix.", "Abre o notepad", "Abre o Excel", "Abre o terminal", "Abre o cmd", "Abre o PowerShell", "Executa o PowerShell", "Abre o Word por favor",
  "Bom dia Jarvis, abre o Chrome", "Abre o Chrome, Jarvis.", "Abre o Chrome e o Spotify.", "Abre o Discord"]:
    try: tc(fr)
    except Exception as ex: print("  EXC", fr, repr(ex))
print("== confirmacao / destrutivos")
for fr, resp in [("Desliga o computador.", ["Sim."]), ("Desliga o computador.", ["Não, pode não."]), ("Desliga o computador.", ["Sim, pode desligar."]), ("Desliga o computador.", ["Pode ser."]), ("Desliga o computador.", ["Isso não."]), ("Desliga o computador.", []), ("Desliga o computador.", ["Obrigado."]),
   ("Reinicia o PC.", ["Claro."]), ("Esvazia a lixeira.", ["Sim"]), ("Limpa os temporários.", ["Sim"]), ("Limpa os arquivos temporários.", ["Sim"]), ("Suspende o PC", ["sim"]), ("Limpa a lista de compras", ["sim"])]:
    RESP[:] = resp
    EV.clear()
    f = c.Fala(fr); ctx = Ctx()
    r = [h(f, ctx) for h in c.HANDLERS if True][0:0]
    h, d = quem(fr) if not resp else (None, None)
    if resp:
        EV.clear(); RESP[:] = resp
        for h in c.HANDLERS:
            r = h(f, ctx)
            if r is not None: break
        print(f"  {fr!r:30} resp={resp} -> {r!r:.60} {' '.join(EV)} | falou={ctx.falado}")
    else:
        print(f"  {fr!r:30} resp=[] -> {h} {d}")
print("== Fala bordas")
for fr in ["", " ", "Jarvis", "Jarvis.", "Jarvis,", "Hey Jarvis", "...", "Obrigado.", "Legendas pela comunidade Amara.org", "Tchau.", "Hmm", "Ah", "você", "Sim.", "Não.", "Pausa", "Jarvis, Jarvis, pausa", "JARVIS, PAUSA A MÚSICA!!!", "pausa a  música\n", "Jarvis pausa a música"]:
    try:
        f = c.Fala(fr); h, d = quem(fr)
        print(f"  {fr!r:45} t={f.t!r:25} -> {h} {d[:60]}")
    except Exception as ex:
        print("  EXC", repr(fr), repr(ex))
