# Gera o Jarvis.exe (launcher de clique duplo) com o número de APP_VERSAO nas propriedades do arquivo.
# Uso:  powershell -ExecutionPolicy Bypass -File .\gerar_exe_launcher.ps1             -> gera em %TEMP% e troca o Jarvis.exe da pasta (apaga o antigo)
#       powershell -ExecutionPolicy Bypass -File .\gerar_exe_launcher.ps1 -SemTrocar  -> só gera em %TEMP%\jarvis_exe_build\dist
# Antes: o Tester precisa ter aprovado o jarvis_launcher.py (regra do CLAUDE.md). Recusa número de versão repetido. Não encerra nenhum processo.
param([switch]$SemTrocar)
$ErrorActionPreference = 'Stop'
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$fonte = Join-Path $aqui 'jarvis_launcher.py'
$m = Select-String -Path $fonte -Pattern '^APP_VERSAO\s*=\s*"(\d+)\.(\d+)\.(\d+)"' | Select-Object -First 1
if (-not $m) { throw 'APP_VERSAO (formato "1.0.0") nao encontrada em jarvis_launcher.py' }
$v = $m.Matches[0].Groups; $maj = [int]$v[1].Value; $min = [int]$v[2].Value; $pat = [int]$v[3].Value
$versao = "$maj.$min.$pat"

# nao gerar dois .exe com o mesmo numero
$logs = Join-Path $aqui 'testes\logs'
$ultima = Join-Path $logs 'ultima_versao_launcher.txt'
if (Test-Path $ultima) {
    $anterior = (Get-Content $ultima -Raw).Trim()
    if ($anterior -eq $versao) { throw "A versao $versao ja foi gerada. Aumente APP_VERSAO em jarvis_launcher.py antes de gerar o .exe." }
}

$src = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src'
$uv  = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
if (-not (Test-Path $uv)) { $uv = (Get-Command uv -ErrorAction Stop).Source }
$env:PYTHONUTF8 = '1'
Set-Location $aqui

& $uv run --offline --no-sync --project $src --with pillow python criar_icone.py   # --offline --no-sync: nunca refaz/esvazia o ambiente do OpenJarvis
if ($LASTEXITCODE -ne 0) { throw 'falha ao gerar o icone' }

$w = Join-Path $env:TEMP 'jarvis_exe_build'
if (Test-Path $w) { Remove-Item $w -Recurse -Force }
New-Item -ItemType Directory $w | Out-Null
$vi = Join-Path $w 'versao.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($maj, $min, $pat, 0), prodvers=($maj, $min, $pat, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041604B0', [
      StringStruct('CompanyName', 'Gian'),
      StringStruct('FileDescription', 'Jarvis (abre o assistente de voz)'),
      StringStruct('FileVersion', '$versao'),
      StringStruct('InternalName', 'Jarvis'),
      StringStruct('OriginalFilename', 'Jarvis.exe'),
      StringStruct('ProductName', 'Jarvis'),
      StringStruct('ProductVersion', '$versao')])]),
    VarFileInfo([VarStruct('Translation', [0x0416, 1200])])
  ]
)
"@ | Set-Content -Path $vi -Encoding UTF8

& $uv run --offline --no-sync --project $src --with pyinstaller --with pillow python -m PyInstaller --noconfirm --onefile --windowed `
    --paths $aqui --hidden-import jarvis_abertura --hidden-import jarvis_instancia --hidden-import PIL.ImageTk --hidden-import psutil `
    --name Jarvis --icon (Join-Path $aqui 'jarvis.ico') --version-file $vi `
    --distpath (Join-Path $w 'dist') --workpath (Join-Path $w 'work') --specpath $w $fonte
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou ($LASTEXITCODE)" }
$novo = Join-Path $w 'dist\Jarvis.exe'
if (-not (Test-Path $novo)) { throw 'o .exe nao foi gerado' }
$pv = (Get-Item $novo).VersionInfo.ProductVersion
if ($pv -ne $versao) { throw "versao nas propriedades ($pv) difere de APP_VERSAO ($versao)" }

if ($SemTrocar) { Write-Host "Gerado (sem trocar): $novo  v$versao"; exit 0 }
$destino = Join-Path $aqui 'Jarvis.exe'
Remove-Item $destino -Force -ErrorAction SilentlyContinue
if (Test-Path $destino) { throw "nao consegui apagar $destino (esta em uso?)" }
Copy-Item $novo $destino
New-Item -ItemType Directory $logs -Force | Out-Null
Set-Content -Path $ultima -Value $versao -Encoding ASCII
Write-Host "OK: Jarvis.exe v$versao em $aqui" -ForegroundColor Green
