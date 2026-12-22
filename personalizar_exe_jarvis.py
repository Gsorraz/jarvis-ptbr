"""Troca o ícone e o nome (propriedades do arquivo) de um .exe, para o Gerenciador de Tarefas mostrar "Jarvis" em vez de "Python".

Uso (pelo criar_runtime_jarvis.ps1, com o PyInstaller do cache do uv):
    python personalizar_exe_jarvis.py <icone.ico> <descricao> <versao> <exe> [<exe> ...]

Só mexe nos arquivos passados (cópias do interpretador dentro de %LOCALAPPDATA%\\OpenJarvis\\runtime). Nunca o Python original do sistema.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path


def versao_em_tupla(versao: str) -> tuple[int, int, int]:
    partes = [int(p) for p in versao.split(".")[:3]]
    return tuple(partes + [0] * (3 - len(partes)))  # type: ignore[return-value]


def texto_versao(descricao: str, versao: str, nome_original: str) -> str:
    maj, men, cor = versao_em_tupla(versao)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({maj}, {men}, {cor}, 0), prodvers=({maj}, {men}, {cor}, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041604B0', [
      StringStruct('CompanyName', 'Gian'),
      StringStruct('FileDescription', '{descricao}'),
      StringStruct('FileVersion', '{versao}'),
      StringStruct('InternalName', 'Jarvis'),
      StringStruct('OriginalFilename', '{nome_original}'),
      StringStruct('ProductName', 'Jarvis'),
      StringStruct('ProductVersion', '{versao}')])]),
    VarFileInfo([VarStruct('Translation', [0x0416, 1200])])
  ]
)
"""


def personalizar(exe: Path, ico: Path, descricao: str, versao: str) -> None:
    from PyInstaller import config
    from PyInstaller.utils.win32 import icon, versioninfo

    with tempfile.TemporaryDirectory() as t:
        config.CONF["workpath"] = t   # (o CopyIcons do PyInstaller usa essa pasta para converter ícones)
        arq = Path(t) / "versao.txt"
        arq.write_text(texto_versao(descricao, versao, exe.name), encoding="utf-8")
        info = versioninfo.load_version_info_from_text_file(str(arq))
        icon.CopyIcons(str(exe), str(ico))
        versioninfo.write_version_info_to_executable(str(exe), info)


def main(argv: list[str]) -> int:
    if len(argv) < 5:
        print(__doc__)
        return 2
    ico, descricao, versao = Path(argv[1]), argv[2], argv[3]
    if not ico.is_file():
        print(f"ícone não encontrado: {ico}")
        return 1
    for caminho in argv[4:]:
        exe = Path(caminho)
        if not exe.is_file():
            print(f"exe não encontrado: {exe}")
            return 1
        personalizar(exe, ico, descricao, versao)
        print(f"ok: {exe}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
