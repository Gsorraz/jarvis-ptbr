# Gera o Jarvis.exe (launcher de clique duplo) na pasta do projeto.
# Rodar:  powershell -ExecutionPolicy Bypass -File .\gerar_exe_launcher.ps1
# Antes: o Tester precisa ter aprovado o jarvis_launcher.py (regra do CLAUDE.md).
$ErrorActionPreference = 'Stop'
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$src  = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src'
$uv   = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
if (-not (Test-Path $uv)) { $uv = (Get-Command uv -ErrorAction Stop).Source }
$env:PYTHONUTF8 = '1'
Set-Location $aqui

& $uv run --project $src --with pillow python criar_icone.py
if ($LASTEXITCODE -ne 0) { throw 'falha ao gerar o ícone' }

$trabalho = Join-Path $env:TEMP 'jarvis_exe_build'
if (Test-Path $trabalho) { Remove-Item $trabalho -Recurse -Force }
& $uv run --project $src --with pyinstaller python -m PyInstaller --onefile --windowed `
    --name Jarvis --icon (Join-Path $aqui 'jarvis.ico') `
    --distpath $aqui --workpath (Join-Path $trabalho 'build') --specpath $trabalho `
    (Join-Path $aqui 'jarvis_launcher.py')
if ($LASTEXITCODE -ne 0) { throw 'falha no PyInstaller' }
Write-Host "Pronto: $(Join-Path $aqui 'Jarvis.exe')" -ForegroundColor Green
