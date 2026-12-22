"""Cartão de abertura do Jarvis.exe: no lugar da caixa de aviso cinza do Windows, um cartão escuro com anel animado e barra de progresso
que acompanha o log de inicialização (jarvis-escuta.log) e some sozinho quando o Jarvis fica pronto.

Estados do cartão (`modo`): "abrindo" (progresso real), "pronto", "erro", "aberto" (já está rodando: botões [Entendi] [Reiniciar o Jarvis]),
"travado" (o anterior travou: reabrindo).

Regras:
- a imagem é desenhada com Pillow em `renderizar()` (testável: gera PNG sem abrir janela nenhuma); a janela do tkinter só mostra essa imagem;
- NUNCA abre janela quando há jogo/app em tela cheia (quem chama decide: ver jarvis_launcher.jogo_ou_tela_cheia);
- qualquer falha (sem tkinter/Pillow) levanta exceção e o launcher cai na caixa de aviso antiga.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Callable

W, H = 460, 250            # tamanho lógico do cartão (a 100% de escala)
SS = 2                     # supersampling (suaviza as bordas)
ATUALIZAR_MS = 66          # ~15 quadros por segundo
MAX_ESPERA_S = 150.0       # passou disso o cartão avisa que continua abrindo em segundo plano e fecha

COR = {
    "fundo": (13, 18, 30), "fundo2": (19, 28, 48), "borda": (38, 52, 82), "trilho": (30, 42, 70), "ciano": (79, 209, 255), "azul": (74, 128, 255),
    "verde": (74, 222, 128), "vermelho": (248, 113, 113), "amarelo": (250, 204, 21), "texto": (232, 238, 250), "suave": (160, 174, 200), "fraco": (104, 120, 150),
    "botao": (28, 40, 68), "botao_borda": (62, 84, 128), "botao_ok": (79, 209, 255),
}
PASSOS = ("Iniciar", "Ouvido", "Voz", "Pronto")
# quanto da barra cada passo concluído vale (o 1º é rápido; carregar o Whisper é o maior pedaço)
PROGRESSO_POR_PASSO = (0.0, 0.14, 0.62, 0.86, 1.0)

BOTOES_ABERTO = {"entendi": (32, 180, 218, 222), "reiniciar": (232, 180, 428, 222)}   # retângulos lógicos (x0, y0, x1, y1)


# ------------------------------------------------------------------ leitura do log
_MARCA = re.compile(r"^=+ (\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d) Jarvis iniciado")


def _quando(linha: str) -> float | None:
    m = _MARCA.match(linha.strip())
    if not m:
        return None
    a, mes, d, h, mi, s = (int(x) for x in m.groups())
    try:
        return time.mktime((a, mes, d, h, mi, s, 0, 0, -1))
    except (OverflowError, ValueError):
        return None


def passos_do_log(linhas: list[str], desde: float) -> dict:
    """Lê as linhas do log DEPOIS da última partida iniciada em `desde` (ou depois). Devolve o que já aconteceu."""
    ini = None
    for i, linha in enumerate(linhas):
        t = _quando(linha)
        if t is not None and t >= desde - 3:
            ini = i   # a última partida que começou depois do clique
    estado = {"iniciou": ini is not None, "ouvido": False, "voz": False, "pronto": False, "erro": "", "ja_aberto": False, "agente": False}
    if ini is None:
        return estado
    for linha in linhas[ini + 1:]:
        if "STT pronto" in linha or "usando a voz" in linha and "STT" in linha:
            estado["ouvido"] = True
        if "Voz Kokoro" in linha or ("pronta em" in linha and "oz" in linha):
            estado["voz"] = True
        if linha.startswith("Pronto!") or "Pronto! Diga" in linha:
            estado["pronto"] = True
        if linha.startswith("ERRO ao iniciar") or "ERRO ao iniciar" in linha:
            estado["erro"] = linha.strip()[:90]
        if "já está aberto" in linha or "já está rodando" in linha:
            estado["ja_aberto"] = True
        if linha.startswith("Agente: pronto em"):
            estado["agente"] = True
    return estado


def concluidos(estado: dict) -> int:
    """Quantos passos já terminaram (0 a 4): Iniciar, Ouvido, Voz, Pronto."""
    n = 1 if estado.get("iniciou") else 0
    if estado.get("ouvido"):
        n = max(n, 2)
    if estado.get("voz"):
        n = max(n, 3)
    if estado.get("pronto"):
        n = 4
    return n


def alvo_do_progresso(estado: dict) -> float:
    return PROGRESSO_POR_PASSO[concluidos(estado)]


def ler_log(arq: Path, tamanho: int = 90_000) -> list[str]:
    try:
        with open(arq, "rb") as f:
            f.seek(0, 2)
            fim = f.tell()
            f.seek(max(0, fim - tamanho))
            return f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


# ------------------------------------------------------------------ desenho (Pillow)
_CACHE: dict = {}


def _fonte(tam: int, negrito: bool = False):
    from PIL import ImageFont

    chave = ("f", tam, negrito)
    if chave in _CACHE:
        return _CACHE[chave]
    nomes = ("segoeuib.ttf", "arialbd.ttf") if negrito else ("segoeui.ttf", "arial.ttf")
    fonte = None
    for n in nomes:
        try:
            fonte = ImageFont.truetype(n, tam)
            break
        except OSError:
            continue
    fonte = fonte or ImageFont.load_default()
    _CACHE[chave] = fonte
    return fonte


def _fundo(ss: int):
    """Cartão arredondado com degradê suave (desenhado uma vez por escala)."""
    from PIL import Image, ImageDraw

    chave = ("fundo", ss)
    if chave in _CACHE:
        return _CACHE[chave].copy()
    w, h = W * ss, H * ss
    grad = Image.new("RGB", (w, h), COR["fundo"])
    d = ImageDraw.Draw(grad)
    for y in range(h):
        k = max(0.0, 1.0 - y / (h * 0.55))
        d.line([(0, y), (w, y)], fill=tuple(int(COR["fundo"][i] + (COR["fundo2"][i] - COR["fundo"][i]) * k) for i in range(3)))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    mascara = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mascara).rounded_rectangle([0, 0, w - 1, h - 1], radius=26 * ss, fill=255)
    img.paste(grad, (0, 0), mascara)
    ImageDraw.Draw(img).rounded_rectangle([1, 1, w - 2, h - 2], radius=26 * ss, outline=COR["borda"] + (255,), width=2 * ss)
    _CACHE[chave] = img
    return img.copy()


def _caber(d, texto: str, fonte, largura: float) -> str:
    """Corta o texto (com …) até caber na largura em pixels."""
    texto = str(texto)
    if d.textlength(texto, font=fonte) <= largura:
        return texto
    while len(texto) > 1 and d.textlength(texto + "…", font=fonte) > largura:
        texto = texto[:-1]
    return texto.rstrip() + "…"


def _texto_espacado(d, xy, texto: str, fonte, cor, espaco: float):
    x, y = xy
    for ch in texto:
        d.text((x, y), ch, font=fonte, fill=cor)
        x += d.textlength(ch, font=fonte) + espaco
    return x


def _anel(d, cx: float, cy: float, r: float, ss: int, modo: str, t: float):
    lw = 6 * ss
    caixa = [cx - r, cy - r, cx + r, cy + r]
    if modo == "pronto":
        d.ellipse(caixa, outline=COR["verde"], width=lw)
        p = [(cx - r * 0.42, cy + r * 0.02), (cx - r * 0.1, cy + r * 0.34), (cx + r * 0.46, cy - r * 0.32)]
        d.line(p, fill=COR["verde"], width=int(lw * 0.9), joint="curve")
        return
    if modo == "erro":
        d.ellipse(caixa, outline=COR["vermelho"], width=lw)
        d.line([(cx, cy - r * 0.42), (cx, cy + r * 0.1)], fill=COR["vermelho"], width=int(lw * 0.9))
        d.ellipse([cx - 3 * ss, cy + r * 0.3 - 3 * ss, cx + 3 * ss, cy + r * 0.3 + 3 * ss], fill=COR["vermelho"])
        return
    if modo == "aberto":
        d.ellipse(caixa, outline=COR["ciano"], width=lw)
        d.ellipse([cx - r * 0.3, cy - r * 0.3, cx + r * 0.3, cy + r * 0.3], fill=COR["ciano"])
        return
    d.ellipse(caixa, outline=COR["trilho"], width=lw)
    cor = COR["amarelo"] if modo == "travado" else COR["ciano"]
    ini = (t * 230) % 360 - 90
    d.arc(caixa, ini, ini + 105, fill=cor, width=lw)
    d.arc(caixa, ini - 70, ini - 10, fill=tuple(int(c * 0.45 + COR["fundo"][i] * 0.55) for i, c in enumerate(cor)), width=lw)
    pulso = 0.5 + 0.5 * __import__("math").sin(t * 4.0)
    rr = r * (0.22 + 0.06 * pulso)
    d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=cor)


def renderizar(estado: dict, t: float = 0.0, escala: float = 1.0):
    """Imagem RGB do cartão. estado: modo, prog (0-1), msg, dica, passos (concluídos 0-4), versao. t = segundos (anima o anel)."""
    from PIL import Image, ImageDraw

    ss = SS
    img = _fundo(ss)
    d = ImageDraw.Draw(img)
    modo = estado.get("modo", "abrindo")
    # anel + título
    _anel(d, 86 * ss, 92 * ss, 36 * ss, ss, modo, t)
    _texto_espacado(d, (150 * ss, 46 * ss), "JARVIS", _fonte(36 * ss, True), COR["texto"], 5 * ss)
    cor_msg = {"erro": COR["vermelho"], "travado": COR["amarelo"], "pronto": COR["verde"]}.get(modo, COR["suave"])
    d.text((151 * ss, 94 * ss), _caber(d, estado.get("msg", ""), _fonte(16 * ss), 292 * ss), font=_fonte(16 * ss), fill=cor_msg)
    d.text((151 * ss, 120 * ss), _caber(d, estado.get("dica", ""), _fonte(12 * ss), 292 * ss), font=_fonte(12 * ss), fill=COR["fraco"])
    if modo == "aberto":
        for nome, (x0, y0, x1, y1) in BOTOES_ABERTO.items():
            principal = nome == "entendi"
            d.rounded_rectangle([x0 * ss, y0 * ss, x1 * ss, y1 * ss], radius=12 * ss, fill=COR["botao_ok"] if principal else COR["botao"],
                                outline=None if principal else COR["botao_borda"], width=2 * ss)
            rotulo = "Entendi" if principal else "Reiniciar o Jarvis"
            f = _fonte(15 * ss, True)
            larg = d.textlength(rotulo, font=f)
            d.text(((x0 + x1) * ss / 2 - larg / 2, (y0 + y1) * ss / 2 - 11 * ss), rotulo, font=f, fill=COR["fundo"] if principal else COR["texto"])
    else:
        # barra de progresso
        prog = max(0.0, min(1.0, float(estado.get("prog", 0.0))))
        x0, x1, y0, y1 = 32 * ss, 428 * ss, 170 * ss, 178 * ss
        d.rounded_rectangle([x0, y0, x1, y1], radius=4 * ss, fill=COR["trilho"])
        if prog > 0.01:
            xf = x0 + (x1 - x0) * prog
            cor_fim = COR["verde"] if modo == "pronto" else COR["azul"]
            barra = Image.new("RGB", img.size, COR["ciano"])
            db = ImageDraw.Draw(barra)
            for x in range(int(x0), int(xf) + 1):   # degradê ciano -> azul (ou verde)
                k = (x - x0) / max(1, (x1 - x0))
                db.line([(x, y0), (x, y1)], fill=tuple(int(COR["ciano"][i] + (cor_fim[i] - COR["ciano"][i]) * k) for i in range(3)))
            m = Image.new("L", img.size, 0)
            ImageDraw.Draw(m).rounded_rectangle([x0, y0, max(x0 + 8 * ss, xf), y1], radius=4 * ss, fill=255)   # a máscara arredonda as pontas
            img.paste(barra, (0, 0), m)
            d = ImageDraw.Draw(img)
        d.text((420 * ss - d.textlength(f"{int(prog * 100)}%", font=_fonte(12 * ss)), 142 * ss), f"{int(prog * 100)}%", font=_fonte(12 * ss), fill=COR["suave"])
        # passos
        feitos = int(estado.get("passos", 0))
        for i, nome in enumerate(PASSOS):
            cx = (44 + i * 104) * ss
            cy = 205 * ss
            if i < feitos:
                d.ellipse([cx - 7 * ss, cy - 7 * ss, cx + 7 * ss, cy + 7 * ss], fill=COR["verde"] if modo == "pronto" else COR["ciano"])
                d.line([(cx - 3.5 * ss, cy), (cx - 1 * ss, cy + 3 * ss), (cx + 4 * ss, cy - 3 * ss)], fill=COR["fundo"], width=int(2 * ss))
            elif i == feitos and modo in ("abrindo", "travado"):
                pulso = 0.5 + 0.5 * __import__("math").sin(t * 5.0)
                r = (6 + 2 * pulso) * ss
                d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=COR["ciano"], width=2 * ss)
            else:
                d.ellipse([cx - 5 * ss, cy - 5 * ss, cx + 5 * ss, cy + 5 * ss], outline=COR["fraco"], width=2 * ss)
            cor_t = COR["texto"] if i < feitos else (COR["suave"] if i == feitos else COR["fraco"])
            d.text((cx + 13 * ss, cy - 9 * ss), nome, font=_fonte(13 * ss), fill=cor_t)
    # versão
    v = f"v{estado.get('versao', '')}"
    f = _fonte(11 * ss)
    d.text(((W - 18) * ss - d.textlength(v, font=f), (H - 24) * ss), v, font=f, fill=COR["fraco"])
    final = Image.new("RGB", img.size, (1, 1, 1))   # (1,1,1) é a cor "transparente" da janela (cantos arredondados)
    final.paste(img, (0, 0), img)
    tam = (max(1, round(W * escala)), max(1, round(H * escala)))
    return final.resize(tam, Image.LANCZOS)


def botao_em(x: float, y: float, escala: float = 1.0) -> str:
    """Qual botão do cartão "aberto" está nas coordenadas da janela (x, y) em pixels? "" se nenhum."""
    lx, ly = x / escala, y / escala
    for nome, (x0, y0, x1, y1) in BOTOES_ABERTO.items():
        if x0 <= lx <= x1 and y0 <= ly <= y1:
            return nome
    return ""


# ------------------------------------------------------------------ mensagens por estado
def mensagem(estado_log: dict, modo_inicial: str, passado: float) -> tuple[str, str, str]:
    """(modo, msg, dica) para o momento."""
    if estado_log.get("erro"):
        return "erro", "Não consegui abrir o Jarvis", "Veja o arquivo jarvis-escuta.log em .openjarvis"
    if estado_log.get("pronto"):
        return "pronto", "Pronto. É só me chamar!", "Diga: Jarvis"
    if passado > MAX_ESPERA_S:
        return "abrindo", "Está demorando mais que o normal", "Ele continua abrindo em segundo plano"
    n = concluidos(estado_log)
    msgs = ("Iniciando o programa…", "Carregando o ouvido…", "Preparando a voz…", "Quase pronto…")
    dicas = ("Isso leva de 20 a 40 segundos", "Esse é o passo mais demorado (reconhecimento de voz)", "Falta pouco", "Um instante")
    modo = "travado" if modo_inicial == "travado" and n < 2 else "abrindo"
    msg = msgs[min(n, 3)]
    if modo == "travado":
        msg = "O anterior estava travado: reabrindo…"
    return modo, msg, dicas[min(n, 3)]


# ------------------------------------------------------------------ janela (tkinter)
CANTOS_CARTAO = ("inf-dir", "inf-esq", "inf-centro")
CANTO_PADRAO = "inf-dir"   # 21/12: o cartão aparece no canto inferior (antes ficava no meio da tela), junto da bandeja onde o ícone do Jarvis vai nascer
MARGEM_CARTAO = 16


def canto_escolhido(valor: str | None = None) -> str:
    """JARVIS_ABERTURA_CANTO = inf-dir (padrão) | inf-esq | inf-centro. Valor desconhecido = padrão."""
    v = (valor if valor is not None else os.environ.get("JARVIS_ABERTURA_CANTO", "")).strip().lower()
    return v if v in CANTOS_CARTAO else CANTO_PADRAO


def posicao_canto(larg: int, alt: int, area: tuple, canto: str = CANTO_PADRAO, margem: int = MARGEM_CARTAO) -> tuple[int, int]:
    """(x, y) do cartão no canto inferior da ÁREA ÚTIL (a tela sem a barra de tarefas): area = (esquerda, topo, direita, base).
    Nunca sai da área, mesmo que o cartão seja maior que ela."""
    esq, topo, dir_, base = area
    if canto == "inf-esq":
        x = esq + margem
    elif canto == "inf-centro":
        x = esq + (dir_ - esq - larg) // 2
    else:
        x = dir_ - larg - margem
    y = base - alt - margem
    return max(esq, min(x, dir_ - larg)), max(topo, y)


def area_util(raiz) -> tuple:
    """Área útil do monitor principal (sem a barra de tarefas); se o Windows não responder, a tela inteira."""
    try:
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):   # SPI_GETWORKAREA
            if r.right > r.left and r.bottom > r.top:
                return (r.left, r.top, r.right, r.bottom)
    except Exception:  # noqa: BLE001
        pass
    return (0, 0, raiz.winfo_screenwidth(), raiz.winfo_screenheight())


def _janela(escala_fixa: float | None = None):
    import ctypes
    import tkinter as tk

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    from PIL import ImageTk

    raiz = tk.Tk()
    raiz.withdraw()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.attributes("-transparentcolor", "#010101")
    escala = escala_fixa or max(1.0, raiz.winfo_fpixels("1i") / 96.0)
    larg, alt = round(W * escala), round(H * escala)
    x, y = posicao_canto(larg, alt, area_util(raiz), canto_escolhido())
    raiz.geometry(f"{larg}x{alt}+{x}+{y}")
    rotulo = tk.Label(raiz, bd=0, highlightthickness=0, bg="#010101")
    rotulo.pack()
    raiz.deiconify()
    return raiz, rotulo, ImageTk, escala


def mostrar_abertura(log: Path, desde: float, versao: str, modo_inicial: str = "abrindo", max_s: float = MAX_ESPERA_S,
                     agora: Callable[[], float] = time.time) -> str:
    """Mostra o cartão até o Jarvis ficar pronto (ou erro/espera longa). Devolve "pronto" | "erro" | "demorou" | "fechado"."""
    raiz, rotulo, ImageTk, escala = _janela()
    saida = {"r": "", "fim_em": None, "prog": 0.0, "foto": None, "ultima_leitura": 0.0, "log": passos_do_log([], desde)}
    t0 = agora()

    def fechar(*_a):
        saida["r"] = saida["r"] or "fechado"
        raiz.destroy()

    raiz.bind("<Escape>", fechar)
    rotulo.bind("<Button-1>", fechar)

    def quadro():
        t = agora() - t0
        if t - saida["ultima_leitura"] >= 0.5:
            saida["ultima_leitura"] = t
            saida["log"] = passos_do_log(ler_log(log), desde)
        modo, msg, dica = mensagem(saida["log"], modo_inicial, t)
        alvo = 1.0 if modo == "pronto" else alvo_do_progresso(saida["log"])
        if alvo >= saida["prog"]:
            saida["prog"] = min(alvo, saida["prog"] + 0.012)   # sobe devagar até o alvo (nunca volta)
        # entre os passos a barra "respira" um pouquinho para parecer viva, sem passar do próximo marco
        teto = PROGRESSO_POR_PASSO[min(4, concluidos(saida["log"]) + 1)]
        if alvo < saida["prog"] + 0.001 and saida["prog"] < teto - 0.02 and modo == "abrindo":
            saida["prog"] += 0.0006
        estado = {"modo": modo, "prog": saida["prog"], "msg": msg, "dica": dica, "passos": concluidos(saida["log"]), "versao": versao}
        saida["foto"] = ImageTk.PhotoImage(renderizar(estado, t, escala))
        rotulo.configure(image=saida["foto"])
        if modo in ("pronto", "erro") or t > max_s:
            saida["r"] = saida["r"] or {"pronto": "pronto", "erro": "erro"}.get(modo, "demorou")
            if saida["fim_em"] is None:
                saida["fim_em"] = t + (2.2 if modo == "pronto" else 9.0)
            if t >= saida["fim_em"]:
                raiz.destroy()
                return
        raiz.after(ATUALIZAR_MS, quadro)

    raiz.after(10, quadro)
    raiz.mainloop()
    return saida["r"] or "fechado"


def mostrar_ja_aberto(descricao: str, versao: str, agora: Callable[[], float] = time.time) -> str:
    """Cartão "já está aberto" com [Entendi] e [Reiniciar o Jarvis]. Devolve "ok" ou "reiniciar" (fecha sozinho em 20 s = "ok")."""
    raiz, rotulo, ImageTk, escala = _janela()
    saida = {"r": "ok", "foto": None}
    t0 = agora()

    def clicar(ev):
        b = botao_em(ev.x, ev.y, escala)
        if b == "reiniciar":
            saida["r"] = "reiniciar"
            raiz.destroy()
        elif b == "entendi":
            raiz.destroy()

    rotulo.bind("<Button-1>", clicar)
    raiz.bind("<Escape>", lambda _e: raiz.destroy())
    estado = {"modo": "aberto", "msg": "O Jarvis já está aberto", "dica": (descricao or "Procure o ícone redondo perto do relógio (^)")[:70], "versao": versao}

    def quadro():
        t = agora() - t0
        saida["foto"] = ImageTk.PhotoImage(renderizar(estado, t, escala))
        rotulo.configure(image=saida["foto"])
        if t > 20:
            raiz.destroy()
            return
        raiz.after(200, quadro)

    raiz.after(10, quadro)
    raiz.mainloop()
    return saida["r"]
