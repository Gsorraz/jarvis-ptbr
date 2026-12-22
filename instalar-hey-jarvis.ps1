<#
  Modo "Hey Jarvis" do OpenJarvis: sempre ouvindo, em segundo plano, sem janela.

  - Copia o jarvis_escuta.py para %LOCALAPPDATA%\OpenJarvis\bin
  - Cria os comandos  jarvis-escuta  (terminal)  e  o modo oculto
  - Coloca o Jarvis para abrir sozinho com o Windows (pasta Inicializar)
  - Cria o atalho "Jarvis (Hey Jarvis)" no Menu Iniciar
  - Já inicia em segundo plano (ícone perto do relógio)

  Rodar (PowerShell normal):
    powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\instalar-hey-jarvis.ps1"

  Para tirar da inicialização do Windows:
    powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\instalar-hey-jarvis.ps1" -Remover
#>
param([switch] $Remover)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Ok    ($m) { Write-Host "  OK: $m" -ForegroundColor Green }
function Info  ($m) { Write-Host "  $m" -ForegroundColor Cyan }
function Falha ($m) { Write-Host "  ERRO: $m" -ForegroundColor Red; throw $m }

$root    = Join-Path $env:LOCALAPPDATA 'OpenJarvis'
$src     = Join-Path $root 'src'
$bin     = Join-Path $root 'bin'
$vbs     = Join-Path $bin 'jarvis-escuta-oculto.vbs'
$startup = [Environment]::GetFolderPath('Startup')
$menu    = Join-Path ([Environment]::GetFolderPath('Programs')) 'Jarvis (Hey Jarvis).lnk'
$atalhoInicio = Join-Path $startup 'Jarvis (Hey Jarvis).lnk'

function Parar-Jarvis {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'jarvis_escuta\.py' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

try {
    if ($Remover) {
        Parar-Jarvis
        Remove-Item $atalhoInicio, $menu -ErrorAction SilentlyContinue
        Ok 'Jarvis parado e removido da inicialização do Windows.'
        return
    }

    $m = [System.Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [System.Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = [System.Environment]::ExpandEnvironmentVariables("$m;$u")
    $uvDir = Join-Path $env:USERPROFILE '.local\bin'
    if (Test-Path $uvDir) { $env:Path = "$uvDir;$env:Path" }

    if (-not (Test-Path (Join-Path $src 'pyproject.toml'))) {
        Falha "OpenJarvis não encontrado em $src. Rode antes o instalar-openjarvis-ptbr.ps1."
    }
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) { Falha 'uv não encontrado no PATH.' }

    $arquivosPy = @('jarvis_escuta.py', 'jarvis_comandos.py', 'jarvis_otimizar.py', 'jarvis_hud.py', 'jarvis_stt.py', 'jarvis_ia.py', 'jarvis_agente.py', 'jarvis_extras.py', 'jarvis_pastas.py', 'jarvis_chamada.py', 'jarvis_base.py', 'jarvis_painel.py', 'jarvis_remoto.py', 'jarvis_diag.py', 'jarvis_zap.py', 'jarvis_traces.py', 'jarvis_aprender.py', 'jarvis_resumo_nuvem.py', 'jarvis_instancia.py', 'jarvis_par.py', 'jarvis_menu.py', 'jarvis_fala_natural.py')
    foreach ($a in $arquivosPy) {
        if (-not (Test-Path (Join-Path $PSScriptRoot $a))) { Falha "$a não está ao lado deste script ($PSScriptRoot)." }
    }

    # 1. Para uma versão antiga que esteja rodando, e copia a nova
    Parar-Jarvis
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    foreach ($a in $arquivosPy) { Copy-Item (Join-Path $PSScriptRoot $a) (Join-Path $bin $a) -Force }
    Ok "Arquivos do Jarvis atualizados em $bin"

    # 1b. Pacote de voz (Kokoro ONNX): copia só os .py; os modelos (337 MB) ficam onde estão
    $vozesOrigem = Join-Path $PSScriptRoot 'vozes'
    if (Test-Path (Join-Path $vozesOrigem 'voz_kokoro.py')) {
        $vozesDestino = Join-Path $bin 'vozes'
        New-Item -ItemType Directory -Force -Path $vozesDestino | Out-Null
        Get-ChildItem $vozesOrigem -Filter '*.py' | Copy-Item -Destination $vozesDestino -Force
        $cfgVoz = Join-Path $env:USERPROFILE '.openjarvis\config_voz.json'
        New-Item -ItemType Directory -Force -Path (Split-Path $cfgVoz) | Out-Null
        $cfg = [ordered]@{ voz = 'pm_alex'; velocidade = 1.0 }
        if (Test-Path $cfgVoz) {
            try { (Get-Content $cfgVoz -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } } catch { }
        }
        $cfg['pasta_modelos'] = $vozesOrigem   # voz e velocidade escolhidas antes são mantidas
        [System.IO.File]::WriteAllText($cfgVoz, ($cfg | ConvertTo-Json), (New-Object System.Text.UTF8Encoding $false))
        $temModelo = (Test-Path (Join-Path $vozesOrigem 'kokoro-v1.0.onnx')) -and (Test-Path (Join-Path $vozesOrigem 'voices-v1.0.bin'))
        if ($temModelo) { Ok "Voz Kokoro ONNX pronta (modelos em $vozesOrigem)" }
        else { Info "Modelos do Kokoro não encontrados: rode vozes\baixar_modelo_kokoro.ps1. Até lá vale a voz do OpenJarvis." }
    }

    # 2. Comando jarvis-escuta (usa o caminho completo do uv: funciona no logon)
    $cmd = @"
@echo off
set "SRC=%LOCALAPPDATA%\OpenJarvis\src"
set PYTHONUTF8=1
rem 21/12: o Jarvis.exe (PyInstaller) deixa TCL_LIBRARY/TK_LIBRARY apontando para a pasta temporaria dele, que some quando ele termina: o Tk do Jarvis
rem herdava isso e nao achava o init.tcl (log de 05/12 e 18/12: "HUD desativado", sem indicador na tela). Limpar aqui resolve para qualquer atalho.
set "TCL_LIBRARY="
set "TK_LIBRARY="
set "UV=$uv"
if not exist "%UV%" set "UV=uv"
set "LOG=%LOCALAPPDATA%\OpenJarvis\inicializacao.log"
rem Registro de cada partida: se o atalho do Windows chegou ate aqui, a linha aparece (e quanto o uv levou).
echo %date% %time% jarvis-escuta.cmd iniciou >> "%LOG%"
rem No logon a rede pode nao ter subido: o "uv run" normal consulta a internet, espera ~60 s e FALHA (o Jarvis nao abre).
rem --offline resolve pelo cache em 0,3 s. --no-sync: nunca refaz/esvazia o ambiente do OpenJarvis no meio da inicializacao.
rem 2/12: executavel proprio do Jarvis (copia do Python com o nome e o icone dele no Gerenciador de Tarefas; criar_runtime_jarvis.ps1).
rem Vale se passar no teste de imports a cada partida; se faltar algo (cache do uv limpo, pasta apagada), volta ao "uv run" de antes.
set "RT=%LOCALAPPDATA%\OpenJarvis\runtime\python.exe"
set "USARRT="
if exist "%RT%" ("%RT%" -c "import pystray, PIL, ddgs, kokoro_onnx, nanobot, faster_whisper, sounddevice, psutil, tkinter" >nul 2>&1 && set "USARRT=1")
echo %date% %time% executavel proprio do Jarvis: [%USARRT%] (vazio = usando o uv) >> "%LOG%"
set "OFFLINE=--offline"
if defined USARRT goto sem_uv
"%UV%" run --offline --no-sync --project "%SRC%" --with "openwakeword==0.6.0" --with pystray --with pillow --with ddgs --with kokoro-onnx --with nanobot-ai python -c "pass" >nul 2>&1
rem Nao use "if errorlevel 1" aqui: ele ignora codigos negativos (como o de uma falha fatal).
if not "%errorlevel%"=="0" set "OFFLINE="
echo %date% %time% uv: [%OFFLINE%] (vazio = cache incompleto, usando a rede) >> "%LOG%"
:sem_uv
set "TENTATIVAS=0"
:partida
if defined USARRT goto partida_rt
"%UV%" run %OFFLINE% --no-sync --project "%SRC%" --with "openwakeword==0.6.0" --with pystray --with pillow --with ddgs --with kokoro-onnx --with nanobot-ai python "%~dp0jarvis_escuta.py" %*
goto saiu
:partida_rt
"%RT%" "%~dp0jarvis_escuta.py" %*
:saiu
set "SAIDA=%errorlevel%"
echo %date% %time% jarvis_escuta.py terminou (codigo %SAIDA%) >> "%LOG%"
rem 13/11: o Whisper (ctranslate2/CUDA) abortou com 0xC0000409 as 09:06 e o Jarvis ficou fora do ar ate eu reabrir (3 h 45 min).
rem Falha fatal do Windows (codigo negativo 0xC0000xxx) = reabre sozinho, no maximo 3 vezes (nao entra em laco se quebrar na partida).
rem Sair pelo icone (codigo 0), encerrar pelo Windows ou matar o processo (codigos -1 / positivos) NAO reabrem.
rem 26/11: "Fatal Python error: Aborted" (abort() do runtime C no Windows) sai com codigo 3, que o teste abaixo nao tratava como falha fatal.
if "%SAIDA%"=="3" goto reabrir
if %SAIDA% GEQ -1073000000 goto fim
:reabrir
if %TENTATIVAS% GEQ 3 goto fim
set /a TENTATIVAS+=1
echo %date% %time% reabrindo apos falha fatal: tentativa %TENTATIVAS% de 3 >> "%LOG%"
ping -n 6 127.0.0.1 >nul
goto partida
:fim
"@
    Set-Content -Path (Join-Path $bin 'jarvis-escuta.cmd') -Value $cmd -Encoding ASCII

    # 3. Lançador oculto (sem janela)
    $vbsTxt = @'
Set sh = CreateObject("WScript.Shell")
cmd = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\OpenJarvis\bin\jarvis-escuta.cmd"
sh.Run """" & cmd & """ --bandeja", 0, False
'@
    Set-Content -Path $vbs -Value $vbsTxt -Encoding ASCII
    Ok 'Comandos criados (jarvis-escuta e modo oculto)'

    # 4. Instala dependências e baixa o modelo agora (para o 1º início ser rápido)
    Info 'Instalando openWakeWord + ícone da bandeja e conferindo o modelo "Hey Jarvis"...'
    $teste = @'
import sys, types
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1])))
import pystray, PIL, ddgs, kokoro_onnx, nanobot  # noqa: F401
import jarvis_escuta as je
m = je.carregar_wakeword()
print("  modelos:", list(m.models.keys()))
try:
    from vozes import voz_kokoro
    print("  voz Kokoro ONNX disponivel:", voz_kokoro.disponivel())
except ImportError:
    print("  pacote vozes nao encontrado (usa a voz do OpenJarvis)")
'@
    $py = Join-Path $env:TEMP 'teste_hey_jarvis.py'
    [System.IO.File]::WriteAllText($py, $teste, (New-Object System.Text.UTF8Encoding $false))
    & $uv run --project $src --with 'openwakeword==0.6.0' --with pystray --with pillow --with ddgs --with kokoro-onnx --with nanobot-ai python $py $bin
    if ($LASTEXITCODE -ne 0) { Falha 'falha ao instalar as dependências do Hey Jarvis.' }
    Ok 'Dependências prontas'

    # 5. Atalhos: inicialização do Windows + Menu Iniciar
    $sh = New-Object -ComObject WScript.Shell
    foreach ($lnk in @($atalhoInicio, $menu)) {
        $a = $sh.CreateShortcut($lnk)
        $a.TargetPath = "$env:WINDIR\System32\wscript.exe"
        $a.Arguments = "`"$vbs`""
        $a.WorkingDirectory = $bin
        $a.Description = 'Jarvis sempre ouvindo (Hey Jarvis)'
        $a.IconLocation = "$env:WINDIR\System32\SndVol.exe,0"
        $a.Save()
    }
    Ok 'Abre sozinho com o Windows + atalho no Menu Iniciar'

    # 6. Inicia agora em segundo plano
    Start-Process -FilePath "$env:WINDIR\System32\wscript.exe" -ArgumentList "`"$vbs`""
    Ok 'Jarvis iniciado em segundo plano'

    Write-Host ""
    Write-Host "  Pronto! Pode fechar este PowerShell." -ForegroundColor Green
    Write-Host "  Em uns 20-40 s aparece um ícone redondo perto do relógio (setinha ^)" -ForegroundColor Yellow
    Write-Host "  e ele diz 'Pronto. É só me chamar.'" -ForegroundColor Yellow
    Write-Host "  Cores: cinza=carregando, verde=aguardando, azul=ouvindo," -ForegroundColor Yellow
    Write-Host "         laranja=pensando, roxo=falando, vermelho=erro" -ForegroundColor Yellow
    Write-Host "  Clique com o botão direito no ícone para Pausar, Abrir log ou Sair." -ForegroundColor Yellow
    Write-Host "  Diga 'Hey Jarvis' e depois 'o que você sabe fazer' para ouvir os comandos." -ForegroundColor Yellow
    Write-Host "  Spotify direto (Premium): rode  jarvis-escuta --spotify  uma vez no terminal." -ForegroundColor Yellow
}
catch {
    Write-Host "  Motivo: $($_.Exception.Message)" -ForegroundColor Red
}
