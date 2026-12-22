# Cria o "executavel proprio" do Jarvis: uma COPIA do Python do OpenJarvis com o icone e o nome dele (propriedades do arquivo).
# Assim o Gerenciador de Tarefas mostra "Jarvis" com o icone redondo, em vez de "Python".
#
# Uso:  powershell -ExecutionPolicy Bypass -File .\criar_runtime_jarvis.ps1            -> cria/atualiza %LOCALAPPDATA%\OpenJarvis\runtime
#       powershell -ExecutionPolicy Bypass -File .\criar_runtime_jarvis.ps1 -Destino C:\teste\rt   -> cria em outra pasta (para testar)
#
# O que faz (nada disso mexe no ambiente do OpenJarvis nem no Python original do uv):
#   1. copia a pasta do Python base (~70 MB) para uma pasta .novo, ao lado do destino;
#   2. grava ali um .pth que aponta para os mesmos pacotes que o "uv run" usava (cache do uv + .venv do OpenJarvis);
#   3. troca icone e descricao de python.exe / pythonw.exe da COPIA (personalizar_exe_jarvis.py, com o PyInstaller do cache do uv);
#   4. testa os imports do Jarvis com a copia; so se passar, troca a pasta antiga pela nova.
# O jarvis-escuta.cmd usa a copia se ela passar num teste de imports a cada partida; se algo faltar (cache do uv limpo, etc.), volta ao "uv run" de antes.
# Nao encerra nenhum processo. Se o Jarvis estiver usando a pasta de destino, a troca falha e a pasta antiga continua intacta.
param([string]$Destino = (Join-Path $env:LOCALAPPDATA 'OpenJarvis\runtime'))
$ErrorActionPreference = 'Stop'
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src'
$ico = Join-Path $aqui 'jarvis.ico'
$patch = Join-Path $aqui 'personalizar_exe_jarvis.py'
$uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
if (-not (Test-Path $uv)) { $uv = (Get-Command uv -ErrorAction Stop).Source }
foreach ($f in @($ico, $patch)) { if (-not (Test-Path $f)) { throw "nao encontrei $f" } }
$env:PYTHONUTF8 = '1'
Remove-Item Env:VIRTUAL_ENV -ErrorAction SilentlyContinue   # (um ambiente ativo de outro projeto so gera aviso no uv)
$com = @('--with', 'openwakeword==0.6.0', '--with', 'pystray', '--with', 'pillow', '--with', 'ddgs', '--with', 'kokoro-onnx', '--with', 'nanobot-ai')

# --- Python base (o mesmo do .venv do OpenJarvis)
$cfg = Get-Content (Join-Path $src '.venv\pyvenv.cfg') | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
if (-not $cfg) { throw 'pyvenv.cfg do OpenJarvis sem "home"' }
$base = ($cfg -split '=', 2)[1].Trim()
if (-not (Test-Path (Join-Path $base 'python.exe'))) { throw "Python base nao encontrado: $base" }

# --- pacotes que o "uv run ..." do Jarvis enxerga (sys.path de dentro do ambiente temporario dele)
$ErrorActionPreference = 'Continue'   # (o stderr dos programas nativos nao pode virar erro fatal; os codigos de saida sao conferidos abaixo)
$saida = & $uv run --offline --no-sync --project $src @com python -c "import sys; print('\n'.join(sys.path))" 2>$null
if ($LASTEXITCODE -ne 0) { throw 'o uv nao conseguiu montar o ambiente (offline); abortei sem mudar nada' }
$venv = (Join-Path $src '.venv').Replace('\', '/').TrimEnd('/')
$pastas = @()
foreach ($p in $saida) {
    $q = $p.Replace('\', '/').TrimEnd('/')
    if (-not $q) { continue }
    $ok = ($q -match '/uv/cache/archive-v0/[^/]+/Lib/site-packages$') -or ($q -eq $venv) -or ($q -eq "$venv/Lib/site-packages")
    if ($ok -and (Test-Path $q) -and ($pastas -notcontains $q)) { $pastas += $q }
}
if ($pastas.Count -lt 2) { throw "nao achei os pacotes do Jarvis no sys.path do uv ($($pastas.Count))" }
# a ordem do uv: o que vem do "--with" primeiro, depois o .venv
$ordem = @($pastas | Where-Object { $_ -match 'archive-v0' }) + @($pastas | Where-Object { $_ -notmatch 'archive-v0' })
$pth = 'import site; ' + (($ordem | ForEach-Object { "site.addsitedir(`"$_`")" }) -join '; ')

# --- monta na pasta .novo
$novo = "$Destino.novo"
if (Test-Path $novo) { Remove-Item $novo -Recurse -Force }
New-Item -ItemType Directory -Force -Path $novo | Out-Null
& robocopy $base $novo /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy falhou ($LASTEXITCODE)" }
$sp = Join-Path $novo 'Lib\site-packages'
New-Item -ItemType Directory -Force -Path $sp | Out-Null
[System.IO.File]::WriteAllText((Join-Path $sp 'jarvis_overlay.pth'), $pth + "`r`n", (New-Object System.Text.UTF8Encoding $false))

# --- icone e nome (so da copia)
$versao = '1.0.0'
& $uv run --offline --no-sync --project $src --with pyinstaller --with pillow python $patch $ico 'Jarvis' $versao (Join-Path $novo 'python.exe') (Join-Path $novo 'pythonw.exe')
if ($LASTEXITCODE -ne 0) { throw 'falha ao trocar o icone/nome da copia' }

# --- teste: a copia enxerga tudo o que o Jarvis importa?
$testeImports = 'import pystray, PIL, ddgs, kokoro_onnx, nanobot, faster_whisper, sounddevice, psutil, tkinter, torch, ctranslate2, openwakeword, win32api'
& (Join-Path $novo 'python.exe') -c $testeImports
if ($LASTEXITCODE -ne 0) { throw 'a copia do Python nao conseguiu importar os pacotes do Jarvis; nada foi trocado' }
$desc = (Get-Item (Join-Path $novo 'python.exe')).VersionInfo.FileDescription
if ($desc -ne 'Jarvis') { throw "a descricao do .exe nao ficou 'Jarvis' (veio '$desc')" }

# --- troca (a pasta antiga so sai se o teste passou)
if (Test-Path $Destino) {
    $velho = "$Destino.velho"
    if (Test-Path $velho) { Remove-Item $velho -Recurse -Force }
    Rename-Item $Destino $velho -ErrorAction Stop
    try { Rename-Item $novo (Split-Path -Leaf $Destino) -ErrorAction Stop } catch { Rename-Item $velho (Split-Path -Leaf $Destino) -ErrorAction Stop; throw }
    Remove-Item $velho -Recurse -Force -ErrorAction SilentlyContinue
} else {
    Rename-Item $novo (Split-Path -Leaf $Destino) -ErrorAction Stop
}
Write-Host "Pronto: $Destino\python.exe (nome 'Jarvis', icone redondo). Pacotes: $($ordem.Count) pastas."
