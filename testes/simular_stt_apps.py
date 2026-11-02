"""Simula (sem abrir nada, sem áudio, sem janela):
  (c) falsos positivos de achar_app (por nome) e achar_app_pelo_som (por som), com um Menu Iniciar de ~35 apps;
      e se algum caminho abre app SEM confirmação por voz;
  (d) se eco_do_vocabulario descarta comandos legítimos.
Uso: <OpenJarvis>\\Scripts\\python.exe -I -B testes\\simular_stt_apps.py
"""

from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import jarvis_hud  # noqa: E402

jarvis_hud.jogo_aberto = lambda: None  # nenhum jogo: simulação pura
import jarvis_escuta as je  # noqa: E402
import jarvis_comandos as cmds  # noqa: E402

# Menu Iniciar simulado (nomes que um PC de trabalho brasileiro costuma ter)
MENU = ["Google Chrome", "Microsoft Edge", "Brave", "Spotify", "Discord", "Steam", "WhatsApp", "Telegram Desktop",
        "Zoom", "Microsoft Teams", "Word", "Excel", "PowerPoint", "Outlook", "OneNote", "Calculadora",
        "Bloco de Notas", "Paint", "Configurações", "Calendário", "Câmera", "Fotos", "Relógio",
        "Microsoft Store", "Windows PowerShell", "Prompt de Comando", "Visual Studio Code", "Notepad++",
        "TeamViewer", "Manager Gold", "TomTicket", "Helldivers 2", "Adobe Acrobat Reader", "7-Zip",
        "Gravador de Voz", "OBS Studio"]
je._APPS_CACHE = {je._norm(n): (n, f"{n.replace(' ', '')}.id") for n in MENU}

PEDIDOS = ["relatorio", "planilha", "arquivo", "musica", "calendario", "email", "pasta", "video", "filme",
           "trabalho", "cardapio", "tela", "config", "timer", "lembrete", "jogos", "imagem", "documento",
           "internet", "sistema", "teclado", "impressora", "cadastro", "clima", "mapas", "notas", "gold",
           "manager", "ticket", "power", "office", "codigo", "codificar", "word", "wordpad", "excel", "exel",
           "discord", "stim", "steam", "zap", "whats", "telegram", "netflix", "instagram", "facebook",
           "tiktok", "chatgpt", "notion", "trello", "figma", "photoshop", "premiere", "onedrive", "dropbox",
           "mercado", "nubank", "pix", "waze", "uber", "kromi", "crompe", "spotifi", "discor", "estim",
           "edje", "kroma", "navegador", "explorador", "lixeira", "terminal", "windows", "microsoft",
           "google", "prompt", "bloco"]

print("== (c) achar_app (por nome) e achar_app_pelo_som (por som), Menu simulado com", len(MENU), "apps")
so_som = []
for p in PEDIDOS:
    nome = je.achar_app(p)
    som = je.achar_app_pelo_som(p)
    if nome:
        print(f"  NOME  {p:<12} -> {nome[0]}")
    elif som:
        so_som.append((p, som[0]))
        print(f"  SOM   {p:<12} -> {som[0]}   (exige 'sim')")
print(f"  pedidos que casam SÓ pelo som: {len(so_som)} de {len(PEDIDOS)}")

print("\n== confirmação por voz (só casamentos SEM nome): 'não' nunca abre; 'sim' abre")
divergencias = []
for p, _alvo in so_som:
    for resposta, deve_abrir in (("não", False), ("sim", True)):
        abriu: list = []
        je.abrir_app = lambda appid, _a=abriu: _a.append(appid)
        je.abrir_url = lambda u: None
        ctx = cmds.Contexto(falar=lambda t: None, ouvir=lambda _r=resposta: _r, llm=lambda *a, **k: "",
                            bip=lambda *a, **k: None, notificar=lambda *a: None)
        resultado = je.tentar_comando(f"Abre o {p}", ctx)
        if deve_abrir != bool(abriu):
            divergencias.append((p, resposta, resultado))
print("  divergências:", divergencias or "nenhuma")

print("\n== (d) eco_do_vocabulario em comandos legítimos (True = DESCARTARIA o comando)")
LEGIT = ["Abre o Chrome", "Abre o Spotify e o Discord", "Abre o Manager Gold", "Abre o Power BI",
         "Abre o Word", "Abre o Excel", "Abre o TomTicket", "Abre o WhatsApp", "Pesquisa gatos no Google",
         "Desliga o computador", "Abre o Rainbow Six", "Abre o Helldivers", "Abrir Chrome Spotify",
         "Manager Gold", "Power BI", "Rainbow Six", "Pesquisar", "Abre o YouTube", "Abre o Gmail",
         "Comandos para o Jarvis", "Abre o Outlook e o PowerPoint", "Desligar", "Abrir Chrome e Spotify"]
for frase in LEGIT:
    print(f"  eco={str(je.eco_do_vocabulario(frase)):<5} {frase}")
print("  eco(prompt inteiro) =", je.eco_do_vocabulario(je.VOCABULARIO_STT))
print("  eco('obrigado')     =", je.eco_do_vocabulario("obrigado"))
