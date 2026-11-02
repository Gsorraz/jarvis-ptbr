"""Sondagem da voz do Jarvis (Kokoro ONNX): falsos positivos de "mudar voz / falar mais rapido",
config_voz.json corrompido / sem permissao / com tipos errados, e achar_modelos/disponivel.
NAO carrega o modelo, NAO toca audio, NAO abre janela. Usa pasta temporaria."""
import json, os, sys, tempfile, importlib.util
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))
import jarvis_comandos as c
import jarvis_otimizar as o
from vozes import config_voz as cv
from vozes import voz_kokoro as vk

tmp = Path(tempfile.mkdtemp(prefix="jarvis_voz_"))
cv.ARQUIVO = tmp / "config_voz.json"
c.PASTA = o.c.PASTA = tmp
c.ARQ_SPOTIFY, c.ARQ_LEMBRETES, c.ARQ_PASTAS = tmp / "s.json", tmp / "l.json", tmp / "p.json"
o.ARQ_NOTAS, o.ARQ_SITES = tmp / "n.json", tmp / "si.json"
EV = []
c._tecla = lambda vk_, vezes=1: EV.append(f"tecla{hex(vk_)}")
c._combo = lambda *v: EV.append("combo")
c._abrir_uri = lambda u: EV.append(f"uri:{u}")
c.titulo_spotify = lambda: None
c._http = lambda *a, **k: (204, None)
c.pesquisar_web = lambda *a, **k: []


class Ctx(c.Contexto):
    def __init__(self):
        super().__init__(falar=lambda t: None, ouvir=lambda: "", llm=lambda *a, **k: "x", bip=lambda *a, **k: None,
                         notificar=lambda *a: None)


def rodar(fr):
    EV.clear()
    f = c.Fala(fr)
    ctx = Ctx()
    if not f.t:
        return "(vazio)", None
    for h in c.HANDLERS:
        r = h(f, ctx)
        if r is not None:
            return h.__name__, r
    return "NENHUM", None


def zera(voz="pm_alex", vel=1.0):
    cv._cache.update(mtime=None, dados=None)
    cv.ARQUIVO.write_text(json.dumps({"voz": voz, "velocidade": vel, "pasta_modelos": r"F:\x\vozes"}), "utf-8")
    cv._cache.update(mtime=None, dados=None)


print("### 1) frases -> muda a config?  (MUDOU = persistiu mudanca de voz/velocidade)")
FRASES = [
 "Mudar voz para Dora.", "Troca a voz para o Santa.", "Fala com a Dora.", "Fala com o Alex.", "Fala com Alex.", "Fala com a Santa.", "Fale com o Alex.",
 "Fala pro Alex.", "Fala para o Alex.", "Fala pra Dora.", "Quero a Dora.", "Quero o Alex.", "Bota a Dora.", "Coloca a Dora.", "Coloca Alex.", "Usa o Alex.", "Usa a voz da Dora.",
 "Alex.", "Dora.", "Santa.", "Voz Dora.", "Voz do Alex.", "Fala Alex.", "Fala Dora.", "Fala, Santa.", "Quero ouvir a Dora.", "Quero falar com o Alex.", "Quero falar com a Dora.",
 "Troca de voz.", "Mudar a voz.", "Muda de voz.", "Qual voz você está usando?", "Qual é a sua voz?", "Qual voz é essa?",
 "Mais rápido.", "Mais devagar.", "Mais rápido, por favor.", "Fala mais rápido.", "Fala mais devagar.", "Fala devagar.", "Fala rápido.", "Fala bem mais devagar.", "Fala mais devagar com ele.",
 "Fala mais devagar que eu não entendi.", "Fale mais rápido, Jarvis.", "Jarvis, fala mais devagar.", "Fala lentamente.", "Fala pausado.", "Fala depressa.",
 "Fala normal.", "Fala normal comigo.", "Voz normal.", "Velocidade normal.", "Fala na velocidade normal.", "Fala mais alto.", "Fala mais baixo.", "Fala baixo.", "Fala alto.",
 "Mais rápido, mais rápido!", "Mais devagar, por favor.", "Mais devagar aí.", "Mais devagar agora.", "Mais rápido o jogo.", "Fala mais rápido que o Alex.",
 "Aumenta a velocidade.", "Diminui a velocidade.", "Velocidade máxima.", "Fala sério.", "Fala comigo.", "Fala aí.", "Fala Jarvis.", "Fala, Jarvis.",
 "Troca a playlist para treino.", "Muda para o Spotify.", "Coloca o Alex Turner.", "Toca Alex.", "Toca Dora.", "Coloca Santa Clara.", "Bota Dora a Aventureira.",
 "Dora a aventureira.", "Alex, vem cá.", "A Dora falou comigo.", "Fala com a Dora depois.", "Fala com a Dora pra mim.", "Usa o Santa pra mim.",
]
for fr in FRASES:
    zera()
    antes = cv.carregar()
    h, r = rodar(fr)
    depois = cv.carregar()
    mudou = "MUDOU" if (antes["voz"], antes["velocidade"]) != (depois["voz"], depois["velocidade"]) else "     "
    print(f"  {mudou} [{h:12}] {fr!r:45} -> {str(r)[:90]!r}")

print("\n### 2) config_voz.json estranho: carregar()/gerar-config/disponivel nao podem levantar excecao")
CASOS = {
 "vazio": b"", "lixo binario": b"\x00\xff\xfe\x01garbage", "lista": b"[1,2,3]", "string": b'"pm_alex"', "numero": b"5", "null": b"null",
 "BOM utf8": b'\xef\xbb\xbf{"voz":"pf_dora","velocidade":1.2,"pasta_modelos":"F:\\\\x"}',
 "voz lista": b'{"voz":["x"]}', "voz dict": b'{"voz":{"a":1}}', "voz null": b'{"voz":null}', "voz numero": b'{"voz":9}',
 "vel lista": b'{"velocidade":[1]}', "vel texto": b'{"velocidade":"abc"}', "vel inf": b'{"velocidade":Infinity}', "vel nan": b'{"velocidade":NaN}',
 "vel negativa": b'{"velocidade":-3}', "vel bool": b'{"velocidade":true}', "vel dict": b'{"velocidade":{}}',
 "pasta numero": b'{"pasta_modelos":5}', "pasta lista": b'{"pasta_modelos":["x"]}', "pasta null": b'{"pasta_modelos":null}', "pasta dict": b'{"pasta_modelos":{}}',
 "json truncado": b'{"voz":"pf_dora","velo', "utf16": '{"voz":"pf_dora"}'.encode("utf-16"),
}
for nome, dados in CASOS.items():
    cv._cache.update(mtime=None, dados=None)
    cv.ARQUIVO.write_bytes(dados)
    cv._cache.update(mtime=None, dados=None)
    saida = []
    for rotulo, fn in (("carregar", lambda: cv.carregar()), ("achar_modelos", lambda: vk.achar_modelos()), ("disponivel", lambda: vk.disponivel()),
                       ("_voz 'qual voz'", lambda: rodar("Qual voz você está usando?")[1]), ("_voz 'mais rapido'", lambda: rodar("Fala mais rápido")[1]),
                       ("_voz 'dora'", lambda: rodar("Mudar voz para Dora")[1])):
        try:
            v = fn()
            saida.append(f"{rotulo}=OK")
        except Exception as e:
            saida.append(f"{rotulo}=EXC {type(e).__name__}: {str(e)[:50]}")
    ruim = [s for s in saida if "EXC" in s]
    print(f"  {'FALHA' if ruim else 'ok   '} {nome:14} {' | '.join(ruim) if ruim else ''}")

print("\n### 3) arquivo corrompido + mudar voz: perde pasta_modelos?")
cv.ARQUIVO.write_bytes(b"{quebrado")
cv._cache.update(mtime=None, dados=None)
print("  _voz ->", rodar("Mudar voz para Dora")[1][:60])
print("  conteudo depois:", cv.ARQUIVO.read_text("utf-8").replace("\n", " "))

print("\n### 4) sem permissao de escrita")
zera()
os.system(f'attrib +R "{cv.ARQUIVO}"')
for fr in ("Mudar voz para Dora", "Fala mais rápido", "Velocidade normal"):
    try:
        h, r = rodar(fr)
        print(f"  {fr!r:28} -> {h} {str(r)[:100]!r}")
    except Exception as e:
        print(f"  {fr!r:28} -> EXC {type(e).__name__}")
os.system(f'attrib -R "{cv.ARQUIVO}"')
orig = Path.write_text
def nega(self, *a, **k):
    raise PermissionError(13, "Acesso negado")
Path.write_text = nega
for fr in ("Mudar voz para Dora", "Fala mais rápido"):
    h, r = rodar(fr)
    print(f"  (dir sem permissao) {fr!r:24} -> {h} {str(r)[:100]!r}")
try:
    cv.trocar_voz("dora")
except Exception as e:
    print("  config_voz.trocar_voz direto ->", type(e).__name__, "(o menu da bandeja chama isto sem try)")
Path.write_text = orig

print("\n### 5) disponibilidade")
print("  kokoro_onnx instalado neste python:", importlib.util.find_spec("kokoro_onnx") is not None)
print("  modelos em", vk.PASTA, ":", os.path.exists(vk.MODELO), os.path.exists(vk.VOZES))
cv.ARQUIVO.unlink(missing_ok=True)
cv._cache.update(mtime=None, dados=None)
os.environ.pop("JARVIS_VOZES", None)
print("  achar_modelos sem config:", vk.achar_modelos())
