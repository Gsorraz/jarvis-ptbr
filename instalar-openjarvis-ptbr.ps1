<#
  Instala o OpenJarvis no Windows com voz e respostas em português do Brasil.

  O que este script faz, em ordem:
    1. Confere o Visual Studio Build Tools (C++). Se faltar, instala via winget
       (download grande + janela de administrador/UAC).
    2. Roda o instalador oficial do OpenJarvis (sem o serviço de inicialização
       automática). Ele instala Python, git, uv, Ollama e um modelo pequeno.
    3. Adiciona a parte de voz (Kokoro).
    4. Baixa o modelo qwen3.5:9b (~6,6 GB), melhor em português.
    5. Grava a configuração em português (voz pm_alex, Whisper em pt).
    6. Testa: baixa os modelos de voz e fala uma frase em voz alta.

  Como rodar (PowerShell normal, não precisa ser administrador):
    powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\instalar-openjarvis-ptbr.ps1"
#>

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Passo ($n, $msg) { Write-Host ""; Write-Host "=== [$n/6] $msg ===" -ForegroundColor Magenta }
function Info  ($msg) { Write-Host "  $msg" -ForegroundColor Cyan }
function Ok    ($msg) { Write-Host "  OK: $msg" -ForegroundColor Green }
function Falha ($msg) { Write-Host ""; Write-Host "  ERRO: $msg" -ForegroundColor Red; throw $msg }

function Atualizar-Path {
    $m = [System.Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [System.Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = [System.Environment]::ExpandEnvironmentVariables("$m;$u")
    $uvDir = Join-Path $env:USERPROFILE '.local\bin'
    if (Test-Path $uvDir) { $env:Path = "$uvDir;$env:Path" }
}

function Tem-MSVC {
    foreach ($cmd in @(Get-Command link.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
        $item = Get-Item -LiteralPath $cmd.Source -ErrorAction SilentlyContinue
        if ($item -and $item.VersionInfo.CompanyName -match '^Microsoft' -and
            $item.VersionInfo.OriginalFilename -ieq 'link.exe') { return $true }
    }
    if (-not ${env:ProgramFiles(x86)}) { return $false }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path -LiteralPath $vswhere)) { return $false }
    $found = & $vswhere -latest -products * `
        -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
        -find 'VC\Tools\MSVC\**\bin\Host*\*\link.exe' 2>$null
    foreach ($l in $found) { if (Test-Path -LiteralPath $l -PathType Leaf) { return $true } }
    return $false
}

$log = Join-Path $env:TEMP 'openjarvis-ptbr-install.log'
try { Start-Transcript -Path $log -Force | Out-Null } catch { }

try {
    # ---------------------------------------------------------------- 1
    Passo 1 'Visual Studio Build Tools (C++)'
    if (Tem-MSVC) {
        Ok 'Build Tools já instalado'
    } else {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Falha 'winget não encontrado. Instale o "App Installer" pela Microsoft Store e rode de novo.'
        }
        Info 'Instalando Build Tools (vários GB, pode levar 10-30 min).'
        Info 'Vai aparecer uma janela de ADMINISTRADOR (UAC): clique em SIM.'
        & winget install --id Microsoft.VisualStudio.2022.BuildTools --exact `
            --accept-source-agreements --accept-package-agreements `
            --override "--wait --quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
        if (-not (Tem-MSVC)) {
            Falha 'Build Tools não ficou disponível. Se o UAC foi recusado, rode o script de novo e clique em Sim.'
        }
        Ok 'Build Tools instalado'
    }

    # ---------------------------------------------------------------- 2
    Passo 2 'Instalador oficial do OpenJarvis'
    $inst = Join-Path $env:TEMP 'openjarvis-install.ps1'
    Info 'Baixando https://open-jarvis.github.io/OpenJarvis/install.ps1'
    Invoke-WebRequest -UseBasicParsing -Uri 'https://open-jarvis.github.io/OpenJarvis/install.ps1' -OutFile $inst
    Info 'Rodando (Python, git, uv, Ollama, compilação; leva alguns minutos)...'
    & powershell -NoProfile -ExecutionPolicy Bypass -File $inst -SkipService
    if ($LASTEXITCODE -ne 0) { Falha "o instalador oficial falhou (código $LASTEXITCODE). Veja as mensagens [fail] acima." }
    Atualizar-Path
    $src = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src'
    if (-not (Test-Path (Join-Path $src 'pyproject.toml'))) { Falha "não achei o OpenJarvis em $src" }
    Ok "OpenJarvis instalado em $src"

    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) { Falha 'uv não encontrado no PATH. Feche e abra o PowerShell e rode de novo.' }

    # ---------------------------------------------------------------- 3
    Passo 3 'Voz (Kokoro)'
    Push-Location $src
    try {
        & $uv sync --extra desktop --group desktop-native --extra voice
        if ($LASTEXITCODE -ne 0) { Falha 'falha ao instalar a parte de voz (uv sync).' }
    } finally { Pop-Location }
    Ok 'Voz instalada'

    # ---------------------------------------------------------------- 4
    Passo 4 'Modelo qwen3.5:9b (~6,6 GB)'
    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollama) { Falha 'Ollama não encontrado no PATH. Feche e abra o PowerShell e rode de novo.' }
    & $ollama pull 'qwen3.5:9b'
    if ($LASTEXITCODE -ne 0) { Falha 'falha ao baixar o modelo qwen3.5:9b.' }
    Ok 'Modelo pronto'

    # ---------------------------------------------------------------- 5 e 6
    Passo 5 'Configuração em português'
    $py = Join-Path $env:TEMP 'openjarvis_ptbr_setup.py'
    $pyCode = @'
import shutil
import time

from openjarvis.core.config import get_config_path, load_config

CONFIG = """# OpenJarvis - configuração em português (gerada pelo instalador pt-BR)

[engine]
default = "ollama"

[intelligence]
default_model = "qwen3.5:9b"

[agent]
default_agent = "simple"
default_system_prompt = \"\"\"Você é o OpenJarvis, um assistente de IA que roda localmente no computador do usuário. \
Você não é um serviço de nuvem e não é Claude, ChatGPT, Gemini ou outro assistente de marca. \
Se perguntarem quem você é, diga que é o OpenJarvis. \
Responda SEMPRE em português do Brasil, mesmo que a pergunta venha em outro idioma. \
Seja útil, direto e preciso. Como suas respostas podem ser lidas em voz alta, \
prefira frases curtas e evite tabelas, listas longas e símbolos de markdown.\"\"\"

[speech]
backend = "faster-whisper"
model = "small"
language = "pt"
device = "cpu"
compute_type = "int8"
tts_backend = "kokoro"
voice_id = "pm_alex"
voice_speed = 1.0
"""

path = get_config_path()
path.parent.mkdir(parents=True, exist_ok=True)
if path.exists():
    backup = path.with_name(f"config.backup-{time.strftime('%Y%m%d-%H%M%S')}.toml")
    shutil.copy2(path, backup)
    print(f"  Config anterior salva em {backup}")
path.write_text(CONFIG, encoding="utf-8")
print(f"  Config gravada em {path}")

cfg = load_config()
assert cfg.speech.language == "pt" and cfg.speech.voice_id == "pm_alex"
assert "português" in cfg.agent.default_system_prompt
print(f"  Modelo: {cfg.intelligence.default_model} | voz: {cfg.speech.voice_id} | idioma: {cfg.speech.language}")

print()
print("=== [6/6] Teste de voz ===")
from rich.console import Console
from openjarvis.cli._voice_chat import VoiceSession, speak

console = Console()
session = VoiceSession(cfg)

print("  Baixando o Whisper (ouvido, ~460 MB na primeira vez)...")
stt = session.get_stt_backend()
if stt is None:
    raise SystemExit("  ERRO: nenhum backend de reconhecimento de voz ficou disponível.")
print(f"  OK: reconhecimento de voz pronto ({getattr(stt, 'backend_id', type(stt).__name__)})")

print("  Baixando o Kokoro (voz, ~330 MB na primeira vez)...")
tts = session.get_tts_backend()
if tts is None or getattr(tts, "backend_id", "") != "kokoro":
    raise SystemExit("  ERRO: a voz Kokoro não ficou disponível.")
print("  OK: voz pronta. Falando agora, preste atenção no som...")
speak("Olá, Gian! O OpenJarvis está instalado e já fala português.", console, session)
print("  OK: teste de voz concluído")
'@
    [System.IO.File]::WriteAllText($py, $pyCode, (New-Object System.Text.UTF8Encoding $false))
    & $uv run --project $src python $py
    if ($LASTEXITCODE -ne 0) { Falha 'a configuração ou o teste de voz falhou. Veja a mensagem acima.' }

    Write-Host ""
    Write-Host "  ==============================================" -ForegroundColor Green
    Write-Host "   Pronto! OpenJarvis instalado em português." -ForegroundColor Green
    Write-Host "  ==============================================" -ForegroundColor Green
    Write-Host ""
    Write-Host "  Feche este PowerShell, abra um novo e rode:" -ForegroundColor Yellow
    Write-Host "      jarvis --voice     (Enter para falar, ele responde em voz)" -ForegroundColor Yellow
    Write-Host "      jarvis gui         (interface no navegador)" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  Log completo: $log"
}
catch {
    Write-Host ""
    Write-Host "  Motivo: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  A instalação parou. Log completo: $log" -ForegroundColor Red
}
finally {
    try { Stop-Transcript | Out-Null } catch { }
}
