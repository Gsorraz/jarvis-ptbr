"""Janela escura para MOSTRAR e COPIAR um texto (script SQL, tabela, comando) que o Jarvis acabou de explicar.

Uso (o Jarvis chama sozinho): pythonw jarvis_painel.py <arquivo.txt> <título>
O arquivo temporário é apagado assim que é lido. A janela só mostra texto: não executa nada. Esc ou o botão Fechar a fecham.
"""
from __future__ import annotations

import json
import os
import sys
import tkinter as tk
from pathlib import Path

FUNDO, CARTAO, TEXTO, SUAVE, DESTAQUE = "#0d1017", "#151a24", "#e8ebf2", "#8b93a7", "#6ea8ff"
ARQ_INDICADOR = Path.home() / ".openjarvis" / "jarvis-indicador.json"
TAMANHOS = {"pequeno": 30, "medio": 42, "grande": 60}   # os mesmos do indicador do Jarvis (jarvis_hud.py)
MARGEM, ALTURA_BARRA, FOLGA = 14, 40, 16


def posicao_do_painel(canto: str, tamanho: str, tela_l: int, tela_a: int, jan_l: int, jan_a: int) -> tuple:
    """(x, y) da janela: COLADA ao indicador do Jarvis (a bolinha animada que mostra "falando"), do lado de dentro da tela, com o
    fundo alinhado ao dele (cantos de baixo) ou o topo (cantos de cima). Mesma conta de posicao_indicador() do jarvis_hud.py."""
    tam = TAMANHOS.get(tamanho, TAMANHOS["medio"])
    ind_y = MARGEM if canto.startswith("sup") else tela_a - tam - MARGEM - ALTURA_BARRA
    x = MARGEM + tam + FOLGA if canto.endswith("esq") else tela_l - MARGEM - tam - FOLGA - jan_l
    y = ind_y if canto.startswith("sup") else ind_y + tam - jan_a
    return max(0, min(x, tela_l - jan_l)), max(0, min(y, tela_a - jan_a - ALTURA_BARRA))


def _indicador() -> tuple:
    try:
        d = json.loads(ARQ_INDICADOR.read_text("utf-8-sig"))
        canto = d.get("canto") if d.get("canto") in ("sup-dir", "sup-esq", "inf-dir", "inf-esq") else "inf-esq"
        tamanho = d.get("tamanho") if d.get("tamanho") in TAMANHOS else "medio"
        return canto, tamanho
    except Exception:  # noqa: BLE001
        return "inf-esq", "medio"


def colar(saida: str) -> int:
    """Caixa para COLAR a imagem de um erro (Ctrl+V de um print/foto, ou escolher o arquivo). Salva em `saida` (PNG) e fecha;
    o Jarvis lê o texto da imagem (OCR do Windows, offline), procura na base e, se não achar, na internet. Nada é enviado daqui."""
    from tkinter import filedialog

    raiz = tk.Tk()
    raiz.title("Jarvis — colar a imagem do erro")
    raiz.configure(bg=FUNDO)
    tela_l, tela_a = raiz.winfo_screenwidth(), raiz.winfo_screenheight()
    largura, altura = min(560, tela_l - 120), min(360, tela_a - 160)
    canto, tamanho = _indicador()
    x, y = posicao_do_painel(canto, tamanho, tela_l, tela_a, largura, altura)
    raiz.geometry(f"{largura}x{altura}+{x}+{y}")
    try:
        raiz.attributes("-topmost", True)
    except tk.TclError:
        pass
    tk.Label(raiz, text="Cole a imagem do erro aqui", bg=FUNDO, fg=TEXTO, font=("Segoe UI Semibold", 14)).pack(pady=(18, 4))
    tk.Label(raiz, text="Ctrl+V com o print ou a foto copiada (WhatsApp Web, e-mail, Paint...)\nou escolha o arquivo da imagem.",
             bg=FUNDO, fg=SUAVE, font=("Segoe UI", 10), justify="center").pack()
    area = tk.Label(raiz, text="Ctrl + V", bg=CARTAO, fg=DESTAQUE, font=("Segoe UI Semibold", 22), highlightbackground="#262d3b", highlightthickness=1)
    area.pack(fill="both", expand=True, padx=18, pady=14)
    estado = tk.Label(raiz, text="", bg=FUNDO, fg=DESTAQUE, font=("Segoe UI", 10))
    estado.pack()

    def salvar(imagem) -> None:
        try:
            imagem.convert("RGB").save(saida, "PNG")
        except Exception:  # noqa: BLE001
            estado.config(text="Não consegui usar essa imagem.")
            return
        area.config(text="Recebi ✓", fg="#3ddc88")
        estado.config(text="O Jarvis está lendo…")
        raiz.after(1400, raiz.destroy)

    def colar_da_area(_e=None) -> None:
        try:
            from PIL import Image, ImageGrab

            dado = ImageGrab.grabclipboard()
            if isinstance(dado, list) and dado:   # arquivo(s) copiado(s) no Explorer
                dado = Image.open(dado[0])
            if dado is None:
                estado.config(text="Não há imagem copiada. Copie o print/foto e tente de novo.")
                return
            salvar(dado)
        except Exception:  # noqa: BLE001
            estado.config(text="Não consegui ler a área de transferência.")

    def escolher() -> None:
        try:
            from PIL import Image

            caminho = filedialog.askopenfilename(parent=raiz, title="Imagem do erro", filetypes=[("Imagens", "*.png *.jpg *.jpeg *.bmp *.webp")])
            if caminho:
                salvar(Image.open(caminho))
        except Exception:  # noqa: BLE001
            estado.config(text="Não consegui abrir esse arquivo.")

    rodape = tk.Frame(raiz, bg=FUNDO)
    rodape.pack(pady=(0, 16))
    for rotulo, cmd, principal in (("Colar (Ctrl+V)", colar_da_area, True), ("Escolher arquivo…", escolher, False), ("Cancelar", raiz.destroy, False)):
        tk.Button(rodape, text=rotulo, command=cmd, bg=("#2f6bff" if principal else "#202738"), fg="#ffffff", activebackground="#4b82ff",
                  activeforeground="#ffffff", relief="flat", bd=0, padx=16, pady=8, font=("Segoe UI Semibold", 10), cursor="hand2").pack(side="left", padx=5)
    raiz.bind("<Control-v>", colar_da_area)
    raiz.bind("<Escape>", lambda _e: raiz.destroy())
    raiz.mainloop()
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    if sys.argv[1] == "--colar":
        return colar(sys.argv[2]) if len(sys.argv) > 2 else 2
    caminho = Path(sys.argv[1])
    titulo = sys.argv[2] if len(sys.argv) > 2 else "Jarvis"
    try:
        texto = caminho.read_text("utf-8", errors="replace")
    except OSError:
        return 1
    finally:
        try:
            os.remove(caminho)
        except OSError:
            pass

    raiz = tk.Tk()
    raiz.title(f"Jarvis — {titulo}")
    raiz.configure(bg=FUNDO)
    tela_l, tela_a = raiz.winfo_screenwidth(), raiz.winfo_screenheight()
    largura, altura = min(760, tela_l - 120), min(480, tela_a - 160)
    canto, tamanho = _indicador()
    x, y = posicao_do_painel(canto, tamanho, tela_l, tela_a, largura, altura)   # perto da animação do Jarvis falando
    raiz.geometry(f"{largura}x{altura}+{x}+{y}")
    raiz.minsize(420, 260)
    try:
        raiz.attributes("-topmost", True)
        raiz.after(600, lambda: raiz.attributes("-topmost", False))
    except tk.TclError:
        pass

    cab = tk.Frame(raiz, bg=FUNDO)
    cab.pack(fill="x", padx=16, pady=(14, 6))
    tk.Label(cab, text=titulo, bg=FUNDO, fg=TEXTO, font=("Segoe UI Semibold", 13), anchor="w").pack(side="left")
    estado = tk.Label(cab, text="", bg=FUNDO, fg=DESTAQUE, font=("Segoe UI", 10))
    estado.pack(side="right")

    moldura = tk.Frame(raiz, bg=CARTAO, highlightbackground="#262d3b", highlightthickness=1)
    moldura.pack(fill="both", expand=True, padx=16, pady=6)
    rolagem = tk.Scrollbar(moldura, troughcolor=CARTAO, bg="#262d3b", activebackground="#33405a", relief="flat", bd=0)
    rolagem.pack(side="right", fill="y")
    caixa = tk.Text(moldura, bg=CARTAO, fg=TEXTO, insertbackground=TEXTO, selectbackground="#2b4a7d", selectforeground="#ffffff",
                    font=("Cascadia Mono", 11), wrap="none", relief="flat", bd=0, padx=14, pady=12, undo=False,
                    yscrollcommand=rolagem.set)
    caixa.pack(side="left", fill="both", expand=True)
    rolagem.config(command=caixa.yview)
    caixa.insert("1.0", texto)
    caixa.config(state="disabled")   # só leitura: a seleção e o Ctrl+C continuam funcionando

    def copiar(selecao: bool = False) -> None:
        if selecao:
            try:
                dado = caixa.get("sel.first", "sel.last")
            except tk.TclError:
                dado = texto
        else:
            dado = texto
        raiz.clipboard_clear()
        raiz.clipboard_append(dado)
        raiz.update()
        estado.config(text="Copiado ✓")
        raiz.after(2200, lambda: estado.config(text=""))

    rodape = tk.Frame(raiz, bg=FUNDO)
    rodape.pack(fill="x", padx=16, pady=(6, 14))

    def botao(rotulo: str, comando, principal: bool = False) -> None:
        tk.Button(rodape, text=rotulo, command=comando, bg=("#2f6bff" if principal else "#202738"), fg="#ffffff", activebackground="#4b82ff",
                  activeforeground="#ffffff", relief="flat", bd=0, padx=18, pady=8, font=("Segoe UI Semibold", 10),
                  cursor="hand2").pack(side="left", padx=(0, 8))

    botao("Copiar tudo", copiar, True)
    botao("Copiar seleção", lambda: copiar(True))
    botao("Fechar", raiz.destroy)
    tk.Label(rodape, text="Só mostra o texto: nada é executado.", bg=FUNDO, fg=SUAVE, font=("Segoe UI", 9)).pack(side="right")

    raiz.bind("<Escape>", lambda _e: raiz.destroy())
    raiz.bind("<Control-a>", lambda _e: (caixa.tag_add("sel", "1.0", "end-1c"), "break")[1])
    raiz.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
