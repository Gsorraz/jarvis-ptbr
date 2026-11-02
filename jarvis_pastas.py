"""Índice das pastas do computador para o Jarvis abrir por voz ("abre o HD 2", "abre a pasta Backups").

Rodar sozinho (varre os discos fixos e grava ~/.openjarvis/jarvis-pastas-auto.json):
    python jarvis_pastas.py --indexar        (ou: .\\indexar-pastas.ps1)

Dentro do Jarvis: "atualiza minhas pastas" refaz o índice; "quais discos eu tenho" lista os discos.

Regras:
- só LÊ nomes de pastas (não abre arquivos, não mexe em nada); pula Windows, Program Files, ProgramData, lixeira,
  pastas ocultas/de sistema, atalhos de pasta (junctions) e lixo de programação (node_modules, __pycache__...);
- vai até o nível 3 (ex.: F:\\Backups\\Pythonprojeto\\Jarvis), no máximo 4000 pastas e 25 s, mantendo as mais rasas;
- seus nomes manuais (jarvis-pastas.json) e as pastas do Windows (Downloads, Documentos...) têm prioridade sobre o índice;
- abrir pasta continua pedindo confirmação quando Helldivers 2 ou Rainbow Six estiverem abertos (guarda_jogo).
"""

from __future__ import annotations

import ctypes
import datetime as dt
import difflib
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from pathlib import Path

ARQ_INDICE = Path.home() / ".openjarvis" / "jarvis-pastas-auto.json"
MAX_NIVEL = 4
MAX_PASTAS = 8000
MAX_SEGUNDOS = 40.0

# no nível 1 de cada disco (nomes normalizados)
IGNORAR_RAIZ = {"windows", "program files", "program files (x86)", "programdata", "recovery", "config.msi", "msdownld.tmp",
                "perflogs", "inetpub", "documents and settings", "system volume information", "windowsapps", "boot"}
# do nível 2 em diante
IGNORAR_SEMPRE = {"node_modules", "__pycache__", "site-packages", "$recycle.bin", "system volume information"}   # em qualquer nível
IGNORAR_FUNDO = {"node_modules", "__pycache__", "site-packages", "appdata", "cache", "caches", "obj", "dist", "build",
                 "venv", "env", "temp", "tmp", "logs", "backups_antigos", "$recycle.bin", "lib", "include", "scripts_venv"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ().$+-]", " ", s)).strip()


def chave(s: str) -> str:
    """Nome sem espaços nem pontuação: "Manager Gold", "manager-gold" e "ManagerGold" viram "managergold"."""
    return re.sub(r"[^a-z0-9]", "", norm(s))


# ------------------------------------------------------------------ discos
def discos_fixos() -> list[dict]:
    """Discos fixos (HD/SSD) do PC, na ordem das letras: HD 1 = o primeiro, HD 2 = o segundo..."""
    saida: list[dict] = []
    try:
        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        mascara = k.GetLogicalDrives()
        for i in range(26):
            if not mascara & (1 << i):
                continue
            letra = chr(ord("A") + i)
            raiz = f"{letra}:\\"
            if k.GetDriveTypeW(raiz) != 3:   # 3 = disco fixo
                continue
            rotulo = ctypes.create_unicode_buffer(261)
            k.GetVolumeInformationW(raiz, rotulo, 261, None, None, None, None, 0)
            try:
                uso = shutil.disk_usage(raiz)
                total, livre = round(uso.total / 2**30), round(uso.free / 2**30)
            except OSError:
                total = livre = 0
            saida.append({"letra": letra, "rotulo": rotulo.value, "total_gb": total, "livre_gb": livre})
    except Exception:  # noqa: BLE001 (fora do Windows ou sem ctypes: nenhum disco)
        return []
    for n, d in enumerate(saida, 1):
        d["hd"] = n
    return saida


# ------------------------------------------------------------------ varredura
def _atributos(entrada) -> int:
    try:
        return entrada.stat(follow_symlinks=False).st_file_attributes  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return 0


def _pasta_valida(entrada, nivel: int, pai_norm: str, usuario: str) -> bool:
    try:
        if not entrada.is_dir(follow_symlinks=False):
            return False
    except OSError:
        return False
    nome = entrada.name
    n = nome.lower()   # nomes de pasta comparados como estão (o norm() troca "_" por espaço e "node_modules" não bateria)
    if not n.strip() or nome.startswith((".", "$")):
        return False
    attrs = _atributos(entrada)
    if attrs & 0x2 or attrs & 0x4 or attrs & 0x400:   # oculta, de sistema, atalho de pasta (junction/symlink)
        return False
    if nivel == 1 and n in IGNORAR_RAIZ:
        return False
    if nivel >= 2 and n in IGNORAR_FUNDO:
        return False
    if n in IGNORAR_SEMPRE:
        return False
    if nivel == 2 and pai_norm == "users" and n != usuario.lower():   # só o seu perfil
        return False
    return True


def varrer(raizes: list[dict] | None = None, max_nivel: int = MAX_NIVEL, max_pastas: int = MAX_PASTAS,
           max_segundos: float = MAX_SEGUNDOS, usuario: str | None = None, relogio=time.monotonic) -> dict:
    """Varre por níveis (as pastas mais rasas entram primeiro; se estourar o limite, as fundas é que ficam de fora).
    `raizes`: [{"letra": "C", "caminho": "C:\\\\", ...}]; sem ele usa os discos fixos."""
    usuario = usuario or os.environ.get("USERNAME") or Path.home().name
    discos = raizes if raizes is not None else discos_fixos()
    inicio = relogio()
    pastas: list[dict] = []
    truncado = False
    atual = [(d, Path(d.get("caminho") or f"{d['letra']}:\\"), "") for d in discos]
    for nivel in range(1, max_nivel + 1):
        proximo = []
        for disco, pasta, pai_norm in atual:
            if truncado:
                break
            try:
                with os.scandir(pasta) as it:
                    filhos = sorted(it, key=lambda e: e.name.lower())
            except OSError:
                continue
            for e in filhos:
                if relogio() - inicio > max_segundos or len(pastas) >= max_pastas:
                    truncado = True
                    break
                if not _pasta_valida(e, nivel, pai_norm, usuario):
                    continue
                pastas.append({"nome": e.name, "chave": chave(e.name), "caminho": str(Path(e.path)),
                               "disco": disco["letra"], "nivel": nivel})
                proximo.append((disco, Path(e.path), e.name.lower()))
        atual = proximo
        if truncado or not atual:
            break
    return {"versao": 1, "gerado": dt.datetime.now().isoformat(timespec="seconds"), "discos": list(discos),
            "pastas": pastas, "truncado": truncado, "segundos": round(relogio() - inicio, 1)}


def gravar(indice: dict, arquivo: Path | None = None) -> Path:
    destino = arquivo or ARQ_INDICE
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    tmp.write_text(json.dumps(indice, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, destino)   # troca atômica: nunca fica um arquivo pela metade
    _cache.update(mtime=None)  # o relógio de arquivos do Windows anda de ~15 ms em ~15 ms: duas gravações seguidas podem ter o mesmo mtime
    return destino


def indexar(arquivo: Path | None = None, **kw) -> dict:
    indice = varrer(**kw)
    gravar(indice, arquivo)
    _cache.update(mtime=None)   # o Jarvis em execução relê o arquivo novo
    return indice


# ------------------------------------------------------------------ leitura
_cache: dict = {"mtime": None, "dados": {}, "arquivo": None}


def carregar(arquivo: Path | None = None) -> dict:
    """Índice gravado ({} se não existir ou estiver quebrado). Relê só quando o arquivo muda."""
    alvo = arquivo or ARQ_INDICE
    try:
        mt = alvo.stat().st_mtime
    except OSError:
        return {}
    if _cache["arquivo"] == str(alvo) and _cache["mtime"] == mt:
        return _cache["dados"]
    try:
        dados = json.loads(alvo.read_text("utf-8-sig"))
        if not isinstance(dados, dict) or not isinstance(dados.get("pastas"), list):
            return {}
    except (OSError, ValueError):
        return {}
    _cache.update(mtime=mt, dados=dados, arquivo=str(alvo))
    return dados


def disco_por_nome(nome: str, indice: dict | None = None) -> dict | None:
    """"hd 2", "disco 2", "disco f", "ssd" -> o disco; None se não for nome de disco."""
    indice = indice if indice is not None else carregar()
    discos = indice.get("discos") or []
    n = norm(nome)
    m = re.fullmatch(r"(?:hd|disco|drive|unidade|hdd)(?: local)? (\d)", n)
    if m:
        return next((d for d in discos if d.get("hd") == int(m.group(1))), None)
    m = re.fullmatch(r"(?:hd|disco|drive|unidade|hdd)(?: local)? ([a-z])", n)
    if m:
        return next((d for d in discos if d["letra"].lower() == m.group(1)), None)
    if chave(n) and len(chave(n)) >= 3:   # pelo nome do disco: "ssd", "ssd 1tb"
        achados = [d for d in discos if d.get("rotulo") and (chave(n) == chave(d["rotulo"]) or (n in ("ssd", "nvme") and n in norm(d["rotulo"])))]
        if len(achados) == 1:
            return achados[0]
    return None


def achar(nome: str, disco: str | None = None, indice: dict | None = None) -> list[dict]:
    """Pastas do índice cujo nome bate com `nome` (sem espaços/acentos). Só as de menor nível quando há várias;
    com `disco` ("f") filtra por ele. Sem igual exato, aceita UMA parecida (>= 0.85) para erro do reconhecimento de voz."""
    indice = indice if indice is not None else carregar()
    pastas = indice.get("pastas") or []
    if disco:
        pastas = [p for p in pastas if p["disco"].lower() == disco.lower()]
    k = chave(nome)
    if len(k) < 3:
        return []
    iguais = [p for p in pastas if p["chave"] == k]
    if not iguais:
        chaves = sorted({p["chave"] for p in pastas})
        perto = difflib.get_close_matches(k, chaves, n=2, cutoff=0.85)
        if len(perto) == 1:
            iguais = [p for p in pastas if p["chave"] == perto[0]]
    if not iguais:
        return []
    menor = min(p["nivel"] for p in iguais)
    return [p for p in iguais if p["nivel"] == menor]


def resumo(indice: dict) -> str:
    discos = indice.get("discos") or []
    partes = [f"HD {d['hd']} = {d['letra']}:" + (f" ({d['rotulo']})" if d.get("rotulo") else "") +
              f", {d['livre_gb']} GB livres de {d['total_gb']} GB" for d in discos]
    return "; ".join(partes)


# ------------------------------------------------------------------ voz
def _c():
    import jarvis_comandos
    return jarvis_comandos


def _falar_discos(indice: dict) -> str:
    discos = indice.get("discos") or []
    if not discos:
        return "Ainda não mapeei seus discos. Diga: atualiza minhas pastas."
    frases = []
    for d in discos:
        nome = f", o {d['rotulo']}" if d.get("rotulo") else ""
        frases.append(f"HD {d['hd']} é o disco {d['letra']}{nome}, com {d['livre_gb']} gigas livres de {d['total_gb']}")
    return f"Você tem {len(discos)} " + ("disco. " if len(discos) == 1 else "discos. ") + ". ".join(frases) + "."


def _disco_fixo_agora(caminho: str) -> bool:
    """O caminho está num disco fixo que existe agora? (o índice é só um arquivo JSON: não confio nele às cegas)"""
    return caminho[:2].upper() in {d["letra"] + ":" for d in discos_fixos()}


def abrir_do_indice(alvo: str, tem_palavra_pasta: bool, ctx) -> str | None:
    """Chamado pelo _pastas do jarvis_comandos DEPOIS das pastas manuais e das do Windows. None = não é do índice.
    "hd 2" abre o disco; "backups" / "scripts do disco c" só abre se disseram a palavra "pasta" (senão "abre o discord"
    abriria uma pasta chamada Discord em vez do programa)."""
    c = _c()
    indice = carregar()
    if not indice:
        return None
    disco = disco_por_nome(alvo, indice)
    if disco:   # "hd 2", "disco f", "ssd": o próprio nome do disco (disco_por_nome só aceita esses formatos ou o rótulo)
        raiz = Path(f"{disco['letra']}:\\")
        if not _disco_fixo_agora(str(raiz)) or not raiz.exists():
            return f"O disco {disco['letra']} não está disponível agora."
        if not c.guarda_jogo(ctx, "abrir uma janela"):
            return "Ok, não abri."
        c._abrir_pasta(raiz)
        return f"Abrindo o HD {disco['hd']}, disco {disco['letra']}."
    if not tem_palavra_pasta:
        return None
    nome, letra = alvo, None
    m = re.match(r"^(?P<n>.+?) (?:no|do|da|em|dentro do|dentro da) (?:disco|hd|drive|unidade) (?P<d>[a-z]|\d)$", alvo)
    if m:
        nome = m.group("n")
        d2 = disco_por_nome(f"disco {m.group('d')}", indice)
        if not d2:
            return f"Não achei o disco {m.group('d')}."
        letra = d2["letra"]
    achadas = achar(nome, letra, indice)
    achadas = [p for p in achadas if Path(p["caminho"]).is_dir()]
    if not achadas:
        return None
    if len(achadas) > 1:
        onde = " e ".join(f"no disco {p['disco']}, em {Path(p['caminho']).parent}" for p in achadas[:3])
        return (f"Achei {len(achadas)} pastas chamadas {achadas[0]['nome']}: {onde}. "
                f"Diga, por exemplo: abre a pasta {achadas[0]['nome']} do disco {achadas[0]['disco']}.")
    p = achadas[0]
    if not _disco_fixo_agora(p["caminho"]):
        return f"A pasta {p['nome']} está num disco que não está disponível agora. Diga: atualiza minhas pastas."
    if not c.guarda_jogo(ctx, "abrir uma janela"):
        return "Ok, não abri."
    c._abrir_pasta(Path(p["caminho"]))
    return f"Abrindo a pasta {p['nome']}, no disco {p['disco']}."


def _discos_voz(f, ctx) -> str | None:
    t = f.t
    if re.match(r"^(?:quais|que|qual) (?:sao )?(?:os |meus |as |minhas )*(?:discos|hds?|ssds?|unidades)(?: (?:eu )?(?:tenho|tem|existem))?(?: no (?:pc|computador))?$|"
                r"^(?:lista(?:r)?|mostr[ae]r?) (?:os |meus )*(?:discos|hds?)$|^(?:quantos|quantas) (?:discos|hds?) (?:eu )?tenho$", t):
        indice = carregar()
        if not indice:
            ctx.falar("Ainda não mapeei seus discos. Mapeando agora.")
            indice = indexar()
        return _falar_discos(indice)
    return None


def _reindexar_voz(f, ctx) -> str | None:
    t = f.t
    if re.match(r"^(?:atualiz[ae]r?|reindex[ae]r?|mape[ie]a?r?|escane[ie]a?r?|varr[ae]r?|refa[zc]er?)"
                    r"(?: (?:as|minhas|todas as|as minhas|de novo as|de novo))* pastas(?: (?:do|no|de) (?:pc|computador|meus discos|discos))?$|"
                    r"^(?:procur[ae]r?|busc[ae]r?|ach[ae]r?)(?: (?:as|todas as))? (?:minhas|todas as) pastas(?: (?:do|no|de) (?:pc|computador|meus discos|discos))?$|"
                    r"^(?:atualiz[ae]r?|reindex[ae]r?|refa[zc]er?)(?: (?:o|meu))* indice (?:de|das) pastas$", t):
        return _reindexar(ctx)
    return None


def _reindexar(ctx) -> str:
    ctx.falar("Procurando as pastas dos seus discos. Um instante.")
    try:
        indice = indexar()
    except Exception as exc:  # noqa: BLE001
        _c().log(f"indexar pastas: {exc}")
        return "Não consegui varrer os discos agora."
    n, d = len(indice["pastas"]), len(indice["discos"])
    aviso = " Parei no limite de tempo, então as pastas mais fundas ficaram de fora." if indice.get("truncado") else ""
    return f"Pronto. Achei {n} pastas em {d} " + ("disco" if d == 1 else "discos") + f", em {indice['segundos']:.0f} segundos." + aviso


HANDLERS = [_discos_voz, _reindexar_voz]


# ------------------------------------------------------------------ linha de comando
def _principal(argv: list[str]) -> int:
    if "--indexar" not in argv and "--mostrar" not in argv:
        print(__doc__)
        return 0
    if "--mostrar" in argv:
        indice = carregar()
        if not indice:
            print("Nenhum índice ainda. Rode:  python jarvis_pastas.py --indexar")
            return 1
    else:
        print("Varrendo os discos fixos (até 25 s)...")
        indice = indexar()
    print(f"\nDiscos: {resumo(indice)}")
    por_disco: dict = {}
    for p in indice["pastas"]:
        por_disco.setdefault(p["disco"], []).append(p)
    for letra, lista in por_disco.items():
        n1 = [p for p in lista if p["nivel"] == 1]
        print(f"\n== {letra}:  {len(lista)} pastas ({len(n1)} na raiz)")
        for p in n1:
            print(f"   {p['nome']}")
    print(f"\n{len(indice['pastas'])} pastas em {indice['segundos']} s" + (" (PAROU NO LIMITE)" if indice.get("truncado") else "") +
          f"\nGravado em: {ARQ_INDICE}")
    print('\nPor voz: "abre o HD 2", "abre a pasta <nome>", "abre a pasta <nome> do disco F", "quais discos eu tenho", "atualiza minhas pastas".')
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    sys.exit(_principal(sys.argv[1:]))
