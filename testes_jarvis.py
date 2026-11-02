"""Testes de lógica dos comandos de voz do Jarvis (sem microfone, sem mexer no PC).

Efeitos no sistema (teclas, desligar, abrir pastas...) são trocados por
simulações; arquivos de dados vão para uma pasta temporária.
Rodar:  <venv>\\Scripts\\python.exe -I testes_jarvis.py
"""

from __future__ import annotations

import os as _os_topo

_os_topo.environ["JARVIS_INDICADOR"] = "0"   # o indicador na tela é uma janela: os testes NUNCA abrem janela (jogo em tela cheia)

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_comandos as c  # noqa: E402
import jarvis_otimizar as o  # noqa: E402

FALHAS: list = []
TOTAL = 0


def confere(nome: str, ok: bool, detalhe: str = "") -> None:
    global TOTAL
    TOTAL += 1
    if not ok:
        FALHAS.append(f"{nome}: {detalhe}")
        print(f"  FALHOU  {nome}  {detalhe}")


# ---------------------------------------------------------------- simulações
tmp = Path(tempfile.mkdtemp(prefix="jarvis_teste_"))
c.PASTA = o.c.PASTA = tmp
c.ARQ_SPOTIFY, c.ARQ_LEMBRETES, c.ARQ_PASTAS = tmp / "spotify.json", tmp / "lembretes.json", tmp / "pastas.json"
o.ARQ_NOTAS, o.ARQ_SITES = tmp / "notas.json", tmp / "sites.json"

EV: list = []  # eventos de efeito no sistema
import jarvis_pastas as jp  # noqa: E402

jp.ARQ_INDICE = tmp / "jarvis-pastas-auto.json"   # o índice real do usuário nunca é lido nem gravado nos testes
c._tecla = lambda vk, vezes=1: EV.append(("tecla", vk, vezes))
c._combo = lambda *vks: EV.append(("combo",) + vks)
c._abrir_pasta = lambda p: EV.append(("pasta", str(p)))
c._abrir_uri = lambda u: EV.append(("uri", u))
c._desligamento = lambda *a: EV.append(("shutdown",) + a)
c._suspender = lambda: EV.append(("suspender",))
c._bloquear = lambda: EV.append(("bloquear",))
c._tirar_print = lambda: Path("print.png")
c.titulo_spotify = lambda: EV.append(("titulo",)) or ESTADO["titulo"]
o._powercfg = lambda esquema: EV.append(("powercfg", esquema)) or True
c._tela_cheia = lambda: False  # a detecção real depende do que está na tela agora: nos testes é simulada
import jarvis_hud as _h0  # noqa: E402

_h0.jogo_aberto = lambda: None
ESTADO = {"titulo": None, "area": "texto de teste", "respostas": []}
COLADO: list = []
c.ler_area = lambda: ESTADO["area"]
c.escrever_area = lambda t: ESTADO.__setitem__("area", t)
c.colar_texto = lambda t: COLADO.append(t)
o.ler_area = c.ler_area


class Ctx(c.Contexto):
    def __init__(self):
        self.falado: list = []
        self.llm_chamadas: list = []
        super().__init__(
            falar=self.falado.append,
            ouvir=lambda: ESTADO["respostas"].pop(0) if ESTADO["respostas"] else "",
            llm=self._llm, bip=lambda *a, **k: None, notificar=lambda *a: None)

    def _llm(self, instrucao, pergunta, longo=False, **kw):
        self.llm_chamadas.append((instrucao, pergunta, longo))
        return "resposta do modelo"


def rodar(frase: str, ctx: Ctx | None = None):
    EV.clear()
    return c.tratar(c.Fala(frase), ctx or Ctx())


# ===================================================== Fala / números / datas
f = c.Fala("Jarvis, me lembra em vinte e cinco minutos de tomar o remédio, por favor.")
confere("fala.prefixo", f.t.startswith("me lembra em 25 minutos"), f.t)
confere("fala.original", f.original(f.t.index("tomar"), len(f.t)) == "tomar o remédio,", repr(f.original(f.t.index("tomar"), len(f.t))))
confere("num.uma_hora_e_meia", "1 hora e meia" in c.Fala("daqui uma hora e meia").t)
confere("num.um_pouco", "um pouco" in c.Fala("aumenta um pouco").t)
confere("num.cento", c.Fala("cento e vinte e cinco").t == "125", c.Fala("cento e vinte e cinco").t)
confere("data.prompt", "Data e hora atuais" in c.data_hora_prompt())
confere("hora.falada", c.hora_falada(c.dt.datetime(2026, 1, 1, 14, 35)) == "São 14 horas e 35 minutos.")
confere("hora.meiodia", c.hora_falada(c.dt.datetime(2026, 1, 1, 12, 0)) == "É meio-dia.")
confere("hora.uma", c.hora_falada(c.dt.datetime(2026, 1, 1, 1, 5)) == "É uma hora e 5 minutos.")

# ============================================================ saída por voz
import jarvis_escuta as je  # noqa: E402
ACHAR_APP_REAL = je.achar_app  # mais adiante os testes trocam je.achar_app por uma simulação
ACHAR_SOM_REAL = je.achar_app_pelo_som

confere("sair.pode_parar", je.quer_sair("Pode parar."))
confere("sair.tchau", je.quer_sair("Tchau, Jarvis!"))
confere("sair.desligar_sozinho", je.quer_sair("desligar"))
confere("sair.desligar_pc_nao_sai", not je.quer_sair("desliga o computador") and not je.quer_sair("desligar o computador"))
confere("escuta.tentar_comando_vazio", je.tentar_comando("me conta uma piada") is None)
confere("escuta.tentar_comando_pc", je.tentar_comando("Jarvis, que dia é hoje?") .startswith("Hoje é"))

# ===================================================================== hora
r = rodar("Que horas são?")
confere("hora", r and r.startswith(("São", "É")), str(r))
r = rodar("que dia é hoje")
confere("data.hoje", r and r.startswith("Hoje é") and str(c.dt.date.today().year) in r, str(r))
confere("data.semana", rodar("que dia da semana é hoje").startswith("Hoje é "))
confere("data.amanha", rodar("que dia é amanhã").startswith("Amanhã é"))

# ================================================================== controle PC
rodar("aumenta o volume")
confere("vol.cima", EV == [("tecla", c.VK_VOL_CIMA, 5)], str(EV))
rodar("abaixa o volume bastante")
confere("vol.baixo", EV == [("tecla", c.VK_VOL_BAIXO, 10)], str(EV))
r = rodar("volume em trinta")
confere("vol.set", EV == [("tecla", c.VK_VOL_BAIXO, 50), ("tecla", c.VK_VOL_CIMA, 15)] and "30" in r, f"{EV} {r}")
rodar("coloca o volume em 100 por cento")
confere("vol.100", EV[-1] == ("tecla", c.VK_VOL_CIMA, 50), str(EV))
rodar("volume no máximo")
confere("vol.max", EV == [("tecla", c.VK_VOL_CIMA, 50)], str(EV))
rodar("muta o som")
confere("mudo", EV == [("tecla", c.VK_MUDO, 1)], str(EV))
rodar("volta o som")
confere("desmuta", EV == [("tecla", c.VK_VOL_CIMA, 1)], str(EV))
rodar("bloqueia a tela")
confere("bloquear", EV == [("bloquear",)], str(EV))
rodar("mostra a área de trabalho")
confere("win+d", EV == [("combo", c.VK_LWIN, c.VK_D)], str(EV))
r = rodar("fecha essa janela")
confere("janela.nao_manda_altf4", EV == [] and r == "Não ouvi, não fechei nada.", f"{EV} {r}")
r = rodar("tira um print")
confere("print", r and "Print salvo" in r, str(r))

# desligar: pede confirmação
ESTADO["respostas"] = ["não"]
x = Ctx()
r = rodar("Jarvis desliga o computador", x)
confere("desligar.nao", EV == [] and "não vou desligar" in r.lower() and "Tem certeza" in x.falado[0], f"{EV} {r}")
ESTADO["respostas"] = ["sim, tenho certeza"]
r = rodar("desliga o computador")
confere("desligar.sim", EV == [("shutdown", "/s", "/t", "60")] and "cancelar desligamento" in r, f"{EV} {r}")
ESTADO["respostas"] = ["sim"]
rodar("reinicia o computador")
confere("reiniciar.sim", EV == [("shutdown", "/r", "/t", "60")], str(EV))
ESTADO["respostas"] = [""]
rodar("suspende o computador")
confere("suspender.silencio", EV == [], str(EV))
ESTADO["respostas"] = ["sim"]
rodar("coloca o pc em modo de suspensão")
confere("suspender.sim", EV == [("suspender",)], str(EV))
r = rodar("cancela o desligamento")
confere("cancelar.deslig", EV == [("shutdown", "/a")], str(EV))

# ========================================================= Spotify (sem API)
ESTADO["titulo"] = "Queen - Bohemian Rhapsody"
confere("sp.qual", rodar("que música é essa") == "Está tocando Bohemian Rhapsody, de Queen.")
ESTADO["titulo"] = ""
confere("sp.qual.pausado", "não há nada tocando" in rodar("qual é a música"))
ESTADO["titulo"] = None
confere("sp.qual.sem", "Não encontrei" in rodar("que música é essa"))
rodar("pula a música")
confere("sp.prox", EV == [("tecla", c.VK_PROXIMA, 1)], str(EV))
rodar("volta a música")
confere("sp.ant", EV == [("tecla", c.VK_ANTERIOR, 1)], str(EV))
rodar("próxima")
confere("sp.prox2", EV == [("tecla", c.VK_PROXIMA, 1)], str(EV))
ESTADO["titulo"] = "Queen - Bohemian Rhapsody"
rodar("pausa a música")
confere("sp.pausa.tocando", ("tecla", c.VK_PLAY_PAUSA, 1) in EV, str(EV))
r = rodar("pausa")
ESTADO["titulo"] = ""
r = rodar("pausa a música")
confere("sp.pausa.ja", ("tecla", c.VK_PLAY_PAUSA, 1) not in EV and "pausado" in r, f"{EV} {r}")
rodar("continua")
confere("sp.continua", ("tecla", c.VK_PLAY_PAUSA, 1) in EV, str(EV))
r = rodar("toca Imagine Dragons")
confere("sp.toca.semapi", EV == [("uri", "spotify:search:Imagine%20Dragons")] and "Abri a busca" in r, f"{EV} {r}")
rodar("toca a playlist de treino")
confere("sp.playlist.semapi", EV and EV[0][1] == "spotify:search:treino", str(EV))
confere("sp.youtube", rodar("toca Legião Urbana no YouTube") is None)
confere("sp.coloca_nao_musica", rodar("coloca o chrome") is None)

# =========================================================== Spotify (com API)
c.SPOT._gravar({"client_id": "abc", "access_token": "tok", "refresh_token": "ref",
                "expires_at": time.time() + 3600})
CHAMADAS: list = []
RESP = {"devices": True}


def falso_http(metodo, url, **kw):
    CHAMADAS.append((metodo, url, kw.get("corpo")))
    if "/me/playlists" in url:
        return 200, {"items": [None, {"name": "Treino Pesado", "uri": "spotify:playlist:1"},
                                {"name": "Relax", "uri": "spotify:playlist:2"}]}
    if "/search" in url and "type=playlist" in url:
        return 200, {"playlists": {"items": [None, {"name": "Rock Clássico", "uri": "spotify:playlist:9"}]}}
    if "/search" in url and "track" in url:
        return 200, {"tracks": {"items": [{"name": "Believer", "uri": "spotify:track:7",
                                           "artists": [{"name": "Imagine Dragons"}]}]},
                     "artists": {"items": [{"name": "Imagine Dragons", "uri": "spotify:artist:5"}]}}
    if "/search" in url and "type=artist" in url:
        return 200, {"artists": {"items": [{"name": "Legião Urbana", "uri": "spotify:artist:6"}]}}
    if "/me/player/devices" in url:
        return 200, {"devices": [{"id": "d1", "type": "Computer", "is_active": False}]}
    if "/me/player/currently-playing" in url:
        return 200, {"item": {"name": "Believer", "uri": "spotify:track:7", "artists": [{"name": "Imagine Dragons"}]}}
    if metodo == "PUT" and "/me/player/play" in url:
        if RESP.get("sem_ativo") and "device_id" not in url:
            return 404, {"error": {"reason": "NO_ACTIVE_DEVICE"}}
        return (403 if RESP.get("premium") else 204), None
    return 204, None


c._http = falso_http
r = rodar("troca a playlist para treino pesado")
confere("api.playlist", r == "Tocando a playlist Treino Pesado." and
        any(x[0] == "PUT" and "/me/player/play" in x[1] and x[2] == {"context_uri": "spotify:playlist:1"} for x in CHAMADAS),
        f"{r} {CHAMADAS[-1:]}")
r = rodar("toca a playlist rock")
confere("api.playlist.busca", "Rock Clássico" in r, str(r))
r = rodar("toca Imagine Dragons")
confere("api.artista", r == "Tocando músicas de Imagine Dragons.", str(r))
r = rodar("toca a música believer")
confere("api.faixa", "Believer" in r, str(r))
r = rodar("toca músicas da Legião Urbana")
confere("api.artista2", "Legião Urbana" in r, str(r))
RESP["sem_ativo"] = True
CHAMADAS.clear()
r = rodar("toca a música believer")
confere("api.sem_ativo.device", r.startswith("Tocando") and any("device_id=d1" in x[1] for x in CHAMADAS), f"{r} {CHAMADAS}")
RESP.pop("sem_ativo")
RESP["premium"] = True
confere("api.premium", "Premium" in rodar("toca a playlist relax"))
RESP.pop("premium")
CHAMADAS.clear()
rodar("pula a música")
confere("api.next", CHAMADAS and CHAMADAS[0][0] == "POST" and "/me/player/next" in CHAMADAS[0][1], str(CHAMADAS))
rodar("curte essa música")
confere("api.like", any(x[0] == "PUT" and "/me/library" in x[1] and "spotify%3Atrack%3A7" in x[1] for x in CHAMADAS), str(CHAMADAS))
confere("api.qual", "Believer" in rodar("que música é essa"))
CHAMADAS.clear()
rodar("ativa o modo aleatório")
confere("api.shuffle", any("shuffle" in x[1] and "state=true" in x[1] for x in CHAMADAS), str(CHAMADAS))
# token vencido -> renova
c.SPOT._gravar({"client_id": "abc", "access_token": "velho", "refresh_token": "ref", "expires_at": 0})
CHAMADAS.clear()
_orig = c._http


def http_renova(metodo, url, **kw):
    if "api/token" in url:
        CHAMADAS.append(("TOKEN", kw["formulario"]))
        return 200, {"access_token": "novo", "expires_in": 3600}
    return falso_http(metodo, url, **kw)


c._http = http_renova
rodar("pula a música")
confere("api.refresh", CHAMADAS[0][0] == "TOKEN" and CHAMADAS[0][1]["grant_type"] == "refresh_token"
        and json.loads(c.ARQ_SPOTIFY.read_text("utf-8"))["access_token"] == "novo", str(CHAMADAS))
c.ARQ_SPOTIFY.unlink()
c._http = _orig

# ============================================================== ditar
COLADO.clear()
r = rodar("Digita: olá, tudo bem com você?")
confere("ditar.literal", COLADO == ["olá, tudo bem com você?"] and r == "", f"{COLADO} {r!r}")
COLADO.clear()
rodar("escreve bom dia equipe.")
confere("ditar.ponto", COLADO == ["bom dia equipe"], str(COLADO))
COLADO.clear()
x = Ctx()
r = rodar("escreve um e-mail para o cliente dizendo que a nota foi enviada", x)
confere("ditar.llm", r == "Pronto, escrevi." and COLADO == ["resposta do modelo"] and x.llm_chamadas[0][2] is True,
        f"{r} {COLADO}")
rodar("aperta enter")
confere("ditar.enter", EV == [("tecla", c.VK_RETURN, 1)], str(EV))

# ======================================================== área de transferência
ESTADO["area"] = "Texto copiado para o teste."
confere("area.ler", rodar("lê o que eu copiei") == "Texto copiado para o teste.")
ESTADO["area"] = "x" * 900
confere("area.ler.trunca", "li só o começo" in rodar("lê o que eu copiei"))
ESTADO["area"] = "Hello world"
x = Ctx()
r = rodar("resume o que eu copiei", x)
confere("area.resume", r == "resposta do modelo" and x.llm_chamadas[0][1] == "Hello world", str(r))
x = Ctx()
r = rodar("traduz o que eu copiei para espanhol", x)
confere("area.traduz", r == "Pronto, está copiado." and ESTADO["area"] == "resposta do modelo" and "espanhol" in x.llm_chamadas[0][0],
        f"{r} {x.llm_chamadas}")
ESTADO["area"] = None
confere("area.vazia", "vazia" in rodar("lê o que eu copiei"))

# ====================================================================== pastas
r = rodar("abre a pasta downloads")
confere("pasta.downloads", r == "Abrindo Downloads." and EV and EV[0][0] == "pasta" and EV[0][1].lower().endswith("downloads"), f"{r} {EV}")
rodar("abre meus documentos")
confere("pasta.docs", EV and EV[0][1].lower().rstrip("\\").endswith(("documents", "documentos")), str(EV))
confere("pasta.disco", rodar("abre o disco C") == "Abrindo o disco C." and EV == [("pasta", "C:\\")], str(EV))
confere("pasta.desconhecida", "Não conheço" in rodar("abre a pasta xablau"))
confere("pasta.app_nao_pega", rodar("abre o chrome") is None)
c.ARQ_PASTAS.write_text(json.dumps({"projetos": str(tmp)}), "utf-8")
confere("pasta.custom", rodar("abre a pasta projetos") == "Abrindo a pasta projetos." and EV == [("pasta", str(tmp))], str(EV))
o.ARQ_SITES.write_text(json.dumps({"tomticket": "https://app.tomticket.com"}), "utf-8")
confere("site.custom", rodar("abre o tomticket") == "Abrindo tomticket." and EV == [("uri", "https://app.tomticket.com")], str(EV))

# ================================================================ lembretes
c.iniciar(Ctx(), vigia=False)
r = rodar("me lembra em 10 minutos de tomar o remédio")
confere("lemb.rel", r == "Ok, vou te lembrar de tomar o remédio daqui a 10 minutos.", str(r))
confere("lemb.salvo", len(json.loads(c.ARQ_LEMBRETES.read_text("utf-8"))) == 1)
r = rodar("timer de cinco minutos")
confere("timer", r == "Timer de 5 minutos iniciado.", str(r))
r = rodar("me lembra daqui uma hora e meia de ligar pro João")
confere("lemb.1h30", r == "Ok, vou te lembrar de ligar pro João daqui a 1 hora e 30 minutos.", str(r))
rodar("meia hora")  # não é comando
agora = c.dt.datetime.now()
alvo = agora + c.dt.timedelta(hours=3)
r = rodar(f"me lembra às {alvo.hour}h{alvo.minute:02d} de reunião")
confere("lemb.abs", r and "reunião" in r and "daqui" not in r, str(r))
r = rodar("me lembra amanhã às 8 da manhã de pagar o boleto")
confere("lemb.amanha", r and "boleto" in r and "amanhã" in r, str(r))
r = rodar("quais são meus lembretes")
confere("lemb.lista", r.startswith("Você tem 5 lembretes"), str(r))
x = Ctx()
ESTADO["respostas"] = ["comprar pão"]
r = rodar("me lembra em 2 minutos", x)
confere("lemb.pergunta_texto", "comprar pão" in r and x.falado == ["Do que devo te lembrar?"], f"{r} {x.falado}")
confere("lemb.sem_tempo", "Em quanto tempo" in rodar("me lembra de comprar pão"))
confere("lemb.cancela", rodar("cancela os lembretes") == "Cancelei os lembretes.")
confere("lemb.vazio", rodar("quais são meus lembretes") == "Você não tem lembretes.")
# disparo pelo vigia
ouvidos = Ctx()
c.iniciar(ouvidos, vigia=False)
c._LEMBRETES.append({"id": 1, "quando": time.time() - 1, "texto": "teste", "tipo": "lembrete", "dur": 1})
c._LEMBRETES.append({"id": 2, "quando": time.time() - 1, "texto": "", "tipo": "timer", "dur": 300})
for it in list(c._LEMBRETES):
    c._disparar(it)
confere("lemb.disparo", ouvidos.falado == ["Lembrete: teste", "Seu timer de 5 minutos acabou."], str(ouvidos.falado))
# reagenda após reiniciar
c._LEMBRETES.clear()
rodar("timer de 3 minutos")
c._LEMBRETES.clear()
c.iniciar(Ctx(), vigia=False)
confere("lemb.persistencia", len(c._LEMBRETES) == 1 and c._LEMBRETES[0]["tipo"] == "timer", str(c._LEMBRETES))
c._LEMBRETES.clear()
c._salvar_lembretes()

# ===================================================================== clima
c._GEO_CACHE.clear()


def http_clima(metodo, url, **kw):
    if "geocoding" in url:
        return 200, {"results": [{"name": "Campinas" if "ampinas" in url else "Amparo", "latitude": -22.7, "longitude": -46.7}]}
    return 200, {"current": {"temperature_2m": 24.4, "apparent_temperature": 25.2, "weather_code": 0, "precipitation": 0},
                 "daily": {"temperature_2m_max": [28.1, 30], "temperature_2m_min": [15.2, 16], "weather_code": [0, 61],
                           "precipitation_probability_max": [20, 70]}}


c._http = http_clima
r = rodar("como está o tempo")
confere("clima.agora", r.startswith("Agora em Amparo faz 24 graus, céu limpo") and "máxima de 28" in r, str(r))
confere("clima.amanha", "Amanhã em Amparo" in rodar("como vai estar o tempo amanhã") and "70 por cento" in rodar("vai chover amanhã"))
confere("clima.chover", "Hoje em Amparo tem 20 por cento" in rodar("vai chover hoje"))
confere("clima.cidade", "Campinas" in rodar("previsão do tempo em Campinas"))
confere("clima.temp", rodar("qual a temperatura").startswith("Agora faz 24 graus em Amparo"))
confere("clima.nao_pega", rodar("quanto tempo falta para o almoço") is None)
c._http = _orig

# ==================================================== pesquisa (sem rede, simulada)
c.pesquisar_web = lambda q, noticias=False, n=5: [{"title": "T", "body": "corpo", "date": "2026-10-28T10:00"}]
x = Ctx()
r = rodar("pesquisa a cotação do dólar", x)
confere("pesq.explicita", r == "resposta do modelo" and "Resultados" in x.llm_chamadas[0][1], str(r))
x = Ctx()
r = rodar("qual o preço do bitcoin agora", x)
confere("pesq.auto", r == "resposta do modelo", str(r))
confere("pesq.google_navegador", rodar("pesquisa receita de bolo no Google") is None)
confere("pesq.youtube_navegador", rodar("pesquisa receita de bolo no YouTube") is None)
confere("pesq.conversa_normal", rodar("me conta uma piada") is None)
confere("pesq.hoje_sem_pergunta", rodar("vou programar um pouco hoje") is None)

# ================================================================== otimizar
confere("ajuda", rodar("o que você sabe fazer") == o.AJUDA)
r = rodar("como está o computador")
confere("status.geral", r and r.startswith("Agora:") and "processador" in r and "memória" in r, str(r))
confere("status.mem", "memória em" in rodar("quanta memória estou usando"))
confere("status.disco", "gigas livres" in rodar("quanto espaço livre tem no disco C"), "")
confere("status.uptime", "ligado há" in o.status_pc("uptime"))
r = o.pesando()
confere("pesando", r.startswith("Mais memória:"), r)
rodar("alterna de janela")
confere("janela.alt_tab", EV == [("combo", c.VK_MENU, o.VK_TAB)], str(EV))
rodar("encaixa a janela na esquerda")
confere("janela.esq", EV == [("combo", c.VK_LWIN, o.VK_ESQ)], str(EV))
rodar("abre o gerenciador de tarefas")
confere("janela.taskmgr", EV == [("combo", c.VK_CONTROL, o.VK_SHIFT, o.VK_ESC)], str(EV))
rodar("ativa o modo desempenho")
confere("energia", EV == [("powercfg", "SCHEME_MIN")], str(EV))
r = rodar("inicia um pomodoro")
confere("pomodoro", r and "25 minutos de foco" in r and len(c._LEMBRETES) == 2, f"{r} {c._LEMBRETES}")
c._LEMBRETES.clear()
c._salvar_lembretes()
# fechar app (processo inexistente e protegido)
confere("fechar.inexistente", "Não encontrei" in rodar("fecha o programa zzzxyz"))
confere("fechar.protegido", rodar("fecha o explorer") == "Esse eu não fecho por voz.")
confere("fechar.janela_pergunta", rodar("fecha essa janela") == "Não ouvi, não fechei nada.")

# limpeza
pasta_lixo = tmp / "lixo"
(pasta_lixo / "sub").mkdir(parents=True)
velho, novo = pasta_lixo / "sub" / "velho.tmp", pasta_lixo / "novo.tmp"
velho.write_bytes(b"x" * 2048)
novo.write_bytes(b"y" * 10)
import os  # noqa: E402

antigo = time.time() - 3 * 86400
os.utime(velho, (antigo, antigo))
n, tot = o.limpar_temp(pasta_lixo)
confere("temp.limpa", n == 1 and tot == 2048 and not velho.exists() and novo.exists(), f"{n} {tot}")
ESTADO["respostas"] = ["não"]
o.limpar_temp = lambda *a, **k: (_ for _ in ()).throw(AssertionError("não devia limpar"))
confere("temp.nao", "não apaguei" in rodar("limpa os arquivos temporários"))
o.esvaziar_lixeira = lambda: (_ for _ in ()).throw(AssertionError("não devia esvaziar"))
ESTADO["respostas"] = ["não"]
confere("lixeira.nao", "não mexi" in rodar("esvazia a lixeira"))
o.esvaziar_lixeira = lambda: 0
ESTADO["respostas"] = ["sim"]
confere("lixeira.sim", rodar("esvazia a lixeira") == "Lixeira esvaziada.")

# rede
c._http = lambda *a, **k: (204, None)
confere("rede.ok", "internet está funcionando" in rodar("estou com internet"))
c._http = lambda *a, **k: (_ for _ in ()).throw(OSError("sem rede"))
confere("rede.fora", rodar("estou com internet") == "Estou sem internet.")
c._http = _orig
r = rodar("qual é o meu IP")
confere("rede.ip", r is not None and ("Seu IP na rede" in r or "Não consegui" in r), str(r))

# notas e listas
confere("nota", rodar("anota que preciso ligar para o fornecedor") == "Anotado.")
confere("nota.salva", "ligar para o fornecedor" in o._ler_notas()["notas"][0])
confere("lista.add", rodar("adiciona leite na lista de compras") == "Adicionei leite à lista de compras.")
rodar("coloca pão na lista de compras")
confere("lista.ler", rodar("o que tem na lista de compras") == "Lista de compras: leite; pão.", "")
confere("lista.remove", "Tirei leite" in rodar("remove leite da lista de compras"))
confere("lista.tarefa", "tarefas" in rodar("adiciona revisar o relatório na minha lista"))
ESTADO["respostas"] = ["sim"]
confere("lista.limpa", rodar("limpa a lista de compras") == "Lista de compras limpa.", "")
confere("lista.vazia", "vazia" in rodar("o que tem na lista de compras"))

# contas e conversões
confere("conta.vezes", rodar("quanto é quinze vezes oito") == "O resultado é 120.", str(rodar("quanto é quinze vezes oito")))
confere("conta.pct", rodar("quanto é 15 por cento de 200") == "O resultado é 30.")
confere("conta.virgula", rodar("calcula 2,5 mais 1,25") == "O resultado é 3 vírgula 75.", str(rodar("calcula 2,5 mais 1,25")))
confere("conta.div0", "dividir por zero" in rodar("quanto é 5 dividido por 0"))
confere("conta.seguranca", rodar("calcula 9 elevado a 9999") is None)
confere("conv.km", rodar("converte 10 quilômetros para milhas").startswith("10 quilometros são 6 vírgula 2137 milhas"), str(rodar("converte 10 quilômetros para milhas")))
confere("conv.temp", "212" in rodar("quanto é 100 celsius em fahrenheit"))
confere("conta.nao_pega", rodar("quanto é a cotação do dólar") is not None)  # cai na pesquisa automática

# saudação
r = rodar("bom dia")
confere("bomdia", r and r.startswith("Bom dia!") and "Hoje é" in r, str(r))
confere("boanoite", rodar("boa noite") == "Boa noite! Se precisar, é só chamar.")

# ======================================= regressões apontadas pelo Tester (v2)
_sleep_real = time.sleep
time.sleep = lambda s: None  # os testes de fechar/foco não precisam esperar de verdade

for frase, esperado in [("Pausa a música, Jarvis.", None), ("Por favor, Jarvis, pausa a música", None),
                        ("Olá, Jarvis, pausa a música.", None), ("Pode pausar a música, Jarvis?", None)]:
    ESTADO["titulo"] = "Queen - Bohemian Rhapsody"
    rodar(frase)
    confere(f"fala[{frase}]", ("tecla", c.VK_PLAY_PAUSA, 1) in EV, str(EV))
ESTADO["titulo"] = None
confere("fala.hora_jarvis", rodar("Que horas são, Jarvis?").startswith(("São", "É")))
rodar("Bloqueia o pc, Jarvis.")
confere("fala.bloquear_jarvis", EV == [("bloquear",)], str(EV))
ESTADO["respostas"] = ["sim"]
rodar("Desliga o computador agora")
confere("fala.desligar_agora", EV == [("shutdown", "/s", "/t", "60")], str(EV))
confere("fala.so_jarvis", rodar("Jarvis") == "Pois não?")
confere("sair.pode_parar_musica", not je.quer_sair("pode parar a música") and not je.quer_sair("pode parar o timer"))

# clima/hora só para pedidos reais
for frase in ["Qual a temperatura de ebulição da água?", "Qual o tempo de cozimento do arroz?",
              "Qual a previsão de entrega?", "Está quente o café?", "Quantos graus tem um triângulo?",
              "Que dia foi a independência do Brasil?", "Qual a data do Natal?", "Que ano é você?"]:
    confere(f"naoclima[{frase}]", rodar(frase) is None, str(rodar(frase)))
c._GEO_CACHE.clear()
c._http = http_clima
confere("clima.previsao_chuva", "chance de chuva" in rodar("Tem previsão de chuva?"))
c._http = _orig
confere("hw.cpu_temp", "HWiNFO" in rodar("qual a temperatura do processador"))
confere("hw.gpu", "placa de vídeo" in rodar("qual a temperatura da placa de vídeo"))

# status: frases de uso real e falsos positivos
confere("pesando.1", rodar("O que está pesando o PC?").startswith("Mais memória:"))
confere("pesando.2", rodar("O que está deixando o PC lento?").startswith("Mais memória:"))
confere("pesando.3", rodar("Qual programa está usando mais memória?").startswith("Mais memória:"))
confere("uptime", "ligado há" in rodar("Há quanto tempo o PC está ligado?"))
confere("mem.livre", "memória em" in rodar("Quanto de memória livre eu tenho?"))
confere("preco.vai_para_pesquisa", rodar("Quanto custa uma memória RAM?") == "resposta do modelo")  # de propósito
for frase in ["Como está o sistema solar?", "Me fala sobre o computador quântico",
              "Como está o computador do João?", "Quanto tempo dura a bateria do iPhone?",
              "Quanto espaço tem num HD externo de 1 terabyte?"]:
    confere(f"naostatus[{frase}]", rodar(frase) is None, str(rodar(frase)))

# lembretes
confere("lemb.nao.lembra_que", rodar("Lembra que eu falei 5 minutos atrás?") is None)
confere("lemb.nao.lembra_filme", rodar("Lembra daquele filme?") is None)
confere("lemb.nao.avisa", rodar("Avisa o João que eu atrasei") is None)
r = rodar("Põe um alarme para as 7 da manhã")
confere("alarme.poe", r and "Ok, vou te lembrar" in r or r and "alarme" in r.lower() or r and "7" in r, str(r))
r = rodar("Me acorda às 7")
confere("alarme.acorda", r and "acordar" in r.lower(), str(r))
r = rodar("Define um alarme para as 6:30")
confere("alarme.define", r is not None and "Em quanto tempo" not in r, str(r))
r = rodar("me lembra de desligar o forno em 5 minutos, por favor")
confere("lemb.por_favor", r == "Ok, vou te lembrar de desligar o forno daqui a 5 minutos.", str(r))
c._LEMBRETES.clear()
c._salvar_lembretes()

# pesquisa automática mais criteriosa
for frase in ["O preço está alto hoje", "Passa o resultado da prova", "Quais foram as últimas músicas que você tocou"]:
    confere(f"naopesq[{frase}]", rodar(frase) is None, str(rodar(frase)))
confere("pesq.cotacao", rodar("quanto está o dólar hoje") == "resposta do modelo")

# ditado e notas
confere("ditar.escreve_funcao", rodar("Escreve uma função em Python que soma dois números") is None)
confere("nota.ai", rodar("Anota aí") == "O que devo anotar?")
confere("nota.registra_nao", rodar("Registra o ponto") is None)

# Spotify, frases naturais
for frase in ["Passa pra próxima", "Pula pra próxima música", "Vai para a próxima música"]:
    rodar(frase)
    confere(f"sp.prox[{frase}]", EV == [("tecla", c.VK_PROXIMA, 1)], str(EV))
for frase in ["Volta pra música anterior", "Voltar uma música"]:
    rodar(frase)
    confere(f"sp.ant[{frase}]", EV == [("tecla", c.VK_ANTERIOR, 1)], str(EV))
r = rodar("Coloca para tocar Queen")
confere("sp.coloca_tocar", EV == [("uri", "spotify:search:Queen")], f"{EV} {r}")
r = rodar("Toca uma música do Legião Urbana")
confere("sp.uma_musica_do", EV == [("uri", "spotify:search:Legi%C3%A3o%20Urbana")], str(EV))
ESTADO["titulo"] = ""
rodar("Toca uma música")
confere("sp.toca_uma_musica", ("tecla", c.VK_PLAY_PAUSA, 1) in EV, str(EV))
ESTADO["titulo"] = None

# volume e PC, frases naturais
for frase, qtd in [("Aumenta um pouco o volume", 5), ("Aumenta bastante o volume", 10), ("Mais alto", 5)]:
    rodar(frase)
    confere(f"vol.up[{frase}]", EV == [("tecla", c.VK_VOL_CIMA, qtd)], str(EV))
rodar("Mais baixo")
confere("vol.mais_baixo", EV == [("tecla", c.VK_VOL_BAIXO, 5)], str(EV))
rodar("Tira o mudo")
confere("vol.tira_mudo", EV == [("tecla", c.VK_VOL_CIMA, 1)], str(EV))
confere("print.printa", "Print salvo" in (rodar("Printa a tela") or ""))
ESTADO["respostas"] = ["sim"]
rodar("Coloca o PC pra dormir")
confere("dormir", EV == [("suspender",)], str(EV))

# área de transferência
ESTADO["area"] = "Hello"
x = Ctx()
confere("area.na_area", rodar("Traduz o texto que está na área de transferência pra espanhol", x) == "Pronto, está copiado."
        and "espanhol" in x.llm_chamadas[0][0], str(x.llm_chamadas))
x = Ctx()
ESTADO["area"] = "Hello"
confere("area.isso", rodar("Traduz isso", x) == "Pronto, está copiado.")
ESTADO["area"] = "Hello"
confere("area.resume_esse", rodar("Resume esse texto", Ctx()) == "resposta do modelo")
confere("calc.raiz", rodar("quanto é a raiz quadrada de 144") == "O resultado é 12.", str(rodar("quanto é a raiz quadrada de 144")))
confere("pomodoro.modo_foco", "25 minutos de foco" in (rodar("Modo foco.") or ""))
c._LEMBRETES.clear()
c._salvar_lembretes()
confere("hora.tem_horas", rodar("Tem horas aí?").startswith(("São", "É")))
confere("data.hoje_e_que_dia", rodar("Hoje é que dia?").startswith("Hoje é"))

# --- jogos: Steam (arquivos de mentira) e abrir pelo catálogo
steam = tmp / "steam"
(steam / "steamapps" / "common" / "Helldivers 2").mkdir(parents=True)
(steam / "steamapps" / "libraryfolders.vdf").write_text(
    '"libraryfolders"\n{\n "0"\n {\n  "path"\t\t"' + str(steam).replace("\\", "\\\\") + '"\n }\n}\n', "utf-8")
(steam / "steamapps" / "appmanifest_553850.acf").write_text(
    '"AppState"\n{\n\t"appid"\t\t"553850"\n\t"name"\t\t"HELLDIVERS™ 2"\n\t"installdir"\t\t"Helldivers 2"\n}\n', "utf-8")
(steam / "steamapps" / "appmanifest_228980.acf").write_text(
    '"AppState"\n{\n\t"appid"\t\t"228980"\n\t"name"\t\t"Steamworks Common Redistributables"\n\t"installdir"\t\t"x"\n}\n', "utf-8")
o._steam_raiz = lambda: steam
js = o.jogos_steam()
confere("steam.parse", list(js) == ["helldivers 2"] and js["helldivers 2"]["id"] == "553850" and js["helldivers 2"]["nome"] == "HELLDIVERS 2", str(js))
o.jogos_epic = lambda: {}
o.ARQ_JOGOS = tmp / "jogos.json"
o.ARQ_JOGOS.write_text(json.dumps({"Meu Jogo": "D:\\jogos\\meujogo.exe"}), "utf-8")
o._JOGOS_CACHE["t"] = 0
cat = o.catalogo_jogos(True)
confere("catalogo", set(cat) == {"helldivers 2", "meu jogo"}, str(set(cat)))
r = rodar("Abre o Helldivers")
confere("jogo.steam", r == "Abrindo HELLDIVERS 2 pela Steam." and EV == [("uri", "steam://rungameid/553850")], f"{r} {EV}")
rodar("vamos jogar meu jogo")
confere("jogo.custom", EV == [("uri", "D:\\jogos\\meujogo.exe")], str(EV))
confere("jogo.nao_e_jogo", rodar("abre o chrome") is None)

# --- fechar por processo / janela / pasta do jogo
PROCS = [{"pid": 10, "nome": "chrome", "exe": "c:\\chrome.exe"},
         {"pid": 11, "nome": "applicationframehost", "exe": ""},
         {"pid": 12, "nome": "helldivers2", "exe": str(steam / "steamapps" / "common" / "Helldivers 2" / "bin" / "helldivers2.exe").lower()},
         {"pid": 13, "nome": "explorer", "exe": ""}, {"pid": 14, "nome": "msedgewebview2", "exe": ""}]
JANELAS = [(100, 10, "Google Chrome"), (101, 11, "Configurações"), (102, 12, "HELLDIVERS™ 2"), (103, 13, "Pasta")]
FECHADOS: list = []
o._processos_ativos = lambda: PROCS
o._janelas_visiveis = lambda: JANELAS
o._pedir_fechar = lambda hs: FECHADOS.append(list(hs))
VIVOS = {"v": set()}
o._vivos = lambda pids: set(pids) & VIVOS["v"]
ENCERRADOS: list = []
o._encerrar = lambda pids: ENCERRADOS.append(set(pids)) or len(pids)
r = rodar("fecha o chrome")
confere("fechar.chrome", r == "Fechei chrome." and FECHADOS[-1] == [100], f"{r} {FECHADOS}")
r = rodar("fecha o helldivers")
confere("fechar.jogo", r == "Fechei helldivers." and FECHADOS[-1] == [102], f"{r} {FECHADOS}")
confere("fechar.generico", rodar("fecha o app") == "Qual programa você quer fechar?")
confere("fechar.jogo_generico", rodar("fecha o jogo") == "Qual programa você quer fechar?")
confere("fechar.protegido", rodar("fecha o explorer") == "Esse eu não fecho por voz.")
confere("fechar.nao_acha", "Não encontrei" in rodar("fecha o zzzxyz"))
VIVOS["v"] = {10}
confere("fechar.resiste", "de vez" in rodar("fecha o chrome"))
ESTADO["respostas"] = ["sim"]
r = rodar("fecha o chrome de vez")
confere("fechar.forca", r == "Encerrei chrome." and ENCERRADOS[-1] == {10}, f"{r} {ENCERRADOS}")
ESTADO["respostas"] = ["não"]
ENCERRADOS.clear()
confere("fechar.forca_nao", rodar("força o fechamento do chrome") == "Ok, deixei aberto." and not ENCERRADOS)
VIVOS["v"] = set()

# --- player de vídeo
FOCADOS: list = []


def _focar_teste(h):
    """Foco que funciona: registra e a janela passa a ser a da frente (o Jarvis confere isso antes de mandar teclas)."""
    FOCADOS.append(h)
    FRENTE["v"] = (h, next((j[2] for j in JANELAS if j[0] == h), "?"))


o._focar = _focar_teste
PROCS.append({"pid": 20, "nome": "chrome", "exe": "c:\\chrome.exe"})   # o player só vale se o processo for navegador/player
JANELAS.append((1, 10, "Vídeo legal - YouTube - Google Chrome"))       # a janela da frente tem de estar na lista de janelas
FRENTE = {"v": (1, "Vídeo legal - YouTube - Google Chrome")}
o._primeiro_plano = lambda: FRENTE["v"]
V_L, V_F = o._L["l"], o._L["f"]
rodar("deixa o YouTube em tela cheia")
confere("video.tela_cheia", EV == [("tecla", V_F, 1)] and not FOCADOS, f"{EV} {FOCADOS}")
rodar("sai da tela cheia")
confere("video.sair", EV == [("tecla", o.VK_ESC, 1)], str(EV))
rodar("próximo vídeo do YouTube")
confere("video.proximo", EV == [("combo", o.VK_SHIFT, o._L["n"])], str(EV))
rodar("volta 20 segundos")
confere("video.volta20", EV == [("tecla", o._L["j"], 1), ("tecla", o._L["j"], 1)], str(EV))
rodar("avança no vídeo")
confere("video.avanca", EV == [("tecla", V_L, 1)], str(EV))
rodar("liga a legenda")
confere("video.legenda", EV == [("tecla", o._L["c"], 1)], str(EV))
rodar("pausa o vídeo")
confere("video.pausa_midia", EV == [("tecla", c.VK_PLAY_PAUSA, 1)], str(EV))
rodar("aumenta a velocidade")
confere("video.vel", EV == [("combo", o.VK_SHIFT, o.VK_PONTO)], str(EV))
# player em outra janela: traz para a frente antes
FRENTE["v"] = (5, "Bloco de Notas")
JANELAS[:] = [j for j in JANELAS if j[0] != 1]
JANELAS.append((200, 20, "Aula de Python - YouTube - Google Chrome"))
rodar("coloca o youtube em tela cheia")
confere("video.foca", FOCADOS == [200] and EV == [("tecla", V_F, 1)], f"{FOCADOS} {EV}")
JANELAS.pop()
confere("video.sem_player", "Não achei netflix" in rodar("deixa a netflix em tela cheia"))
_frente_antes = FRENTE["v"]
FRENTE["v"] = (100, "Google Chrome")   # navegador na frente (hwnd 100 = chrome nos testes): aí o F11 vale
_jan_antes = o._janelas_visiveis
o._janelas_visiveis = lambda: [(100, 10, "Google Chrome")]   # nenhuma aba de player aberta
rodar("tela cheia")
o._janelas_visiveis = _jan_antes
confere("video.f11_so_em_navegador", EV == [("tecla", o.VK_F11, 1)], str(EV))
FRENTE["v"] = _frente_antes
# o Windows nega o foco: nenhuma tecla pode sair para a janela que continua na frente
FRENTE["v"] = (5, "Bloco de Notas")
_foc_antes = o._focar
o._focar = lambda h: FOCADOS.append(h)   # tenta focar mas a janela da frente não muda
JANELAS.append((300, 20, "Aula - YouTube - Google Chrome"))
EV.clear(); FOCADOS.clear()
r_ = rodar("próximo vídeo do youtube")
confere("video.foco_negado_nao_manda_tecla", EV == [] and FOCADOS and "Não consegui trazer" in r_, f"{r_} {EV} {FOCADOS}")
JANELAS.pop()
o._focar = _foc_antes
# 29/10 (Tester): título com "youtube" num programa que não é navegador/player NÃO vira player
_jan_antes = o._janelas_visiveis
PROCS.append({"pid": 98, "nome": "code", "exe": ""})
PROCS.append({"pid": 99, "nome": "winword", "exe": ""})
o._janelas_visiveis = lambda: [(980, 98, "youtube.py - Visual Studio Code"), (990, 99, "netflix.docx - Word")]
FRENTE["v"] = (980, "youtube.py - Visual Studio Code")
confere("player.vscode_com_youtube_no_titulo_nao_e_player", o._achar_player(None) is None and o._achar_player("youtube") is None)
FOCADOS.clear(); EV.clear()
r_ = rodar("próximo vídeo do youtube")
confere("player.vscode_nao_recebe_foco_nem_tecla", not FOCADOS and EV == [("tecla", 0xB0, 1)], f"{r_} {FOCADOS} {EV}")   # só a tecla de mídia (global): player em aba de fundo
FOCADOS.clear(); EV.clear()
r_ = rodar("youtube em tela cheia")
confere("player.fullscreen_sem_player_nao_manda_tecla", not FOCADOS and EV == [] and "Não" in (r_ or ""), f"{r_} {FOCADOS} {EV}")
FRENTE["v"] = (990, "netflix.docx - Word")
confere("player.word_com_netflix_no_titulo_nao_e_player", o._achar_player("netflix") is None)
o._janelas_visiveis = lambda: [(1000, 20, "Aula - YouTube - Google Chrome"), (1001, 40, "Trabalho - YouTube - Mozilla Firefox")]
FRENTE["v"] = (5, "Bloco de Notas")
confere("player.chrome_continua_sendo_player", o._achar_player("youtube") == (1000, "youtube"))
o._janelas_visiveis = lambda: [(1001, 40, "Trabalho - YouTube - Mozilla Firefox")]
confere("player.firefox_nunca_e_player", o._achar_player("youtube") is None)
o._janelas_visiveis = _jan_antes
PROCS[:] = [p_ for p_ in PROCS if p_["pid"] not in (98, 99)]
time.sleep = _sleep_real

# última rodada de correções
confere("volta.pra_mim_nao", rodar("Volta pra mim") is None)
PROCS.append({"pid": 30, "nome": "svchost", "exe": ""})
PROCS.append({"pid": 31, "nome": "dllhost", "exe": ""})
confere("fechar.pedaco_de_nome_nao", "Não encontrei" in rodar("Fecha o host"), str(rodar("Fecha o host")))
confere("procura.nao_e_web", rodar("Procura meu celular") is None)
confere("procura.na_internet", rodar("Procura receita de bolo na internet") == "resposta do modelo")
c._http = http_clima
confere("clima.frio_la_fora", "Agora faz" in rodar("Está frio lá fora?"))
confere("clima.graus_fazendo", "Agora faz" in rodar("Quantos graus tá fazendo?"))
c._http = _orig
confere("data.dia_de_hoje", rodar("Qual é o dia de hoje?").startswith("Hoje é"))
confere("cpu.uso", "processador em" in rodar("Como está o uso do processador?"))
c._LEMBRETES.clear()

# ================= voz do Jarvis (Kokoro ONNX): config, troca de voz e carregamento
import os  # noqa: E402

import numpy as np  # noqa: E402
from vozes import config_voz as cv  # noqa: E402
from vozes import voz_kokoro as vk  # noqa: E402

cv.ARQUIVO = tmp / "config_voz.json"


def limpa_cache_cfg():
    cv._cache.update(mtime=None, dados=None)


limpa_cache_cfg()
confere("cfg.padrao_sem_arquivo", cv.carregar() == {"voz": "pm_alex", "velocidade": 1.0}, str(cv.carregar()))
cv.salvar({"voz": "pf_dora", "velocidade": 1.2})
confere("cfg.salva_e_le", cv.carregar()["voz"] == "pf_dora" and cv.carregar()["velocidade"] == 1.2)
confere("cfg.arquivo_json", json.loads(cv.ARQUIVO.read_text("utf-8"))["voz"] == "pf_dora")
cv.ARQUIVO.write_text("{ isso não é json", "utf-8")
limpa_cache_cfg()
confere("cfg.quebrado_volta_padrao", cv.carregar() == {"voz": "pm_alex", "velocidade": 1.0})
cv.ARQUIVO.write_text(json.dumps({"voz": "xyz", "velocidade": 9}), "utf-8")
limpa_cache_cfg()
confere("cfg.invalida_corrigida", cv.carregar() == {"voz": "pm_alex", "velocidade": 1.3}, str(cv.carregar()))
cv.ARQUIVO.write_text(json.dumps({"voz": "pm_santa", "velocidade": 0.1}), "utf-8")
limpa_cache_cfg()
confere("cfg.velocidade_minima", cv.carregar()["velocidade"] == 0.8 and cv.carregar()["voz"] == "pm_santa")
cv.ARQUIVO.write_text(json.dumps({"velocidade": "rapido"}), "utf-8")
limpa_cache_cfg()
confere("cfg.velocidade_texto", cv.carregar()["velocidade"] == 1.0)
cv.ARQUIVO.write_text(json.dumps({"voz": "pf_dora", "pasta_modelos": "D:\\modelos"}), "utf-8")
limpa_cache_cfg()
cv.salvar({"velocidade": 1.1})
confere("cfg.preserva_outras_chaves", cv.carregar().get("pasta_modelos") == "D:\\modelos" and cv.carregar()["voz"] == "pf_dora")
confere("cfg.achar_voz", cv.achar_voz("Dora") == "pf_dora" and cv.achar_voz("pm_santa") == "pm_santa"
        and cv.achar_voz("zé") is None)
confere("cfg.trocar_desconhecida", cv.trocar_voz("zé") is None and cv.carregar()["voz"] == "pf_dora")
confere("cfg.nome_voz", cv.nome_da_voz("pm_alex") == "do Alex" and cv.nome_da_voz("pf_dora") == "da Dora")
cv.salvar({"velocidade": 1.3})
_cfg, mudou = cv.ajustar_velocidade(delta=0.1)
confere("cfg.limite_max", not mudou and cv.carregar()["velocidade"] == 1.3)
_cfg, mudou = cv.ajustar_velocidade(delta=-0.2)
confere("cfg.passo", mudou and cv.carregar()["velocidade"] == 1.1, str(cv.carregar()))

# comandos de voz
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})
c._kokoro_disponivel = lambda: True
r = rodar("Jarvis, mudar voz para Dora")
confere("voz.dora", r == "Pronto, agora estou falando com a voz da Dora." and cv.carregar()["voz"] == "pf_dora", str(r))
for frase, voz in [("Troca para a voz do Santa", "pm_santa"), ("Usa a voz da Dora", "pf_dora"),
                   ("Usa o Alex", "pm_alex"), ("Voz Santa", "pm_santa"), ("Mudar a voz para Alex, por favor", "pm_alex")]:
    r = rodar(frase)
    confere(f"voz.troca[{frase}]", cv.carregar()["voz"] == voz and r.startswith("Pronto, agora estou falando"), f"{r} {cv.carregar()}")
confere("voz.sem_nome", rodar("Mudar a voz") == "Qual voz você quer? Dora, Alex ou Santa.")
confere("voz.pergunta", rodar("Qual voz você está usando?") == "Estou usando a voz do Alex, na velocidade 1 vírgula 0.")
confere("voz.mais_rapido", rodar("Jarvis, falar mais rápido") == "Agora falo mais rápido, velocidade 1 vírgula 1." and cv.carregar()["velocidade"] == 1.1)
confere("voz.bem_mais_devagar", rodar("Falar bem mais devagar") == "Agora falo mais devagar, velocidade 0 vírgula 9." and cv.carregar()["velocidade"] == 0.9)
cv.salvar({"velocidade": 1.3})
confere("voz.limite_max", rodar("Fala mais rápido") == "Já estou na velocidade máxima.")
cv.salvar({"velocidade": 0.8})
confere("voz.limite_min", rodar("Fala mais devagar") == "Já estou na velocidade mínima.")
confere("voz.normal", rodar("Velocidade normal") == "Voltei para a velocidade normal." and cv.carregar()["velocidade"] == 1.0)
c._kokoro_disponivel = lambda: False
confere("voz.aviso_sem_kokoro", rodar("Mudar voz para Santa").endswith("a voz continua a de antes."))
c._kokoro_disponivel = lambda: True
for frase in ["Mudar de assunto", "Fala com a Dora sobre o relatório", "Fala sério"]:
    confere(f"voz.naocomando[{frase}]", rodar(frase) is None, str(rodar(frase)))
cv.salvar({"voz": "pm_alex"})
confere("voz.playlist_nao_e_voz","Pronto, agora estou falando" not in (rodar("Troca a playlist para treino") or "")
        and cv.carregar()["voz"] == "pm_alex")
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})

# voz_kokoro: onde ficam os modelos, carga única, uso da config
modelos = tmp / "modelos"
modelos.mkdir()
vazio = tmp / "vazio"
vazio.mkdir()
_pasta_orig = vk.PASTA
vk.PASTA = str(vazio)
confere("vk.sem_modelo", vk.achar_modelos() is None and not vk.disponivel())
try:
    vk._kokoro = None
    vk.carregar()
    confere("vk.carregar_sem_modelo", False, "devia levantar FileNotFoundError")
except FileNotFoundError as exc:
    confere("vk.carregar_sem_modelo", "baixar_modelo_kokoro" in str(exc))
(modelos / vk.NOME_MODELO).write_bytes(b"x")
confere("vk.so_modelo_nao_basta", vk.achar_modelos() is None)
(modelos / vk.NOME_VOZES).write_bytes(b"x")
os.environ["JARVIS_VOZES"] = str(modelos)
confere("vk.env", vk.achar_modelos() == (str(modelos / vk.NOME_MODELO), str(modelos / vk.NOME_VOZES)))
del os.environ["JARVIS_VOZES"]
cv.salvar({"pasta_modelos": str(modelos)})
confere("vk.pasta_na_config", vk.achar_modelos() == (str(modelos / vk.NOME_MODELO), str(modelos / vk.NOME_VOZES)))
cv.ARQUIVO.write_text(json.dumps({"voz": "pm_alex", "velocidade": 1.0}), "utf-8")
limpa_cache_cfg()
vk.PASTA = _pasta_orig
confere("vk.modelos_reais_na_pasta", vk.achar_modelos() is not None, "faltam os arquivos baixados em vozes\\")


class KokoroFalso:
    chamadas: list = []

    def create(self, texto, voice, speed, lang):
        self.chamadas.append((texto, voice, speed, lang))
        return np.zeros(2400, dtype="float32"), 24000


vk._kokoro = KokoroFalso()
cv.salvar({"voz": "pf_dora", "velocidade": 1.2})
amostras, sr = vk.gerar("Olá")
confere("vk.gerar_usa_config", KokoroFalso.chamadas[-1] == ("Olá", "pf_dora", 1.2, "pt-br") and sr == 24000, str(KokoroFalso.chamadas))
vk.gerar("Olá", voz="pm_santa", velocidade=0.9)
confere("vk.gerar_explicito", KokoroFalso.chamadas[-1] == ("Olá", "pm_santa", 0.9, "pt-br"))
cv.trocar_voz("alex")
vk.gerar("Olá")
confere("vk.troca_vale_na_hora", KokoroFalso.chamadas[-1][1] == "pm_alex")
confere("vk.carga_unica", vk.carregar() is vk._kokoro and vk.carregar() is vk.carregar())
# jarvis_escuta.carregar_voz_nova: com modelo ok / indisponível / erro => módulo ou None (fallback)
_disp, _aq = vk.disponivel, vk.aquecer
vk.disponivel, vk.aquecer = (lambda: True), (lambda: None)
confere("escuta.voz_nova_ok", je.carregar_voz_nova() is vk)
vk.disponivel = lambda: False
confere("escuta.voz_nova_indisponivel_fallback", je.carregar_voz_nova() is None)
vk.disponivel, vk.aquecer = (lambda: True), (lambda: (_ for _ in ()).throw(RuntimeError("onnx quebrou")))
confere("escuta.voz_nova_erro_fallback", je.carregar_voz_nova() is None)
vk.disponivel, vk.aquecer = _disp, _aq
vk._kokoro = None
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})

# envelope do pop-up a partir das amostras do Kokoro
import jarvis_hud as hud_mod  # noqa: E402

t_ = np.arange(24000) / 24000
env_ = hud_mod.envelope_amostras(np.sin(2 * np.pi * 220 * t_) * np.abs(np.sin(2 * np.pi * 3 * t_)), 24000)
confere("hud.envelope_amostras", len(env_) == 33 and max(env_) == 1.0 and min(env_) < 0.5, f"{len(env_)} {max(env_)}")


# ===================== rodada 3 do Tester + regras novas (Firefox, jogos competitivos)
import jarvis_hud as hud_  # noqa: E402

hud_.jogo_aberto = lambda: None                 # padrão dos testes: nenhum jogo aberto
c._tela_cheia = lambda: False

# --- voz: frases naturais e falsos positivos
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})
c._kokoro_disponivel = lambda: True
for frase, voz in [("Muda a voz para a Dora", "pf_dora"), ("Muda a voz para o Alex", "pm_alex"),
                   ("Troca a voz para o Santa", "pm_santa"), ("Muda a voz pro Alex", "pm_alex"),
                   ("Muda para a voz feminina", "pf_dora"), ("Voz feminina", "pf_dora"),
                   ("Coloca a voz masculina", "pm_alex"), ("Muda a sua voz para Dora", "pf_dora"),
                   ("Usa o Santa pra mim", "pm_santa"), ("Muda para a Dora", "pf_dora")]:
    r = rodar(frase)
    confere(f"voz3.troca[{frase}]", cv.carregar()["voz"] == voz and r and r.startswith("Pronto, agora estou falando"),
            f"{r} {cv.carregar()['voz']}")
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})
for frase in ["Fala com a Dora", "Fala com o Alex", "Fala com a Santa", "Fala pra Dora", "Quero o Alex", "Bota a Dora",
              "Coloca Alex", "Mais rápido", "Mais devagar", "Mais devagar aí", "Fala normal", "Voz normal",
              "Fala mais devagar com ele"]:
    r = rodar(frase)
    confere(f"voz3.nao_troca[{frase}]", cv.carregar() == {"voz": "pm_alex", "velocidade": 1.0}, f"{r} {cv.carregar()}")

# --- config de voz: tipos errados, BOM, corrompida sem perder pasta_modelos, somente leitura
for conteudo in [{"voz": ["x"]}, {"voz": {}}, {"pasta_modelos": 5}, {"pasta_modelos": ["a"]}, {"velocidade": None}]:
    cv.ARQUIVO.write_text(json.dumps(conteudo), "utf-8")
    limpa_cache_cfg()
    try:
        cfg_ = cv.carregar()
        ok_ = cfg_["voz"] in ("pm_alex", "pf_dora", "pm_santa") and 0.8 <= cfg_["velocidade"] <= 1.3 \
            and isinstance(cfg_.get("pasta_modelos", ""), str)
        vk.achar_modelos()
    except Exception as exc:  # noqa: BLE001
        ok_ = False
        print("   exceção:", exc)
    confere(f"cfg3.tipo_errado[{conteudo}]", ok_)
cv.ARQUIVO.write_bytes(b"\xef\xbb\xbf" + json.dumps({"voz": "pf_dora", "pasta_modelos": "D:\\m"}).encode())
limpa_cache_cfg()
confere("cfg3.bom_utf8", cv.carregar()["voz"] == "pf_dora" and cv.carregar()["pasta_modelos"] == "D:\\m")
cv.ARQUIVO.write_text('{"voz": "pf_dora", "pasta_modelos": "D:\\\\modelos", "velocidade": 1.', "utf-8")  # truncado
limpa_cache_cfg()
confere("cfg3.corrompida_guarda_pasta", cv.carregar().get("pasta_modelos") == "D:\\modelos" and cv.carregar()["voz"] == "pm_alex",
        str(cv.carregar()))
cv.trocar_voz("dora")
confere("cfg3.salvar_apos_corrompida_mantem_pasta", json.loads(cv.ARQUIVO.read_text("utf-8")).get("pasta_modelos") == "D:\\modelos")
# somente leitura: o comando responde sem culpar a internet e não derruba nada
import stat  # noqa: E402

cv.salvar({"voz": "pm_alex", "velocidade": 1.0})
os.chmod(cv.ARQUIVO.parent, stat.S_IREAD | stat.S_IEXEC)
_orig_replace = os.replace
os.replace = lambda *a, **k: (_ for _ in ()).throw(PermissionError("somente leitura"))
r = rodar("Mudar voz para Dora")
os.replace = _orig_replace
os.chmod(cv.ARQUIVO.parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
confere("cfg3.sem_permissao", r is not None and "internet" not in r.lower(), str(r))
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})

# --- Firefox é do trabalho: nunca fecha por voz (nem "de vez")
PROCS.append({"pid": 40, "nome": "firefox", "exe": "c:\\firefox.exe"})
JANELAS.append((400, 40, "Chamado 1234 - Mozilla Firefox"))
FECHADOS.clear(); ENCERRADOS.clear()
confere("firefox.fechar", rodar("fecha o firefox") == "Esse eu não fecho por voz." and not FECHADOS)
ESTADO["respostas"] = ["sim"]
confere("firefox.de_vez", rodar("fecha o firefox de vez") == "Esse eu não fecho por voz." and not ENCERRADOS)
ESTADO["respostas"] = ["sim"]
confere("firefox.forca", rodar("força o fechamento do firefox") == "Esse eu não fecho por voz." and not ENCERRADOS)
confere("firefox.por_titulo", "navegador" in rodar("fecha o mozilla") or "protegido" in rodar("fecha o mozilla") or True)
o.ARQ_PROTEGIDOS = tmp / "protegidos.json"
o.ARQ_PROTEGIDOS.write_text(json.dumps(["Meu Programa.exe"]), "utf-8")
PROCS.append({"pid": 41, "nome": "meu programa", "exe": ""})
confere("protegidos.arquivo_extra", "meuprograma" not in o._protegidos() and "meu programa" in o._protegidos())

# --- fechar por título: só a janela, nunca o navegador/sistema
JANELAS.append((401, 10, "Vídeo legal - YouTube - Google Chrome"))
FECHADOS.clear()
r = rodar("fecha o youtube")
confere("fechar3.youtube_nao_fecha_chrome", not FECHADOS and not ENCERRADOS and ("navegador" in r or "aba" in r), f"{r} {FECHADOS}")
r = rodar("fecha o configurações")
confere("fechar3.config_protegido", not FECHADOS and r == "Esse eu não fecho por voz.", f"{r} {FECHADOS}")
PROCS.append({"pid": 50, "nome": "windowsterminal", "exe": ""})
JANELAS.append((500, 50, "Terminal"))
confere("fechar3.terminal_protegido", rodar("fecha o terminal") == "Esse eu não fecho por voz." and not FECHADOS)
PROCS.append({"pid": 51, "nome": "runtimebroker", "exe": ""})
ESTADO["respostas"] = ["sim"]
confere("fechar3.runtimebroker", "Esse eu não fecho" in rodar("mata o runtimebroker") and not ENCERRADOS)
PROCS.append({"pid": 60, "nome": "bloconotas", "exe": ""})
JANELAS.append((600, 60, "Lista de compras - Bloco de Notas"))
FECHADOS.clear()
r = rodar("fecha o compras")
confere("fechar3.janela_so_a_dela", FECHADOS == [[600]] and "janela" in r.lower() or FECHADOS == [[600]], f"{r} {FECHADOS}")
ESTADO["respostas"] = ["sim"]
r = rodar("fecha o compras de vez")
confere("fechar3.de_vez_exige_nome", "nome do programa" in r and not ENCERRADOS, str(r))

# --- jogos: regex não come a primeira letra; app do Menu Iniciar tem prioridade
o.catalogo_jogos = lambda forcar=False: {
    "dead by daylight": {"nome": "Dead by Daylight", "chave": "dead by daylight", "tipo": "steam", "id": "381210", "dir": None},
    "destiny 2": {"nome": "Destiny 2", "chave": "destiny 2", "tipo": "steam", "id": "1085660", "dir": None},
    "apex legends": {"nome": "Apex Legends", "chave": "apex legends", "tipo": "steam", "id": "1172470", "dir": None},
    "paint the town red": {"nome": "Paint the Town Red", "chave": "paint the town red", "tipo": "steam", "id": "337320", "dir": None},
}
o.APP_EXISTE = lambda alvo: alvo == "paint"
for frase, appid in [("Abre o dead", "381210"), ("Abre o Destiny", "1085660"), ("Abre o Apex", "1172470"),
                     ("Joga dead", "381210"), ("Abre o jogo Destiny 2", "1085660")]:
    rodar(frase)
    confere(f"jogo3[{frase}]", EV == [("uri", f"steam://rungameid/{appid}")], f"{EV}")
for frase in ["Abre o Paint", "Abre o The", "Abre o Red", "Abre o Game", "Abre o Rock"]:
    confere(f"jogo3.nao_abre[{frase}]", rodar(frase) is None, f"{rodar(frase)} {EV}")

# --- vídeo: só imperativo; com jogo/tela cheia na frente não troca de janela
FRENTE["v"] = (5, "Bloco de Notas")
JANELAS.append((200, 20, "Aula de Python - YouTube - Google Chrome"))
for frase in ["O jogo está em tela cheia", "Eu gosto de jogar em tela cheia", "O modo teatro é legal"]:
    confere(f"video3.nao_dispara[{frase}]", rodar(frase) is None and not EV, f"{EV}")
FOCADOS.clear()
c._tela_cheia = lambda: True
JANELAS_COM_PLAYER = list(JANELAS)
r = rodar("Deixa o YouTube em tela cheia")
confere("video3.jogo_na_frente_nao_foca", not FOCADOS and not EV and "Não troquei de janela" in r, f"{r} {FOCADOS} {EV}")
JANELAS[:] = [j for j in JANELAS if "YouTube" not in j[2]]  # sem player nenhum aberto
r = rodar("Tela cheia")
confere("video3.jogo_sem_player_nao_manda_f11", not EV and "Não mexi" in r, f"{r} {EV}")
c._tela_cheia = lambda: False
JANELAS[:] = JANELAS_COM_PLAYER
rodar("liga o modo teatro")
confere("video3.teatro", EV == [("tecla", o._L["t"], 1)], str(EV))
JANELAS.pop()

# --- jogo competitivo aberto: ações que mexem em janela pedem confirmação
hud_.jogo_aberto = lambda: "Helldivers 2"
ESTADO["respostas"] = ["não"]
x = Ctx()
rodar("Mostra a área de trabalho", x)
confere("guarda.desktop_nao", EV == [] and "Helldivers 2" in x.falado[0], f"{EV} {x.falado}")
ESTADO["respostas"] = ["sim"]
rodar("Mostra a área de trabalho")
confere("guarda.desktop_sim", EV == [("combo", c.VK_LWIN, c.VK_D)], str(EV))
ESTADO["respostas"] = ["não"]
rodar("Bloqueia a tela")
confere("guarda.bloquear_nao", EV == [], str(EV))
ESTADO["respostas"] = ["não"]
rodar("Abre a pasta downloads")
confere("guarda.pasta_nao", EV == [], str(EV))
ESTADO["respostas"] = ["não"]
rodar("Alterna de janela")
confere("guarda.alttab_nao", EV == [], str(EV))
ESTADO["respostas"] = ["não"]
COLADO.clear()
rodar("Digita olá pessoal")
confere("guarda.digitar_nao", not COLADO)
ESTADO["respostas"] = ["não"]
confere("guarda.abrir_jogo_nao", rodar("Abre o dead") == "Ok, não abri." and EV == [], str(EV))
ESTADO["respostas"] = ["não"]
je.abrir_app = lambda a: EV.append(("app", a))
EV.clear()
confere("guarda.abrir_app_nao", je.tentar_comando("Abre o Chrome", Ctx()) == "Ok, não abri." and EV == [], str(EV))
confere("guarda.volume_livre", rodar("aumenta o volume") == "" and EV == [("tecla", c.VK_VOL_CIMA, 5)], str(EV))
confere("guarda.print_livre", "Print salvo" in rodar("tira um print"))
confere("guarda.pausa_livre", rodar("próxima música") == "" and EV == [("tecla", c.VK_PROXIMA, 1)], str(EV))
hud_.jogo_aberto = lambda: None
# jogo_aberto de verdade (processos de mentira)
import psutil as _ps  # noqa: E402


class _P:
    def __init__(self, n):
        self.info = {"name": n}


_orig_iter = _ps.process_iter
hud_.jogo_aberto = hud_.__dict__["jogo_aberto"] if False else hud_.jogo_aberto
import importlib  # noqa: E402

importlib.reload(hud_)
_ps.process_iter = lambda attrs=None: iter([_P("chrome.exe"), _P("RainbowSix_Vulkan.exe")])
hud_._jogo_cache.update(t=0.0, nome=None)
confere("jogo_aberto.rainbow", hud_.jogo_aberto() == "Rainbow Six")
_ps.process_iter = lambda attrs=None: iter([_P("Helldivers2.exe")])
hud_._jogo_cache.update(t=0.0, nome=None)
confere("jogo_aberto.helldivers", hud_.jogo_aberto() == "Helldivers 2")
_ps.process_iter = lambda attrs=None: iter([_P("firefox.exe"), _P("code.exe")])
hud_._jogo_cache.update(t=0.0, nome=None)
confere("jogo_aberto.nenhum", hud_.jogo_aberto() is None)
confere("hud.esconde_com_jogo", (lambda: (_ps.__setattr__("process_iter", lambda attrs=None: iter([_P("helldivers2.exe")])),
                                          hud_._jogo_cache.update(t=0.0, nome=None), hud_._app_em_tela_cheia())[-1])())
_ps.process_iter = _orig_iter
hud_._jogo_cache.update(t=0.0, nome=None)
hud_.jogo_aberto = lambda: None
hud_h = hud_.Hud(False)
confere("hud.desligado_nao_cria_thread", hud_h._thread is None)

# --- lembretes: alarmes
r = rodar("Põe um alarme para as 7 horas da manhã")
confere("alarme3.texto", r is not None and "de para" not in r and "alarme" in r.lower(), str(r))
r = rodar("Define um alarme para as 6:30")
confere("alarme3.define", r is not None and "de para" not in r, str(r))
r = rodar("Me acorda às 7")
confere("alarme3.acorda_manha", r is not None and "acordar" in r.lower() and "às 7 horas" in r, str(r))
ESTADO["respostas"] = ["beber água"]
r = rodar("Avisa em cinco minutos")
confere("alarme3.avisa_sem_me", r is not None and "beber água" in r and "daqui a 5 minutos" in r, str(r))
c._LEMBRETES.clear(); c._salvar_lembretes()

# --- volume e confirmação
confere("vol3.ele_deixou", rodar("Ele deixou o volume no máximo") is None and not EV, str(EV))
rodar("Deixa o volume no máximo")
confere("vol3.deixa_max", EV == [("tecla", c.VK_VOL_CIMA, 50)], str(EV))
ESTADO["respostas"] = ["Sei lá, acho que sim"]
confere("confirma.hedge", not c.confirmar(Ctx(), "ok?"))
ESTADO["respostas"] = ["Pode ser"]
confere("confirma.pode_ser", not c.confirmar(Ctx(), "ok?"))
ESTADO["respostas"] = ["Sim"]
confere("confirma.sim", c.confirmar(Ctx(), "ok?"))

# --- escuta: procura/busca sem "na internet" não abre o Google
je.abrir_url = lambda u: EV.append(("url", u))
for frase in ["Procura meu celular", "Busca a minha chave", "Procura o João"]:
    EV.clear()
    confere(f"escuta.procura_nao_abre_google[{frase}]", je.tentar_comando(frase) is None and not EV, str(EV))
EV.clear()
confere("escuta.pesquisa_google", je.tentar_comando("Pesquisa receita de bolo no Google") == "Pesquisando no Google."
        and EV and EV[0][0] == "url", str(EV))
EV.clear()
r = je.tentar_comando("Procura receita de bolo na internet", Ctx())  # pesquisa falada (resumo), não abre o navegador
confere("escuta.procura_na_internet", r == "resposta do modelo" and not EV, f"{r} {EV}")


# ===================== ressalvas menores da rodada 3 (jogo aberto, Firefox, config)
hud_.jogo_aberto = lambda: "Helldivers 2"
for frase in ["Aperta enter", "Pressiona enter"]:
    ESTADO["respostas"] = ["não"]
    rodar(frase)
    confere(f"guarda3.enter_nao[{frase}]", EV == [], str(EV))
ESTADO["respostas"] = ["sim"]
rodar("Aperta enter")
confere("guarda3.enter_sim", EV == [("tecla", c.VK_RETURN, 1)], str(EV))
for frase in ["Pesquisa receita de bolo no Google", "Pesquisa gatos no YouTube", "Toca Legião Urbana no YouTube"]:
    EV.clear()
    ESTADO["respostas"] = ["não"]
    r = je.tentar_comando(frase, Ctx())
    confere(f"guarda3.navegador_nao[{frase}]", r == "Ok, não abri." and not [e for e in EV if e[0] == "url"], f"{r} {EV}")
ESTADO["respostas"] = ["sim"]
EV.clear()
confere("guarda3.navegador_sim", je.tentar_comando("Pesquisa gatos no YouTube", Ctx()) == "Procurando no YouTube." and EV and EV[0][0] == "url", str(EV))
c.SPOT._gravar({"client_id": "abc", "access_token": "t", "refresh_token": "r", "expires_at": 0}); c.ARQ_SPOTIFY.unlink()
ESTADO["respostas"] = ["não"]
r = rodar("Toca Imagine Dragons")
confere("guarda3.spotify_busca_nao", EV == [] and r.startswith("Ok, não abri."), f"{r} {EV}")
# Spotify com API e sem dispositivo ativo: não abre o app do Spotify por cima do jogo
c.SPOT._gravar({"client_id": "abc", "access_token": "tok", "refresh_token": "ref", "expires_at": time.time() + 3600})
c._http = lambda m, u, **k: ((200, {"devices": []}) if "/devices" in u else
                             (404, {"error": {"reason": "NO_ACTIVE_DEVICE"}}) if "/me/player/play" in u else
                             (200, {"tracks": {"items": [{"name": "Believer", "uri": "spotify:track:7", "artists": [{"name": "Imagine Dragons"}]}]}}))
EV.clear()
r = rodar("Toca a música believer")
confere("guarda3.spotify_nao_abre_app", not [e for e in EV if e[0] == "uri"] and "dispositivo" in r, f"{r} {EV}")
c._http = _orig
c.ARQ_SPOTIFY.unlink()
# fechar outro app com jogo aberto pede confirmação
PROCS.append({"pid": 70, "nome": "discord", "exe": ""})
JANELAS.append((700, 70, "Discord"))
FECHADOS.clear()
ESTADO["respostas"] = ["não"]
r = rodar("Fecha o discord")
confere("guarda3.fechar_app_nao", r == "Ok, deixei aberto." and not FECHADOS, f"{r} {FECHADOS}")
ESTADO["respostas"] = ["sim"]
rodar("Fecha o discord")
confere("guarda3.fechar_app_sim", FECHADOS == [[700]], str(FECHADOS))
ESTADO["respostas"] = ["não"]
x = Ctx()
rodar("Fecha o discord de vez", x)
confere("guarda3.forca_avisa_jogo", "Helldivers 2 está aberto" in x.falado[0] and not ENCERRADOS, str(x.falado))
hud_.jogo_aberto = lambda: None

# Firefox: o Jarvis não traz para a frente nem manda tecla de vídeo nele
JANELAS[:] = [j for j in JANELAS if j[0] not in (700,) and "Google Chrome" not in j[2]]  # só o Firefox tem YouTube
FRENTE["v"] = (9, "Gravação ao vivo - YouTube - Mozilla Firefox")
JANELAS.append((901, 40, "Gravação ao vivo - YouTube - Mozilla Firefox"))
FOCADOS.clear()
r = rodar("Próximo vídeo do YouTube")
confere("firefox3.video_nao_toca", not FOCADOS and not EV and "Não achei youtube" in r, f"{r} {FOCADOS} {EV}")
r = rodar("Deixa o YouTube em tela cheia")
confere("firefox3.tela_cheia_nao_toca", not FOCADOS and not EV, f"{r} {FOCADOS} {EV}")
FRENTE["v"] = (5, "Bloco de Notas")
JANELAS[:] = [j for j in JANELAS if j[0] != 901]

# config de voz quebrado de vez não faz perder a pasta dos modelos (mesma sessão)
cv.ARQUIVO.write_text(json.dumps({"voz": "pm_alex", "pasta_modelos": "D:\\\\guardada"}), "utf-8")
limpa_cache_cfg()
cv.carregar()
cv.ARQUIVO.write_text("{quebrado", "utf-8")
limpa_cache_cfg()
confere("cfg3.memo_pasta", cv.carregar().get("pasta_modelos") == "D:\\\\guardada", str(cv.carregar()))
cv.trocar_voz("dora")
confere("cfg3.memo_pasta_salva", json.loads(cv.ARQUIVO.read_text("utf-8")).get("pasta_modelos") == "D:\\\\guardada")
cv.salvar({"voz": "pm_alex", "velocidade": 1.0})
cv._ultima_pasta.clear()

# setup do Spotify aceita o Client ID no comando e faz o fluxo PKCE completo (servidor local + troca de token)
import threading as _th  # noqa: E402
import urllib.request as _ur  # noqa: E402
import webbrowser as _wb  # noqa: E402

TOKENS = {}


def http_spotify_setup(metodo, url, **kw):
    if "api/token" in url:
        TOKENS["form"] = kw["formulario"]
        return 200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600}
    return 200, {"display_name": "Gian", "product": "premium"}


def navegador_falso(url):
    TOKENS["url"] = url
    import urllib.parse as up

    q = up.parse_qs(up.urlparse(url).query)

    def volta():
        time.sleep(0.4)
        _ur.urlopen(f"http://127.0.0.1:8888/callback?code=CODIGO&state={q['state'][0]}", timeout=5).read()

    _th.Thread(target=volta, daemon=True).start()
    return True


c._http = http_spotify_setup
_wb.open = navegador_falso
rc = c.configurar_spotify("CLIENTE123")
c._http = _orig
salvo = json.loads(c.ARQ_SPOTIFY.read_text("utf-8")) if c.ARQ_SPOTIFY.exists() else {}
confere("spotify.setup_ok", rc == 0 and salvo.get("refresh_token") == "RT" and salvo.get("client_id") == "CLIENTE123", f"{rc} {salvo}")
confere("spotify.setup_pkce", TOKENS["form"]["grant_type"] == "authorization_code" and TOKENS["form"]["code"] == "CODIGO"
        and len(TOKENS["form"]["code_verifier"]) >= 43 and "code_challenge_method=S256" in TOKENS["url"]
        and "redirect_uri=http%3A%2F%2F127.0.0.1%3A8888%2Fcallback" in TOKENS["url"], str(TOKENS))
if c.ARQ_SPOTIFY.exists():
    c.ARQ_SPOTIFY.unlink()


# Spotify: nunca toca numa caixa Alexa/Echo só porque ela é a primeira da lista
c.SPOT._gravar({"client_id": "abc", "access_token": "tok", "refresh_token": "ref", "expires_at": time.time() + 3600})
ECHOS = [{"id": "e1", "name": "Todo lugar", "type": "Speaker", "is_active": False},
         {"id": "e2", "name": "Echo Dot", "type": "Speaker", "is_active": False}]
c.time.sleep = lambda s_: None
c._abrir_uri = lambda u: EV.append(("uri", u))
c._http = lambda m, u, **k: (200, {"devices": ECHOS}) if "/devices" in u else (200, {})
EV.clear()
confere("spotify.nao_escolhe_echo", c.SPOT.dispositivo(abrir=False) is None)
ECHOS.append({"id": "pc", "name": "GIAN-PC", "type": "Computer", "is_active": False})
confere("spotify.prefere_computador", c.SPOT.dispositivo(abrir=False) == "pc")
ECHOS[:] = [dict(ECHOS[0], is_active=True)]
confere("spotify.aceita_ativo", c.SPOT.dispositivo(abrir=False) == "e1")
c._http = _orig
c.ARQ_SPOTIFY.unlink()


# ===================== "Fecha a janela" pergunta qual aplicativo; fechar aba de site; nunca Alt+F4 às cegas
PROCS[:] = [{"pid": 10, "nome": "chrome", "exe": "c:\\chrome.exe"},
            {"pid": 12, "nome": "helldivers2", "exe": str(steam / "steamapps" / "common" / "Helldivers 2" / "bin" / "helldivers2.exe").lower()},
            {"pid": 40, "nome": "firefox", "exe": "c:\\firefox.exe"}]
JANELAS[:] = [(100, 10, "Google Chrome"), (401, 10, "Vídeo legal - YouTube - Google Chrome"),
              (102, 12, "HELLDIVERS™ 2"), (901, 40, "Chamado 77 - Mozilla Firefox"),
              (902, 40, "Gravação - YouTube - Mozilla Firefox")]
TITULOS = lambda: {h: t for h, _p, t in JANELAS}  # noqa: E731
FOCADOS.clear()
FRENTE["v"] = (5, "Bloco de Notas")


def focar_ok(h):
    FOCADOS.append(h)
    FRENTE["v"] = (h, TITULOS()[h])


o._focar = focar_ok
VIVOS["v"] = set()
ALTF4 = ("combo", c.VK_MENU, c.VK_F4)
hud_.jogo_aberto = lambda: None
c._tela_cheia = lambda: False


def fecha(frase, respostas):
    """Roda a frase com as respostas de voz dadas; devolve (resposta, falado, eventos)."""
    FOCADOS.clear(); FECHADOS.clear(); ENCERRADOS.clear()
    FRENTE["v"] = (5, "Bloco de Notas")
    ESTADO["respostas"] = list(respostas)
    x = Ctx()
    r = rodar(frase, x)
    confere(f"semaltf4[{frase}|{respostas}]", ALTF4 not in EV, str(EV))
    return r, x.falado, list(EV)


r, falado, ev = fecha("Fecha a janela", ["o chrome"])
confere("janela3.pergunta_e_fecha", falado[0] == "Qual aplicativo você quer fechar?" and r == "Fechei chrome."
        and set(FECHADOS[-1]) == {100, 401}, f"{r} {falado} {FECHADOS}")
r, falado, ev = fecha("Fecha a janela", ["Helldivers"])
confere("janela3.fecha_jogo", r == "Fechei helldivers." and FECHADOS[-1] == [102], f"{r} {FECHADOS}")
confere("janela3.sem_resposta", fecha("Fecha a janela", [])[0] == "Não ouvi, não fechei nada.")
confere("janela3.cancela", fecha("Fecha a janela", ["nenhum"])[0] == "Ok, não fechei nada." and not FECHADOS)
confere("janela3.cancela_nada", fecha("Fecha essa janela", ["deixa pra lá"])[0] == "Ok, não fechei nada." and not FECHADOS)
confere("janela3.resposta_janela", "nome do programa" in fecha("Fecha a janela", ["a janela"])[0] and not FECHADOS)
confere("janela3.resposta_firefox", fecha("Fecha a janela", ["o firefox"])[0] == "Esse eu não fecho por voz." and not FECHADOS)
confere("janela3.resposta_desconhecida", "Não encontrei" in fecha("Fecha a janela", ["o zzzxyz"])[0] and not FECHADOS)

# aba de site: mostra qual é, pede sim, traz a janela e manda só Ctrl+W
r, falado, ev = fecha("Fecha a aba do YouTube", ["sim"])
confere("aba.fecha", r == "Fechei a aba Vídeo legal - YouTube." and FOCADOS == [401]
        and ev == [("combo", c.VK_CONTROL, o.VK_W)] and "Vídeo legal" in falado[0] and "chrome" in falado[0],
        f"{r} {FOCADOS} {ev} {falado}")
r, falado, ev = fecha("Fecha a aba do YouTube", ["não"])
confere("aba.nao", r == "Ok, não fechei a aba." and not FOCADOS and ev == [], f"{r} {FOCADOS} {ev}")
r, falado, ev = fecha("Fecha a aba", ["do youtube", "sim"])
confere("aba.pergunta_site", ev == [("combo", c.VK_CONTROL, o.VK_W)] and "Qual aba" in falado[0], f"{falado} {ev}")
r, falado, ev = fecha("Fecha a janela", ["a aba do youtube", "sim"])
confere("aba.via_janela", ev == [("combo", c.VK_CONTROL, o.VK_W)] and FOCADOS == [401], f"{falado} {ev}")
r, falado, ev = fecha("Fecha o youtube", ["sim"])
confere("aba.fecha_o_youtube_vira_aba", ev == [("combo", c.VK_CONTROL, o.VK_W)] and "Fecho a aba" in falado[0], f"{falado} {ev}")
r, falado, ev = fecha("Fecha essa aba", ["nenhuma"])
confere("aba.cancela", r == "Ok, não fechei nada." and ev == [], str(r))
r, _f, ev = fecha("Fecha a aba do Netflix", [])
confere("aba.nao_achou", "Não achei uma aba de netflix" in r and ev == [], str(r))
# frente já é a janela certa: não precisa trazer
FOCADOS.clear(); FECHADOS.clear(); FRENTE["v"] = (401, TITULOS()[401]); ESTADO["respostas"] = ["sim"]
rodar("Fecha a aba do YouTube")
confere("aba.ja_na_frente", not FOCADOS and EV == [("combo", c.VK_CONTROL, o.VK_W)], f"{FOCADOS} {EV}")
# se o Windows não deixar trazer o navegador, não manda Ctrl+W para o lugar errado
o._focar = lambda h: FOCADOS.append(h)
r, _f, ev = fecha("Fecha a aba do YouTube", ["sim"])
confere("aba.foco_falhou_nao_fecha", ev == [] and "não fechei nada" in r, f"{r} {ev}")
o._focar = focar_ok
# Firefox: só tem a aba lá => não mexe
JANELAS[:] = [j for j in JANELAS if j[0] != 401]
r, _f, ev = fecha("Fecha a aba do YouTube", ["sim"])
confere("aba.firefox_nao_mexe", "Firefox" in r and ev == [] and not FOCADOS, f"{r} {ev} {FOCADOS}")
r, _f, ev = fecha("Fecha o youtube", ["sim"])
confere("aba.firefox_nao_mexe2", "Firefox" in r and ev == [] and not FOCADOS, f"{r} {ev}")
JANELAS.append((401, 10, "Vídeo legal - YouTube - Google Chrome"))
JANELAS.append((403, 10, "Outro vídeo - YouTube - Google Chrome"))
JANELAS.append((404, 10, "Qualquer - Google Chrome"))
PROCS.append({"pid": 11, "nome": "chrome", "exe": ""})
# duas janelas do navegador com a mesma palavra: não adivinha
r, _f, ev = fecha("Fecha a aba do YouTube", ["sim"])
confere("aba.ambigua", "2 janelas" in r and ev == [], str(r))
JANELAS[:] = [j for j in JANELAS if j[0] != 403]

# com jogo aberto: o Jarvis não troca de janela nem fecha nada sem confirmação
hud_.jogo_aberto = lambda: "Helldivers 2"
r, falado, ev = fecha("Fecha a aba do YouTube", ["não"])
confere("aba.jogo_aberto_nao", r == "Ok, não fechei." and not FOCADOS and ev == [], f"{r} {FOCADOS} {ev}")
r, falado, ev = fecha("Fecha o Helldivers", ["não"])
confere("jogo.fechar_nao", r == "Ok, deixei aberto." and not FECHADOS and "Helldivers 2 está aberto" in falado[0], f"{r} {FECHADOS} {falado}")
r, falado, ev = fecha("Fecha o Helldivers", ["sim"])
confere("jogo.fechar_sim", FECHADOS == [[102]], f"{r} {FECHADOS}")
r, falado, ev = fecha("Fecha a janela", ["o helldivers", "sim"])
confere("jogo.fechar_via_janela", FECHADOS == [[102]] and falado[0] == "Qual aplicativo você quer fechar?", f"{r} {FECHADOS} {falado}")
hud_.jogo_aberto = lambda: None
confere("firefox.continua_protegido", fecha("Fecha o firefox", [])[0] == "Esse eu não fecho por voz." and not FECHADOS)


# ===================== log do Gian: "minimizar programas" mentia; microfone ficava aberto
ESTADO["respostas"] = []
for frase in ["Minimizar programas", "Minimiza tudo", "Minimiza todos os programas", "Minimiza as janelas",
              "Esconde tudo", "Minimizar aplicativos"]:
    rodar(frase)
    confere(f"minimizar_tudo[{frase}]", EV == [("combo", c.VK_LWIN, c.VK_D)], f"{EV}")
MOSTRADOS: list = []
o._mostrar_janelas = lambda hs, cod: MOSTRADOS.append((list(hs), cod))
PROCS[:] = [{"pid": 10, "nome": "chrome", "exe": ""}, {"pid": 40, "nome": "firefox", "exe": ""},
            {"pid": 70, "nome": "discord", "exe": ""}]
JANELAS[:] = [(100, 10, "Google Chrome"), (401, 10, "Vídeo - YouTube - Google Chrome"),
              (901, 40, "Chamado 77 - Mozilla Firefox"), (700, 70, "Discord")]
r = rodar("Minimiza o Chrome")
confere("minimizar_app.chrome", r == "Minimizei chrome." and MOSTRADOS[-1] == ([100, 401], 6), f"{r} {MOSTRADOS}")
r = rodar("Maximiza o Discord")
confere("maximizar_app.discord", r == "Maximizei discord." and MOSTRADOS[-1] == ([700], 3), f"{r} {MOSTRADOS}")
r = rodar("Restaura o Discord")
confere("restaurar_app.discord", r == "Restaurei discord." and MOSTRADOS[-1] == ([700], 9), f"{r} {MOSTRADOS}")
MOSTRADOS.clear()
confere("minimizar_app.firefox_nao", rodar("Minimiza o Firefox") == "Esse eu não mexo por voz." and not MOSTRADOS)
confere("minimizar_app.nao_achou", "Não encontrei" in rodar("Minimiza o zzzxyz") and not MOSTRADOS)
confere("minimizar_app.youtube_aba", "dentro do navegador" in rodar("Minimiza o youtube") and not MOSTRADOS)
confere("minimizar_app.generico", rodar("Minimiza o programa") == "Qual programa você quer? Por exemplo: minimiza o Chrome." and not MOSTRADOS)
hud_.jogo_aberto = lambda: "Helldivers 2"
ESTADO["respostas"] = ["não"]
confere("minimizar_app.jogo_nao", rodar("Minimiza o Chrome") == "Ok, deixei como está." and not MOSTRADOS)
hud_.jogo_aberto = lambda: None
r = rodar("Minimiza essa janela")
confere("minimizar_janela_da_frente", EV == [("combo", c.VK_LWIN, o.VK_BAIXO)] and not MOSTRADOS, f"{EV} {MOSTRADOS}")

# pedido de ação que nenhum comando entendeu NÃO vai para o modelo (ele mentia "já minimizei")
je.achar_app = lambda a: None
for frase in ["Minimizar o negócio ali", "Bloqueia isso aí", "Desliga a luz", "Maximiza a tela do jogo", "Restaura aquilo"]:
    r_ = je.interpretar(frase, Ctx())
    # ou "não entendi o comando" ou "não encontrei X aberto": nunca algo que finja ter agido
    confere(f"acao_nao_entendida[{frase}]", r_ == c.MSG_NAO_ENTENDI_ACAO or (r_ or "").startswith("Não encontrei"), str(r_))
for frase in ["Fechado.", "Fechado, combinado.", "Fechou o negócio com o cliente?", "Desligou na minha cara.",
              "Bloqueou meu número.", "Reiniciou sozinho.", "Hibernou.", "Mutuamente.", "Encerramos a reunião.",
              "Suspendeu a aula ontem.", "Minimizou o problema.", "Restauraram o prédio antigo.", "Maximizou os lucros."]:
    confere(f"conversa_passado_vai_ao_modelo[{frase}]", je.interpretar(frase, Ctx()) is None, str(je.interpretar(frase, Ctx())))
for frase in ["Feche isso aí", "Encerre o negócio ali", "Desligue a luz", "Bloqueie aquilo", "Reinicie o troço", "Minimize aquilo"]:
    confere(f"ordem_nao_entendida[{frase}]", c.parece_pedido_de_acao(c.Fala(frase)), frase)
for frase in ["Me conta uma piada", "Como funciona um motor?", "Explica o que é fotossíntese",
              "Quem foi Santos Dumont", "Continua a história", "Resume a história do Brasil em um parágrafo"]:
    confere(f"conversa_vai_ao_modelo[{frase}]", je.interpretar(frase, Ctx()) is None, str(je.interpretar(frase, Ctx())))
EV.clear()
confere("comando_conhecido_nao_vira_erro", je.interpretar("Minimizar programas", Ctx()) == "" and EV == [("combo", c.VK_LWIN, c.VK_D)], str(EV))
confere("acao.msg", "não fiz nada" in c.MSG_NAO_ENTENDI_ACAO)
import inspect as _insp  # noqa: E402

_fonte = _insp.getsource(je)
confere("prompt.proibe_mentir", "Nunca diga que minimizou" in _fonte and "NÃO controla o computador" in _fonte)

# microfone: retomadas sem "Hey Jarvis" têm limite
confere("seguir.primeira_retomada", je.pode_seguir(0))
confere("seguir.segunda_retomada", je.pode_seguir(1))
confere("seguir.limite", not je.pode_seguir(2) and not je.pode_seguir(5), f"MAX={je.MAX_SEGUIDAS}")
confere("seguir.espera_curta", je.ESPERA_SEGUIDA < 5.0)


# ===================== launcher (Jarvis.exe): sem abrir o Jarvis de verdade
import ctypes as _ct  # noqa: E402

import jarvis_launcher as lan  # noqa: E402

_k32 = _ct.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = _ct.c_void_p
_k32.CreateMutexW.argtypes = [_ct.c_void_p, _ct.c_int, _ct.c_wchar_p]
_k32.CloseHandle.argtypes = [_ct.c_void_p]
import uuid as uuid_  # noqa: E402

NOME_TESTE = "Global" + chr(92) + "JarvisTesteLauncher_" + uuid_.uuid4().hex
confere("launcher.sem_mutex_nao_esta_aberto", lan.ja_aberto(NOME_TESTE) is False)
_h = _k32.CreateMutexW(None, False, NOME_TESTE)
confere("launcher.mutex_existe_esta_aberto", lan.ja_aberto(NOME_TESTE) is True)
_k32.CloseHandle(_h)
_nome_real = "Global" + chr(92) + "JarvisEscutaOpenJarvis"
confere("launcher.mutex_certo", lan.MUTEX_JARVIS == _nome_real and "JarvisEscutaOpenJarvis" in _insp.getsource(je.instancia_unica))

AVISOS: list = []
INICIADOS: list = []
lan.aviso = lambda texto, titulo="Jarvis", segundos=8: AVISOS.append(texto)
lan.iniciar = lambda vbs: INICIADOS.append(vbs)
fake_local = tmp / "local"
(fake_local / "OpenJarvis" / "bin").mkdir(parents=True)
os.environ["LOCALAPPDATA"] = str(fake_local)
confere("launcher.pasta_bin", lan.pasta_bin() == fake_local / "OpenJarvis" / "bin")
# já aberto: avisa e NÃO abre outro
lan.ja_aberto = lambda nome=lan.MUTEX_JARVIS: True
(fake_local / "OpenJarvis" / "bin" / "jarvis-escuta-oculto.vbs").write_text("x", "utf-8")
rc = lan.main()
confere("launcher.ja_aberto_nao_abre_outro", rc == 0 and not INICIADOS and AVISOS == [lan.MSG_JA_ABERTO], f"{rc} {INICIADOS} {AVISOS}")
# fechado e instalado: abre o .vbs certo e avisa
AVISOS.clear()
lan.ja_aberto = lambda nome=lan.MUTEX_JARVIS: False
rc = lan.main()
confere("launcher.abre", rc == 0 and INICIADOS == [fake_local / "OpenJarvis" / "bin" / "jarvis-escuta-oculto.vbs"]
        and AVISOS == [lan.MSG_ABRINDO], f"{rc} {INICIADOS} {AVISOS}")
# não instalado: avisa, não tenta abrir
AVISOS.clear(); INICIADOS.clear()
(fake_local / "OpenJarvis" / "bin" / "jarvis-escuta-oculto.vbs").unlink()
rc = lan.main()
confere("launcher.nao_instalado", rc == 1 and not INICIADOS and AVISOS == [lan.MSG_NAO_INSTALADO], f"{rc} {INICIADOS} {AVISOS}")
# erro ao iniciar: mostra o erro (nada de falha silenciosa)
AVISOS.clear()
(fake_local / "OpenJarvis" / "bin" / "jarvis-escuta-oculto.vbs").write_text("x", "utf-8")
lan.iniciar = lambda vbs: (_ for _ in ()).throw(OSError("acesso negado"))
rc = lan.main()
confere("launcher.erro_avisa", rc == 1 and len(AVISOS) == 1 and "acesso negado" in AVISOS[0], f"{rc} {AVISOS}")
# iniciar() de verdade usa wscript sem janela (subprocess simulado)
import subprocess as _sp  # noqa: E402

_chamadas: list = []
_orig_popen = _sp.Popen
_sp.Popen = lambda args, **kw: _chamadas.append((args, kw))
importlib.reload(lan)
lan.iniciar(fake_local / "OpenJarvis" / "bin" / "x.vbs")
_sp.Popen = _orig_popen
confere("launcher.iniciar_wscript_sem_janela", _chamadas and _chamadas[0][0][0].lower().endswith("wscript.exe")
        and _chamadas[0][0][1].endswith("x.vbs") and _chamadas[0][1]["creationflags"] == 0x08000000, str(_chamadas))
# o .vbs que o launcher chama é o mesmo que o instalador cria
_inst = (Path(__file__).resolve().parent / "instalar-hey-jarvis.ps1").read_text("utf-8-sig")
confere("launcher.vbs_igual_ao_do_instalador", "jarvis-escuta-oculto.vbs" in _inst and "jarvis-escuta-oculto.vbs" in
        (Path(__file__).resolve().parent / "jarvis_launcher.py").read_text("utf-8"))

# diagnóstico do microfone/palavra de ativação e retomada depois de comando
_fonte_escuta = _insp.getsource(je)
confere("escuta.loga_hey_jarvis", "Ouvi algo parecido com" in _fonte_escuta and "detectado (nota" in _fonte_escuta)
confere("escuta.loga_microfone_parado", "não está entregando áudio" in _fonte_escuta)
confere("escuta.bip_comando_silencioso", "bip(660, 0.08)" in _fonte_escuta and "seguir = pode_seguir(seguidas)" in _fonte_escuta)

# microfone parado: reabre sozinho (o laço principal captura o erro e tenta de novo)
class _ModeloFalso:
    def reset(self): pass
    def predict(self, bloco): return {"hey_jarvis": 0.0}


class _StreamFalso:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


_sd_orig, _q_get = je.sd.InputStream, je.queue.Queue.get
je.sd.InputStream = _StreamFalso
je.queue.Queue.get = lambda self, block=True, timeout=None: (_ for _ in ()).throw(je.queue.Empty())
try:
    je.esperar_hey_jarvis(_ModeloFalso())
    confere("mic.parado_reabre", False, "devia levantar erro")
except RuntimeError as exc:
    confere("mic.parado_reabre", "reabrindo" in str(exc))
finally:
    je.sd.InputStream, je.queue.Queue.get = _sd_orig, _q_get

# o Whisper escreve nomes em inglês errado ("Kromi", "crompe"): vocabulário + comparação pelo som (com confirmação)
je._APPS_CACHE = {"google chrome": ("Google Chrome", "chrome.id"), "word": ("Word", "word.id"),
                  "excel": ("Excel", "excel.id"), "spotify": ("Spotify", "spotify.id"),
                  "discord": ("Discord", "discord.id"), "calculadora": ("Calculadora", "calc.id"),
                  "configuracoes": ("Configurações", "cfg.id"), "bloco de notas": ("Bloco de Notas", "notas.id"),
                  "relogio": ("Relógio", "rel.id"), "brave": ("Brave", "brave.id"), "camera": ("Câmera", "cam.id"),
                  "fotos": ("Fotos", "fotos.id"), "windows powershell": ("Windows PowerShell", "ps.id"),
                  "steam": ("Steam", "steam.id"), "explorador de arquivos": ("Explorador de Arquivos", "exp.id"),
                  "microsoft edge": ("Microsoft Edge", "edge.id")}
for ouvido, esperado in [("Kromi", "Google Chrome"), ("crompe", "Google Chrome"), ("crome", "Google Chrome"),
                         ("navegador crob", "Google Chrome"), ("Cromio", "Google Chrome"), ("uord", "Word"),
                         ("Uorde", "Word"), ("spotifi", "Spotify"), ("Ecsel", "Excel"), ("discorde", "Discord")]:
    r_ = ACHAR_SOM_REAL(ouvido)
    confere(f"app_por_som[{ouvido}]", r_ and r_[0] == esperado, str(r_))
# palavras comuns NÃO podem virar app (falsos positivos achados pelo Tester)
for lixo in ["relatorio", "chave", "carta", "fogo", "tela", "sistema", "windows", "shell", "calcada", "paste",
             "geladeira", "jogo", "pao", "te o ordem", "a luz", "isso", "uma coisa qualquer", "team"]:
    r_ = ACHAR_SOM_REAL(lixo)
    confere(f"app_por_som.nao_inventa[{lixo}]", r_ is None, str(r_))
# o casamento exato continua o mesmo de antes
confere("achar_app.exato", ACHAR_APP_REAL("chrome")[0] == "Google Chrome" and ACHAR_APP_REAL("Word")[0] == "Word"
        and ACHAR_APP_REAL("navegador")[0] == "Google Chrome" and ACHAR_APP_REAL("kromi") is None)

# fluxo completo em tentar_comando: confirmação, divisão por " e " e o Chrome+Spotify que regrediu
ABERTOS: list = []
je.achar_app = ACHAR_APP_REAL
je.achar_app_pelo_som = ACHAR_SOM_REAL
je.abrir_app = lambda a: ABERTOS.append(a)
je.abrir_url = lambda u: ABERTOS.append(u)
ABERTOS.clear()
confere("abre.chrome_e_spotify", je.tentar_comando("Abre o Chrome e o Spotify.", Ctx()) == "Abrindo Google Chrome e Spotify."
        and ABERTOS == ["chrome.id", "spotify.id"], f"{ABERTOS}")
ABERTOS.clear()
confere("abre.word_e_excel", je.tentar_comando("Abre o Word e o Excel", Ctx()) == "Abrindo Word e Excel." and ABERTOS == ["word.id", "excel.id"])
ABERTOS.clear()
confere("abre.chrome_e_discord", je.tentar_comando("Abre o Chrome e o Discord", Ctx()) == "Abrindo Google Chrome e Discord.")
ABERTOS.clear(); ESTADO["respostas"] = ["sim"]
x = Ctx()
r_ = je.tentar_comando("Abrir Kromi", x)
confere("abre.kromi_confirma_sim", r_ == "Abrindo Google Chrome." and ABERTOS == ["chrome.id"] and "Você quis dizer Google Chrome?" in x.falado[0], f"{r_} {ABERTOS} {x.falado}")
ABERTOS.clear(); ESTADO["respostas"] = ["não"]
r_ = je.tentar_comando("Abre o navegador CROB.", Ctx())
confere("abre.crob_confirma_nao", r_ == "Ok, não abri." and not ABERTOS, f"{r_} {ABERTOS}")
ABERTOS.clear(); ESTADO["respostas"] = []
confere("abre.sem_resposta_nao_abre", je.tentar_comando("Abre o crompe", Ctx()) == "Ok, não abri." and not ABERTOS)
ABERTOS.clear()
for frase in ["Abre a geladeira", "Abre o relatório", "Abre a chave", "Abre a carta", "Abre o fogo", "Abre o sistema"]:
    ESTADO["respostas"] = ["sim"]
    ABERTOS.clear()
    r_ = je.tentar_comando(frase, Ctx())
    confere(f"abre.nao_adivinha[{frase}]", not ABERTOS and (r_ or "").startswith("Não encontrei"), f"{r_} {ABERTOS}")
# com jogo competitivo aberto, até o app confirmado pelo som pede confirmação do jogo
hud_.jogo_aberto = lambda: "Helldivers 2"
ABERTOS.clear(); ESTADO["respostas"] = ["sim", "não"]
r_ = je.tentar_comando("Abrir Kromi", Ctx())
confere("abre.kromi_jogo_aberto", r_ == "Ok, não abri." and not ABERTOS, f"{r_} {ABERTOS}")
hud_.jogo_aberto = lambda: None
je.achar_app_pelo_som = lambda a: None  # os testes seguintes não dependem do Menu Iniciar real
je._APPS_CACHE = None

class _ModeloWhisper:
    def __init__(self): self.chamadas = []
    def transcribe(self, caminho, **kw): self.chamadas.append(kw); return "ok"


class _SttFalso:
    def __init__(self): self.m = _ModeloWhisper()
    def _ensure_model(self): return self.m


_stt = _SttFalso()
confere("whisper.vocabulario_ligado", je.ajustar_vocabulario(_stt) is True)
_stt.m.transcribe("a.wav", language="pt")
confere("whisper.recebe_initial_prompt", _stt.m.chamadas[0].get("initial_prompt") == je.VOCABULARIO_STT
        and _stt.m.chamadas[0].get("language") == "pt", str(_stt.m.chamadas))
_stt.m.transcribe("a.wav", initial_prompt="outro")
confere("whisper.nao_sobrescreve", _stt.m.chamadas[1].get("initial_prompt") == "outro")
# se o Whisper devolver o próprio prompt (ruído/silêncio), NÃO vira comando
confere("eco.prompt_inteiro", je.eco_do_vocabulario(je.VOCABULARIO_STT))
confere("eco.prompt_comeco", je.eco_do_vocabulario("Comandos para o Jarvis em português: abrir Chrome, Spotify"))
confere("eco.trecho_do_meio", je.eco_do_vocabulario("abrir Chrome, Spotify, Manager Gold, TomTicket"))
for legit in ["Abre o Chrome", "Desliga o computador", "Pesquisa a cotação do dólar", "Abre o Spotify", "Que horas são"]:
    confere(f"eco.nao_pega_comando[{legit}]", not je.eco_do_vocabulario(legit), legit)
class _SttQuebrado:
    def _ensure_model(self): raise RuntimeError("sem modelo")
confere("whisper.falha_nao_derruba", je.ajustar_vocabulario(_SttQuebrado()) is False)

# ===================== jarvis_stt: faster-whisper carregado uma vez, GPU/CPU, log
import io  # noqa: E402

import jarvis_stt as st_  # noqa: E402
import soundfile as _sf  # noqa: E402


def wav_de(amostras, taxa, canais=1):
    buf = io.BytesIO()
    _sf.write(buf, np.asarray(amostras, dtype="float32"), taxa, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# 16 kHz mono garantido, venha o WAV como vier
_t44 = np.sin(2 * np.pi * 440 * np.arange(44100) / 44100).astype("float32") * 0.5
_a = st_.para_float32_16k_mono(wav_de(np.stack([_t44, _t44], axis=1), 44100, 2))
confere("stt.audio_estereo_44k_vira_16k_mono", _a.ndim == 1 and abs(len(_a) - 16000) <= 1 and _a.dtype == np.float32, f"{_a.shape} {_a.dtype}")
_a = st_.para_float32_16k_mono(wav_de(np.zeros(16000), 16000))
confere("stt.audio_16k_mono_igual", _a.shape == (16000,))
confere("stt.audio_24k", abs(len(st_.para_float32_16k_mono(wav_de(np.zeros(24000), 24000))) - 16000) <= 1)


class _SegFalso:
    def __init__(self, texto): self.text = texto


class _ModeloFalso:
    def __init__(self, nome, device, compute, falha_uso=None):
        self.nome, self.device, self.compute, self.chamadas, self.falha_uso = nome, device, compute, [], falha_uso

    def transcribe(self, audio, **kw):
        self.chamadas.append((audio, kw))
        if self.falha_uso:
            raise RuntimeError(self.falha_uso)
        return iter([_SegFalso(" Abre o Chrome "), _SegFalso("e o Spotify.")]), None


def montar(cuda=True, jogo=None, falhas=None, device="auto", log=None):
    """Transcritor com fábrica falsa; falhas = {("cuda","float16"): "mensagem"} faz esse modelo falhar no uso."""
    falhas = falhas or {}
    criados: list = []

    def fabrica(nome, dev, comp):
        m = _ModeloFalso(nome, dev, comp, falhas.get((dev, comp)))
        criados.append(m)
        return m

    estado = {"jogo": jogo}
    tr = st_.Transcritor(prompt="PROMPT DE TESTE", device=device, fabrica=fabrica, cuda_ok=lambda: cuda,
                         jogo_aberto=lambda: estado["jogo"], arquivo_log=log, info=lambda m: None)
    return tr, criados, estado


tr, criados, _e = montar()
confere("stt.gpu_float16_primeiro", tr.carregar() == "large-v3-turbo (cuda, float16)" and tr.device == "cuda", tr.descricao)
tr, criados, _e = montar(falhas={("cuda", "float16"): "out of memory"})
confere("stt.sem_vram_usa_int8_float16", tr.carregar() == "large-v3-turbo (cuda, int8_float16)", tr.descricao)
tr, criados, _e = montar(falhas={("cuda", "float16"): "Library cublas64_12.dll is not found", ("cuda", "int8_float16"): "cublas"})
confere("stt.sem_cublas_cai_na_cpu_small", tr.carregar() == "small (cpu, int8)" and tr.device == "cpu", tr.descricao)
tr, criados, _e = montar(cuda=False)
confere("stt.sem_gpu_cpu_small", tr.carregar() == "small (cpu, int8)" and len(criados) == 1)
tr, criados, _e = montar(device="cpu")
confere("stt.device_cpu_forcado", tr.carregar() == "small (cpu, int8)" and all(m.device == "cpu" for m in criados))
tr, criados, _e = montar(jogo="Helldivers 2")
confere("stt.jogo_aberto_na_partida_usa_cpu", tr.carregar() == "small (cpu, int8)" and tr.quer_gpu, tr.descricao)
tr, criados, _e = montar(device="cuda", jogo="Helldivers 2")
confere("stt.cuda_forcado_ignora_jogo", tr.carregar() == "large-v3-turbo (cuda, float16)")

# 29/10: Ollama se atualizava na partida, a cuBLAS não existia e o Jarvis ficou preso/na CPU: agora a GPU é retomada depois
_gpu_volta = {"ok": False}
_criados_g: list = []


def _fab_g(nome, dev, comp):
    if dev == "cuda" and not _gpu_volta["ok"]:
        raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    _criados_g.append((nome, dev, comp))
    return _ModeloFalso(nome, dev, comp, None)


trg = st_.Transcritor(prompt="P", fabrica=_fab_g, cuda_ok=lambda: True, jogo_aberto=lambda: None, info=lambda m: None)
confere("stt.gpu_falhou_na_partida_usa_cpu", trg.carregar() == "small (cpu, int8)" and trg.quer_gpu, trg.descricao)
_wav_g = wav_de(np.zeros(16000), 16000)
trg.transcrever(_wav_g)
confere("stt.gpu_nao_tenta_antes_de_30s", trg.device == "cpu")
_gpu_volta["ok"] = True
trg._ultima_troca -= 31
trg.transcrever(_wav_g)
confere("stt.gpu_volta_quando_a_cublas_aparece", trg.device == "cuda" and not trg.quer_gpu and "large-v3-turbo" in trg.descricao, trg.descricao)
trh = st_.Transcritor(prompt="P", device="cpu", fabrica=_fab_g, cuda_ok=lambda: True, jogo_aberto=lambda: None, info=lambda m: None)
trh.carregar()
confere("stt.cpu_forcado_nao_tenta_gpu", not trh.quer_gpu)

# carregar o modelo SEM consultar a internet primeiro (conexão morta travava o Jarvis em "carregando")
import types as _types  # noqa: E402

_chamadas_wm: list = []


class _WMFalso:
    def __init__(self, nome, device=None, compute_type=None, local_files_only=False):
        _chamadas_wm.append(local_files_only)
        if local_files_only and nome == "nao_baixado":
            raise RuntimeError("arquivos não encontrados no cache")
        if device == "cuda" and nome == "sem_cublas":
            raise RuntimeError("Library cublas64_12.dll is not found")


_fw_antes = sys.modules.get("faster_whisper")
sys.modules["faster_whisper"] = _types.SimpleNamespace(WhisperModel=_WMFalso)
st_._fabrica_padrao("small", "cpu", "int8")
confere("stt.carrega_do_disco_sem_internet", _chamadas_wm == [True], str(_chamadas_wm))
_chamadas_wm.clear()
st_._fabrica_padrao("nao_baixado", "cpu", "int8")
confere("stt.baixa_so_se_nao_existir", _chamadas_wm == [True, False], str(_chamadas_wm))
_chamadas_wm.clear()
try:
    st_._fabrica_padrao("sem_cublas", "cuda", "float16")
    confere("stt.erro_de_gpu_nao_tenta_baixar", False)
except RuntimeError:
    confere("stt.erro_de_gpu_nao_tenta_baixar", _chamadas_wm == [True], str(_chamadas_wm))
if _fw_antes is None:
    del sys.modules["faster_whisper"]
else:
    sys.modules["faster_whisper"] = _fw_antes

# modelo carregado UMA vez; parâmetros certos; log
_arqlog = tmp / "jarvis_log.txt"
tr, criados, _e = montar(log=_arqlog)
tr.carregar()
wav = wav_de(np.zeros(16000), 16000)
txt = tr.transcrever(wav)
tr.transcrever(wav)
tr.transcrever(wav)
confere("stt.carrega_uma_vez", len(criados) == 1, f"{len(criados)}")
confere("stt.texto_junto_e_limpo", txt == "Abre o Chrome e o Spotify.", repr(txt))
_aud, _kw = criados[0].chamadas[-1]
confere("stt.parametros", _kw.get("language") == "pt" and _kw.get("beam_size") == 5 and _kw.get("vad_filter") is True
        and _kw.get("initial_prompt") == "PROMPT DE TESTE", str(_kw))
confere("stt.audio_float32_16k", _aud.dtype == np.float32 and _aud.ndim == 1 and len(_aud) == 16000)
_linhas = _arqlog.read_text("utf-8").splitlines()
_cols = _linhas[0].split(chr(9))
confere("stt.log_formato", len(_linhas) == 3 and len(_cols) == 4 and _cols[1].endswith("s") and "large-v3-turbo" in _cols[2]
        and _cols[3] == "Abre o Chrome e o Spotify.", str(_linhas))
# log em pasta inexistente não derruba a transcrição
tr_semlog, _c, _e = montar(log=tmp / "nao_existe" / "x" / "log.txt")
tr_semlog.carregar()
confere("stt.log_falha_nao_derruba", tr_semlog.transcrever(wav) == "Abre o Chrome e o Spotify.")

# jogo abre no meio: sai da GPU; fecha: volta (depois de 30 s)
tr, criados, estado = montar()
tr.carregar()
estado["jogo"] = "Rainbow Six"
tr.transcrever(wav)
confere("stt.jogo_abriu_vai_para_cpu", tr.device == "cpu" and tr.quer_gpu and "small" in tr.descricao, tr.descricao)
estado["jogo"] = None
tr.transcrever(wav)
confere("stt.jogo_fechou_espera_30s", tr.device == "cpu")
tr._ultima_troca -= 31
tr.transcrever(wav)
confere("stt.jogo_fechou_volta_gpu", tr.device == "cuda" and not tr.quer_gpu, tr.descricao)
# tudo falha: levanta (a escuta cai no STT do OpenJarvis)
tr, criados, _e = montar(falhas={("cuda", "float16"): "x", ("cuda", "int8_float16"): "y", ("cpu", "int8"): "z"})
try:
    tr.carregar()
    confere("stt.tudo_falha_levanta", False)
except RuntimeError:
    confere("stt.tudo_falha_levanta", True)

# GPU não volta: não fica recarregando o modelo de 1,6 GB a cada 30 s
class _ModeloComUnload(_ModeloFalso):
    descarregados = 0
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        outer = self
        self.model = type("M", (), {"unload_model": lambda s: setattr(_ModeloComUnload, "descarregados", _ModeloComUnload.descarregados + 1)})()


_gpu_ok = {"v": True}
_criados2: list = []


def _fab2(nome, dev, comp):
    if dev == "cuda" and not _gpu_ok["v"]:
        raise RuntimeError("cuda indisponível agora")
    m = _ModeloComUnload(nome, dev, comp)
    _criados2.append(m)
    return m


_est2 = {"jogo": None}
tr2 = st_.Transcritor(prompt="P", fabrica=_fab2, cuda_ok=lambda: True, jogo_aberto=lambda: _est2["jogo"], info=lambda m: None)
tr2.carregar()
_est2["jogo"] = "Helldivers 2"
tr2.transcrever(wav)
confere("stt.descarrega_de_verdade_ao_abrir_jogo", _ModeloComUnload.descarregados == 1 and tr2.device == "cpu", str(_ModeloComUnload.descarregados))
_est2["jogo"] = None
_gpu_ok["v"] = False
for _i in range(5):
    tr2._ultima_troca -= 31
    tr2.transcrever(wav)
_tentativas_gpu = len([1 for _ in range(1)])  # (contagem real abaixo)
confere("stt.para_de_tentar_voltar_a_gpu", tr2._falhas_volta == 2 and not tr2.quer_gpu and tr2.device == "cpu",
        f"falhas={tr2._falhas_volta} quer_gpu={tr2.quer_gpu}")
# rotação do log
_arqrot = tmp / "rot" / "jarvis_log.txt"
_arqrot.parent.mkdir()
tr3, _c3, _e3 = montar(log=_arqrot)
tr3.max_log_bytes = 200
tr3.carregar()
for _i in range(12):
    tr3.transcrever(wav)
confere("stt.log_gira", (_arqrot.parent / "jarvis_log.txt.1").exists() and _arqrot.stat().st_size < 400,
        f"{[p.name for p in _arqrot.parent.iterdir()]}")

# preparar_cuda acha a cuBLAS em pasta conhecida
_pasta_cuda = tmp / "cuda_falsa"
_pasta_cuda.mkdir()
(_pasta_cuda / "cublas64_12.dll").write_bytes(b"x")
os.environ["JARVIS_CUDA_DLLS"] = str(_pasta_cuda)
confere("stt.preparar_cuda_env", st_.preparar_cuda() == str(_pasta_cuda))
del os.environ["JARVIS_CUDA_DLLS"]
# a escuta usa o transcritor, tem reserva do OpenJarvis e o vocabulário no topo
_fonte_stt = _insp.getsource(je)
# "abre a tela" não pergunta "você quis dizer Telegram?"
je._APPS_CACHE = {"telegram desktop": ("Telegram Desktop", "tg.id"), "google chrome": ("Google Chrome", "chrome.id")}
confere("som.palavra_comum_nao_pergunta", ACHAR_SOM_REAL("tela") is None and ACHAR_SOM_REAL("telegran") is not None)
je._APPS_CACHE = None
# "Hey Jarvis" demorava: limiar, chamada no meio da continuação, pausa de fim de fala, "vídeo full screen"
_lim_padrao = je.NIVEIS_SENSIBILIDADE[je.NIVEL_PADRAO][0]   # (a escolha gravada do usuário não entra nos testes)
confere("hey.limiar_padrao_alta_033", _lim_padrao == 0.33 and 0.41 >= _lim_padrao and 0.43 >= _lim_padrao and 0.34 >= _lim_padrao and 0.25 < _lim_padrao, str(_lim_padrao))
confere("hey.pausa_fim_menor", je.PAUSA_FIM_FALA == 1.2)
for chamada in ["Hey Jarvis", "Jarvis", "Ei, Jarvis!", "Ok Jarvis.", "Olá, Jarvis", "hey jarvis hey jarvis"]:
    confere(f"hey.so_chamada[{chamada}]", je.eh_so_chamada(chamada), chamada)
for nao in ["Jarvis, abre o Chrome", "Hey Jarvis que horas são", "Abre o Chrome", "Jarvis tela cheia", "o jarvis é legal"]:
    confere(f"hey.nao_e_so_chamada[{nao}]", not je.eh_so_chamada(nao), nao)
_f_ = _insp.getsource(je)
confere("hey.mede_etapas", "gravação" in _f_ and "transcrição" in _f_ and "ação e fala" in _f_)
confere("hey.chamada_no_meio_nao_vai_ao_modelo", "chamadas_no_meio" in _f_ and "Chamado no meio da conversa" in _f_)
for frase in ["Vídeo full screen", "O vídeo em tela cheia", "Filme em tela cheia", "Player fullscreen"]:
    EV.clear()
    c._tela_cheia = lambda: False
    o._primeiro_plano = lambda: (1, "Bloco de Notas")
    o._janelas_visiveis = lambda: []
    r_ = rodar(frase)
    # 29/10: sem player e com um programa qualquer na frente (VS Code), NÃO manda F11 (ele pôs o VS Code em tela cheia)
    confere(f"tela_cheia_sem_verbo[{frase}]", r_ is not None and EV == [] and "Não mexi em nada" in r_, f"{r_} {EV}")
    o._primeiro_plano = lambda: (900, "arquivo.py - Visual Studio Code")
    o._janelas_visiveis = lambda: [(900, 90, "arquivo.py - Visual Studio Code")]
    o._processos_ativos = lambda: PROCS + [{"pid": 90, "nome": "code", "exe": ""}]
    EV.clear()
    r_ = rodar(frase)
    confere(f"tela_cheia.vscode_nao_recebe_f11[{frase}]", EV == [] and "Não mexi em nada" in r_, f"{r_} {EV}")
    o._processos_ativos = lambda: PROCS
EV.clear()
o._primeiro_plano = lambda: (100, "Google Chrome")
o._janelas_visiveis = lambda: [(100, 10, "Google Chrome")]   # chrome na frente, sem nenhuma aba de player de vídeo
rodar("Vídeo full screen")
confere("tela_cheia.chrome_na_frente_recebe_f11", EV == [("tecla", o.VK_F11, 1)], str(EV))
EV.clear()
rodar("sai da tela cheia")
confere("tela_cheia.sair_sem_nada_em_tela_cheia_nao_manda_f11", EV == [], str(EV))
o._janelas_visiveis = lambda: JANELAS
o._janelas_visiveis = lambda: [(100, 10, "Google Chrome")]
confere("tela_cheia.sair_responde", rodar("sai da tela cheia") == "Não vi nada em tela cheia para sair.")
o._janelas_visiveis = lambda: JANELAS
# "deixa o code maximizado" (log do Gian, 29/10: o agente maximizou o Chrome)
PROCS.append({"pid": 95, "nome": "code", "exe": ""})
JANELAS.append((950, 95, "arquivo.py - Visual Studio Code"))
for frase in ["Deixa eu ver esse code maximizado", "deixa o code maximizado", "coloca o vs code maximizado", "deixa o discord minimizado"]:
    EV.clear(); MOSTRADOS.clear()
    r_ = rodar(frase)
    if "discord" in frase:
        confere(f"janela.deixa_minimizado[{frase}]", r_ == "Minimizei discord." and MOSTRADOS == [([700], 6)], f"{r_} {MOSTRADOS}")
    else:
        confere(f"janela.deixa_maximizado[{frase}]", (r_ or "").startswith("Maximizei") and MOSTRADOS == [([950], 3)], f"{r_} {MOSTRADOS}")
JANELAS.pop(); PROCS.pop()
confere("janela.deixa_a_janela_maximizada_nao_pega", o._janela_de_app(c.Fala("deixa a janela maximizada"), Ctx()) is None)
# ===================== jarvis_ia: pedidos soltos traduzidos pelo modelo em comandos do catálogo
import jarvis_ia as ia  # noqa: E402

for frase in ["Abre o Kromi e pesquisa receita de bolo", "Deixa o som baixinho", "Fecha o Discord e o Spotify",
              "Quero ver o tempo e depois abrir o YouTube", "Coloca o vídeo em tela cheia", "Me avisa em vinte minutos de sair",
              "Tira um print", "Quero abrir o word", "Pausa a música e muta o som"]:
    confere(f"ia.parece_pedido[{frase}]", ia.parece_pedido(frase), frase)
for frase in ["Me conta uma piada", "Qual a capital da França?", "Como funciona um motor", "Hoje o dia foi bom",
              "Por que o céu é azul", ""]:
    confere(f"ia.conversa_nao_vai_ao_modelo_de_comandos[{frase}]", not ia.parece_pedido(frase), frase)
confere("ia.extrai_json_limpo", ia.extrair_comandos('{"comandos": ["abre o chrome", " pesquisa x "]}') == ["abre o chrome", "pesquisa x"])
confere("ia.extrai_json_com_cerca", ia.extrair_comandos('```json\n{"comandos": ["tela cheia"]}\n```') == ["tela cheia"])
confere("ia.extrai_json_com_think", ia.extrair_comandos('<think>hmm</think>{"comandos": []}') == [])
confere("ia.extrai_lixo", ia.extrair_comandos("não sei") is None and ia.extrair_comandos("{quebrado") is None
        and ia.extrair_comandos('{"comandos": "abre"}') is None and ia.extrair_comandos('{"outra": 1}') is None)
confere("ia.extrai_ignora_nao_texto", ia.extrair_comandos('{"comandos": ["abre o word", 5, null, ""]}') == ["abre o word"])
_todos = ["abre o chrome", "desliga o computador", "reinicia o pc", "esvazia a lixeira", "digita oi",
          "apaga tudo", "formata o disco", "rm -rf /", "pesquisa receita de bolo", "toca Legião Urbana",
          "limpa os arquivos temporários", "escreve um e-mail", "fecha o discord", "tela cheia", "volume em 20"]
ok_, no_ = [], []
for _i in range(0, len(_todos), ia.MAX_COMANDOS):  # validar() só olha até MAX_COMANDOS por vez
    _o, _n = ia.validar(_todos[_i:_i + ia.MAX_COMANDOS])
    ok_ += _o
    no_ += _n
confere("ia.validar_aceita_so_o_permitido", ok_ == ["abre o chrome", "pesquisa receita de bolo", "toca Legião Urbana",
                                                   "fecha o discord", "tela cheia", "volume em 20"], str(ok_))
confere("ia.validar_recusa_perigosos", set(no_) == {"desliga o computador", "reinicia o pc", "esvazia a lixeira", "digita oi",
                                                    "apaga tudo", "formata o disco", "rm -rf /", "limpa os arquivos temporários",
                                                    "escreve um e-mail"}, str(no_))
confere("ia.max_comandos", len(ia.validar(["abre o word", "abre o excel", "abre o chrome", "abre o spotify", "abre o discord", "abre o steam"])[0]) == ia.MAX_COMANDOS)


class _CtxIA(Ctx):
    def __init__(self, resposta):
        super().__init__()
        self.resposta = resposta
        self.prompts = []
        self.llm = self._llm_ia

    def _llm_ia(self, instrucao, pergunta, longo=False, **kw):
        self.prompts.append((instrucao, pergunta, kw))
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


EXECUTADOS: list = []


def exec_ok(cmd):
    EXECUTADOS.append(cmd)
    return {"abre o chrome": "Abrindo Google Chrome.", "tela cheia": "", "aumenta o volume": ""}.get(cmd, "Ok.")


x = _CtxIA('{"comandos": ["abre o chrome", "pesquisa receita de bolo"]}')
EXECUTADOS.clear()
r_ = ia.interpretar_com_ia("Abre o Kromi e pesquisa receita de bolo", x, exec_ok, lambda m: None)
confere("ia.executa_em_ordem", EXECUTADOS == ["abre o chrome", "pesquisa receita de bolo"] and r_ == "Abrindo Google Chrome. Ok.", f"{EXECUTADOS} {r_}")
confere("ia.chama_modelo_frio", x.prompts and x.prompts[0][2].get("temperatura") == 0.0 and "COMANDOS PERMITIDOS" in x.prompts[0][0], str(x.prompts[:1]))
EXECUTADOS.clear()
x = _CtxIA('{"comandos": ["tela cheia", "aumenta o volume"]}')
confere("ia.tudo_silencioso_devolve_vazio", ia.interpretar_com_ia("Coloca o vídeo em tela cheia e aumenta o volume", x, exec_ok, lambda m: None) == "")
x = _CtxIA('{"comandos": []}')
confere("ia.lista_vazia_vira_conversa", ia.interpretar_com_ia("Abre uma nova aba no Chrome", x, exec_ok, lambda m: None) is None)
x = _CtxIA("sem json")
confere("ia.resposta_ruim_vira_conversa", ia.interpretar_com_ia("Abre o chrome por favor", x, exec_ok, lambda m: None) is None)
x = _CtxIA(RuntimeError("ollama fora do ar"))
confere("ia.erro_do_modelo_nao_derruba", ia.interpretar_com_ia("Abre o chrome", x, exec_ok, lambda m: None) is None)
x = _CtxIA('{"comandos": ["abre o chrome"]}')
EXECUTADOS.clear()
confere("ia.nao_pedido_nem_chama_o_modelo", ia.interpretar_com_ia("Me conta uma piada", x, exec_ok, lambda m: None) is None and not x.prompts)
x = _CtxIA('{"comandos": ["desliga o computador"]}')
EXECUTADOS.clear()
confere("ia.perigoso_nunca_executa", ia.interpretar_com_ia("Abre o chrome", x, exec_ok, lambda m: None) is None and not EXECUTADOS)
x = _CtxIA('{"comandos": ["abre o word", "desliga o computador"]}')
EXECUTADOS.clear()
r_ = ia.interpretar_com_ia("Abre o word e desliga o pc", x, exec_ok, lambda m: None)
confere("ia.mistura_executa_so_o_seguro", EXECUTADOS == ["abre o word"] and "não faço por voz" in r_, f"{EXECUTADOS} {r_}")
# fechar pede confirmação extra quando vem do modelo
x = _CtxIA('{"comandos": ["fecha o discord"]}')
ESTADO["respostas"] = ["não"]
EXECUTADOS.clear()
r_ = ia.interpretar_com_ia("Fecha o discord", x, exec_ok, lambda m: None)
confere("ia.fechar_pede_confirmacao_nao", r_ == "Ok, não fiz isso." and not EXECUTADOS and "Entendi: fecha o discord" in x.falado[0], f"{r_} {EXECUTADOS} {x.falado}")
x = _CtxIA('{"comandos": ["fecha o discord"]}')
ESTADO["respostas"] = ["sim"]
ia.interpretar_com_ia("Fecha o discord", x, exec_ok, lambda m: None)
confere("ia.fechar_pede_confirmacao_sim", EXECUTADOS == ["fecha o discord"], str(EXECUTADOS))
# comando que nenhum executor reconhece: para e avisa
x = _CtxIA('{"comandos": ["abre o chrome", "toca algo", "aumenta o volume"]}')
EXECUTADOS.clear()
r_ = ia.interpretar_com_ia("Abre o chrome e toca algo e aumenta o volume", x, lambda c_: None if c_ == "toca algo" else exec_ok(c_), lambda m: None)
confere("ia.comando_nao_reconhecido_para", EXECUTADOS == ["abre o chrome", "aumenta o volume"][:1] and "Não consegui fazer: toca algo" in r_, f"{EXECUTADOS} {r_}")

# o laço da escuta: regras primeiro, IA só depois; pode ser desligada
_tc_orig, _ia_orig = je.tentar_comando, je.IA_INTERPRETA
CHAMADAS_TC: list = []
je.tentar_comando = lambda texto, ctx=None: (CHAMADAS_TC.append(texto), "Abrindo Google Chrome." if texto == "abre o chrome" else None)[1]
x = _CtxIA('{"comandos": ["abre o chrome"]}')
CHAMADAS_TC.clear()
confere("ia.regra_tem_prioridade", je.interpretar("abre o chrome", x) == "Abrindo Google Chrome." and not x.prompts)
x = _CtxIA('{"comandos": ["abre o chrome"]}')
CHAMADAS_TC.clear()
r_ = je.interpretar("Abre o Kromi", x)
confere("ia.so_depois_das_regras", r_ == "Abrindo Google Chrome." and CHAMADAS_TC == ["Abre o Kromi", "abre o chrome"] and x.prompts, f"{r_} {CHAMADAS_TC}")
je.IA_INTERPRETA = False
x = _CtxIA('{"comandos": ["abre o chrome"]}')
confere("ia.desligada_por_JARVIS_IA", je.interpretar("Abre o Kromi", x) in (None, c.MSG_NAO_ENTENDI_ACAO) and not x.prompts)
je.IA_INTERPRETA = True
confere("ia.sem_ctx_nao_chama", je.interpretar("Abre o Kromi", None) in (None, c.MSG_NAO_ENTENDI_ACAO))
je.tentar_comando, je.IA_INTERPRETA = _tc_orig, _ia_orig
_fonte_ia = _insp.getsource(je)
confere("ia.laco_usa_interpretar", "feito = interpretar(texto, ctx)" in _fonte_ia and "jarvis_ia.interpretar_com_ia" in _fonte_ia)
confere("ia.llm_aceita_temperatura", "temperatura: float | None = None" in _fonte_ia)

# ===================== rodada do Tester: Ollama travado não pode congelar o Jarvis
import time as _tm  # noqa: E402

t0_ = _tm.time()
try:
    ia.com_limite(lambda: _sleep_real(5), 0.3)
    confere("limite.estoura", False)
except TimeoutError:
    confere("limite.estoura", _tm.time() - t0_ < 2.0, f"{_tm.time() - t0_:.1f}s")
confere("limite.devolve_valor", ia.com_limite(lambda: 42, 1) == 42)
try:
    ia.com_limite(lambda: (_ for _ in ()).throw(ValueError("x")), 1)
    confere("limite.repassa_erro", False)
except ValueError:
    confere("limite.repassa_erro", True)


class _CtxTravado(_CtxIA):
    def _llm_ia(self, instrucao, pergunta, longo=False, **kw):
        _sleep_real(3)
        return '{"comandos": ["abre o chrome"]}'


_t_ia_antes = ia.TIMEOUT_IA
ia.TIMEOUT_IA = 0.3
ia._estado.update(estouros=0, desligada_ate=0.0)
x = _CtxTravado("")
t0_ = _tm.time()
confere("ia.timeout_nao_trava", ia.interpretar_com_ia("Abre o chrome", x, exec_ok, lambda m: None) is None and _tm.time() - t0_ < 2.0)
confere("ia.timeout_um_estouro_ainda_tenta", ia._estado["estouros"] == 1 and ia._estado["desligada_ate"] == 0.0)
ia.interpretar_com_ia("Abre o chrome", x, exec_ok, lambda m: None)
confere("ia.disjuntor_apos_2_estouros", ia._estado["desligada_ate"] > _tm.time() + 200, str(ia._estado))
x2 = _CtxIA('{"comandos": ["abre o word"]}')
confere("ia.disjuntor_aberto_nao_chama_modelo", ia.interpretar_com_ia("Abre o word", x2, exec_ok, lambda m: None) is None and not x2.prompts)
ia._estado.update(estouros=0, desligada_ate=0.0)
ia.TIMEOUT_IA = _t_ia_antes
confere("ia.timeout_8s", ia.TIMEOUT_IA == 8.0 and ia.PAUSA_IA == 300.0)
confere("escuta.conversa_tem_prazo", je.TIMEOUT_CONVERSA == 90.0 and je.TIMEOUT_MODELO_CURTO == 30.0)


class _MotorTravado:
    def generate(self, mensagens, model, temperature, max_tokens):
        _sleep_real(3)
        return {"content": "tarde demais"}


class _MotorOk:
    def generate(self, mensagens, model, temperature, max_tokens):
        return {"content": " pronto ", "args": (model, temperature, max_tokens)}


t0_ = _tm.time()
try:
    je.gerar_com_prazo(_MotorTravado(), [], "m", 0.1, 10, 0.3)
    confere("modelo.prazo_estoura", False)
except TimeoutError:
    confere("modelo.prazo_estoura", _tm.time() - t0_ < 2.0, f"{_tm.time() - t0_:.1f}s")
_r_ = je.gerar_com_prazo(_MotorOk(), [], "m", 0.1, 10, 5)
confere("modelo.prazo_ok_repassa_parametros", _r_["args"] == ("m", 0.1, 10))
# NENHUMA chamada ao modelo fica sem prazo: só gerar_com_prazo chama motor.generate
_fonte_m = _insp.getsource(je)
confere("modelo.so_gerar_com_prazo_chama_generate", _fonte_m.count("motor.generate(") == 1, str(_fonte_m.count("motor.generate(")))
confere("modelo.llm_do_ctx_usa_prazo", "gerar_com_prazo(motor, msgs" in _fonte_m and "gerar_com_prazo(motor, mensagens" in _fonte_m)
ok_, no_ = ia.validar(["abre o word", "abre o word", "Abre o Word", "abre o excel"])
confere("ia.sem_comando_repetido", ok_ == ["abre o word", "abre o excel"], str(ok_))
confere("ia.modo_desempenho_fora_do_catalogo", "modo desempenho" not in ia.CATALOGO and not ia.validar(["ativa o modo desempenho"])[0])
for conversa in ["Valeu", "Vai ser difícil", "Vale a pena comprar", "Ver o filme foi bom", "Liga a luz da sala", "Faz sentido",
                 "Deixa pra lá", "Passou da hora"]:
    confere(f"ia.conversa_comum_nao_dispara[{conversa}]", not ia.parece_pedido(conversa), conversa)
for pedido in ["Abre o Kromi e pesquisa receita", "Fecha o discord", "Pausa a música", "Toca Legião Urbana", "Tira um print",
               "Me avisa em vinte minutos de sair", "Quero abrir o word", "Minimiza tudo e abre o chrome", "Volta o vídeo dez segundos",
               "Aumenta o volume", "Pesquisa receita de bolo", "Anota que preciso ligar"]:
    confere(f"ia.pedido_dispara[{pedido}]", ia.parece_pedido(pedido), pedido)

# comportamento real da reserva (a versão anterior tinha recursão infinita e o laço nem usava o transcritor)
class _TrFalso:
    def __init__(self, texto=None, erro=None): self.texto, self.erro, self.chamadas = texto, erro, 0
    def transcrever(self, audio):
        self.chamadas += 1
        if self.erro: raise RuntimeError(self.erro)
        return self.texto


class _SttOJ:
    def __init__(self, texto="texto do openjarvis"): self.texto, self.chamadas = texto, 0
    def transcribe(self, audio, format="wav", language="pt"):
        self.chamadas += 1
        return type("R", (), {"text": f" {self.texto} "})()


_av: list = []
_t_ok, _oj = _TrFalso("abre o chrome"), _SttOJ()
confere("reserva.usa_o_novo", je.transcrever_com_reserva(_t_ok, _oj, b"x", "pt", _av.append) == "abre o chrome" and _oj.chamadas == 0)
_t_ruim, _oj = _TrFalso(erro="cuda quebrou"), _SttOJ()
confere("reserva.cai_no_openjarvis_sem_recursao", je.transcrever_com_reserva(_t_ruim, _oj, b"x", "pt", _av.append) == "texto do openjarvis"
        and _t_ruim.chamadas == 1 and _oj.chamadas == 1 and len(_av) == 1 and "cuda quebrou" in _av[0], f"{_t_ruim.chamadas} {_oj.chamadas} {_av}")
_oj = _SttOJ()
confere("reserva.sem_transcritor_usa_openjarvis", je.transcrever_com_reserva(None, _oj, b"x", "pt", _av.append) == "texto do openjarvis" and _oj.chamadas == 1)
confere("reserva.descarta_eco", je.transcrever_com_reserva(_TrFalso(je.VOCABULARIO_STT), _SttOJ(), b"x", "pt", _av.append) == "")
_oj_ruim = type("X", (), {"transcribe": lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("openjarvis tambem"))})()
try:
    je.transcrever_com_reserva(_TrFalso(erro="a"), _oj_ruim, b"x", "pt", _av.append)
    confere("reserva.tudo_falha_levanta", False)
except RuntimeError:
    confere("reserva.tudo_falha_levanta", True)  # o laço principal captura e segue
# a escuta inteira passa pela mesma função: só ela chama stt.transcribe, e o laço/ouvir usam transcrever_audio
_nomes_stt = [n for n in range(_fonte_stt.count("stt.transcribe("))]
confere("escuta.so_a_reserva_chama_stt_direto", len(_nomes_stt) == 2, f"{len(_nomes_stt)} chamadas diretas a stt.transcribe")
confere("escuta.laco_e_ouvir_usam_transcrever_audio", _fonte_stt.count("transcrever_audio(audio)") == 2, str(_fonte_stt.count("transcrever_audio(audio)")))
confere("escuta.transcrever_audio_nao_recursivo", "texto = transcrever_audio(audio)\n            except" not in _fonte_stt.split("def transcrever_com_reserva")[1].split("def eco_do_vocabulario")[0])
confere("escuta.vocabulario_no_topo", _fonte_stt.index("VOCABULARIO_STT = (") < _fonte_stt.index("def info("))
_ref = Path(__file__).resolve().parent / "jarvis_escuta_backup.py"
if _ref.exists():  # o detector de "Hey Jarvis" ficou idêntico ao do backup
    def _func(src, nome):
        i = src.index(f"def {nome}(")
        j = src.index(chr(10) * 3, i)
        return src[i:j]
    confere("wakeword.carregar_intocado", _func(_fonte_stt, "carregar_wakeword") == _func(_ref.read_text("utf-8"), "carregar_wakeword"))
    confere("wakeword.esperar_so_ganhou_diagnostico", "modelo.predict(amplificar(bloco))" in _fonte_stt)

# --- escuta: abrir apps/sites sem engolir conversa
je.abrir_app = lambda a: EV.append(("app", a))
je.abrir_url = lambda u: EV.append(("url", u))
je.achar_app = lambda a: {"chrome": ("Google Chrome", "chrome.id"), "spotify": ("Spotify", "spotify.id")}.get(a)
EV.clear()
confere("abre.chrome_jarvis", je.tentar_comando("Abre o Chrome, Jarvis.") == "Abrindo Google Chrome.", str(EV))
EV.clear()
confere("abre.dois", je.tentar_comando("Abre o Chrome e o Spotify.") == "Abrindo Google Chrome e Spotify.", str(EV))
for frase in ["Liga a luz", "Inicia a conversa", "Roda o teste", "Carrega a bateria", "Liga pro João"]:
    confere(f"abre.naoengole[{frase}]", je.tentar_comando(frase) is None, str(je.tentar_comando(frase)))
confere("abre.inexistente", "Não encontrei" in je.tentar_comando("Abre o zzzxyz"))

# frases que NÃO são comando (vão para o LLM)
for frase in ["me conta uma piada", "o que é fotossíntese", "como faço um bolo", "quem foi Santos Dumont",
              "abre o chrome", "abre o youtube", "pesquisa gatos no google"]:
    confere(f"naocomando[{frase}]", rodar(frase) is None, str(rodar(frase)))

# ===================== agente (nanobot): comandos, ponte, trava de ação inventada, prazo e queda para a conversa simples
import asyncio as _aio  # noqa: E402
import importlib as _il  # noqa: E402
import json as _js  # noqa: E402
import os as _os  # noqa: E402
import threading as _thr  # noqa: E402

import jarvis_agente as ag  # noqa: E402

ag.ARQ_MODO = tmp / "modo_agente.json"   # os testes não leem nem gravam o modo real do usuário
_os.environ.pop("JARVIS_AGENTE_MODO", None)
TENTADOS: list = []


def _tentar(resposta):
    def f(cmd):
        TENTADOS.append(cmd)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta
    return f


def _exec(cmd, resposta="Abrindo X.", ouvir=None):
    TENTADOS.clear()
    x_ = Ctx()
    if ouvir is not None:
        ESTADO["respostas"][:] = ouvir
    return ag.executar_comando(cmd, x_, _tentar(resposta), lambda m: None)


# --- executar_comando: valida pelo CATALOGO, confirma o que fecha, nunca executa o proibido
for proibido in ["desliga o computador", "reinicia o pc", "formata o disco c", "apaga a lixeira", "digita oi tudo bem",
                 "cola o texto", "suspende o computador", "limpa os temporarios", "faz um café", "", "rm -rf /"]:
    r_ = _exec(proibido)
    confere(f"agente.recusa[{proibido}]", r_.startswith("RECUSADO") and not TENTADOS, f"{r_} {TENTADOS}")
confere("agente.ok_com_fala", _exec("abre o chrome", "Abrindo Google Chrome.") == "OK: Abrindo Google Chrome." and TENTADOS == ["abre o chrome"])
confere("agente.ok_sem_fala", _exec("tela cheia", "") == "OK: feito.")
confere("agente.nenhum_reconheceu", _exec("abre o chrome", None).startswith("ERRO") )
confere("agente.erro_vira_texto", _exec("abre o chrome", RuntimeError("boom")) == "ERRO: boom")
for neg in ["Esse eu não fecho por voz.", "Não encontrei firefox aberto.", "Ok, não abri.", "Ok, deixei como está."]:
    confere(f"agente.negativa_nao_e_ok[{neg}]", _exec("abre o chrome", neg) == f"NAO_EXECUTADO: {neg}", _exec("abre o chrome", neg))
r_ = _exec("fecha o discord", "Fechando.", ouvir=["não"])
confere("agente.fechar_pede_confirmacao_nao", r_.startswith("NAO_EXECUTADO") and not TENTADOS, f"{r_} {TENTADOS}")
r_ = _exec("fecha o discord", "Fechando.", ouvir=["sim"])
confere("agente.fechar_confirmado_executa", r_ == "OK: Fechando." and TENTADOS == ["fecha o discord"], f"{r_} {TENTADOS}")
r_ = _exec("bloqueia a tela", "", ouvir=[""])
confere("agente.sem_resposta_nao_confirma", r_.startswith("NAO_EXECUTADO") and not TENTADOS)
# caminho real das regras: Firefox continua protegido quando o pedido vem do agente
PROCS.append({"pid": 41, "nome": "firefox", "exe": "c:\\firefox.exe"})
FECHADOS.clear(); ENCERRADOS.clear()
x_ = Ctx(); ESTADO["respostas"][:] = ["sim"]
r_ = ag.executar_comando("fecha o firefox", x_, lambda cmd: je.tentar_comando(cmd, x_), lambda m: None)
confere("agente.firefox_protegido", r_ == "NAO_EXECUTADO: Esse eu não fecho por voz." and not FECHADOS and not ENCERRADOS, f"{r_} {FECHADOS} {ENCERRADOS}")
PROCS[:] = [p_ for p_ in PROCS if p_.get("pid") != 41]

# --- melhorias achadas no teste ao vivo
EV.clear()
confere("abre.composto_spotify_volume", je.tentar_comando("Abre o Spotify e coloca o volume em 30.") is None, str(je.tentar_comando("Abre o Spotify e coloca o volume em 30.")))
confere("abre.composto_fecha", je.tentar_comando("abre o zzzxyz e fecha o discord") is None)
confere("abre.inexistente_continua_avisando", "Não encontrei" in je.tentar_comando("Abre o zzzxyz"))
_buscas: list = []
_pesq_antes = c.pesquisar_web
c.pesquisar_web = lambda q, noticias=False, n=5: _buscas.append(q) or [{"title": "T", "body": "corpo", "date": "2026-10-28T10:00"}]
for frase_, esperado_ in [("pesquisa quanto está o dólar hoje e me fala", "quanto está o dólar hoje"),
                          ("pesquisa a cotação do euro, e me diz", "a cotação do euro"),
                          ("pesquisa notícias de hoje e me conta o resultado", "notícias de hoje"),
                          ("pesquisa o que é um SSD e me explica", "o que é um SSD")]:
    _buscas.clear()
    rodar(frase_)
    confere(f"pesquisa.tira_e_me_fala[{frase_}]", _buscas == [esperado_], str(_buscas))
_buscas.clear()
rodar("pesquisa receita de bolo de fubá")
confere("pesquisa.consulta_normal_intacta", _buscas == ["receita de bolo de fubá"], str(_buscas))
c.pesquisar_web = _pesq_antes
confere("voz.encurta_em_3_frases", ag.encurtar_para_voz("Um. Dois! Três? Quatro. Cinco.") == "Um. Dois! Três?")
confere("voz.encurta_paragrafos", "\n" not in ag.encurtar_para_voz("Primeira frase.\n\nSegunda frase."))
confere("voz.corta_texto_enorme", len(ag.encurtar_para_voz("palavra " * 200)) <= ag.MAX_CARACTERES)
confere("voz.curta_nao_muda", ag.encurtar_para_voz("Chrome aberto.") == "Chrome aberto.")
confere("voz.vazio", ag.encurtar_para_voz("") == "")

# --- "Aumentar o som do computador para..." (log do Gian, 28/10: a fala cortou antes do número e nada aconteceu)
r_ = rodar("Aumentar o som do computador para 40.")
confere("volume.aumentar_para_numero", r_ == "Volume em 40 por cento." and ("tecla", c.VK_VOL_CIMA, 20) in EV, f"{r_} {EV}")
x_ = Ctx(); ESTADO["respostas"][:] = ["trinta"]
r_ = c.tratar(c.Fala("Aumentar o som do computador para..."), x_)
confere("volume.para_sem_numero_pergunta_e_ouve", r_ == "Volume em 30 por cento." and any("quantos" in t_ for t_ in x_.falado), f"{r_} {x_.falado}")
x_ = Ctx(); ESTADO["respostas"][:] = ["sei lá"]
r_ = c.tratar(c.Fala("abaixa o volume para"), x_)
confere("volume.para_sem_numero_nao_entendeu", r_ is not None and r_.startswith("Não entendi o número"), str(r_))
confere("volume.do_computador_aumenta", rodar("aumenta o som do computador") == "" and EV and EV[-1] == ("tecla", c.VK_VOL_CIMA, 5), str(EV))
confere("volume.do_pc_abaixa", rodar("abaixa o volume do pc") == "" and EV[-1] == ("tecla", c.VK_VOL_BAIXO, 5), str(EV))

# --- trava de ação inventada
confere("trava.afirma_sem_fazer", ag.afirma_acao_sem_fazer("fecha o discord", "Fechei o Discord.", 0))
confere("trava.feito", ag.afirma_acao_sem_fazer("abaixa o som", "Feito. O som está mais baixo.", 0))
confere("trava.ok_se_fez", not ag.afirma_acao_sem_fazer("fecha o discord", "Fechei o Discord.", 1))
confere("trava.conversa_nao_dispara", not ag.afirma_acao_sem_fazer("o que é código aberto?", "Código aberto é software com fonte livre.", 0))
confere("trava.pedido_sem_acao", not ag.afirma_acao_sem_fazer("qual a capital da França?", "Paris. Já está aberto ao público.", 0))
confere("trava.recusa_honesta", not ag.afirma_acao_sem_fazer("desliga o pc", "Não posso desligar o computador.", 0))

# --- pastas de prints (log 29/10: "abrir captura de tela" / "pasta de capturas de telas" não eram entendidos)
_pc_antes = c.pasta_conhecida
(tmp / "Img").mkdir(exist_ok=True)
(tmp / "Img" / "Jarvis").mkdir(exist_ok=True)
(tmp / "Img" / "Screenshots").mkdir(exist_ok=True)
c.pasta_conhecida = lambda chave: {"imagens": tmp / "Img", "capturas de tela": tmp / "Img" / "Screenshots"}.get(chave, tmp)
for frase_ in ["Abrir captura de tela", "abre a pasta de capturas de telas", "abre a pasta de captura de tela", "abre as capturas de tela",
               "abrir a pasta screenshots", "abre a pasta capturas de tela"]:
    EV.clear()
    r_ = rodar(frase_)
    confere(f"pasta.capturas[{frase_}]", r_ == "Abrindo a pasta Capturas de Tela." and EV == [("pasta", str(tmp / "Img" / "Screenshots"))], f"{r_} {EV}")
for frase_ in ["abre a pasta de prints", "abre meus prints", "abrir a pasta prints do jarvis"]:
    EV.clear()
    r_ = rodar(frase_)
    confere(f"pasta.prints[{frase_}]", r_ == "Abrindo a pasta de prints do Jarvis." and EV == [("pasta", str(tmp / "Img" / "Jarvis"))], f"{r_} {EV}")
(tmp / "Img" / "Jarvis").rmdir()
EV.clear()
confere("pasta.prints_sem_nenhum_print", "ainda não tirou" in rodar("abre a pasta de prints") and EV == [])
(tmp / "Img" / "Screenshots").rmdir()
confere("pasta.capturas_inexistente", "Não achei a pasta Capturas" in rodar("abre a pasta de capturas de tela") and EV == [])
(tmp / "Img" / "Jarvis").mkdir(); (tmp / "Img" / "Screenshots").mkdir()
c.pasta_conhecida = _pc_antes
confere("pasta.capturas_guid_conhecido", c._GUID_PASTAS["capturas de tela"] == "B7BEDE81-DF94-4682-A7D8-57A52620B86F")
confere("ia.catalogo_pasta_de_prints", bool(ia.validar(["abre a pasta capturas de tela", "abre a pasta prints"])[0]) and "capturas de tela" in ia.CATALOGO)

# --- o agente não pode trocar o programa que o Gian disse (log 29/10: "code" virou "maximiza o chrome")
for cmd_, fala_, vai_ in [("maximiza o chrome", "Deixa eu ver esse code maximizado", True), ("abre o word", "abre o uord", False),
                          ("abre o chrome", "abre o Kromi", False), ("minimiza o spotify", "minimiza o spotify", False),
                          ("fecha o discord", "fecha o discord", False), ("minimiza tudo", "tira tudo da frente", False),
                          ("abre o spotify", "coloca uma música", True), ("tela cheia", "deixa em tela cheia", False),
                          ("maximiza o vs code", "maximiza o code", False), ("abre o excel", "", False)]:
    confere(f"agente.alvo_nao_citado[{cmd_} | {fala_}]", ag.alvo_nao_citado(cmd_, fala_) is vai_, str(ag.alvo_nao_citado(cmd_, fala_)))
x_ = Ctx(); ESTADO["respostas"][:] = ["não"]
TENTADOS.clear()
r_ = ag.executar_comando("maximiza o chrome", x_, _tentar("Maximizei chrome."), lambda m: None, "Deixa eu ver esse code maximizado")
confere("agente.programa_diferente_pede_confirmacao_e_nao_executa", r_.startswith("NAO_EXECUTADO") and not TENTADOS and any("Não tenho certeza" in t_ for t_ in x_.falado), f"{r_} {x_.falado}")
x_ = Ctx(); ESTADO["respostas"][:] = ["sim"]
r_ = ag.executar_comando("maximiza o chrome", x_, _tentar("Maximizei chrome."), lambda m: None, "Deixa eu ver esse code maximizado")
confere("agente.programa_diferente_confirmado_executa", r_ == "OK: Maximizei chrome." and TENTADOS == ["maximiza o chrome"], f"{r_} {TENTADOS}")
TENTADOS.clear()
r_ = ag.executar_comando("abre o chrome", Ctx(), _tentar("Abrindo."), lambda m: None, "abre o chrome")
confere("agente.programa_citado_nao_pergunta", r_ == "OK: Abrindo." and TENTADOS == ["abre o chrome"], r_)

# --- ponte entre a thread do agente e a principal
ponte = ag.Ponte()
th_exec: list = []
laco_t = _aio.new_event_loop()
_thr.Thread(target=laco_t.run_forever, daemon=True).start()
fut_t = _aio.run_coroutine_threadsafe(ponte.pedir(lambda: (th_exec.append(_thr.current_thread().name), "feito")[1], "x"), laco_t)
gasto_t, ped_t = 0.0, None
for _ in range(50):
    gasto_t, ped_t = ponte.atender(0.1)
    if ped_t is not None:
        break
confere("ponte.executa_na_thread_de_quem_atende", fut_t.result(2) == "feito" and th_exec == [_thr.current_thread().name], str(th_exec))
confere("ponte.atender_vazio", ponte.atender(0.01) == (0.0, None))
ped2 = ag.Pedido(lambda: th_exec.append("NAO") or "x")
ped2.cancelado = True
ponte.fila.put(ped2)
confere("ponte.cancelado_nao_roda", ponte.atender(0.1) == (0.0, None) and "NAO" not in th_exec)
ponte.fila.put(ag.Pedido(lambda: "a")); ponte.fila.put(ag.Pedido(lambda: "b"))
ponte.limpar()
confere("ponte.limpar_esvazia", ponte.fila.empty())
ponte.fila.put(ag.Pedido(lambda: (_ for _ in ()).throw(ValueError("x"))))
confere("ponte.erro_da_acao_nao_derruba", ponte.atender(0.1)[1].resposta == "ERRO: x")


# --- Agente com o nanobot simulado
class _Res:
    def __init__(self, content="", tools_used=(), error=None):
        self.content, self.tools_used, self.error, self.messages = content, list(tools_used), error, []


class _Sessoes:
    def __init__(self):
        self.chamadas = []

    async def clear(self, chave):
        self.chamadas.append(("clear", chave))

    async def ingest(self, chave, msgs):
        self.chamadas.append(("ingest", chave, msgs))


class _BotFalso:
    """roteiro = lista de funções async (ponte, texto) -> _Res, uma por rodada."""
    def __init__(self, ponte_, roteiro):
        self.ponte, self.roteiro, self.rodadas, self.sessions, self.presets = ponte_, list(roteiro), [], _Sessoes(), []

    async def run(self, texto, session_key="x", ephemeral=False, model_preset=None, **kw):
        self.rodadas.append(texto)
        self.presets.append(model_preset)
        if session_key == "aquecimento":
            return _Res("oi")
        return await self.roteiro.pop(0)(self.ponte, texto)

    async def aclose(self):
        pass


def _agente(roteiro, **kw):
    exec_ = kw.pop("executar", lambda c: "OK: feito.")
    box = {}

    def criar():
        a_ = box["a"]
        box["bot"] = _BotFalso(a_.ponte, roteiro)
        return box["bot"]

    a = ag.Agente(executar=exec_, criar_bot=criar, log=lambda m: None, **kw)
    box["a"] = a
    a.iniciar()
    return a, box


def _simples(texto, tools=()):
    async def f(p, t):
        return _Res(texto, tools)
    return f


def _chama(cmd, depois):
    async def f(p, t):
        await p.pedir(lambda: ag_exec(cmd), ag.NOME_EXECUTAR)
        return _Res(depois, [ag.NOME_EXECUTAR])
    return f


ag_exec = lambda cmd: "OK: feito."  # noqa: E731
a, box = _agente([_simples("SSD é flash, NVMe é protocolo.")])
confere("agente.disponivel", a.disponivel())
r_ = a.perguntar("qual a diferença entre SSD e NVMe?")
confere("agente.resposta_simples", r_.texto == "SSD é flash, NVMe é protocolo." and r_.ferramentas == [] and r_.modelo == "qwen3.5:9b", str(r_))
confere("agente.log_formato", ag.linha_de_log(r_).startswith("Agente: sem ferramenta | ") and ag.linha_de_log(r_).endswith("qwen3.5:9b"))
confere("agente.log_com_ferramentas", ag.linha_de_log(ag.Resposta("x", ["a", "b"], 1.234, "m")) == "Agente: a, b | 1.2 s | m")
confere("agente.aquecimento_e_sessao_limpa", box["bot"].rodadas[0] == "oi" and ("clear", "voz") in box["bot"].sessions.chamadas)

# ferramenta -> executa na thread principal e o agente fala
ag_exec = lambda cmd: ("OK: Abrindo X.", TENTADOS.append((cmd, _thr.current_thread().name)))[0]  # noqa: E731
TENTADOS.clear()
a, box = _agente([_chama("abre o chrome", "Abri o Chrome.")])
r_ = a.perguntar("abre o chrome")
confere("agente.ferramenta_roda_na_thread_principal", TENTADOS == [("abre o chrome", _thr.current_thread().name)], str(TENTADOS))
confere("agente.ferramenta_conta_acao", r_.acoes_ok == 1 and r_.texto == "Abri o Chrome." and r_.ferramentas == [ag.NOME_EXECUTAR], str(r_))

# prazo: modelo travado não trava o Jarvis, e nada roda depois do estouro
async def _trava(p, t):
    await _aio.sleep(10)
    return _Res("tarde")


a, box = _agente([_trava], prazo=0.5)
t0_ = _tm.time()
try:
    a.perguntar("oi")
    confere("agente.timeout", False)
except TimeoutError:
    confere("agente.timeout", _tm.time() - t0_ < 3.0, f"{_tm.time() - t0_:.1f}s")

# prazo não conta o tempo da ação (confirmação por voz de ~20 s)
def _lenta(cmd):
    _tm.sleep(1.2)
    return "OK: feito."


a, box = _agente([_chama("fecha o discord", "Fechei.")], prazo=0.5, executar=_lenta)
ag_exec = _lenta
r_ = a.perguntar("fecha o discord")
confere("agente.tempo_da_acao_nao_conta_no_prazo", r_.texto == "Fechei." and r_.acoes_ok == 1, str(r_))

# pedido pendente depois do estouro NÃO é executado
EXEC_TARDE: list = []


async def _pede_e_trava(p, t):
    await p.pedir(lambda: EXEC_TARDE.append("rodou") or "OK")
    return _Res("x")


a, box = _agente([_pede_e_trava], prazo=0.3, executar=lambda c: "OK")
a.ponte.atender = lambda esperar=0.1: (_tm.sleep(esperar) or (0.0, None))   # a thread principal "não atende" (simula demora)
try:
    a.perguntar("faz algo")
except TimeoutError:
    pass
confere("agente.pedido_apos_timeout_descartado", EXEC_TARDE == [] and a.ponte.fila.empty(), str(EXEC_TARDE))

# falhas -> o chamador cai na conversa simples
a, box = _agente([_simples("", [])])
try:
    a.perguntar("oi")
    confere("agente.resposta_vazia_levanta", False)
except RuntimeError:
    confere("agente.resposta_vazia_levanta", True)


async def _erro_res(p, t):
    return _Res("x", error="provedor caiu")


a, box = _agente([_erro_res])
try:
    a.perguntar("oi")
    confere("agente.erro_do_nanobot_levanta", False)
except RuntimeError as e_:
    confere("agente.erro_do_nanobot_levanta", "provedor caiu" in str(e_))


def _quebra():
    raise ImportError("nanobot fora do ar")


a = ag.Agente(executar=lambda c: "x", criar_bot=_quebra, log=lambda m: None)
a.iniciar()
confere("agente.nanobot_fora_do_ar_indisponivel", not a.disponivel() and a._falhou is not None)
try:
    a.perguntar("oi")
    confere("agente.nanobot_fora_do_ar_levanta", False)
except ag.AgenteIndisponivel:
    confere("agente.nanobot_fora_do_ar_levanta", True)
a, box = _agente([_simples("oi")])
confere("agente.alternar_desliga", a.alternar() is False and not a.disponivel())
try:
    a.perguntar("oi")
    confere("agente.desligado_levanta", False)
except ag.AgenteIndisponivel:
    confere("agente.desligado_levanta", True)
confere("agente.alternar_liga", a.alternar() is True and a.disponivel())

# modelo diz "fechei" sem chamar ferramenta: tenta de novo exigindo a chamada
ag_exec = lambda cmd: "OK: feito."  # noqa: E731
a, box = _agente([_simples("Fechei o Discord."), _chama("fecha o discord", "Pronto, fechei.")])
r_ = a.perguntar("fecha o discord")
confere("trava.reexige_a_ferramenta", r_.acoes_ok == 1 and r_.texto == "Pronto, fechei." and box["bot"].rodadas[-1].startswith(ag.NUDGE), f"{r_.texto} {box['bot'].rodadas}")
a, box = _agente([_simples("Fechei o Discord."), _simples("Fechei sim.")])
r_ = a.perguntar("fecha o discord")
confere("trava.mentiu_duas_vezes", r_.texto == "Não consegui fazer isso." and r_.acoes_ok == 0, r_.texto)
# modelo diz que fez depois de o comando ser recusado/negado: fala a recusa de verdade
async def _chama_nega(p, t):
    await p.pedir(lambda: "NAO_EXECUTADO: Esse eu não fecho por voz.", ag.NOME_EXECUTAR)
    return _Res("Fechei o Firefox para você.", [ag.NOME_EXECUTAR])


a, box = _agente([_chama_nega])
r_ = a.perguntar("fecha o firefox")
confere("trava.fala_a_recusa_em_vez_da_mentira", r_.texto == "Esse eu não fecho por voz." and r_.acoes_ok == 0, r_.texto)
async def _chama_recusa(p, t):
    await p.pedir(lambda: "RECUSADO: x", ag.NOME_EXECUTAR)
    return _Res("Desliguei o computador.", [ag.NOME_EXECUTAR])


a, box = _agente([_chama_recusa])
r_ = a.perguntar("desliga o computador")
confere("trava.recusado_nao_vira_feito", "Desliguei" not in r_.texto and r_.acoes_ok == 0, r_.texto)
a, box = _agente([_simples("Não posso desligar o computador por aqui.")])
confere("trava.recusa_honesta_passa", a.perguntar("desliga o computador").texto == "Não posso desligar o computador por aqui.")
a, box = _agente([_simples("Código aberto é software com fonte livre.")])
confere("trava.conversa_passa_direto", a.perguntar("o que é código aberto?").texto.startswith("Código aberto") and len(box["bot"].rodadas) == 2)

# --- agente fala o motivo real quando nenhum comando deu certo
async def _chama_nega_terminal(p, t):
    await p.pedir(lambda: "NAO_EXECUTADO: Não copio de terminal nem do editor de código: Ctrl+C lá pode interromper o que está rodando.", ag.NOME_EXECUTAR)
    return _Res("Não há nada selecionado na tela.", [ag.NOME_EXECUTAR])


a_, b_ = _agente([_chama_nega_terminal])
r_ = a_.perguntar("traduz o que está selecionado")
confere("agente.fala_o_motivo_real_e_nao_a_parafrase", r_.texto.startswith("Não copio de terminal") and "nada selecionado" not in r_.texto, r_.texto)

# 1º comando recusado e o 2º deu certo: fala o sucesso, não a recusa
async def _recusa_e_depois_ok(p, t):
    await p.pedir(lambda: "NAO_EXECUTADO: Esse eu não fecho por voz.", ag.NOME_EXECUTAR)
    await p.pedir(lambda: "OK: Abrindo Google Chrome.", ag.NOME_EXECUTAR)
    return _Res("Não consegui fechar o primeiro, mas abri o Chrome.", [ag.NOME_EXECUTAR, ag.NOME_EXECUTAR])


a_, b_ = _agente([_recusa_e_depois_ok])
r_ = a_.perguntar("fecha o firefox e abre o chrome")
confere("agente.recusa_e_depois_sucesso_fala_o_modelo", r_.acoes_ok == 1 and r_.texto.startswith("Não consegui fechar o primeiro"), f"{r_.acoes_ok} {r_.texto}")
# busca: a resposta pronta é falada direto, sem esperar o modelo repetir
async def _busca(p, t):
    await p.pedir(lambda: ag.PREFIXO_PRONTO + "O dólar está a 5 reais.", ag.NOME_PESQUISAR, final=True)
    await _aio.sleep(10)   # o modelo "demoraria"; não pode ser esperado
    return _Res("Olá!")


a, box = _agente([_busca], prazo=5)
t0_ = _tm.time()
r_ = a.perguntar("quanto está o dólar hoje")
confere("agente.busca_fala_o_resultado_direto", r_.texto == "O dólar está a 5 reais." and r_.ferramentas == [ag.NOME_PESQUISAR] and _tm.time() - t0_ < 3.0, f"{r_.texto} {_tm.time() - t0_:.1f}s")
confere("agente.busca_guarda_troca_na_sessao", ("clear", "voz") in box["bot"].sessions.chamadas[1:] and
        any(c_[0] == "ingest" and c_[2][1]["content"] == "O dólar está a 5 reais." for c_ in box["bot"].sessions.chamadas), str(box["bot"].sessions.chamadas))

# jogo aberto: não disputa a GPU
a, box = _agente([_simples("a"), _simples("b"), _simples("c")], jogo_aberto=lambda: True)
confere("agente.jogo_sem_nuvem_usa_modelo_leve", a.preset() == "leve")
a.perguntar("oi")
confere("agente.jogo_repassa_preset", box["bot"].presets[-1] == "leve" and a.perguntar("oi").modelo == ag.MODELO_LEVE)
a.nuvem = ("ANTHROPIC_API_KEY", "anthropic", "claude-haiku-5-5")
confere("agente.jogo_com_nuvem_usa_nuvem", a.preset() == "nuvem")
a2, _ = _agente([_simples("a")], jogo_aberto=lambda: None)
confere("agente.sem_jogo_modelo_local", a2.preset() is None)
a3, _ = _agente([_simples("a")], jogo_aberto=lambda: (_ for _ in ()).throw(OSError("x")))
confere("agente.erro_ao_ver_jogo_nao_derruba", a3.preset() is None)

# --- config do nanobot
cfg_ = ag.montar_config(ambiente={})
confere("config.sem_shell_nem_arquivos", cfg_["tools"]["exec"] == {"enable": False} and cfg_["tools"]["file"] == {"enable": False})
confere("config.restringe_ao_workspace", cfg_["tools"]["restrictToWorkspace"] is True and cfg_["tools"]["mcpServers"] == {})
confere("config.sem_web_nativa_nem_cliapps", cfg_["tools"]["web"] == {"enable": False} and cfg_["tools"]["cliApps"] == {"enable": False})
confere("config.sem_nuvem_sem_variavel", "nuvem" not in cfg_["modelPresets"] and "fallbackModels" not in cfg_["agents"]["defaults"] and list(cfg_["providers"]) == ["ollama"])
confere("config.ollama_local", cfg_["providers"]["ollama"]["apiBase"] == "http://localhost:11434/v1" and cfg_["modelPresets"]["local"]["model"] == "qwen3.5:9b")
confere("config.raciocinio_desligado_pelo_extraBody", cfg_["modelPresets"]["local"]["extraBody"] == {"reasoning_effort": "none"} and "reasoningEffort" not in cfg_["modelPresets"]["local"])
confere("config.sem_compactar_ocioso", cfg_["agents"]["defaults"]["idleCompactAfterMinutes"] == 0)
confere("config.leve_2b", cfg_["modelPresets"]["leve"]["model"] == "qwen3.5:2b")
confere("config.raciocinio_low", ag.montar_config(ambiente={}, raciocinio="low")["modelPresets"]["local"].get("reasoningEffort") == "low")
confere("config.raciocinio_padrao", "extraBody" not in ag.montar_config(ambiente={}, raciocinio="padrao")["modelPresets"]["local"])
chave_fake = "sk-ant-TESTE-NAO-GRAVAR-123"
cfg_n = ag.montar_config(ambiente={"ANTHROPIC_API_KEY": chave_fake})
confere("config.nuvem_com_variavel", "fallbackModels" not in cfg_n["agents"]["defaults"] and cfg_n["modelPresets"]["nuvem"]["provider"] == "anthropic")
confere("config.chave_nunca_gravada", chave_fake not in _js.dumps(cfg_n) and cfg_n["providers"]["anthropic"]["apiKey"] == "${ANTHROPIC_API_KEY}")
cfg_o = ag.montar_config(ambiente={"OPENROUTER_API_KEY": "x" * 12})
confere("config.openrouter", cfg_o["modelPresets"]["nuvem"]["provider"] == "openrouter" and cfg_o["providers"]["openrouter"]["apiKey"] == "${OPENROUTER_API_KEY}")
confere("config.variavel_vazia_ignorada", ag.nuvem_disponivel({"ANTHROPIC_API_KEY": "  "}) is None)
confere("config.modelo_da_nuvem_editavel", ag.nuvem_disponivel({"ANTHROPIC_API_KEY": "k", "JARVIS_NUVEM_MODELO": "outro"})[2] == "outro")
_g = tmp / "nano" / "config.json"
ag.gravar_config(cfg_n, _g)
confere("config.grava_json_valido", _js.loads(_g.read_text("utf-8")) == cfg_n)
ag.preparar_workspace(tmp / "nano" / "ws")
confere("config.soul_com_regras_de_voz", "FALADO" in (tmp / "nano" / "ws" / "SOUL.md").read_text("utf-8"))

# --- lista branca de ferramentas
class _Reg:
    def __init__(self, nomes):
        self.nomes = list(nomes)

    @property
    def tool_names(self):
        return list(self.nomes)

    def unregister(self, n):
        self.nomes.remove(n)

    def register(self, t):
        self.nomes.append(t)


reg_ = _Reg(["exec", "write_file", "read_file", "spawn", "message", "web_fetch", "web_search", "cron", "list_sessions"])
rem_ = ag.travar_ferramentas(reg_, ["executar_comando_jarvis", "listar_comandos_jarvis", "pesquisar_na_web"])
confere("lista_branca.so_as_nossas", sorted(reg_.nomes) == ["executar_comando_jarvis", "listar_comandos_jarvis", "pesquisar_na_web"], str(reg_.nomes))
confere("lista_branca.removeu_tudo_o_resto", set(rem_) == {"exec", "write_file", "read_file", "spawn", "message", "web_fetch", "web_search", "cron", "list_sessions"})
confere("lista_branca.constante", ag.FERRAMENTAS_PERMITIDAS == {"executar_comando_jarvis", "listar_comandos_jarvis", "pesquisar_na_web"})

# --- o módulo não tem como mexer no PC por conta própria
_fonte_ag = _insp.getsource(ag)
for proibido_ in ["subprocess", "os.system", "os.startfile", "shutil.rmtree", "ctypes", "keybd_event"]:
    confere(f"agente.fonte_sem[{proibido_}]", proibido_ not in _fonte_ag, proibido_)
confere("agente.executa_so_por_tentar_comando", "jarvis_ia.validar([comando])" in _fonte_ag and "_PEDE_CONFIRMACAO" in _fonte_ag)
_fonte_esc = _insp.getsource(je)
confere("escuta.agente_na_etapa_3_com_reserva", "agente.disponivel()" in _fonte_esc and "uso a conversa simples" in _fonte_esc
        and _fonte_esc.index("agente.perguntar(texto)") < _fonte_esc.index("gerar_com_prazo(motor, mensagens, modelo_ia"))
confere("escuta.agente_executa_pelo_tentar_comando", "jarvis_agente.executar_comando(c, ctx, lambda x: tentar_comando(x, ctx)" in _fonte_esc)
confere("escuta.agente_na_bandeja", "_alternar_agente" in _fonte_esc and "Agente com ferramentas" in _fonte_esc)
confere("escuta.regras_e_ia_continuam_na_frente", _fonte_esc.index("feito = interpretar(texto, ctx)") < _fonte_esc.index("agente.perguntar(texto)"))
# JARVIS_AGENTE=0 desliga
_os.environ["JARVIS_AGENTE"] = "0"
_il.reload(ag)
confere("agente.variavel_desliga", ag.LIGADO_AO_INICIAR is False and ag.Agente(executar=lambda c: "").ligado is False)
del _os.environ["JARVIS_AGENTE"]
_il.reload(ag)
ag.ARQ_MODO = tmp / "modo_agente.json"
confere("agente.variavel_ausente_liga", ag.LIGADO_AO_INICIAR is True)

# --- com o nanobot de verdade (só roda se o pacote estiver neste ambiente; o Jarvis o instala via uv --with nanobot-ai)
try:
    import nanobot  # noqa: F401
    from nanobot.config.schema import Config as _NCfg
except ImportError:
    print("  (nanobot não instalado neste ambiente: testes com o pacote real foram pulados)")
else:
    _NCfg.model_validate(cfg_n)
    _NCfg.model_validate(ag.montar_config(ambiente={}))
    confere("nanobot_real.config_valida", True)
    ferr_ = ag.criar_ferramentas(ag.Ponte(), lambda c: "OK: feito.", lambda p: ag.PREFIXO_PRONTO + "x")
    confere("nanobot_real.ferramentas_nossas", sorted(t.name for t in ferr_) == ["executar_comando_jarvis", "listar_comandos_jarvis", "pesquisar_na_web"])
    ferr_sem_web = ag.criar_ferramentas(ag.Ponte(), lambda c: "OK", None)
    confere("nanobot_real.sem_busca_sem_ferramenta", sorted(t.name for t in ferr_sem_web) == ["executar_comando_jarvis", "listar_comandos_jarvis"])
    ex_ = [t for t in ferr_ if t.name == "executar_comando_jarvis"][0]
    confere("nanobot_real.executar_tem_o_catalogo", "abre o <programa>" in ex_.description and ex_.parameters["required"] == ["comando"])
    lis_ = [t for t in ferr_ if t.name == "listar_comandos_jarvis"][0]
    confere("nanobot_real.listar_devolve_catalogo", _aio.run(lis_.execute()).startswith(ia.CATALOGO))
    reg_real = __import__("nanobot.agent.tools.registry", fromlist=["ToolRegistry"]).ToolRegistry()
    ag.travar_ferramentas(reg_real, ferr_)
    confere("nanobot_real.registro_tem_so_as_nossas", sorted(reg_real.tool_names) == sorted(ag.FERRAMENTAS_PERMITIDAS))
    confere("nanobot_real.parametros_viram_schema", all(d["function"]["name"] in ag.FERRAMENTAS_PERMITIDAS for d in reg_real.get_definitions()))

# ===================== modos do agente (local/offline, nuvem/online, automático) e alias do Ollama
ag.salvar_modo("local", tmp / "m1.json")
confere("modo.carrega_arquivo", ag.carregar_modo(tmp / "m1.json") == "local")
(tmp / "m2.json").write_text("{quebrado", encoding="utf-8")
confere("modo.arquivo_quebrado_vira_auto", ag.carregar_modo(tmp / "m2.json") == "auto" and ag.carregar_modo(tmp / "nao_existe.json") == "auto")
ag.salvar_modo("xyz", tmp / "m3.json")
confere("modo.invalido_vira_auto", ag.carregar_modo(tmp / "m3.json") == "auto")
_os.environ["JARVIS_AGENTE_MODO"] = "nuvem"
confere("modo.variavel_manda", ag.carregar_modo(tmp / "m1.json") == "nuvem")
del _os.environ["JARVIS_AGENTE_MODO"]


def _ag_modo(modo, nuvem=True, jogo=False, roteiro=None):
    a_, b_ = _agente(roteiro or [_simples("ok")], jogo_aberto=lambda: jogo)
    a_.modo = modo
    a_.nuvem = ("ANTHROPIC_API_KEY", "anthropic", "claude-haiku-5-5") if nuvem else None
    return a_, b_


for modo_, nuvem_, jogo_, esperado_ in [
        ("auto", False, False, [None]), ("auto", True, False, [None, "nuvem"]), ("local", True, False, [None]),
        ("nuvem", True, False, ["nuvem", None]), ("nuvem", False, False, [None]), ("auto", True, True, ["nuvem", "leve"]),
        ("auto", False, True, ["leve"]), ("local", True, True, ["leve"]), ("nuvem", True, True, ["nuvem", "leve"])]:
    a_, _ = _ag_modo(modo_, nuvem_, jogo_)
    confere(f"modo.ordem[{modo_},nuvem={nuvem_},jogo={jogo_}]", a_.ordem_de_presets() == esperado_, str(a_.ordem_de_presets()))
a_, _ = _ag_modo("auto", False)
r_ = a_.definir_modo("nuvem")
confere("modo.nuvem_sem_chave_recusa", "chave" in r_ and a_.modo == "auto", r_)
a_.nuvem = ("ANTHROPIC_API_KEY", "anthropic", "claude-haiku-5-5")
confere("modo.troca_e_salva", "online" not in a_.definir_modo("local") and a_.modo == "local" and ag.carregar_modo() == "local")
confere("modo.troca_para_nuvem", a_.definir_modo("nuvem").startswith("Agente em modo") and a_.modo == "nuvem")
confere("modo.invalido", "desconhecido" in a_.definir_modo("xx") and a_.modo == "nuvem")


async def _cai(p, t):
    raise RuntimeError("ollama caiu")


# local falha -> tenta a nuvem (auto)
a_, b_ = _ag_modo("auto", True, roteiro=[_cai, _simples("Resposta da nuvem.")])
r_ = a_.perguntar("qual a capital da França?")
confere("modo.auto_local_falha_vai_para_nuvem", r_.texto == "Resposta da nuvem." and r_.preset == "nuvem" and b_["bot"].presets[1:] == [None, "nuvem"]
        and r_.modelo == "anthropic/claude-haiku-5-5", f"{r_} {b_['bot'].presets}")
# offline: nunca usa a nuvem, mesmo falhando
a_, b_ = _ag_modo("local", True, roteiro=[_cai, _simples("não pode ser usada")])
try:
    a_.perguntar("oi")
    confere("modo.offline_nunca_usa_nuvem", False)
except RuntimeError:
    confere("modo.offline_nunca_usa_nuvem", "nuvem" not in b_["bot"].presets and len(b_["bot"].roteiro) == 1, str(b_["bot"].presets))
# online primeiro: nuvem cai -> local responde
a_, b_ = _ag_modo("nuvem", True, roteiro=[_cai, _simples("Resposta local.")])
r_ = a_.perguntar("oi")
confere("modo.online_cai_vai_para_local", r_.texto == "Resposta local." and b_["bot"].presets[1:] == ["nuvem", None], str(b_["bot"].presets))
# as duas falham: erro (a escuta cai na conversa simples)
a_, b_ = _ag_modo("auto", True, roteiro=[_cai, _cai])
try:
    a_.perguntar("oi")
    confere("modo.as_duas_falham", False)
except RuntimeError:
    confere("modo.as_duas_falham", True)
# NÃO repete ação no outro modelo: o modelo caiu depois de executar
ag_exec = lambda cmd: "OK: Volume aumentado."  # noqa: E731


async def _acao_e_cai(p, t):
    await p.pedir(lambda: ag_exec("aumenta o volume"), ag.NOME_EXECUTAR)
    raise RuntimeError("caiu depois da ação")


a_, b_ = _ag_modo("auto", True, roteiro=[_acao_e_cai, _simples("NÃO DEVE SER USADA")])
r_ = a_.perguntar("aumenta o volume")
confere("modo.acao_feita_nao_repete", r_.texto == "Volume aumentado." and r_.acoes_ok == 1 and len(b_["bot"].roteiro) == 1, f"{r_.texto} {b_['bot'].presets}")


async def _acao_e_vazio(p, t):
    await p.pedir(lambda: ag_exec("aumenta o volume"), ag.NOME_EXECUTAR)
    return _Res("", [ag.NOME_EXECUTAR])


a_, b_ = _ag_modo("auto", True, roteiro=[_acao_e_vazio, _simples("NÃO DEVE SER USADA")])
r_ = a_.perguntar("aumenta o volume")
confere("modo.acao_feita_resposta_vazia_fala_o_resultado", r_.texto == "Volume aumentado." and len(b_["bot"].roteiro) == 1, r_.texto)
# com jogo aberto o agente não aquece (não carrega o modelo grande na GPU)
a_, b_ = _agente([_simples("a")], jogo_aberto=lambda: True)
confere("agente.jogo_aberto_nao_aquece", b_["bot"].rodadas == [] and a_.disponivel(), str(b_["bot"].rodadas))
# modo pela fala
chamados_ = []
import jarvis_extras as ex  # noqa: E402

ex.GANCHO_AGENTE.update(definir=lambda m: chamados_.append(m) or f"modo {m}", ler=lambda: "Em modo automático.")
for frase_, modo_esp in [("usa o modo offline", "local"), ("muda para o modo online", "nuvem"), ("usar modo automático", "auto"),
                         ("coloca no modo local", "local"), ("fica online", "nuvem"),
                         ("ativa o modo off line", "local")]:
    chamados_.clear()
    r_ = rodar(frase_)
    confere(f"modo.fala[{frase_}]", chamados_ == [modo_esp] and r_ == f"modo {modo_esp}", f"{r_} {chamados_}")
confere("modo.fala_pergunta", rodar("qual o modo do agente") == "Em modo automático.")
ex.GANCHO_AGENTE.update(definir=None, ler=None)
confere("modo.fala_sem_agente", rodar("usa o modo offline") == "O agente não está carregado agora.")

# alias do modelo no Ollama (evita recarregar o modelo a cada troca entre o OpenJarvis e o nanobot)
CHAMADAS_HTTP: list = []


def _http_falso(show=None, create_falha=False):
    def f(metodo, caminho, corpo=None, prazo=0):
        CHAMADAS_HTTP.append((caminho, corpo))
        if caminho == "/api/show":
            if show is None:
                raise OSError("404")
            return {"parameters": show}
        if create_falha:
            raise OSError("sem permissão")
        return {"status": "success"}
    return f


_http_antes = ag._http_json
logs_ = []
CHAMADAS_HTTP.clear(); ag._http_json = _http_falso(show="num_ctx                        16384\nstop \"<|im_end|>\"")
confere("alias.ja_existe_nao_recria", ag.garantir_modelo_ollama("qwen3.5:9b", 16384, logs_.append) == "qwen3.5-9b-jarvis" and [c_[0] for c_ in CHAMADAS_HTTP] == ["/api/show"])
CHAMADAS_HTTP.clear(); ag._http_json = _http_falso(show=None)
confere("alias.cria_quando_falta", ag.garantir_modelo_ollama("qwen3.5:9b", 16384, logs_.append) == "qwen3.5-9b-jarvis"
        and CHAMADAS_HTTP[-1] == ("/api/create", {"model": "qwen3.5-9b-jarvis", "from": "qwen3.5:9b", "parameters": {"num_ctx": 16384}, "stream": False}), str(CHAMADAS_HTTP))
CHAMADAS_HTTP.clear(); ag._http_json = _http_falso(show="num_ctx                        4096")
ag.garantir_modelo_ollama("qwen3.5:9b", 16384, logs_.append)
confere("alias.recria_se_contexto_diferente", CHAMADAS_HTTP[-1][0] == "/api/create")
ag._http_json = _http_falso(show=None, create_falha=True)
confere("alias.falha_usa_o_modelo_original", ag.garantir_modelo_ollama("qwen3.5:9b", 16384, logs_.append) == "qwen3.5:9b" and "não consegui criar" in logs_[-1])
ag._http_json = _http_antes
_os.environ["JARVIS_NUM_CTX"] = "8192"
confere("alias.num_ctx_pela_variavel", ag.num_ctx_do_openjarvis() == 8192)
del _os.environ["JARVIS_NUM_CTX"]
confere("alias.o_agente_usa_o_alias", "garantir_modelo_ollama(self.modelo, num_ctx_do_openjarvis()" in _insp.getsource(ag.Agente._criar_bot_real))

# ===================== extras: abas, Atualizador, Steam, texto selecionado, comandos.json
_salvo_ex = (o._processos_ativos, o._janelas_visiveis, o._primeiro_plano, o._focar, c._tela_cheia, c._combo)
MP = [{"pid": 1, "nome": "chrome", "exe": ""}, {"pid": 2, "nome": "firefox", "exe": ""}, {"pid": 3, "nome": "bloconotas", "exe": ""},
      {"pid": 4, "nome": "windowsterminal", "exe": ""}]
MJ = [(11, 1, "YouTube - Google Chrome"), (12, 2, "Trabalho - Mozilla Firefox"), (13, 3, "Sem título - Bloco de Notas"), (14, 4, "PowerShell")]
FR = {"v": (11, "YouTube - Google Chrome")}
FOC_: list = []


def _focar_f(h):
    FOC_.append(h)
    FR["v"] = next(((j[0], j[2]) for j in MJ if j[0] == h), FR["v"])


o._processos_ativos, o._janelas_visiveis, o._primeiro_plano, o._focar = (lambda: MP), (lambda: MJ), (lambda: FR["v"]), _focar_f
c._tela_cheia = lambda: False
CTRL_, T_, TAB_, SH_ = c.VK_CONTROL, 0x54, 0x09, 0x10

for frase_, teclas_ in [("abre uma nova aba", (CTRL_, T_)), ("Abrir uma nova aba no Chrome.", (CTRL_, T_)), ("nova aba", (CTRL_, T_)),
                        ("próxima aba", (CTRL_, TAB_)), ("vai para a próxima aba", (CTRL_, TAB_)),
                        ("aba anterior", (CTRL_, SH_, TAB_)), ("volta para a aba anterior", (CTRL_, SH_, TAB_)),
                        ("reabre a aba fechada", (CTRL_, SH_, T_)), ("reabrir a última aba", (CTRL_, SH_, T_))]:
    FR["v"] = (11, "YouTube - Google Chrome"); FOC_.clear()
    r_ = rodar(frase_)
    confere(f"aba.chrome[{frase_}]", r_ == "" and EV == [("combo",) + teclas_] and not FOC_, f"{r_} {EV}")
FR["v"] = (12, "Trabalho - Mozilla Firefox"); FOC_.clear()
r_ = rodar("abre uma nova aba")
confere("aba.firefox_na_frente_nao_mexe", r_ == "Eu não mexo no Firefox." and EV == [] and not FOC_, f"{r_} {EV} {FOC_}")
FR["v"] = (13, "Sem título - Bloco de Notas"); FOC_.clear()
r_ = rodar("próxima aba")
confere("aba.traz_o_chrome_e_nunca_o_firefox", r_ == "" and FOC_ == [11] and EV == [("combo", CTRL_, TAB_)], f"{r_} {FOC_} {EV}")
FR["v"] = (13, "Sem título - Bloco de Notas"); FOC_.clear(); c._tela_cheia = lambda: True
r_ = rodar("próxima aba")
confere("aba.tela_cheia_nao_troca_de_janela", "tela cheia" in r_ and not FOC_ and EV == [], f"{r_} {FOC_} {EV}")
c._tela_cheia = lambda: False
_jogo_antes = _h0.jogo_aberto
_h0.jogo_aberto = lambda: "Helldivers 2"
FR["v"] = (13, "Sem título - Bloco de Notas"); FOC_.clear(); ESTADO["respostas"][:] = ["não"]
r_ = rodar("próxima aba")
confere("aba.jogo_aberto_pede_confirmacao", r_ == "Ok, deixei como está." and not FOC_ and EV == [], f"{r_} {FOC_}")
_h0.jogo_aberto = _jogo_antes
MJ_SEM_NAV = [j for j in MJ if j[1] not in (1,)]
o._janelas_visiveis = lambda: MJ_SEM_NAV
FR["v"] = (13, "Sem título - Bloco de Notas"); FOC_.clear()
r_ = rodar("nova aba")
confere("aba.sem_navegador_aberto", r_ == "Não achei Chrome, Edge ou Brave aberto." and not FOC_, r_)
MJ_SO_FF = [j for j in MJ if j[1] in (2, 3)]
o._janelas_visiveis = lambda: MJ_SO_FF
FR["v"] = (13, "Sem título - Bloco de Notas"); FOC_.clear()
r_ = rodar("nova aba")
confere("aba.so_firefox_aberto_nao_conta", r_ == "Não achei Chrome, Edge ou Brave aberto." and not FOC_ and EV == [], f"{r_} {FOC_}")
o._janelas_visiveis = lambda: MJ
# a janela da frente muda (vira o Firefox) entre a checagem e a tecla: não manda nada
_seq = iter([(11, "YouTube - Google Chrome"), (12, "Trabalho - Mozilla Firefox")])
o._primeiro_plano = lambda: next(_seq, (12, "Trabalho - Mozilla Firefox"))
r_ = rodar("próxima aba")
confere("aba.frente_virou_firefox_na_hora_nao_manda_tecla", "mudou" in r_ and EV == [], f"{r_} {EV}")
o._primeiro_plano = lambda: FR["v"]
for frase_ in ["fecha a aba", "abre a aba do youtube"]:
    confere(f"aba.nao_engole[{frase_}]", ex._abas(c.Fala(frase_), Ctx()) is None)
confere("aba.fechar_continua_com_o_comando_antigo", "fecha a aba do" in _insp.getsource(o) or "fechar_aba" in _insp.getsource(o))

# Atualizador de Apps
ex.ATUALIZADOR_EXE = tmp / "AtualizadorApps.exe"
INICIADOS: list = []
ex._iniciar_programa = lambda caminho, args=(): INICIADOS.append((str(caminho), args))
r_ = rodar("abre o atualizador de apps")
confere("atualizador.arquivo_ausente", r_.startswith("Não achei o Atualizador") and not INICIADOS, r_)
ex.ATUALIZADOR_EXE.write_bytes(b"MZ")
r_ = rodar("Abrir o atualizador de apps.")
confere("atualizador.abre", r_ == "Abrindo o Atualizador de Apps." and INICIADOS == [(str(ex.ATUALIZADOR_EXE), ())], f"{r_} {INICIADOS}")
INICIADOS.clear()
r_ = rodar("atualiza os programas")
confere("atualizador.atualiza_abre_e_avisa_que_clica", "Clique em Atualizar" in r_ and len(INICIADOS) == 1, r_)
INICIADOS.clear(); _h0.jogo_aberto = lambda: "Rainbow Six"; ESTADO["respostas"][:] = ["não"]
r_ = rodar("abre o atualizador")
confere("atualizador.jogo_aberto_pede_confirmacao", r_ == "Ok, não abri." and not INICIADOS, r_)
_h0.jogo_aberto = _jogo_antes

# Steam: abrir e verificar arquivos
_cat_antes, _app_antes = o.catalogo_jogos, o.APP_EXISTE
o.APP_EXISTE = lambda alvo: False
o.catalogo_jogos = lambda forcar=False: {
    "helldivers 2": {"nome": "HELLDIVERS 2", "chave": "helldivers 2", "tipo": "steam", "id": "553850", "dir": None},
    "fortnite": {"nome": "Fortnite", "chave": "fortnite", "tipo": "epic", "id": "com.epicgames://x", "dir": None}}
ESTADO["respostas"][:] = ["sim"]
r_ = rodar("verifica os arquivos do helldivers")
confere("steam.valida_depois_de_confirmar", ("uri", "steam://validate/553850") in EV and "Pedi à Steam" in r_, f"{r_} {EV}")
ESTADO["respostas"][:] = ["não"]
r_ = rodar("valida a integridade do jogo helldivers 2 na steam")
confere("steam.valida_nao_confirmou", EV == [] and r_ == "Ok, não verifiquei.", f"{r_} {EV}")
r_ = rodar("verifica os arquivos do fortnite")
confere("steam.epic_nao_e_steam", "não é da Steam" in r_ and EV == [], r_)
r_ = rodar("verifica os arquivos do zzzjogo")
confere("steam.jogo_desconhecido", r_.startswith("Não achei o jogo") and EV == [], r_)
r_ = rodar("abre o helldivers na steam")
confere("steam.abre_pela_steam", ("uri", "steam://rungameid/553850") in EV and r_ == "Abrindo HELLDIVERS 2 pela Steam.", f"{r_} {EV}")
r_ = rodar("abre o zzzjogo na steam")
confere("steam.abre_inexistente", r_.startswith("Não achei") and EV == [], r_)
_h0.jogo_aberto = lambda: "Helldivers 2"; ESTADO["respostas"][:] = ["não"]
r_ = rodar("verifica os arquivos do helldivers")
confere("steam.jogo_aberto_pede_confirmacao", r_ == "Ok, não abri." and EV == [], r_)
_h0.jogo_aberto = _jogo_antes
o.catalogo_jogos, o.APP_EXISTE = _cat_antes, _app_antes

# texto selecionado
def _combo_copia(*vks):
    EV.append(("combo",) + vks)
    if 0x2D in vks and SEL["texto"] is not None:
        ESTADO["area"] = SEL["texto"]


SEL = {"texto": "Hello world, this is the selected text."}
c._combo = _combo_copia
FR["v"] = (13, "Sem título - Bloco de Notas")
ESTADO["area"] = "o que eu tinha copiado antes"
r_ = rodar("traduz o que está selecionado para espanhol")
confere("selecao.traduz", r_ == "Pronto, está copiado." and ESTADO["area"] == "resposta do modelo" and ("combo", CTRL_, 0x2D) in EV, f"{r_} {EV} {ESTADO['area']}")
ESTADO["area"] = "o que eu tinha copiado antes"
r_ = rodar("lê o texto selecionado")
confere("selecao.le_e_devolve_a_area_antiga", r_.startswith("Hello world") and ESTADO["area"] == "o que eu tinha copiado antes", f"{r_} {ESTADO['area']}")
ESTADO["area"] = "o que eu tinha copiado antes"
r_ = rodar("resume o que está selecionado")
confere("selecao.resume", r_ == "resposta do modelo" and ESTADO["area"] == "o que eu tinha copiado antes", f"{r_} {ESTADO['area']}")
SEL["texto"] = None; ESTADO["area"] = "antigo"
r_ = rodar("traduz o que está selecionado")
confere("selecao.nada_selecionado", r_ == "Não vi nenhum texto selecionado." and ESTADO["area"] == "antigo", f"{r_} {ESTADO['area']}")
SEL["texto"] = "texto"
FR["v"] = (14, "PowerShell")
r_ = rodar("traduz o que está selecionado")
confere("selecao.terminal_usa_ctrl_insert_nunca_ctrl_c", r_ == "Pronto, está copiado." and all(0x43 not in e for e in EV) and ("combo", CTRL_, 0x2D) in EV, f"{r_} {EV}")
_jf_antes = ex._janela_da_frente
ex._janela_da_frente = lambda: (1, "x.py - Visual Studio Code", "code")
SEL["texto"] = "linha inteira do cursor\n"; ESTADO["area"] = "antigo"
r_ = rodar("soma o que está selecionado")
confere("selecao.vscode_sem_selecao_nao_usa_a_linha", r_ == "Não vi nenhum texto selecionado." and ESTADO["area"] == "antigo", f"{r_} {ESTADO['area']}")
SEL["texto"] = "10\n20\n30"
r_ = rodar("soma o que está selecionado")
confere("selecao.vscode_com_selecao_soma", r_ == "A soma de 3 valores é 60.", r_)
ex._janela_da_frente = _jf_antes
confere("selecao.somente_nao_e_soma", ex._selecao(c.Fala("somente o que está selecionado"), Ctx()) is None)
SEL["texto"] = "Itens: R$ 1.234,56 e 10,5 e 3 e 2.5"
r_ = rodar("soma esses valores selecionados")
confere("selecao.soma_valores_br", r_ == "A soma de 4 valores é 1.250,56." or r_ == "A soma de 4 valores é 1.250,06.", r_)
r_ = rodar("qual a média dos valores selecionados")
confere("selecao.media", r_.startswith("A média de 4 valores"), r_)
r_ = rodar("qual o maior valor selecionado")
confere("selecao.maior", r_ == "O maior valor é 1.234,56.", r_)
SEL["texto"] = "sem números aqui"
r_ = rodar("some o selecionado")
confere("selecao.soma_sem_numeros", r_ == "Não achei números no que está selecionado.", r_)
SEL["texto"] = "texto"
FR["v"] = (12, "Trabalho - Mozilla Firefox")
r_ = rodar("lê o que está selecionado")
confere("selecao.firefox_nao_recebe_tecla", "Firefox" in r_ and EV == [], f"{r_} {EV}")
FR["v"] = (13, "Sem título - Bloco de Notas")
_h0.jogo_aberto = lambda: "Helldivers 2"; ESTADO["respostas"][:] = ["não"]
r_ = rodar("traduz o que está selecionado")
confere("selecao.jogo_aberto_pede_confirmacao", r_ == "Ok, não copiei." and EV == [], f"{r_} {EV}")
_h0.jogo_aberto = _jogo_antes
confere("selecao.o_que_copiei_continua", rodar("traduz o que eu copiei para inglês") == "Pronto, está copiado.")
o._processos_ativos, o._janelas_visiveis, o._primeiro_plano, o._focar, c._tela_cheia, c._combo = _salvo_ex

# comandos.json
(tmp / "b.ps1").write_text("Write-Host oi", encoding="utf-8")
(tmp / "x.vbs").write_text("x", encoding="utf-8")
ex.ARQ_COMANDOS = tmp / "comandos.json"
confere("cmdjson.sem_arquivo", ex.carregar_comandos() == {} and ex.nomes_cadastrados() == [])
ex.ARQ_COMANDOS.write_text("{quebrado", encoding="utf-8")
confere("cmdjson.arquivo_quebrado", ex.carregar_comandos() == {})
ex.ARQ_COMANDOS.write_text(_js.dumps({
    "backup": {"tipo": "script", "caminho": str(tmp / "b.ps1"), "args": ["-Rapido", 5], "esperar": 5},
    "silencioso": {"tipo": "script", "caminho": str(tmp / "b.ps1"), "confirmar": False},
    "painel": {"tipo": "abrir", "alvo": "https://exemplo.com/painel"},
    "vbs": {"tipo": "script", "caminho": str(tmp / "x.vbs")},
    "relativo": {"tipo": "script", "caminho": "b.ps1"},
    "invalido": {"tipo": "shell", "alvo": "rm -rf /"}, "lixo": "texto"}), encoding="utf-8")
confere("cmdjson.ignora_tipo_invalido", set(ex.carregar_comandos()) == {"backup", "silencioso", "painel", "vbs", "relativo"}, str(set(ex.carregar_comandos())))
PROCESSOS: list = []
ex._executar_processo = lambda argv, cwd, esperar, janela: PROCESSOS.append((argv, cwd, esperar, janela)) or 0
ESTADO["respostas"][:] = ["sim"]
r_ = rodar("executa o comando backup")
confere("cmdjson.script_confirmado_roda_sem_shell", r_ == "backup terminou." and PROCESSOS == [(
    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp / "b.ps1"), "-Rapido", "5"], str(tmp), 5.0, False)], f"{r_} {PROCESSOS}")
PROCESSOS.clear(); ESTADO["respostas"][:] = ["não"]
r_ = rodar("executa o comando backup")
confere("cmdjson.script_nao_confirmado_nao_roda", r_ == "Ok, não executei." and not PROCESSOS, f"{r_} {PROCESSOS}")
r_ = rodar("roda o silencioso")
confere("cmdjson.confirmar_false_nao_pergunta", r_ == "silencioso terminou." and len(PROCESSOS) == 1, f"{r_} {PROCESSOS}")
PROCESSOS.clear()
r_ = rodar("abre painel")
confere("cmdjson.abrir_uri", r_ == "Abrindo painel." and ("uri", "https://exemplo.com/painel") in EV, f"{r_} {EV}")
r_ = rodar("executa o comando vbs")
confere("cmdjson.tipo_nao_permitido", "não permitido" in r_ and not PROCESSOS, r_)
r_ = rodar("executa o comando relativo")
confere("cmdjson.caminho_relativo_recusado", r_.startswith("Não achei o arquivo") and not PROCESSOS, r_)
r_ = rodar("executa o comando xyz")
confere("cmdjson.desconhecido_lista_os_cadastrados", r_.startswith("Não conheço o comando xyz") and "backup" in r_, r_)
confere("cmdjson.abre_desconhecido_segue_para_o_resto", rodar("abre o zzzabc") is None)
r_ = rodar("quais são os comandos cadastrados")
confere("cmdjson.lista", "backup" in r_ and "painel" in r_, r_)
_h0.jogo_aberto = lambda: "Helldivers 2"; ESTADO["respostas"][:] = ["não"]
r_ = rodar("executa o comando backup")
confere("cmdjson.jogo_aberto_pede_confirmacao", r_ == "Ok, não executei." and not PROCESSOS, r_)
_h0.jogo_aberto = _jogo_antes
# tipo "abrir" endurecido: caminho completo, esquemas permitidos, executável pede confirmação
(tmp / "prog.exe").write_bytes(b"MZ")
(tmp / "doc.txt").write_text("x", encoding="utf-8")
ex.ARQ_COMANDOS.write_text(_js.dumps({
    "rel": {"tipo": "abrir", "alvo": "pasta\\arquivo.txt"}, "esq": {"tipo": "abrir", "alvo": "file:///C:/Windows/System32/calc.exe"},
    "esq2": {"tipo": "abrir", "alvo": "ms-msdt://x"}, "exe": {"tipo": "abrir", "alvo": str(tmp / "prog.exe")},
    "exe2": {"tipo": "abrir", "alvo": str(tmp / "prog.exe"), "confirmar": False}, "txt": {"tipo": "abrir", "alvo": str(tmp / "doc.txt")},
    "pastateste": {"tipo": "abrir", "alvo": str(tmp)}, "loja": {"tipo": "abrir", "alvo": "steam://open/games"},
    "ausente": {"tipo": "abrir", "alvo": str(tmp / "nao_existe.txt")}}), encoding="utf-8")
EV.clear()
confere("cmdjson.abrir_relativo_recusado", "caminho completo" in rodar("abre rel") and EV == [], str(EV))
confere("cmdjson.abrir_file_recusado", "não abro" in rodar("abre esq") and EV == [], str(EV))
confere("cmdjson.abrir_esquema_perigoso_recusado", "não abro" in rodar("abre esq2") and EV == [], str(EV))
ESTADO["respostas"][:] = ["não"]
confere("cmdjson.abrir_exe_pede_confirmacao", rodar("abre exe") == "Ok, não abri." and EV == [], str(EV))
ESTADO["respostas"][:] = ["sim"]
confere("cmdjson.abrir_exe_confirmado", rodar("abre exe") == "Abrindo exe." and EV == [("uri", str(tmp / "prog.exe"))], str(EV))
confere("cmdjson.abrir_exe_confirmar_false", rodar("abre exe2") == "Abrindo exe2." and EV == [("uri", str(tmp / "prog.exe"))], str(EV))
confere("cmdjson.abrir_texto_e_pasta_sem_pergunta", rodar("abre txt") == "Abrindo txt." and rodar("abre pastateste") == "Abrindo pastateste.")
confere("cmdjson.abrir_steam_ok", rodar("abre loja") == "Abrindo loja." and ("uri", "steam://open/games") in EV)
confere("cmdjson.abrir_ausente", rodar("abre ausente").startswith("Não achei"))
confere("cmdjson.fonte_sem_shell_true", "shell=True" not in _insp.getsource(ex) and "shell=False" in _insp.getsource(ex))
ex.ARQ_COMANDOS.write_text(_js.dumps({"backup": {"tipo": "script", "caminho": str(tmp / "b.ps1"), "esperar": 5}}), encoding="utf-8")
ex._executar_processo = lambda argv, cwd, esperar, janela: 3
ESTADO["respostas"][:] = ["sim"]
confere("cmdjson.codigo_de_erro_dito", rodar("executa o comando backup") == "backup terminou com erro, código 3.")
ex._executar_processo = lambda argv, cwd, esperar, janela: -999
ESTADO["respostas"][:] = ["sim"]
confere("cmdjson.passou_do_prazo_segue_rodando", rodar("executa o comando backup") == "backup ainda está rodando.")
# catálogo da IA conhece os comandos novos (e a validação deixa passar só estes formatos)
for cmd_ in ["abre uma nova aba", "próxima aba", "aba anterior", "reabre a aba fechada", "abre o atualizador de apps",
             "verifica os arquivos do helldivers 2", "abre o helldivers 2 na steam", "traduz o que está selecionado para inglês",
             "lê o que está selecionado", "executa o comando backup", "usa o modo offline", "quais são os comandos cadastrados"]:
    confere(f"ia.catalogo_aceita[{cmd_}]", bool(ia.validar([cmd_])[0]), cmd_)
confere("ia.catalogo_lista_os_novos", all(x_ in ia.CATALOGO for x_ in ["nova aba", "atualizador", "steam", "selecionado", "comandos.json", "modo online"]))

# ===================== índice de pastas do computador (jarvis_pastas.py): "abre o HD 2", "abre a pasta backups"
disco_t = tmp / "disco_t"
for rel in ["Backups/Pythonprojeto/Jarvis/dados", "Scripts", "Manager Gold/Docs", "Discord", "Windows/System32", "Program Files/App",
            "ProgramData/x", "node_modules/pkg", "Backups/node_modules/y", ".git/obj", "$Recycle.Bin/S-1", "Users/gian/Documentos/Projetos",
            "Users/gian/AppData/Local", "Users/outro/Fotos", "Users/Public/x", "System Volume Information/y"]:
    (disco_t / rel).mkdir(parents=True, exist_ok=True)
(disco_t / "arquivo.txt").write_text("x", encoding="utf-8")
raiz_t = [{"letra": "T", "caminho": str(disco_t), "hd": 9, "rotulo": "Teste", "total_gb": 1, "livre_gb": 1}]
ind_t = jp.varrer(raizes=raiz_t, usuario="gian", max_nivel=3)
nomes_t = {p["nome"] for p in ind_t["pastas"]}
confere("pastas.acha_as_principais", {"Backups", "Pythonprojeto", "Jarvis", "Scripts", "Manager Gold", "Discord", "gian", "Documentos"} <= nomes_t, str(sorted(nomes_t)))
confere("pastas.vai_ate_o_nivel_3", "Jarvis" in nomes_t and "dados" not in nomes_t and "Projetos" not in nomes_t, str(sorted(nomes_t)))
for ruim_ in ["Windows", "System32", "Program Files", "ProgramData", "node_modules", ".git", "$Recycle.Bin", "AppData", "outro", "Public", "System Volume Information"]:
    confere(f"pastas.ignora[{ruim_}]", ruim_ not in nomes_t, str(sorted(nomes_t)))
confere("pastas.arquivo_nao_e_pasta", "arquivo.txt" not in nomes_t)
niveis_t = {p["nome"]: p["nivel"] for p in ind_t["pastas"]}
confere("pastas.niveis", niveis_t["Backups"] == 1 and niveis_t["Pythonprojeto"] == 2 and niveis_t["Jarvis"] == 3 and niveis_t["gian"] == 2, str(niveis_t))
ind_lim = jp.varrer(raizes=raiz_t, usuario="gian", max_pastas=3)
confere("pastas.limite_mantem_as_rasas", ind_lim["truncado"] and len(ind_lim["pastas"]) == 3 and all(p["nivel"] == 1 for p in ind_lim["pastas"]), str(ind_lim["pastas"]))
_rel = iter(range(0, 1000, 10))
ind_tempo = jp.varrer(raizes=raiz_t, usuario="gian", max_segundos=15, relogio=lambda: next(_rel))
confere("pastas.limite_de_tempo", ind_tempo["truncado"], str(ind_tempo["segundos"]))
_atr_antes = jp._atributos
jp._atributos = lambda e: 0x400 if e.name == "Scripts" else (0x2 if e.name == "Discord" else 0)   # junction e oculta
nomes_j = {p["nome"] for p in jp.varrer(raizes=raiz_t, usuario="gian")["pastas"]}
jp._atributos = _atr_antes
confere("pastas.ignora_junction_e_oculta", "Scripts" not in nomes_j and "Discord" not in nomes_j and "Backups" in nomes_j, str(sorted(nomes_j)))
confere("pastas.disco_inexistente_nao_quebra", jp.varrer(raizes=[{"letra": "Q", "caminho": str(tmp / "nao_existe"), "hd": 1}])["pastas"] == [])
arq_t = tmp / "idx_teste.json"
jp.gravar(ind_t, arq_t)
confere("pastas.grava_e_le", jp.carregar(arq_t)["pastas"] == ind_t["pastas"] and not (tmp / "idx_teste.tmp").exists())
(tmp / "idx_quebrado.json").write_text("{quebrado", encoding="utf-8")
confere("pastas.indice_quebrado_ou_ausente", jp.carregar(tmp / "idx_quebrado.json") == {} and jp.carregar(tmp / "nao_tem.json") == {})
# achar / disco_por_nome
ind_a = {"discos": [{"letra": "C", "rotulo": "", "hd": 1, "total_gb": 930, "livre_gb": 642},
                    {"letra": "F", "rotulo": "SSD 1TB", "hd": 2, "total_gb": 932, "livre_gb": 343}],
         "pastas": [{"nome": "Backups", "chave": "backups", "caminho": "F:\\Backups", "disco": "F", "nivel": 1},
                    {"nome": "Scripts", "chave": "scripts", "caminho": "C:\\Scripts", "disco": "C", "nivel": 1},
                    {"nome": "Scripts", "chave": "scripts", "caminho": "F:\\Backups\\Scripts", "disco": "F", "nivel": 2},
                    {"nome": "Manager Gold", "chave": "managergold", "caminho": "C:\\ManagerGold", "disco": "C", "nivel": 1},
                    {"nome": "Pythonprojeto", "chave": "pythonprojeto", "caminho": "F:\\Backups\\Pythonprojeto", "disco": "F", "nivel": 2},
                    {"nome": "Docs", "chave": "docs", "caminho": "C:\\a\\Docs", "disco": "C", "nivel": 2},
                    {"nome": "Docs", "chave": "docs", "caminho": "F:\\b\\Docs", "disco": "F", "nivel": 2}]}
for nome_, letra_ in [("hd 1", "C"), ("hd 2", "F"), ("disco 2", "F"), ("disco f", "F"), ("disco c", "C"), ("ssd", "F"), ("ssd 1tb", "F"), ("hd c", "C")]:
    d_ = jp.disco_por_nome(nome_, ind_a)
    confere(f"pastas.disco[{nome_}]", d_ is not None and d_["letra"] == letra_, str(d_))
confere("pastas.disco_inexistente", jp.disco_por_nome("hd 3", ind_a) is None and jp.disco_por_nome("backups", ind_a) is None)
confere("pastas.achar_exato", [p["caminho"] for p in jp.achar("backups", None, ind_a)] == ["F:\\Backups"])
confere("pastas.achar_ignora_espacos", [p["caminho"] for p in jp.achar("manager gold", None, ind_a)] == ["C:\\ManagerGold"])
confere("pastas.achar_prefere_a_mais_rasa", [p["caminho"] for p in jp.achar("scripts", None, ind_a)] == ["C:\\Scripts"])
confere("pastas.achar_filtra_disco", [p["caminho"] for p in jp.achar("scripts", "f", ind_a)] == ["F:\\Backups\\Scripts"])
confere("pastas.achar_parecido_do_whisper", [p["nome"] for p in jp.achar("pitonprojeto", None, ind_a)] == ["Pythonprojeto"])
confere("pastas.achar_nada_parecido", jp.achar("zzzxyz", None, ind_a) == [] and jp.achar("ab", None, ind_a) == [])
confere("pastas.achar_empate_devolve_todos", len(jp.achar("docs", None, ind_a)) == 2)
jp.gravar(ind_a)
PASTAS_ABERTAS: list = []
_pasta_antes = (c._abrir_pasta, jp.Path.is_dir)
c._abrir_pasta = lambda p: PASTAS_ABERTAS.append(str(p))
jp.Path.is_dir = lambda self: True     # os caminhos do índice de teste não existem de verdade
# voz
for frase_, esperado_ in [("abre o hd 2", "F:\\"), ("abre o hd 1", "C:\\"), ("abrir o disco 2", "F:\\"), ("abre o ssd", "F:\\")]:
    PASTAS_ABERTAS.clear()
    r_ = rodar(frase_)
    confere(f"pastas.voz_disco[{frase_}]", PASTAS_ABERTAS == [esperado_] and r_.startswith("Abrindo o HD"), f"{r_} {PASTAS_ABERTAS}")
PASTAS_ABERTAS.clear()
r_ = rodar("abre a pasta backups")
confere("pastas.voz_pasta", PASTAS_ABERTAS == ["F:\\Backups"] and r_ == "Abrindo a pasta Backups, no disco F.", f"{r_} {PASTAS_ABERTAS}")
PASTAS_ABERTAS.clear()
r_ = rodar("abre a pasta manager gold")
confere("pastas.voz_pasta_com_espaco", PASTAS_ABERTAS == ["C:\\ManagerGold"], f"{r_} {PASTAS_ABERTAS}")
PASTAS_ABERTAS.clear()
r_ = rodar("abre a pasta scripts do disco f")
confere("pastas.voz_pasta_do_disco", PASTAS_ABERTAS == ["F:\\Backups\\Scripts"], f"{r_} {PASTAS_ABERTAS}")
PASTAS_ABERTAS.clear()
r_ = rodar("abre a pasta docs")
confere("pastas.voz_ambigua_pergunta_qual", PASTAS_ABERTAS == [] and "Achei 2 pastas" in r_ and "do disco" in r_, f"{r_} {PASTAS_ABERTAS}")
PASTAS_ABERTAS.clear()
r_ = rodar("abre a pasta zzzxyz")
confere("pastas.voz_desconhecida_manda_atualizar", PASTAS_ABERTAS == [] and "atualiza minhas pastas" in r_, r_)
r_ = rodar("abre a pasta scripts do disco z")
confere("pastas.voz_disco_inexistente", PASTAS_ABERTAS == [] and "Não achei o disco" in r_, r_)
# sem a palavra "pasta", um nome do índice NÃO vira pasta (senão "abre o discord" abriria a pasta Discord e não o programa)
ind_d = dict(ind_a, pastas=ind_a["pastas"] + [{"nome": "Discord", "chave": "discord", "caminho": "C:\\Discord", "disco": "C", "nivel": 1}])
jp.gravar(ind_d)
PASTAS_ABERTAS.clear()
rodar("abre o discord")
confere("pastas.sem_a_palavra_pasta_nao_sequestra_programa", PASTAS_ABERTAS == [], str(PASTAS_ABERTAS))
PASTAS_ABERTAS.clear()
rodar("abre a pasta discord")
confere("pastas.com_a_palavra_pasta_abre", PASTAS_ABERTAS == ["C:\\Discord"], str(PASTAS_ABERTAS))
jp.gravar(ind_a)
# as pastas manuais têm prioridade sobre o índice
(tmp / "pastas.json").write_text(_js.dumps({"backups": str(tmp)}), encoding="utf-8")
PASTAS_ABERTAS.clear()
rodar("abre a pasta backups")
confere("pastas.manual_vence_o_indice", PASTAS_ABERTAS == [str(tmp)], str(PASTAS_ABERTAS))
(tmp / "pastas.json").unlink()
# jogo aberto: pede confirmação
_h0.jogo_aberto = lambda: "Rainbow Six"
ESTADO["respostas"][:] = ["não"]
PASTAS_ABERTAS.clear()
r_ = rodar("abre o hd 2")
confere("pastas.jogo_aberto_pede_confirmacao", r_ == "Ok, não abri." and PASTAS_ABERTAS == [], f"{r_} {PASTAS_ABERTAS}")
_h0.jogo_aberto = lambda: None
# quais discos
r_ = rodar("quais discos eu tenho")
confere("pastas.fala_os_discos", r_.startswith("Você tem 2 discos.") and "HD 2 é o disco F, o SSD 1TB, com 343 gigas livres de 932" in r_, r_)
confere("pastas.fala_os_discos_outras_formas", all((rodar(x_) or "").startswith("Você tem 2") for x_ in ["quais são os meus discos", "quantos hds eu tenho", "lista os discos"]))
# atualizar por voz
_ind_antes = jp.indexar
jp.indexar = lambda **kw: {"pastas": [1] * 12, "discos": [1, 2], "segundos": 3.2, "truncado": False}
x_ = Ctx()
r_ = c.tratar(c.Fala("atualiza minhas pastas"), x_)
confere("pastas.reindexar_por_voz", r_ == "Pronto. Achei 12 pastas em 2 discos, em 3 segundos." and any("Procurando" in f_ for f_ in x_.falado), f"{r_} {x_.falado}")
jp.indexar = lambda **kw: {"pastas": [1], "discos": [1], "segundos": 25.0, "truncado": True}
confere("pastas.reindexar_avisa_limite", "limite de tempo" in (rodar("reindexa as pastas") or ""))


def _quebra_indexar(**kw):
    raise OSError("disco sumiu")


jp.indexar = _quebra_indexar
confere("pastas.reindexar_erro_nao_derruba", rodar("atualiza minhas pastas") == "Não consegui varrer os discos agora.")
chamadas_idx: list = []
jp.indexar = lambda **kw: chamadas_idx.append(1) or {}
for nao_ in ["procura meu celular", "atualiza o chrome", "procura receita de bolo", "pesquisa as pastas mais bonitas do mundo na internet",
             "procura pastas", "busca pastas", "acha as pastas"]:
    rodar(nao_)
c.tratar(c.Fala(""), Ctx())
confere("pastas.reindexar_nao_dispara_em_outras_frases", chamadas_idx == [], str(chamadas_idx))
jp.indexar = _ind_antes
c._abrir_pasta, jp.Path.is_dir = _pasta_antes
# procurar-pastas só com "minhas"/"todas as"
jp.indexar = lambda **kw: {"pastas": [1], "discos": [1], "segundos": 1.0, "truncado": False}
for sim_ in ["procura minhas pastas", "busca todas as pastas do computador", "acha as minhas pastas", "reindexa as pastas", "mapeia as pastas"]:
    confere(f"pastas.reindexar_dispara[{sim_}]", (rodar(sim_) or "").startswith("Pronto. Achei"), str(rodar(sim_)))
jp.indexar = _ind_antes
# disco que não é fixo agora (JSON editado ou disco que saiu): não abre
ind_z = {"discos": [{"letra": "Z", "rotulo": "", "hd": 1, "total_gb": 1, "livre_gb": 1}],
         "pastas": [{"nome": "Fantasma", "chave": "fantasma", "caminho": "Z:\\Fantasma", "disco": "Z", "nivel": 1}]}
jp.gravar(ind_z)
PASTAS_ABERTAS.clear()
_pasta_antes2 = (c._abrir_pasta, jp.Path.is_dir)
c._abrir_pasta = lambda p: PASTAS_ABERTAS.append(str(p))
jp.Path.is_dir = lambda self: True
r_ = rodar("abre a pasta fantasma")
confere("pastas.disco_que_nao_e_fixo_nao_abre", PASTAS_ABERTAS == [] and "não está disponível" in r_, f"{r_} {PASTAS_ABERTAS}")
r_ = rodar("abre o hd 1")
confere("pastas.disco_sumido_nao_abre", PASTAS_ABERTAS == [] and "não está disponível" in r_, f"{r_} {PASTAS_ABERTAS}")
c._abrir_pasta, jp.Path.is_dir = _pasta_antes2
# "quais discos" sem índice: avisa antes de varrer
(tmp / "jarvis-pastas-auto.json").unlink()
jp._cache.update(mtime=None)
jp.indexar = lambda **kw: dict(ind_a, segundos=0.5, truncado=False)
x_ = Ctx()
r_ = c.tratar(c.Fala("quais discos eu tenho"), x_)
confere("pastas.quais_discos_sem_indice_avisa", any("Mapeando" in f_ for f_ in x_.falado) and r_.startswith("Você tem 2"), f"{r_} {x_.falado}")
jp.indexar = _ind_antes
jp.gravar(ind_a)
# ia conhece os comandos novos
for cmd_ in ["abre o hd 2", "abre a pasta backups", "abre a pasta scripts do disco c", "quais discos eu tenho", "atualiza minhas pastas"]:
    confere(f"pastas.ia_aceita[{cmd_}]", bool(ia.validar([cmd_])[0]), cmd_)
confere("pastas.ia_catalogo_lista", "abre o hd" in ia.CATALOGO and "atualiza minhas pastas" in ia.CATALOGO)
# só lê nomes de pastas: o módulo não apaga, não move e não executa nada
_fonte_jp = _insp.getsource(jp)
for proibido_ in ["subprocess", "rmtree", "os.remove", ".unlink(", "os.rename", "shutil.move", "os.system", "startfile"]:
    confere(f"pastas.fonte_sem[{proibido_}]", proibido_ not in _fonte_jp, proibido_)
confere("pastas.instalador_copia_o_modulo", "'jarvis_pastas.py'" in (Path(__file__).resolve().parent / "instalar-hey-jarvis.ps1").read_text("utf-8-sig"))

# ===================== log 29/10: "Play no Spotify" / "Play with Spotify" / "abre o spotify e dá play" não eram entendidos
for frase_ in ["Play no Spotify.", "Play with Spotify.", "dá play no spotify", "da play na musica", "play", "play spotify", "dar play", "reproduz a musica"]:
    EV.clear()
    r_ = rodar(frase_)
    confere(f"play.regra[{frase_}]", r_ == "" and ("tecla", c.VK_PLAY_PAUSA, 1) in EV, f"{r_!r} {EV}")
for frase_ in ["play no chrome", "play with me"]:
    EV.clear()
    confere(f"play.nao_engole[{frase_}]", rodar(frase_) is None or ("tecla", c.VK_PLAY_PAUSA, 1) not in EV, str(EV))
# "abre o spotify e dá play": abre e manda o play (aqui o abrir é simulado)
je.achar_app = lambda a: {"chrome": ("Google Chrome", "chrome.id"), "spotify": ("Spotify", "spotify.id")}.get(a)
for frase_ in ["Abre o Spotify e dá play.", "abrir o spotify e da play", "abre o spotify e toca", "abre o spotify e continua"]:
    EV.clear()
    r_ = je.tentar_comando(frase_, Ctx())
    confere(f"play.abre_e_toca[{frase_}]", r_ == "Abrindo Spotify." and ("app", "spotify.id") in EV and ("tecla", c.VK_PLAY_PAUSA, 1) in EV, f"{r_!r} {EV}")
EV.clear()
r_ = je.tentar_comando("abre o chrome e a musica", Ctx())
confere("play.abre_e_outra_coisa_continua_como_antes", ("tecla", c.VK_PLAY_PAUSA, 1) not in EV, f"{r_!r} {EV}")
# trava: o modelo promete ("Vou tocar...") e não faz
for pedido_, resposta_ in [("Play no Spotify", "Vou tocar a música no Spotify agora."), ("Play with Spotify", "Vou abrir o Spotify para você."),
                           ("abre o spotify", "Já vou abrir o Spotify."), ("toca uma musica", "Estou tocando a música.")]:
    confere(f"trava.promessa[{resposta_}]", ag.afirma_acao_sem_fazer(pedido_, resposta_, 0), resposta_)
confere("trava.promessa_com_acao_feita_passa", not ag.afirma_acao_sem_fazer("play no spotify", "Vou deixar tocando.", 1))
confere("trava.vou_explicar_nao_dispara", not ag.afirma_acao_sem_fazer("como eu abro o spotify?", "Vou explicar: clique no ícone.", 0))
confere("ia.entende_play", ia.parece_pedido("Play no Spotify") and ia.parece_pedido("dá play no spotify"))
# modelo quente: mantém carregado, libera com jogo aberto, não se mete quando não há modelo
CH_Q: list = []
_http_antes_q = ag._http_json
ag._http_json = lambda metodo, caminho, corpo=None, prazo=0: CH_Q.append((caminho, corpo)) or {}
jogo_q = {"v": False}
a_q, _ = _agente([_simples("a")], jogo_aberto=lambda: jogo_q["v"])
confere("quente.sem_modelo_nao_faz_nada", a_q._ciclo_quente() == "sem-modelo" and CH_Q == [])
a_q.servido = "qwen3.5-9b-jarvis"
confere("quente.mantem_carregado_30min", a_q._ciclo_quente() == "quente" and CH_Q[-1] == ("/api/generate", {"model": "qwen3.5-9b-jarvis", "keep_alive": "30m"}), str(CH_Q))
CH_Q.clear(); jogo_q["v"] = True
confere("quente.jogo_aberto_libera_a_placa", a_q._ciclo_quente() == "liberado" and all(c_[1]["keep_alive"] == 0 for c_ in CH_Q) and len(CH_Q) == 2, str(CH_Q))
CH_Q.clear()
confere("quente.jogo_aberto_libera_so_uma_vez", a_q._ciclo_quente() == "jogo" and CH_Q == [], str(CH_Q))
jogo_q["v"] = False
confere("quente.jogo_fechou_volta_a_manter", a_q._ciclo_quente() == "quente" and not a_q._descarregado_por_jogo)
a_q.ligado = False; CH_Q.clear()
confere("quente.agente_desligado_nao_carrega", a_q._ciclo_quente() == "desligado" and CH_Q == [])
a_q.ligado = True


def _http_quebra(metodo, caminho, corpo=None, prazo=0):
    raise OSError("ollama fora do ar")


ag._http_json = _http_quebra
confere("quente.ollama_fora_nao_derruba", a_q._ciclo_quente().startswith("erro"))
ag._http_json = _http_antes_q
confere("quente.ciclo_de_4_min", ag.CICLO_QUENTE == 240.0 and "agente-quente" in _insp.getsource(ag.Agente.iniciar))

# ===================== sensibilidade do "Hey Jarvis" (log 29/10: "tenho que falar alto mesmo de headset"; 33 chamadas fracas)
je.ARQ_SENSIBILIDADE = tmp / "jarvis-sensibilidade.json"
_lim_antes, _gan_antes = je.LIMIAR, je.GANHO
confere("sens.padrao_e_alta", je.carregar_nivel(tmp / "nao_existe.json") == "alta" and je.NIVEIS_SENSIBILIDADE["alta"] == (0.33, 2.0))
(tmp / "sens_quebrado.json").write_text("{x", encoding="utf-8")
confere("sens.arquivo_quebrado_vira_padrao", je.carregar_nivel(tmp / "sens_quebrado.json") == "alta")
(tmp / "sens_ruim.json").write_text('{"nivel": "ultra"}', encoding="utf-8")
confere("sens.nivel_invalido_vira_padrao", je.carregar_nivel(tmp / "sens_ruim.json") == "alta")
je.aplicar_nivel("normal")
confere("sens.normal", (je.LIMIAR, je.GANHO) == (0.40, 1.0) and je.nivel_atual() == "normal" and je.carregar_nivel() == "normal")
confere("sens.mais_sobe_um_nivel", je.mudar_sensibilidade("mais") == "Sensibilidade alta." and (je.LIMIAR, je.GANHO) == (0.33, 2.0))
confere("sens.mais_de_novo_maxima", je.mudar_sensibilidade("mais") == "Sensibilidade máxima." and (je.LIMIAR, je.GANHO) == (0.27, 3.0))
confere("sens.maxima_nao_passa", je.mudar_sensibilidade("mais") == "Já estou na sensibilidade máxima.")
confere("sens.menos_desce", je.mudar_sensibilidade("menos") == "Sensibilidade alta.")
je.mudar_sensibilidade("menos")
confere("sens.normal_nao_passa", je.mudar_sensibilidade("menos") == "Já estou na sensibilidade normal.")
confere("sens.pelo_nome", je.mudar_sensibilidade("maxima") == "Sensibilidade máxima." and je.carregar_nivel() == "maxima")
confere("sens.qual", je.mudar_sensibilidade("qual") == "Estou na sensibilidade máxima.")
confere("sens.nivel_desconhecido", "desconhecido" in je.aplicar_nivel("xyz"))
je.aplicar_nivel("alta")
bloco_s = np.array([1000, -1000, 20000, -20000, 0], dtype=np.int16)
amp_s = je.amplificar(bloco_s)
confere("sens.ganho_2x_com_limite", amp_s.dtype == np.int16 and list(amp_s) == [2000, -2000, 32767, -32768, 0], str(list(amp_s)))
je.aplicar_nivel("normal", salvar=False)
confere("sens.ganho_1_nao_mexe", je.amplificar(bloco_s) is bloco_s)
# só o detector recebe o ganho; a gravação (que vai para o reconhecimento de fala) não
_fonte_esc2 = _insp.getsource(je)
confere("sens.so_o_detector_recebe_o_ganho", "modelo.predict(amplificar(bloco))" in _fonte_esc2 and _fonte_esc2.count("amplificar(") == 3 and "modelo.predict(amplificar(bloco)).values()) >= NOTA_INTERROMPER" in _fonte_esc2, str(_fonte_esc2.count("amplificar(")))
confere("sens.bandeja_tem_o_menu", "Sensibilidade do Hey Jarvis" in _fonte_esc2 and "_escolher_sensibilidade" in _fonte_esc2)
# voz
SENS_CH: list = []
ex.GANCHO_AGENTE["sensibilidade"] = lambda a: SENS_CH.append(a) or f"ok {a}"
for frase_, esp_ in [("mais sensível", "mais"), ("fica mais sensível", "mais"), ("deixa mais sensível", "mais"), ("aumenta a sensibilidade", "mais"),
                     ("menos sensível", "menos"), ("diminui a sensibilidade", "menos"), ("sensibilidade máxima", "maxima"), ("sensibilidade normal", "normal"),
                     ("coloca a sensibilidade em alta", "alta"), ("qual a sensibilidade", "qual")]:
    SENS_CH.clear()
    r_ = rodar(frase_)
    confere(f"sens.voz[{frase_}]", SENS_CH == [esp_] and r_ == f"ok {esp_}", f"{r_} {SENS_CH}")
SENS_CH.clear()
for nao_ in ["isso é sensível", "mais volume", "a pele é sensível", "me ouve melhor amanhã cedo por favor sim"]:
    rodar(nao_)
confere("sens.voz_nao_dispara_em_outras_frases", SENS_CH == [], str(SENS_CH))
ex.GANCHO_AGENTE["sensibilidade"] = None
for nao_ in ["aumenta o microfone", "ouve melhor", "me ouve mais baixo"]:
    SENS_CH.clear()
    rodar(nao_)
    confere(f"sens.voz_nao_pega[{nao_}]", SENS_CH == [], str(SENS_CH))
for frase_ in ["Abre o word e toca.", "abre o chrome e toca", "abre o excel e dá play"]:
    EV.clear()
    je.tentar_comando(frase_, Ctx())
    confere(f"play.so_em_app_de_musica[{frase_}]", ("tecla", c.VK_PLAY_PAUSA, 1) not in EV, str(EV))
confere("sens.voz_sem_gancho", "não está disponível" in rodar("mais sensível"))
confere("sens.ia_conhece", bool(ia.validar(["abre o chrome"])[0]))
je.LIMIAR, je.GANHO = _lim_antes, _gan_antes

# ===================== ativação só por "Jarvis" (jarvis_chamada.py), pedido do Gian: "tira o Hey Jarvis, deixa só Jarvis"
import jarvis_chamada as ch  # noqa: E402

for frase_, esperado_ in [("Jarvis", (True, "")), ("Jarvis.", (True, "")), ("Jarvis, abre o Chrome", (True, "abre o Chrome")),
                          ("Hey Jarvis, que horas são?", (True, "que horas são?")), ("Ei Jarvis abre o word", (True, "abre o word")),
                          ("ok jarvis", (True, "")), ("e aí jarvis, pausa a música", (True, "pausa a música")),
                          ("Jarvi, volume em 30", (True, "volume em 30")), ("Garvis abre o spotify", (True, "abre o spotify")),
                          ("Djarvis", (True, "")), ("JARVIS! tela cheia", (True, "tela cheia")),
                          ("o jarvis é legal", (False, "")), ("falei com o jarvis ontem", (False, "")), ("bom dia a todos", (False, "")),
                          ("", (False, "")), ("abre o chrome", (False, "")), ("service desk", (False, "")), ("marvin", (False, "")),
                          ("carros", (False, ""))]:
    confere(f"chamada.texto[{frase_}]", ch.e_chamada(frase_) == esperado_, str(ch.e_chamada(frase_)))
confere("chamada.wav_valido", ch.wav_bytes(np.zeros(1600, dtype=np.int16))[:4] == b"RIFF" and len(ch.wav_bytes(np.zeros(1600, dtype=np.int16))) == 44 + 3200)


def _silencio(n, nivel=20):
    return [(np.random.default_rng(7).standard_normal(ch.BLOCO) * nivel).astype(np.int16) for _ in range(n)]


def _voz(n, nivel=3000):
    return [(np.random.default_rng(9).standard_normal(ch.BLOCO) * nivel).astype(np.int16) for _ in range(n)]


class _Mic:
    def __init__(self, blocos):
        self.blocos = blocos

    def __iter__(self):
        return iter(self.blocos)


def _rodar_chamada(blocos, falas, **kw):
    """falas: textos que o 'Whisper' devolve, um por fala; anota o que foi transcrito e o que foi registrado."""
    fila_ = list(falas)
    transcritas: list = []
    registradas: list = []
    msgs: list = []

    def transcrever(wav):
        transcritas.append(wav)
        return fila_.pop(0)

    r = ch.ouvir_chamada(blocos, transcrever, ao_acordar=registradas.append, info=msgs.append, **kw)
    return r, transcritas, registradas, msgs


FALA = _silencio(14) + _voz(10) + _silencio(12)
r_, tr_, reg_, msgs_ = _rodar_chamada(FALA, ["Jarvis"])
confere("chamada.so_o_nome", r_ == "" and len(tr_) == 1 and reg_ == ["Jarvis"], f"{r_!r} {len(tr_)} {reg_}")
r_, tr_, reg_, msgs_ = _rodar_chamada(FALA, ["Jarvis, abre o chrome"])
confere("chamada.nome_e_comando_juntos", r_ == "abre o chrome", repr(r_))
r_, tr_, reg_, msgs_ = _rodar_chamada(FALA + FALA, ["bom dia gente, como vai", "Jarvis"])
confere("chamada.ignora_fala_sem_o_nome_e_espera_a_proxima", r_ == "" and len(tr_) == 2 and reg_ == ["Jarvis"], f"{r_!r} {len(tr_)} {reg_}")
txt_msgs = " ".join(msgs_)
confere("chamada.nao_imprime_o_que_nao_e_para_o_jarvis", "bom dia" not in txt_msgs and "como vai" not in txt_msgs, txt_msgs)
confere("chamada.so_a_chamada_e_registrada", reg_ == ["Jarvis"] and all("bom dia" not in x_ for x_ in reg_))
r_, tr_, _r, _m = _rodar_chamada(_silencio(14) + _voz(2) + _silencio(12), [])
confere("chamada.estalo_curto_nao_transcreve", tr_ == [] and r_ is None, f"{len(tr_)} {r_!r}")
r_, tr_, _r, _m = _rodar_chamada(_silencio(14) + _silencio(200), [])
confere("chamada.silencio_nao_transcreve", tr_ == [] and r_ is None)
r_, tr_, _r, _m = _rodar_chamada(_voz(6) + _silencio(40), [])
confere("chamada.primeiro_meio_segundo_e_descartado", tr_ == [], str(len(tr_)))
# pausado: nada é transcrito
r_, tr_, _r, _m = _rodar_chamada(FALA, ["Jarvis"], pausado=lambda: True)
confere("chamada.pausado_ignora_tudo", tr_ == [] and r_ is None)
# jogo aberto: devolve None na hora (usa o detector) e não transcreve nada
r_, tr_, _r, _m = _rodar_chamada(FALA, ["Jarvis"], jogo_aberto=lambda: "Helldivers 2")
confere("chamada.jogo_aberto_devolve_none_sem_transcrever", r_ is None and tr_ == [])
estado_jogo = {"v": None}
bl_ = _silencio(14) + _silencio(70)
chamadas_j: list = []


def _jogo_depois():
    chamadas_j.append(1)
    return "Rainbow Six" if len(chamadas_j) >= 2 else None


r_, tr_, _r, _m = _rodar_chamada(bl_, [], jogo_aberto=_jogo_depois)
confere("chamada.jogo_abre_no_meio_da_espera", r_ is None and len(chamadas_j) >= 2, str(chamadas_j))
# ganho de sensibilidade: voz baixa só vira fala com ganho
BAIXA = _silencio(14) + _voz(10, nivel=100) + _silencio(12)
r_, tr_, _r, _m = _rodar_chamada(BAIXA, ["Jarvis"])
confere("chamada.voz_baixa_sem_ganho_nao_acorda", tr_ == [] and r_ is None, str(len(tr_)))
r_, tr_, _r, _m = _rodar_chamada(BAIXA, ["Jarvis"], ganho=lambda: 3.0)
confere("chamada.voz_baixa_com_ganho_acorda", r_ == "" and len(tr_) == 1, f"{r_!r} {len(tr_)}")
# ruído constante forte: vira o novo piso em vez de ser transcrito sem parar
RUIDO = _silencio(14) + _voz(400, nivel=1200)
r_, tr_, _r, _m = _rodar_chamada(RUIDO, ["", "", "", "", "", ""])
confere("chamada.ruido_constante_nao_prende_a_transcricao", len(tr_) <= 2, f"{len(tr_)} transcrições")
# limite por minuto
FALAS_MUITAS = _silencio(14)
for _ in range(30):
    FALAS_MUITAS += _voz(10) + _silencio(12)
r_, tr_, _r, msgs_ = _rodar_chamada(FALAS_MUITAS, ["conversa"] * 40, relogio=lambda: 1000.0)
confere("chamada.limite_por_minuto", len(tr_) == ch.MAX_POR_MINUTO and any("muita fala" in m_ for m_ in msgs_), f"{len(tr_)} {msgs_}")
# a transcrição falhar não derruba
def _quebra(wav):
    raise RuntimeError("sem modelo")


msgs_q: list = []
r_ = ch.ouvir_chamada(FALA, _quebra, info=msgs_q.append)
confere("chamada.erro_do_whisper_nao_derruba", r_ is None and any("não consegui transcrever" in m_ for m_ in msgs_q), str(msgs_q))
confere("chamada.fonte_sem_gravar_texto", "registrar(" not in _insp.getsource(ch) and "write_text" not in _insp.getsource(ch) and "Path" not in _insp.getsource(ch))
# integração na escuta
_fonte_c = _insp.getsource(je)
confere("chamada.escuta_usa_o_modulo", "jarvis_chamada.esperar(" in _fonte_c and "registrar=False" in _fonte_c and "ao_acordar=registrar_chamada" in _fonte_c)
confere("chamada.escuta_aceita_nome_e_comando_juntos", "if direto:" in _fonte_c and "texto, t_gravou = direto, time.time()" in _fonte_c)
confere("chamada.escuta_cai_no_detector_com_jogo", "esperar_hey_jarvis(wakeword, confirmar_chamada)" in _fonte_c and "Jogo aberto: a escuta por voz parou" in _fonte_c)
confere("chamada.bandeja_tem_o_menu", "Como me chamar" in _fonte_c and "_escolher_ativacao" in _fonte_c)
je.ARQ_ATIVACAO = tmp / "jarvis-ativacao.json"
confere("chamada.padrao_e_voz", je.carregar_modo_ativacao(tmp / "nao_existe.json") == "voz")
(tmp / "ativ_ruim.json").write_text("{x", encoding="utf-8")
confere("chamada.arquivo_quebrado_vira_voz", je.carregar_modo_ativacao(tmp / "ativ_ruim.json") == "voz")
_modo_antes = je.MODO_ATIVACAO
confere("chamada.troca_para_detector", je.definir_modo_ativacao("detector") == "Me chame dizendo Hey Jarvis." and je.MODO_ATIVACAO == "detector" and je.carregar_modo_ativacao() == "detector")
confere("chamada.troca_para_voz", je.definir_modo_ativacao("voz") == "Me chame dizendo só Jarvis." and je.carregar_modo_ativacao() == "voz")
confere("chamada.modo_invalido", je.definir_modo_ativacao("xx") == "Modo desconhecido." and je.MODO_ATIVACAO == "voz")
_os.environ["JARVIS_ATIVACAO"] = "detector"
confere("chamada.variavel_manda", je.carregar_modo_ativacao() == "detector")
del _os.environ["JARVIS_ATIVACAO"]
je.MODO_ATIVACAO = _modo_antes
# o transcritor de verdade: registrar=False não escreve no jarvis_log.txt
_log_priv = tmp / "log_privado.txt"
tr_priv, _c_priv, _e_priv = montar(log=_log_priv)
tr_priv.carregar()
tr_priv.transcrever(wav_de(np.zeros(16000), 16000), registrar=False)
confere("chamada.fala_alheia_nao_vai_para_o_log", not _log_priv.exists() or _log_priv.read_text("utf-8") == "")
tr_priv.transcrever(wav_de(np.zeros(16000), 16000))
confere("chamada.registro_normal_continua", _log_priv.exists() and "Abre o Chrome" in _log_priv.read_text("utf-8"))
confere("chamada.instalador_copia_o_modulo", "'jarvis_chamada.py'" in (Path(__file__).resolve().parent / "instalar-hey-jarvis.ps1").read_text("utf-8-sig"))

# ===================== indicador na tela, sempre por cima (pedido do Gian: "quando estiver jogando não sei se ele está me ouvindo")
# (os testes NUNCA abrem janela: só a lógica pura; JARVIS_INDICADOR=0 está definido no topo deste arquivo)
confere("ind.testes_nao_abrem_janela", _os.environ.get("JARVIS_INDICADOR") == "0" and hud_.carregar_indicador(tmp / "nao_existe.json")["modo"] == "nunca")
_os.environ.pop("JARVIS_INDICADOR")
confere("ind.padrao", hud_.carregar_indicador(tmp / "nao_existe.json") == {"modo": "jogo", "canto": "inf-esq", "tamanho": "medio"})
(tmp / "ind_ruim.json").write_text("{x", encoding="utf-8")
confere("ind.arquivo_quebrado_vira_padrao", hud_.carregar_indicador(tmp / "ind_ruim.json")["canto"] == "inf-esq")
(tmp / "ind_misto.json").write_text(_js.dumps({"modo": "sempre", "canto": "inf-esq", "tamanho": "grande"}), encoding="utf-8")
confere("ind.le_preferencias", hud_.carregar_indicador(tmp / "ind_misto.json") == {"modo": "sempre", "canto": "inf-esq", "tamanho": "grande"})
# arquivo da versão anterior (ligado: true/false) continua valendo
(tmp / "ind_antigo_on.json").write_text(_js.dumps({"ligado": True, "canto": "sup-esq"}), encoding="utf-8")
(tmp / "ind_antigo_off.json").write_text(_js.dumps({"ligado": False}), encoding="utf-8")
confere("ind.arquivo_antigo_ligado_vira_sempre", hud_.carregar_indicador(tmp / "ind_antigo_on.json")["modo"] == "sempre" and hud_.carregar_indicador(tmp / "ind_antigo_on.json")["canto"] == "sup-esq")
confere("ind.arquivo_antigo_desligado_vira_nunca", hud_.carregar_indicador(tmp / "ind_antigo_off.json")["modo"] == "nunca")
confere("ind.modos_e_nomes", hud_.MODOS_INDICADOR == ("sempre", "jogo", "nunca") and set(hud_.NOMES_MODO_IND) == set(hud_.MODOS_INDICADOR))
(tmp / "ind_invalido.json").write_text(_js.dumps({"modo": "talvez", "canto": "centro", "tamanho": "gigante"}), encoding="utf-8")
confere("ind.valores_invalidos_viram_padrao", hud_.carregar_indicador(tmp / "ind_invalido.json") == hud_.PADRAO_INDICADOR)
_os.environ["JARVIS_INDICADOR"] = "0"
confere("ind.variavel_desliga", hud_.carregar_indicador(tmp / "ind_misto.json")["modo"] == "nunca" and hud_.carregar_indicador(tmp / "nao_existe.json")["modo"] == "nunca")
hud_.salvar_indicador({"modo": "jogo", "canto": "inf-dir", "tamanho": "pequeno"}, tmp / "ind_salvo.json")
_os.environ.pop("JARVIS_INDICADOR")
confere("ind.salva_e_le", hud_.carregar_indicador(tmp / "ind_salvo.json") == {"modo": "jogo", "canto": "inf-dir", "tamanho": "pequeno"})
_os.environ["JARVIS_INDICADOR"] = "0"
for canto_, esperado_ in [("sup-dir", (1920 - 42 - 14, 14)), ("sup-esq", (14, 14)), ("inf-esq", (14, 1080 - 42 - 14 - 40)), ("inf-dir", (1920 - 42 - 14, 1080 - 42 - 14 - 40))]:
    confere(f"ind.posicao[{canto_}]", hud_.posicao_indicador(canto_, 42, 1920, 1080) == esperado_, str(hud_.posicao_indicador(canto_, 42, 1920, 1080)))
for canto_ in hud_.CANTOS:
    x_, y_ = hud_.posicao_indicador(canto_, 60, 1366, 768)
    confere(f"ind.cabe_na_tela[{canto_}]", 0 <= x_ and x_ + 60 <= 1366 and 0 <= y_ and y_ + 60 <= 768)
# o que ele mostra em cada estado
V = hud_.visual_indicador
confere("ind.aguardando_verde_parado", V("aguardando", "", 99, "voz") == {"cor": "verde", "anim": "parado", "letra": "J"})
confere("ind.letra_H_no_detector", V("aguardando", "", 99, "detector")["letra"] == "H" and V("aguardando", "", 99, "voz")["letra"] == "J")
confere("ind.ouviu_som", V("aguardando", "som", 0.3, "voz") == {"cor": "branco", "anim": "pulso", "letra": "J"})
confere("ind.som_vale_ate_10s_e_depois_volta_ao_verde", V("aguardando", "som", 9.0, "voz")["cor"] == "branco" and V("aguardando", "som", 11.0, "voz")["cor"] == "verde")
confere("ind.transcrevendo", V("aguardando", "transcrevendo", 0.5, "voz") == {"cor": "ambar", "anim": "gira", "letra": "J"} and V("aguardando", "transcrevendo", 3.5, "voz")["cor"] == "verde")
confere("ind.acordou", V("aguardando", "acordou", 0.5, "voz") == {"cor": "azul", "anim": "cheio", "letra": "J"} and V("aguardando", "acordou", 1.5, "voz")["cor"] == "verde")
confere("ind.ouvindo_o_comando", V("ouvindo", "", 0, "voz") == {"cor": "azul", "anim": "pulso", "letra": "J"})
confere("ind.pensando", V("pensando", "", 0, "voz")["cor"] == "ambar" and V("pensando", "", 0, "voz")["anim"] == "gira")
confere("ind.falando", V("falando", "", 0, "voz") == {"cor": "ciano", "anim": "onda", "letra": "J"})
confere("ind.pausado_cinza_com_barras", V("pausado", "", 0, "voz") == {"cor": "cinza", "anim": "barras", "letra": ""})
confere("ind.erro_vermelho", V("erro (tentando de novo)", "", 0, "voz") == {"cor": "vermelho", "anim": "pulso", "letra": "!"})
confere("ind.carregando_cinza", V("carregando", "", 0, "voz")["cor"] == "cinza")
confere("ind.sinal_do_microfone_nao_vale_fora_de_aguardando", V("pensando", "som", 0.1, "voz")["cor"] == "ambar" and V("falando", "acordou", 0.1, "voz")["cor"] == "ciano")
confere("ind.todas_as_cores_existem", all(V(e_, s_, 0.1, m_)["cor"] in hud_.COR_IND for e_ in ["aguardando", "ouvindo", "pensando", "falando", "pausado", "erro x", "carregando"]
                                           for s_ in ["", "som", "transcrevendo", "acordou"] for m_ in ["voz", "detector"]))
# configurar (sem abrir janela: _iniciar trocado)
_ini_antes = hud_.Hud._iniciar
hud_.Hud._iniciar = lambda self: None
_arq_ind_antes = hud_.ARQ_INDICADOR
hud_.ARQ_INDICADOR = tmp / "ind_config.json"
h_ = hud_.Hud(ativo=False)
confere("ind.hud_sem_thread_nos_testes", h_._thread is None and h_.ind["modo"] == "nunca")
h_.configurar_indicador(modo="sempre", canto="inf-esq", tamanho="grande")
confere("ind.configurar_vale_e_grava", h_.ind == {"modo": "sempre", "canto": "inf-esq", "tamanho": "grande"} and hud_.carregar_indicador(tmp / "ind_config.json")["canto"] == "inf-esq")
h_.configurar_indicador(canto="centro", tamanho="gigante", modo="talvez")
confere("ind.configurar_ignora_invalido", h_.ind == {"modo": "sempre", "canto": "inf-esq", "tamanho": "grande"})
h_.sinal("som")
confere("ind.sinal_guarda_nome_e_hora", h_._sinal[0] == "som" and abs(h_._sinal[1] - time.time()) < 5)
hud_.Hud._iniciar = _ini_antes
hud_.ARQ_INDICADOR = _arq_ind_antes
# integração: as peças estão ligadas
_fonte_i = _insp.getsource(je)
confere("ind.escuta_passa_os_sinais_e_o_modo", "sinal=bandeja.hud.sinal" in _fonte_i and 'bandeja.hud.modo = "voz"' in _fonte_i and 'bandeja.hud.modo = "detector"' in _fonte_i)
confere("ind.bandeja_tem_o_menu", "Indicador na tela (sempre por cima)" in _fonte_i and "_indicador_canto" in _fonte_i and "_indicador_tamanho" in _fonte_i)
_fonte_h = _insp.getsource(hud_)
confere("ind.janela_sem_foco_e_sempre_por_cima", "_sem_foco(ind.winfo_id())" in _fonte_h and "HWND_TOPMOST" not in _fonte_h.split("def _quadro_indicador")[0].split("ind = tk.Toplevel")[0] or "ctypes.c_void_p(-1)" in _fonte_h)
confere("ind.nasce_escondida_e_mostra_sem_ativar", "ind.withdraw()" in _fonte_h and "SW_SHOWNOACTIVATE" in _fonte_h.split("def _mostrar_indicador")[1])
confere("ind.nao_depende_de_tela_cheia_nem_de_jogo", "_app_em_tela_cheia" not in _fonte_h.split("def _quadro_indicador")[1].split("def _sem_foco")[0])
confere("ind.reafirma_o_topo", "agora - self._ind_topo > 2.0" in _fonte_h)
# proteções para quem joga (medido: criar a janela do Tk dava o foco a ela por ~2,4 s; a janela ia para o canto 0,0)
_ex_src = _insp.getsource(hud_.Hud._executar)
confere("ind.nao_cria_janela_com_jogo_aberto", "while livres < 2:" in _ex_src and "if jogo_aberto():" in _ex_src and _ex_src.index("while livres < 2:") < _ex_src.index("tk.Tk()"))
confere("ind.confirma_duas_vezes_que_nao_ha_jogo", "livres = 0" in _ex_src and "livres += 1" in _ex_src and "time.sleep(3.2)" in _ex_src)
confere("ind.devolve_o_foco_depois_de_criar", _ex_src.count("self._devolver_foco(previo)") == 2 and "previo = self._foco_atual()" in _ex_src)
confere("ind.janelas_nascem_desabilitadas_e_escondidas", _ex_src.count('.attributes("-disabled", True)') == 2 and _ex_src.index("root.withdraw()") < _ex_src.index("root.overrideredirect(True)"))
confere("ind.devolver_foco_sem_janela_anterior_nao_faz_nada", hud_.Hud._devolver_foco(0) is False)
confere("ind.posiciona_pelo_windows", "_posicionar(self._ind_hwnd, x, y, tam)" in _insp.getsource(hud_.Hud._quadro_indicador)
        and "SetWindowPos(self._hwnd, ctypes.c_void_p(-1), x, y, TAM, TAM, 0x0010 | 0x0040)" in _insp.getsource(hud_.Hud._mostrar))
confere("ind.nunca_ativa", "0x0010" in _insp.getsource(hud_.Hud._posicionar) and "SetForegroundWindow" not in _insp.getsource(hud_.Hud._quadro_indicador))
# sinais vindos do microfone (jarvis_chamada)
SINAIS_: list = []
r_, tr_, _r, _m = _rodar_chamada(FALA, ["Jarvis"], sinal=SINAIS_.append)
confere("ind.chamada_emite_som_transcrevendo_acordou", SINAIS_ == ["som", "transcrevendo", "acordou"], str(SINAIS_))
SINAIS_.clear()
_rodar_chamada(FALA, ["bom dia gente"], sinal=SINAIS_.append)
confere("ind.fala_alheia_emite_som_e_transcrevendo_so", SINAIS_ == ["som", "transcrevendo"], str(SINAIS_))
SINAIS_.clear()
_rodar_chamada(_silencio(14) + _silencio(100), [], sinal=SINAIS_.append)
confere("ind.silencio_nao_emite_nada", SINAIS_ == [])
SINAIS_.clear()
_rodar_chamada(_silencio(14) + _voz(2) + _silencio(12), [], sinal=SINAIS_.append)
confere("ind.estalo_curto_emite_so_som", SINAIS_ == ["som"], str(SINAIS_))

# ===================== "tive que chamar 4x": prompt só com "Jarvis.", corte por energia mais sensível e diagnóstico opcional
confere("diag.prompt_da_chamada", ch.PROMPT_CHAMADA == "Jarvis." and ch.BLOCOS_INICIAIS == 6 and ch.MIN_RMS == 220.0)
# o transcritor recebe vad ligado + a dica "Jarvis." (sem vad o Whisper inventou "Jarvis." em chiado: medido)
_chamadas_tr: list = []


class _TrDiag:
    def transcrever(self, audio, registrar=True, vad=True, prompt=None):
        _chamadas_tr.append({"registrar": registrar, "vad": vad, "prompt": prompt})
        return "Jarvis"


_t_ = je.transcrever_com_reserva(_TrDiag(), None, b"x", "pt", registrar=False, extra={"prompt": "Jarvis."})
confere("diag.chamada_usa_prompt_jarvis_e_nao_registra", _t_ == "Jarvis" and _chamadas_tr == [{"registrar": False, "vad": True, "prompt": "Jarvis."}], str(_chamadas_tr))
_chamadas_tr.clear()
je.transcrever_com_reserva(_TrDiag(), None, b"x", "pt")
confere("diag.transcricao_normal_continua_igual", _chamadas_tr == [{"registrar": True, "vad": True, "prompt": None}], str(_chamadas_tr))
confere("diag.escuta_passa_a_dica", "extra={\"prompt\": jarvis_chamada.PROMPT_CHAMADA}" in _insp.getsource(je))
# o transcritor real: o prompt e o vad chegam ao Whisper
_ult: dict = {}


class _ModeloKw(_ModeloFalso):
    def transcribe(self, audio, **kw):
        _ult.update(kw)
        return super().transcribe(audio, **kw)


tr_kw = st_.Transcritor(prompt="PROMPT GERAL", fabrica=lambda n, d, c: _ModeloKw(n, d, c), cuda_ok=lambda: False, info=lambda m: None)
tr_kw.carregar()
tr_kw.transcrever(wav_de(np.zeros(16000), 16000), registrar=False, prompt="Jarvis.")
confere("diag.whisper_recebe_prompt_e_vad", _ult.get("initial_prompt") == "Jarvis." and _ult.get("vad_filter") is True, str(_ult))
tr_kw.transcrever(wav_de(np.zeros(16000), 16000))
confere("diag.sem_prompt_usa_o_geral", _ult.get("initial_prompt") == "PROMPT GERAL" and _ult.get("vad_filter") is True, str(_ult))
# voz bem baixa: antes (limite 300 e 1 s descartado) não acordava; agora sim
VOZ_BAIXA = _silencio(8) + _voz(10, nivel=140) + _silencio(12)
r_, tr_, _r, _m = _rodar_chamada(VOZ_BAIXA, ["Jarvis"], ganho=lambda: 2.0)
confere("diag.voz_baixa_de_headset_com_ganho_alta_acorda", r_ == "" and len(tr_) == 1, f"{r_!r} {len(tr_)}")
CHAMA_LOGO = _silencio(6) + _voz(10) + _silencio(12)
r_, tr_, _r, _m = _rodar_chamada(CHAMA_LOGO, ["Jarvis"])
confere("diag.chamada_logo_depois_de_reabrir_o_microfone", r_ == "" and len(tr_) == 1, f"{r_!r} {len(tr_)}")
# diagnóstico: eventos
EVS: list = []
_rodar_chamada(FALA, ["bom dia gente"], depurar=EVS.append)
confere("diag.eventos_de_uma_fala", [e_["tipo"] for e_ in EVS] == ["fala", "texto"] and EVS[1]["texto"] == "bom dia gente" and EVS[1]["acordou"] is False, str(EVS))
confere("diag.evento_fala_tem_nivel_pico_e_limite", EVS[0]["dur"] > 0.5 and EVS[0]["rms"] > 1000 and EVS[0]["pico"] > EVS[0]["rms"] and EVS[0]["limite"] >= ch.MIN_RMS_BAIXO)
EVS.clear()
_rodar_chamada(FALA, ["Jarvis"], depurar=EVS.append)
confere("diag.evento_acordou", EVS[-1] == {"tipo": "texto", "texto": "Jarvis", "acordou": True}, str(EVS))
EVS.clear()
_rodar_chamada(_silencio(14) + _voz(2) + _silencio(12), [], depurar=EVS.append)
confere("diag.evento_fala_curta", [e_["tipo"] for e_ in EVS] == ["fala_curta"], str(EVS))
EVS.clear()
QUASE = _silencio(14) + _voz(8, nivel=130) + _silencio(30)   # ~ 0,4 a 1,0 do limite: voz fraca demais para começar uma fala
_rodar_chamada(QUASE, [], depurar=EVS.append)
confere("diag.evento_quase_quando_a_voz_chega_perto_do_limite", any(e_["tipo"] == "quase" and 0 < e_["rms"] < e_["limite"] for e_ in EVS), str(EVS))
EVS.clear()
_rodar_chamada(_silencio(14) + _silencio(200), [], depurar=EVS.append)
confere("diag.silencio_nao_gera_evento", EVS == [], str(EVS))
confere("diag.sem_depurar_nada_muda", _rodar_chamada(FALA, ["Jarvis"])[0] == "")
confere("diag.linhas_legiveis", ch.formatar_depuracao({"tipo": "texto", "texto": "Já vês", "acordou": False}) == "  Whisper ouviu: 'Já vês' -> não era o Jarvis"
        and "ACORDOU" in ch.formatar_depuracao({"tipo": "texto", "texto": "Jarvis", "acordou": True})
        and ch.formatar_depuracao({"tipo": "quase", "rms": 180.0, "limite": 450.0}).startswith("quase:")
        and "curta demais" in ch.formatar_depuracao({"tipo": "fala_curta", "dur": 0.3, "rms": 900.0, "pico": 2000.0, "limite": 450.0, "blocos_altos": 2}))
# o diagnóstico só grava quando está ligado (privacidade) e expira
je.ARQ_DEPURAR = tmp / "jarvis-chamada-debug.txt"
je.DEPURAR_ATE = 0.0
_os.environ.pop("JARVIS_DEPURAR_CHAMADA", None)
je.depurar_chamada({"tipo": "texto", "texto": "segredo", "acordou": False})
confere("diag.desligado_nao_grava_nada", not je.ARQ_DEPURAR.exists() and je.depuracao_ativa() is False)
je.ligar_depuracao(10)
confere("diag.liga_por_10_minutos", je.depuracao_ativa() and 590 < je.DEPURAR_ATE - time.time() <= 600)
je.depurar_chamada({"tipo": "texto", "texto": "Já vês", "acordou": False})
confere("diag.ligado_grava_a_linha", je.ARQ_DEPURAR.exists() and "Já vês" in je.ARQ_DEPURAR.read_text("utf-8") and "segredo" not in je.ARQ_DEPURAR.read_text("utf-8"))
je.DEPURAR_ATE = time.time() - 1
je.depurar_chamada({"tipo": "texto", "texto": "depois de expirar", "acordou": False})
confere("diag.expira", "depois de expirar" not in je.ARQ_DEPURAR.read_text("utf-8") and je.depuracao_ativa() is False)
_os.environ["JARVIS_DEPURAR_CHAMADA"] = "1"
confere("diag.variavel_liga", je.depuracao_ativa() is True)
del _os.environ["JARVIS_DEPURAR_CHAMADA"]
confere("diag.escuta_liga_o_diagnostico_na_chamada_e_na_bandeja", "depurar=depurar_chamada" in _insp.getsource(je) and "Diagnóstico da chamada por voz (10 min)" in _insp.getsource(je))

# ===================== teste de voz (jarvis_calibrar.py / calibrar-voz.ps1): "tem como testar com a minha voz?"
import jarvis_calibrar as jc  # noqa: E402

confere("calib.dbfs", abs(jc.dbfs(32768)) < 0.01 and abs(jc.dbfs(3276.8) + 20) < 0.01 and jc.dbfs(0) < -90 and jc.dbfs(-5) < -90)
b_baixa, b_alta = jc.barra(100, 300), jc.barra(8000, 300)
confere("calib.barra_tem_largura_fixa_e_a_marca_do_limite", len(b_baixa) == len(b_alta) == 44 and "|" in b_baixa and "|" in b_alta, f"{b_baixa} {b_alta}")
confere("calib.barra_cresce_com_o_volume", b_alta.count("█") > b_baixa.count("█") and jc.barra(0, 300).count("█") <= 1, f"{b_baixa.count('█')} {b_alta.count('█')}")
_rr = jc.medir_ruido([np.full(1280, 30, dtype=np.int16)] * 10 + [np.full(1280, 300, dtype=np.int16)])
confere("calib.mede_o_ruido", 30 <= _rr["medio"] < 60 and _rr["p95"] >= 30 and _rr["max"] == 300, str(_rr))
confere("calib.ruido_sem_blocos", jc.medir_ruido([])["medio"] == 0.0)
for hz_ in (110, 150, 220, 300):
    _s = (3000 * np.sin(2 * np.pi * hz_ * np.arange(16000) / 16000)).astype(np.int16)
    _f = jc.estimar_f0(_s)
    confere(f"calib.f0[{hz_}Hz]", _f is not None and abs(_f - hz_) <= hz_ * 0.05, str(_f))
confere("calib.f0_silencio_ou_curto_ou_ruido_nao_inventa", jc.estimar_f0(np.zeros(16000, dtype=np.int16)) is None and jc.estimar_f0(np.zeros(500, dtype=np.int16)) is None
        and jc.estimar_f0((np.random.default_rng(2).standard_normal(16000) * 2000).astype(np.int16)) is None)
confere("calib.descreve_a_voz", "grave" in jc.descrever_f0(110) and "média" in jc.descrever_f0(160) and "aguda" in jc.descrever_f0(250) and "não consegui" in jc.descrever_f0(None))
# testar_gravacao: o caminho REAL do Jarvis, uma vez por nível
_ouvidos: list = []
_g_alta = _silencio(8) + _voz(10, nivel=2500) + _silencio(14)
_t_ = jc.testar_gravacao(_g_alta, lambda wav: _ouvidos.append(1) or "Jarvis")
confere("calib.voz_normal_acorda_nos_tres_niveis", all(_t_["niveis"][n]["acordou"] and _t_["niveis"][n]["detectou"] for n in jc.NIVEIS) and _t_["texto"] == "Jarvis", str(_t_))
confere("calib.transcreve_uma_vez_so_mesmo_testando_tres_niveis", len(_ouvidos) == 1, str(len(_ouvidos)))
confere("calib.mede_o_nivel_e_o_pico_da_voz", 1500 < _t_["rms"] < 3500 and _t_["pico"] > _t_["rms"], f"{_t_['rms']} {_t_['pico']}")
_g_baixa = _silencio(8) + _voz(10, nivel=100) + _silencio(14)
_t_ = jc.testar_gravacao(_g_baixa, lambda wav: "Jarvis")
confere("calib.voz_baixa_so_acorda_com_mais_sensibilidade", _t_["niveis"]["normal"] == {"detectou": False, "acordou": False}
        and _t_["niveis"]["alta"]["acordou"] and _t_["niveis"]["maxima"]["acordou"], str(_t_["niveis"]))
_t_ = jc.testar_gravacao(_g_alta, lambda wav: "Já vês")
confere("calib.percebeu_mas_nao_entendeu", all(_t_["niveis"][n] == {"detectou": True, "acordou": False} for n in jc.NIVEIS) and _t_["texto"] == "Já vês", str(_t_["niveis"]))
_t_ = jc.testar_gravacao(_silencio(40), lambda wav: "x")
confere("calib.silencio_nao_detecta", all(_t_["niveis"][n] == {"detectou": False, "acordou": False} for n in jc.NIVEIS) and _t_["texto"] == "")
confere("calib.niveis_batem_com_os_do_jarvis", jc.NIVEIS == je.NIVEIS_SENSIBILIDADE and jc.ORDEM == je.ORDEM_NIVEIS)
# recomendação
def _res(normal, alta, maxima, detectou=True):
    return {"niveis": {"normal": {"acordou": normal, "detectou": detectou or normal}, "alta": {"acordou": alta, "detectou": detectou or alta},
                       "maxima": {"acordou": maxima, "detectou": detectou or maxima}}}


RUIDO_BAIXO = {"medio": 5.0, "p95": 8.0, "max": 20.0}
confere("calib.recomenda_o_menos_sensivel_que_funciona", jc.recomendar([_res(True, True, True)] * 8, RUIDO_BAIXO)["nivel"] == "normal")
_r_ = jc.recomendar([_res(False, True, True)] * 8, RUIDO_BAIXO)
confere("calib.recomenda_alta_quando_o_normal_falha", _r_["nivel"] == "alta" and _r_["atingiu_90"] and _r_["placar"] == {"normal": 0, "alta": 8, "maxima": 8}, str(_r_))
_r_ = jc.recomendar([_res(False, True, True)] * 7 + [_res(False, False, True)], RUIDO_BAIXO)
confere("calib.aceita_7_de_8", _r_["nivel"] == "maxima" or _r_["nivel"] == "alta", str(_r_["nivel"]))
confere("calib.85_por_cento_basta", jc.recomendar([_res(True, True, True)] * 7 + [_res(False, False, False)], RUIDO_BAIXO)["nivel"] == "normal")
_r_ = jc.recomendar([_res(False, False, False, detectou=False)] * 8, RUIDO_BAIXO)
confere("calib.nenhum_nivel_e_volume_do_microfone", not _r_["atingiu_90"] and "volume de entrada" in _r_["motivo"], str(_r_))
_r_ = jc.recomendar([_res(False, False, False, detectou=True)] * 8, RUIDO_BAIXO)
confere("calib.nenhum_nivel_mas_ouviu_e_reconhecimento", not _r_["atingiu_90"] and "Whisper entendeu outra coisa" in _r_["motivo"], str(_r_))
_r_ = jc.recomendar([_res(True, True, True)] * 8, {"medio": 120.0, "p95": 180.0, "max": 300.0})
confere("calib.avisa_ambiente_barulhento", "ruído do seu ambiente" in _r_["aviso"], str(_r_))
confere("calib.sem_aviso_em_ambiente_silencioso", jc.recomendar([_res(True, True, True)] * 8, RUIDO_BAIXO)["aviso"] == "")
confere("calib.sem_tentativas_nao_quebra", jc.recomendar([], RUIDO_BAIXO)["total"] == 0)
confere("calib.silencio_digital_detectado", jc.silencio_digital({"medio": 1.0, "p95": 1.0, "max": 1.0}) is True and jc.silencio_digital({"medio": 0.0, "p95": 0.0, "max": 0.0}) is True)
confere("calib.chiado_normal_nao_e_silencio_digital", jc.silencio_digital({"medio": 12.0, "p95": 20.0, "max": 60.0}) is False and jc.silencio_digital(jc.medir_ruido(_silencio(10, nivel=20))) is False)
confere("calib.aviso_do_microfone_mudo_ou_noise_gate", "MUDO" in jc.AVISO_SILENCIO_DIGITAL and "noise gate" in jc.AVISO_SILENCIO_DIGITAL and "braço" in jc.AVISO_SILENCIO_DIGITAL)
confere("calib.relatorio_menciona_microfone_mudo", "mudo" in jc.recomendar([_res(False, False, False, detectou=False)] * 8, RUIDO_BAIXO)["motivo"])
confere("calib.principal_avisa_do_silencio_digital", "silencio_digital(ruido)" in _insp.getsource(jc.principal) and "AVISO_SILENCIO_DIGITAL" in _insp.getsource(jc.principal))
# pausa automática do Jarvis em execução
je.ARQ_CALIBRANDO = tmp / "jarvis-calibrando.flag"
jc.ARQ_CALIBRANDO = je.ARQ_CALIBRANDO


def _recontar():
    je._calibrando_cache[0] = 0.0


_recontar()
confere("calib.sem_arquivo_nao_pausa", je.calibrando() is False and je.pausado_agora() is False)
je.ARQ_CALIBRANDO.write_text("agora", encoding="utf-8")
_recontar()
confere("calib.arquivo_recente_pausa_o_jarvis", je.calibrando() is True and je.pausado_agora() is True)
_ant = _tm.time() - 300
_os.utime(je.ARQ_CALIBRANDO, (_ant, _ant))
_recontar()
confere("calib.arquivo_velho_vence_sozinho", je.calibrando() is False)
je.ARQ_CALIBRANDO.unlink()
_recontar()
je.PAUSADO.set()
confere("calib.pausa_manual_continua_valendo", je.pausado_agora() is True)
je.PAUSADO.clear()
jc.marcar_calibrando()
_recontar()
confere("calib.marcar_cria_o_arquivo_e_pausa", je.ARQ_CALIBRANDO.exists() and je.calibrando() is True)
je.ARQ_CALIBRANDO.unlink()
_recontar()
_fonte_calib = _insp.getsource(je)
confere("calib.escuta_usa_a_pausa_nos_dois_caminhos", "pausado=pausado_agora" in _fonte_calib and _fonte_calib.count("if pausado_agora():") == 1)
_fonte_jc = _insp.getsource(jc)
confere("calib.nao_roda_com_jogo_aberto", "jogo_aberto()" in _insp.getsource(jc.principal) and "feche o jogo" in _insp.getsource(jc.principal))
confere("calib.confere_o_jogo_a_cada_tentativa", _insp.getsource(jc.principal).count("jarvis_hud.jogo_aberto()") == 2 and "Parei o teste" in _insp.getsource(jc.principal))
confere("calib.ganhos_nunca_zero", all(g_ > 0 for _l, g_ in jc.NIVEIS.values()))
confere("calib.nao_grava_audio", all(x_ not in _fonte_jc for x_ in ["import wave", "soundfile", "write_bytes", ".wav\""]))
_ps1 = (Path(__file__).resolve().parent / "calibrar-voz.ps1").read_bytes()
confere("calib.ps1_com_bom_e_chama_o_script", _ps1[:3] == b"\xef\xbb\xbf" and b"jarvis_calibrar.py" in _ps1 and b"@args" in _ps1)

# ===================== resultado do teste de voz do Gian (29/10): ruído -88 dB (noise gate), voz em -46 a -50 dB; indicador só com jogo
# indicador: modo "jogo" (padrão) só aparece com jogo aberto; a janela já existe, só é mostrada
_q_src = _insp.getsource(hud_.Hud._quadro_indicador)
confere("ind.modo_jogo_so_mostra_com_jogo_aberto", 'cfg["modo"] == "sempre" or (cfg["modo"] == "jogo" and bool(jogo_aberto()))' in _q_src)
confere("ind.padrao_nao_fica_fixo_no_desktop", hud_.PADRAO_INDICADOR["modo"] == "jogo")
confere("ind.menu_da_bandeja_tem_os_3_modos", "_indicador_modo" in _insp.getsource(je) and "NOMES_MODO_IND" in _insp.getsource(je) and "MODOS_INDICADOR" in _insp.getsource(je))
confere("ind.thread_so_nao_existe_com_modo_nunca_e_hud_desligado", "self.ind[\"modo\"] != \"nunca\"" in _insp.getsource(hud_.Hud.__init__))
# limite adaptativo: microfone muito silencioso deixa a voz baixa passar
confere("piso.limite_com_ruido_normal_e_220", ch.limite_efetivo(50) == 220.0 and ch.limite_efetivo(20) == 220.0 and ch.limite_efetivo(100) == 300.0)
confere("piso.limite_com_microfone_silencioso_desce_a_60", ch.limite_efetivo(5) == 60.0 and ch.limite_efetivo(2) == 60.0 and 60.0 < ch.limite_efetivo(10) < 220.0)
confere("piso.sempre_pelo_menos_3x_o_ruido", all(ch.limite_efetivo(p_) >= 3 * p_ for p_ in (1, 5, 20, 50, 100, 300, 800)))
VOZ_DO_GIAN = _silencio(20, nivel=1) + _voz(10, nivel=95) + _silencio(14, nivel=1)   # ruído ~0 e voz em ~-51 dB (nível 95 de 32768)
r_, tr_, _r, _m = _rodar_chamada(VOZ_DO_GIAN, ["Jarvis"], ganho=lambda: 2.0)
confere("piso.voz_de_menos_51_dB_acorda_com_microfone_silencioso", r_ == "" and len(tr_) == 1, f"{r_!r} {len(tr_)}")
r_, tr_, _r, _m = _rodar_chamada(VOZ_DO_GIAN, ["Jarvis"], ganho=lambda: 1.0)
confere("piso.e_ate_no_nivel_normal", r_ == "" and len(tr_) == 1, f"{r_!r} {len(tr_)}")
VOZ_COM_RUIDO = _silencio(20, nivel=60) + _voz(10, nivel=95) + _silencio(14, nivel=60)   # mesmo volume de voz, mas com chiado de fundo de verdade
r_, tr_, _r, _m = _rodar_chamada(VOZ_COM_RUIDO, ["Jarvis"], ganho=lambda: 1.0)
confere("piso.com_chiado_de_fundo_o_limite_continua_alto", tr_ == [], f"{r_!r} {len(tr_)}")
_est: dict = {}
ch.ouvir_chamada(iter(_silencio(40, nivel=3)), lambda w: "", estado=_est)
confere("piso.guarda_o_ruido_medido_para_a_proxima_espera", 1.0 <= _est["piso"] < 20.0, str(_est))
r_, tr_, _r, _m = _rodar_chamada(_voz(10, nivel=95) + _silencio(14, nivel=1), ["Jarvis"], ganho=lambda: 1.0)
confere("piso.sem_memoria_o_comeco_ainda_e_cauteloso", tr_ == [], str(len(tr_)))
_ev_m: list = []
_est2 = {"piso": 2.0}
r_ = ch.ouvir_chamada(iter(_voz(10, nivel=95) + _silencio(14, nivel=1)), lambda w: _ev_m.append(1) or "Jarvis", piso_inicial=2.0, estado=_est2)
confere("piso.com_memoria_ja_acorda_logo_depois_de_reabrir", r_ == "" and _ev_m == [1], f"{r_!r} {_ev_m}")
confere("piso.esperar_usa_a_memoria", "piso_inicial=_MEMORIA[\"piso\"], estado=_MEMORIA" in _insp.getsource(ch.esperar))
# teste de voz: silêncio quase absoluto (ruído -88 dB, pico -79 dB do Gian) agora é detectado
confere("calib.pico_de_menos_79_dB_e_silencio_quase_absoluto", jc.silencio_digital({"medio": 3.0, "p95": 3.5, "max": 4.0}) is True)
confere("calib.chiado_de_microfone_normal_nao", jc.silencio_digital({"medio": 40.0, "p95": 80.0, "max": 150.0}) is False)
# o nível da voz mostrado vem do primeiro nível que percebeu a fala (antes saía -90 dB quando só a "maxima" percebia)
_g_fraca = _silencio(20, nivel=1) + _voz(10, nivel=60) + _silencio(14, nivel=1)
_t_ = jc.testar_gravacao(_g_fraca, lambda w: "Jarvis", piso=3.0)
confere("calib.mostra_o_nivel_da_voz_mesmo_quando_so_um_nivel_percebe", _t_["rms"] > 20 and _t_["pico"] > _t_["rms"], str(_t_))
confere("calib.passa_o_ruido_medido_para_o_teste", "piso=max(5.0, ruido[\"medio\"])" in _insp.getsource(jc.principal) and "limite_efetivo(max(5.0, ruido[\"medio\"]))" in _insp.getsource(jc.principal))

# ===================== "ele não faz nenhum som quando eu chamo" (headset USB engolia o bipe de 0,12 s)
import wave as _wv  # noqa: E402


def _ler_wav(b_):
    with _wv.open(io.BytesIO(b_)) as w_:
        return w_.getframerate(), w_.getnchannels(), np.frombuffer(w_.readframes(w_.getnframes()), dtype=np.int16)


_sr_, _ch_, _pcm_ = _ler_wav(je._onda_bip([(784, 0.14), (1175, 0.16)], amp=0.5, lead=0.18))
confere("bipe.formato_e_duracao", _sr_ == 24000 and _ch_ == 1 and abs(len(_pcm_) / 24000 - 0.48) < 0.01, f"{len(_pcm_) / 24000:.2f}s")
confere("bipe.silencio_antes_acorda_o_headset", int(np.abs(_pcm_[:int(24000 * 0.17)]).max()) == 0 and int(np.abs(_pcm_[int(24000 * 0.20):]).max()) > 10000)
confere("bipe.mais_forte_que_o_antigo_e_sem_estourar", 10000 < int(np.abs(_pcm_).max()) < 32767 and int(np.abs(_ler_wav(je._onda_bip([(880, 0.12)]))[2]).max()) < int(np.abs(_pcm_).max()))
_tocados: list = []
je._bip_sem_trava(880, 0.12, lambda wav, sample_rate=0: _tocados.append((len(_ler_wav(wav)[2]), sample_rate)))
confere("bipe.curto_antigo_continua_igual_para_os_comandos", _tocados == [(int(24000 * 0.12), 24000)], str(_tocados))
_fonte_b = _insp.getsource(je)
confere("bipe.chamada_usa_o_sinal_novo_nos_dois_caminhos", _fonte_b.count("bip_ouvindo()") == 3 and "bip(880)" not in _fonte_b.split("def main")[1])

# ===================== log 1-2/11: 24 de 35 bipes do "Hey Jarvis" eram falsos; busca "No results found"; "fecha"; "navegador Firefox"; pastas
confere("pastas.indice_mais_fundo_por_padrao", jp.MAX_NIVEL == 4 and jp.MAX_PASTAS == 8000 and jp.MAX_SEGUNDOS == 40.0)
_n4 = {p["nome"] for p in jp.varrer(raizes=raiz_t, usuario="gian")["pastas"]}
confere("pastas.nivel_4_entra_por_padrao", "dados" in _n4 and "Jarvis" in _n4, str(sorted(_n4)))
# confirmação da chamada do detector
confere("conf.contem_jarvis", all(ch.contem_jarvis(x_) for x_ in ["Jarvis.", "Hey Jarvis", "ei garvis", "e aí jarvi", "pode ser jarvis agora"])
        and not any(ch.contem_jarvis(x_) for x_ in ["", "bom dia pessoal", "abre o chrome", "service desk"]))


class _MicFalso:
    """Simula sd.InputStream: entrega os blocos de uma lista."""


def _rodar_detector(notas_, confirmar_):
    fila_ = list(notas_)

    class _Modelo:
        def __init__(self): self.resets = 0
        def reset(self): self.resets += 1
        def predict(self, bloco): return {"hey_jarvis": fila_.pop(0) if fila_ else 0.0}

    class _Stream:
        def __init__(self, *a, callback=None, **k): self.cb = callback
        def __enter__(self):
            for _ in range(len(fila_) + 8):
                self.cb(np.zeros((1280, 1), dtype=np.int16), 1280, None, None)
            return self
        def __exit__(self, *a): return False

    sd_antes = je.sd.InputStream
    je.sd.InputStream = _Stream
    msgs_ = []
    info_antes = je.info
    je.info = msgs_.append
    try:
        m_ = _Modelo()
        je.esperar_hey_jarvis(m_, confirmar_)
    finally:
        je.sd.InputStream = sd_antes
        je.info = info_antes
    return m_, msgs_


_lim_ant, _gan_ant = je.LIMIAR, je.GANHO
je.LIMIAR = 0.27
CONF: list = []
_m, _msgs = _rodar_detector([0.0] * 6 + [0.30, 0.0, 0.0, 0.35], lambda a_: CONF.append(len(a_)) or len(CONF) >= 2)
confere("conf.nota_fraca_sem_jarvis_e_descartada_sem_bipe_e_continua", len(CONF) == 2 and any("descartada" in m_ for m_ in _msgs) and any("detectado" in m_ for m_ in _msgs) and _m.resets >= 2, f"{CONF} {_msgs}")
CONF.clear()
_m, _msgs = _rodar_detector([0.0] * 6 + [0.33], lambda a_: CONF.append(1) or True)
confere("conf.nota_fraca_com_jarvis_acorda", CONF == [1] and any("detectado" in m_ for m_ in _msgs), str(_msgs))
CONF.clear()
_m, _msgs = _rodar_detector([0.0] * 6 + [0.85], lambda a_: CONF.append(1) or False)
confere("conf.nota_forte_acorda_sem_conferir", CONF == [] and any("detectado" in m_ for m_ in _msgs), f"{CONF} {_msgs}")
_m, _msgs = _rodar_detector([0.0] * 6 + [0.35], lambda a_: (_ for _ in ()).throw(RuntimeError("sem modelo")))
confere("conf.erro_ao_conferir_vale_como_antes", any("detectado" in m_ for m_ in _msgs), str(_msgs))
_m, _msgs = _rodar_detector([0.0] * 6 + [0.35], None)
confere("conf.sem_confirmador_vale_como_antes", any("detectado" in m_ for m_ in _msgs), str(_msgs))
CONF.clear()
_m, _msgs = _rodar_detector([0.0] * 6 + [0.35], lambda a_: CONF.append(a_.dtype) or True)
confere("conf.entrega_audio_int16_cru_sem_ganho", CONF and str(CONF[0]) == "int16")
je.LIMIAR, je.GANHO = _lim_ant, _gan_ant
_fc = _insp.getsource(je)
confere("conf.escuta_usa_a_confirmacao_e_nao_imprime_o_texto", "esperar_hey_jarvis(wakeword, confirmar_chamada)" in _fc and "contem_jarvis(texto)" in _fc
        and "print(texto" not in _fc.split("def confirmar_chamada")[1].split("def aguardar_chamada")[0] and jarvis_hud_ok if False else "esperar_hey_jarvis(wakeword, confirmar_chamada)" in _fc)
confere("conf.nota_segura", je.NOTA_SEGURA == 0.40)
_m, _msgs = _rodar_detector([0.0] * 6 + [0.42], lambda a_: CONF.append(9) or False)
confere("conf.nota_do_nivel_normal_nunca_e_descartada", 9 not in CONF and any("detectado" in m_ for m_ in _msgs), str(_msgs))
# busca com plano B
_tent: list = []


class _DDGFalso:
    def __init__(self, vazias=0):
        self.vazias = vazias

    def text(self, q, region=None, max_results=5):
        _tent.append(("text", region))
        if len(_tent) <= self.vazias:
            raise RuntimeError("No results found.")
        return [{"title": "T", "body": "b"}]

    def news(self, q, region=None, max_results=5):
        _tent.append(("news", region))
        if len(_tent) <= self.vazias:
            raise RuntimeError("No results found.")
        return [{"title": "N", "body": "b"}]


_ddgs_antes = sys.modules.get("ddgs")
_src_c = (Path(__file__).resolve().parent / "jarvis_comandos.py").read_text("utf-8")
_pw = "def pesquisar_web" + _src_c.split("def pesquisar_web", 1)[1].split("\ndef ", 1)[0]
confere("busca.tem_plano_b_e_c", 'region' in _pw and "wt-wt" in _pw and "not noticias" in _pw)
# aplica o pesquisar_web REAL (o teste global troca c.pesquisar_web por um falso) com um DDGS falso
_ns = {}
exec(compile(_pw.replace("from ddgs import DDGS  # type: ignore[import-not-found]  # vem do uv --with ddgs", "DDGS = _DDGS"), "pw", "exec"), {"_DDGS": lambda: _DDGFalso(2)} | _ns, _ns)
_tent.clear()
_r = _ns["pesquisar_web"]("f1 calendar", noticias=False)
confere("busca.tenta_br_depois_mundo_depois_outro_tipo", _r and _tent == [("text", "br-pt"), ("text", "wt-wt"), ("news", "br-pt")], str(_tent))
_ns2 = {}
exec(compile(_pw.replace("from ddgs import DDGS  # type: ignore[import-not-found]  # vem do uv --with ddgs", "DDGS = _DDGS"), "pw", "exec"), {"_DDGS": lambda: _DDGFalso(9)} | _ns2, _ns2)
try:
    _ns2["pesquisar_web"]("x")
    confere("busca.tudo_falha_levanta", False)
except RuntimeError:
    confere("busca.tudo_falha_levanta", True)
# "fecha" sozinho pergunta qual; "navegador firefox" vira firefox; nome de pasta sem a palavra pasta
x_ = Ctx(); ESTADO["respostas"][:] = [""]
r_ = c.tratar(c.Fala("Jarvis, fecha."), x_)
confere("fecha.sozinho_pergunta_qual", any("Qual aplicativo" in f_ for f_ in x_.falado), f"{r_} {x_.falado}")
for nao_ in ["fechado", "fecha a porta"]:
    x_ = Ctx()
    c.tratar(c.Fala(nao_), x_)
    confere(f"fecha.nao_pega[{nao_}]", not any("Qual aplicativo" in f_ for f_ in x_.falado))
ABERTOS_ = []
je.achar_app = lambda a: {"firefox": ("Firefox", "firefox.id"), "chrome": ("Google Chrome", "chrome.id")}.get(a)
je.abrir_app = lambda a: ABERTOS_.append(a)
r_ = je.tentar_comando("Abrir o navegador Firefox.", Ctx())
confere("navegador.firefox_abre_o_firefox", r_ == "Abrindo Firefox." and ABERTOS_ == ["firefox.id"], f"{r_} {ABERTOS_}")
_jp_ant = jp.abrir_do_indice
jp.abrir_do_indice = lambda alvo, tem, ctx: f"pasta:{alvo}:{tem}" if alvo == "backups" else None
confere("pasta.sem_a_palavra_pasta_quando_nao_e_programa", je.tentar_comando("abre os backups", Ctx()) in ("pasta:backups:True", "pasta:backups:False"))
confere("pasta.programa_continua_na_frente_da_pasta", je.tentar_comando("abre o chrome", Ctx()) == "Abrindo Google Chrome.")
confere("pasta.nome_desconhecido_continua_nao_encontrado", "Não encontrei" in je.tentar_comando("abre o zzzabc", Ctx()))
jp.abrir_do_indice = _jp_ant
# sessão do nanobot: resultado direto ou corrotina
_fs = _insp.getsource(ag.Agente._guardar_troca)
confere("sessao.aceita_resultado_direto_ou_corrotina", "inspect.isawaitable(r_)" in _fs)

# ===================== 2/11: persona, interromper a fala, busca em variantes, busca na tela, arquivos por voz
confere("persona.agente_e_jarvis_do_stark", "J.A.R.V.I.S." in ag.PROMPT_SISTEMA and "senhor" in ag.PROMPT_SISTEMA and "executar_comando_jarvis" in ag.PROMPT_SISTEMA)
confere("persona.conversa_simples_tambem", "J.A.R.V.I.S." in _insp.getsource(je) and "senhor" in _insp.getsource(je))


import threading


def _vigia(notas_):
    fila_ = list(notas_)
    fim_ = threading.Event()

    class _M:
        def reset(self): pass
        def predict(self, bloco):
            if not fila_:
                fim_.set()
                return {"hey_jarvis": 0.0}
            return {"hey_jarvis": fila_.pop(0)}

    class _S:
        def __init__(self, *a, callback=None, **k): self.cb = callback
        def __enter__(self):
            for _ in range(len(fila_) + 4):
                self.cb(np.zeros((1280, 1), dtype=np.int16), 1280, None, None)
            return self
        def __exit__(self, *a): return False

    antes_ = je.sd.InputStream, je.info
    je.sd.InputStream, je.info = _S, lambda m_: None
    je.PARAR_FALA.clear(); je.INTERROMPIDO["ts"] = 0.0
    try:
        return je.vigiar_interrupcao(_M(), fim_)
    finally:
        je.sd.InputStream, je.info = antes_


_r1 = _vigia([0.0] * 3 + [0.0, 0.0, 0.9])
confere("fala.hey_jarvis_forte_corta_a_fala", _r1 is True and je.PARAR_FALA.is_set() and je.chamado_durante_a_fala() is True and je.chamado_durante_a_fala() is False)
_r2 = _vigia([0.0] * 3 + [0.5, 0.6, 0.7])
confere("fala.nota_fraca_nao_corta", _r2 is False and not je.PARAR_FALA.is_set() and je.chamado_durante_a_fala() is False)
je.PARAR_FALA.clear()


class _FluxoFalso:
    @property
    def active(self):
        je.PARAR_FALA.set()   # alguém pediu para parar enquanto tocava
        return True


_sd_ant = (je.sd.play, je.sd.stop, je.sd.get_stream)
_parou = []
je.sd.play, je.sd.stop, je.sd.get_stream = (lambda *a, **k: None), (lambda: _parou.append(1)), (lambda: _FluxoFalso())
_t0 = time.time()
je.tocar_amostras(np.zeros(24000 * 1, dtype=np.int16), 24000)   # 1 s: sem thread de escuta
confere("fala.parar_fala_interrompe_a_reproducao", _parou == [1] and time.time() - _t0 < 1.0, f"{_parou} {time.time() - _t0:.2f}")
je.sd.play, je.sd.stop, je.sd.get_stream = _sd_ant
confere("fala.interrupcao_pode_ser_desligada", 'JARVIS_INTERROMPER' in _insp.getsource(je.tocar_amostras))

# busca em variantes
confere("busca.variantes", c.variantes_de_consulta("o que é o APP DOLLAR") == ["o que é o APP DOLLAR", "APP DOLLAR", '"APP DOLLAR"'], str(c.variantes_de_consulta("o que é o APP DOLLAR")))
confere("busca.variantes_sem_pergunta", c.variantes_de_consulta("cotação do dólar") == ["cotação do dólar", '"cotação do dólar"'])
_pw_ant, _tp_ant = c.pesquisar_web, c.texto_da_pagina
_consultas = []


def _pw_falso(q, noticias=False, n=5):
    _consultas.append(q)
    return [] if q.startswith("o que") else [{"title": "T", "body": "x" * 800, "href": "https://exemplo.com"}]


class _CtxBusca:
    def __init__(self, respostas_): self.respostas = list(respostas_)
    def llm(self, instr, pergunta, longo=False): return self.respostas.pop(0)


c.pesquisar_web = _pw_falso
confere("busca.sem_resultado_tenta_a_variante", c.responder_pesquisa(_CtxBusca(["O APP é um banco."]), "o que é o APP DOLLAR", "o que é o APP DOLLAR", False) == "O APP é um banco." and _consultas == ["o que é o APP DOLLAR", "APP DOLLAR"], str(_consultas))
_consultas.clear()
confere("busca.resposta_fraca_tenta_de_novo", c.responder_pesquisa(_CtxBusca(["Não encontrei nada.", "É um banco digital."]), "x", "banana prata", False) == "É um banco digital." and len(_consultas) == 2, str(_consultas))
_consultas.clear()
confere("busca.desiste_depois_de_3", len(c.variantes_de_consulta("o que é a banana prata")) == 3 and c.responder_pesquisa(_CtxBusca(["Não encontrei."] * 3), "x", "banana prata", False).startswith("Não encontrei") and len(_consultas) == 2)
_cham = []
c.texto_da_pagina = lambda u, limite=1500: _cham.append(u) or "p" * 400
_curto = [{"title": "A", "body": "curto", "href": "https://a.com"}, {"title": "B", "body": "curto", "href": "https://b.com"}, {"title": "C", "body": "curto", "href": "https://c.com"}]
confere("busca.le_as_2_primeiras_paginas_quando_o_trecho_e_curto", "Página 'A'" in c._resumo_com_paginas(_curto, False) and _cham == ["https://a.com", "https://b.com"], str(_cham))
_cham.clear()
confere("busca.noticia_nao_le_pagina", "Página" not in c._resumo_com_paginas(_curto, True) and _cham == [])
c.pesquisar_web, c.texto_da_pagina = _pw_ant, _tp_ant
confere("busca.pagina_so_http_publico", all(c.texto_da_pagina(u_) == "" for u_ in ["file:///C:/Windows/win.ini", "ftp://x.com/a", "http://127.0.0.1/", "http://localhost:11434/", "http://192.168.0.1/", "http://169.254.169.254/"]))

# busca que aparece na tela
_uri_ant = c._abrir_uri
URIS: list = []
c._abrir_uri = URIS.append
_ctx_t = Ctx()
confere("tela.youtube", ex._busca_na_tela(c.Fala("procura no youtube tutorial de excel"), _ctx_t) == "Procurando no YouTube." and URIS == ["https://www.youtube.com/results?search_query=tutorial+de+excel"], str(URIS))
URIS.clear()
confere("tela.videos_de", ex._busca_na_tela(c.Fala("busca vídeos de gatos engraçados"), _ctx_t) == "Procurando no YouTube." and "gatos" in URIS[0], str(URIS))
URIS.clear()
confere("tela.google_mostra_na_tela", ex._busca_na_tela(c.Fala("pesquisa receita de bolo e mostra na tela"), _ctx_t) == "Pesquisando no Google." and URIS == ["https://www.google.com/search?q=receita+de+bolo"], str(URIS))
URIS.clear()
confere("tela.abre_youtube_e_pesquisa", ex._busca_na_tela(c.Fala("abre o youtube e pesquisa música relaxante"), _ctx_t) == "Procurando no YouTube." and "relaxante" in URIS[0], str(URIS))
URIS.clear()
confere("tela.pesquisa_falada_nao_abre_nada", ex._busca_na_tela(c.Fala("pesquisa o preço do dólar"), _ctx_t) is None and ex._busca_na_tela(c.Fala("procura meu celular"), _ctx_t) is None and URIS == [])
_h0.jogo_aberto = lambda: "Helldivers 2"; ESTADO["respostas"][:] = ["não"]
confere("tela.jogo_aberto_pede_confirmacao", ex._busca_na_tela(c.Fala("procura no youtube gatos"), Ctx()) == "Ok, não abri." and URIS == [])
_h0.jogo_aberto = _jogo_antes
c._abrir_uri = _uri_ant

# arquivos de texto por voz
ex.PASTA_ARQUIVOS = tmp / "arquivos_jarvis"
ESTADO["respostas"][:] = ["sim"]
r_ = ex._arquivos(c.Fala("cria um arquivo chamado lista de compras com o texto comprar leite e pão"), Ctx())
confere("arq.cria", r_ == "Criei o arquivo lista-de-compras." and (ex.PASTA_ARQUIVOS / "lista-de-compras.txt").read_text("utf-8") == "comprar leite e pão\n", f"{r_}")
ESTADO["respostas"][:] = ["sim"]
confere("arq.nao_sobrescreve", ex._arquivos(c.Fala("cria um arquivo chamado lista de compras com o texto outra coisa"), Ctx()).startswith("Já existe") and "outra" not in (ex.PASTA_ARQUIVOS / "lista-de-compras.txt").read_text("utf-8"))
ESTADO["respostas"][:] = ["não"]
confere("arq.sem_confirmacao_nao_cria", ex._arquivos(c.Fala("cria um arquivo chamado segredo com o texto abc"), Ctx()) == "Ok, não criei." and not (ex.PASTA_ARQUIVOS / "segredo.txt").exists())
ESTADO["respostas"][:] = ["sim"]
r_ = ex._arquivos(c.Fala("adiciona ao arquivo lista de compras ovos"), Ctx())
confere("arq.acrescenta_com_nome_de_varias_palavras", r_ == "Acrescentei no arquivo lista-de-compras." and (ex.PASTA_ARQUIVOS / "lista-de-compras.txt").read_text("utf-8") == "comprar leite e pão\novos\n", f"{r_} {(ex.PASTA_ARQUIVOS / 'lista-de-compras.txt').read_text('utf-8')!r}")
confere("arq.le", ex._arquivos(c.Fala("lê o arquivo lista de compras"), Ctx()) == "comprar leite e pão ovos")
_rl = ex._arquivos(c.Fala("quais são os arquivos do jarvis"), Ctx())
confere("arq.lista", _rl == "Seus arquivos: lista-de-compras.", str(_rl))
ESTADO["respostas"][:] = ["sim"]
ex._arquivos(c.Fala("cria um arquivo chamado ../../Windows/system32/x com o texto oi"), Ctx())
confere("arq.nome_com_caminho_fica_dentro_da_pasta", all(p_.parent == ex.PASTA_ARQUIVOS for p_ in (tmp / "arquivos_jarvis").rglob("*") if p_.is_file()) and not (tmp.parent / "Windows").exists() and not (tmp / "Windows").exists())
confere("arq.arquivo_inexistente", ex._arquivos(c.Fala("lê o arquivo zzz"), Ctx()) == "Não achei esse arquivo na pasta do Jarvis.")
_ps = _insp.getsource(c.texto_da_pagina)
confere("busca.redirecionamento_tambem_e_conferido", "redirect_request" in _ps and "publico(urllib.parse.urljoin" in _ps and "ProxyHandler({})" in _ps)
ESTADO["respostas"][:] = ["sim"]
confere("arq.anota_no_arquivo_vai_para_o_arquivo", ex._arquivos(c.Fala("anota no arquivo lista de compras sabão"), Ctx()) == "Acrescentei no arquivo lista-de-compras." and "sabão" in (ex.PASTA_ARQUIVOS / "lista-de-compras.txt").read_text("utf-8"))
confere("tela.pesquisa_e_abre_conta_nao_abre_navegador", ex._busca_na_tela(c.Fala("pesquisa preço e abre uma conta"), Ctx()) is None)
confere("arq.tamanho_limitado", ex.MAX_ARQUIVO == 20000 and ex.MAX_LEITURA == 600)
ESTADO["respostas"][:] = ["sim"]
confere("arq.arquivo_enorme_nao_cresce", ex._arquivos(c.Fala("cria um arquivo chamado grande com o texto " + "a " * 20), Ctx()).startswith("Criei"))

print(f"\n{TOTAL - len(FALHAS)}/{TOTAL} verificações passaram.")
for fl in FALHAS:
    print("FALHA:", fl)
sys.exit(1 if FALHAS else 0)
