# Varre os discos do PC (HD 1, HD 2...) e grava o índice de pastas que o Jarvis usa por voz.
# Rodar quando quiser (ou diga ao Jarvis: "atualiza minhas pastas"):
#   powershell -ExecutionPolicy Bypass -File .\indexar-pastas.ps1
# Só LÊ nomes de pastas. Grava apenas %USERPROFILE%\.openjarvis\jarvis-pastas-auto.json.
# O Jarvis em execução relê o arquivo sozinho (não precisa reiniciar). Para o módulo existir no Jarvis, rode antes o
# instalar-hey-jarvis.ps1 (ele copia o jarvis_pastas.py).
$ErrorActionPreference = 'Stop'
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw 'Não achei o Python do OpenJarvis nem um python no PATH.' }
$env:PYTHONUTF8 = '1'
& $py -I (Join-Path $aqui 'jarvis_pastas.py') --indexar
exit $LASTEXITCODE
