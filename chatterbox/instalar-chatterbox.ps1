<#
  Voz nova do Jarvis: Chatterbox Multilingual PT-BR (Resemble AI, licença MIT), rodando na RTX.

  O que faz (pode rodar de novo quando quiser, ele pula o que já está pronto):
   1. Cria um Python 3.11 separado nesta pasta (.venv) com o uv - NÃO mexe no venv do OpenJarvis
   2. Instala torch 2.8 com CUDA 12.8 + as dependências fixadas pelo Space oficial PT-BR
   3. Baixa o código oficial do Space "Chatterbox-Multilingual-TTS-pt-br" (pasta space\)
   4. Baixa 3 vozes de referência em português (pasta vozes_ref\)
   5. Baixa o modelo (~3 GB, fica em hf_cache\ nesta pasta) e gera áudios de teste (pasta testes\)
   6. Liga no Jarvis: grava "motor": "chatterbox" no config_voz.json e reinstala o Hey Jarvis
      (o Kokoro continua de reserva; para voltar: .\instalar-chatterbox.ps1 -Desligar)

  Rodar: clique duas vezes em instalar-chatterbox.cmd (ou)
         powershell -ExecutionPolicy Bypass -File instalar-chatterbox.ps1
#>
param([switch] $Desligar, [switch] $SemJarvis)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Ok    ($m) { Write-Host "  OK: $m" -ForegroundColor Green }
function Info  ($m) { Write-Host "  $m" -ForegroundColor Cyan }
function Falha ($m) { Write-Host "  ERRO: $m" -ForegroundColor Red; throw $m }

$pasta    = $PSScriptRoot
$jarvis   = Split-Path $pasta -Parent
$venv     = Join-Path $pasta '.venv'
$py       = Join-Path $venv 'Scripts\python.exe'
$space    = Join-Path $pasta 'space'
$refs     = Join-Path $pasta 'vozes_ref'
$cfgVoz   = Join-Path $env:USERPROFILE '.openjarvis\config_voz.json'
$env:HF_HOME = Join-Path $pasta 'hf_cache'
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
$log = Join-Path $pasta 'instalar-chatterbox.log'

function Gravar-Config($mudancas) {
    New-Item -ItemType Directory -Force -Path (Split-Path $cfgVoz) | Out-Null
    $cfg = [ordered]@{ voz = 'pm_alex'; velocidade = 1.0 }
    if (Test-Path $cfgVoz) {
        try { (Get-Content $cfgVoz -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } } catch { }
    }
    foreach ($k in $mudancas.Keys) { $cfg[$k] = $mudancas[$k] }
    [System.IO.File]::WriteAllText($cfgVoz, ($cfg | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding $false))
}

try { Start-Transcript -Path $log -Force | Out-Null } catch { }
try {
    if ($Desligar) {
        Gravar-Config @{ motor = 'kokoro' }
        try { Invoke-WebRequest -UseBasicParsing -Method Post -Uri 'http://127.0.0.1:59125/sair' -Body '{}' -TimeoutSec 3 | Out-Null } catch { }
        Ok 'Voltou para o Kokoro (o Chatterbox continua instalado; rode sem -Desligar para ligar de novo).'
        return
    }

    $m = [System.Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [System.Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = [System.Environment]::ExpandEnvironmentVariables("$m;$u")
    $uvDir = Join-Path $env:USERPROFILE '.local\bin'
    if (Test-Path $uvDir) { $env:Path = "$uvDir;$env:Path" }
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) { Falha 'uv não encontrado no PATH (o mesmo que o OpenJarvis usa).' }

    try { $gpu = (& nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader) -join '; '; Info "GPU: $gpu" } catch { Info 'nvidia-smi não encontrado (segue mesmo assim).' }

    # 1. venv próprio
    if (-not (Test-Path $py)) {
        Info 'Criando Python 3.11 separado (.venv)...'
        & $uv venv --python 3.11 $venv
        if ($LASTEXITCODE -ne 0) { Falha 'uv venv falhou.' }
    }
    Ok "venv: $venv"

    # 2. dependências (torch CUDA primeiro, depois o resto mantendo esse torch)
    Info 'Instalando torch 2.8 + CUDA 12.8 (download grande, ~2.5 GB na 1ª vez)...'
    & $uv pip install --python $py 'torch==2.8.0' 'torchaudio==2.8.0' --index-url 'https://download.pytorch.org/whl/cu128'
    if ($LASTEXITCODE -ne 0) { Falha 'falha ao instalar o torch com CUDA.' }
    Info 'Instalando as dependências do Chatterbox...'
    & $uv pip install --python $py 'torch==2.8.0' 'torchaudio==2.8.0' 'numpy==1.26.0' 'resampy==0.4.3' 'librosa==0.10.2.post1' 'setuptools<81' `
        's3tokenizer' 'transformers==4.46.3' 'diffusers==0.29.0' 'omegaconf==2.3.0' 'resemble-perth==1.0.1' `
        'silero-vad==5.1.2' 'conformer==0.3.2' 'safetensors' 'huggingface_hub' 'soundfile' 'einops' 'scipy'
    if ($LASTEXITCODE -ne 0) { Falha 'falha ao instalar as dependências.' }
    & $py -c "import torch; print('  torch', torch.__version__, '| CUDA:', torch.cuda.is_available(), '|', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'sem GPU')"
    if ($LASTEXITCODE -ne 0) { Falha 'o torch não importou.' }
    Ok 'Dependências prontas'

    # 3. código oficial do Space PT-BR
    Info 'Baixando o código do Space oficial PT-BR...'
    & $py -c "from huggingface_hub import snapshot_download; snapshot_download('ResembleAI/Chatterbox-Multilingual-TTS-pt-br', repo_type='space', local_dir=r'$space', allow_patterns=['chatterbox/**', 'app.py', 'requirements.txt'])"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $space 'chatterbox\src\chatterbox\tts.py'))) { Falha 'não consegui baixar o código do Space.' }
    Ok "Código em $space"

    # 4. vozes de referência em português (amostras públicas da Resemble AI)
    New-Item -ItemType Directory -Force -Path $refs | Out-Null
    $base = 'https://storage.googleapis.com/chatterbox-demo-samples'
    $vozes = @(
        @{ Url = "$base/mtl-v3-single-language-prompts/pt-br/pt_br_f2.wav"; Nome = 'pt_br_f2.wav' },
        @{ Url = "$base/mtl_prompts/pt_m1.flac";                           Nome = 'pt_m1.flac' },
        @{ Url = "$base/mtl_prompts/pt/pt_prompts1.flac";                  Nome = 'pt_prompts1.flac' }
    )
    foreach ($v in $vozes) {
        $destino = Join-Path $refs $v.Nome
        if (-not (Test-Path $destino)) {
            try { Invoke-WebRequest -UseBasicParsing -Uri $v.Url -OutFile $destino -TimeoutSec 60 } catch { Info "não baixou $($v.Nome): $($_.Exception.Message)" }
        }
    }
    Ok ("Vozes de referência: " + ((Get-ChildItem $refs -File | ForEach-Object Name) -join ', '))

    # 5. baixa o modelo e gera os testes
    Info 'Baixando o modelo (~3 GB na 1ª vez) e gerando áudios de teste...'
    Push-Location $pasta
    try { & $py (Join-Path $pasta 'servidor_chatterbox.py') --teste } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { Falha 'o teste de voz falhou (veja acima e servidor_chatterbox.log).' }
    Ok 'Teste de voz ok'

    # 6. liga no Jarvis
    $mapa = [ordered]@{ pf_dora = 'pt_br_f2'; pm_alex = 'pt_m1'; pm_santa = 'pt_prompts1' }
    Gravar-Config @{ motor = 'chatterbox'; pasta_chatterbox = $pasta; chatterbox_vozes = $mapa }
    Ok "config_voz.json: motor chatterbox (Dora=pt_br_f2, Alex=pt_m1, Santa=pt_prompts1)"

    $hey = Join-Path $jarvis 'instalar-hey-jarvis.ps1'
    if (-not $SemJarvis -and (Test-Path $hey)) {
        Info 'Reinstalando o Hey Jarvis para pegar a voz nova...'
        & powershell -NoProfile -ExecutionPolicy Bypass -File $hey
    }

    Write-Host ""
    Write-Host "  Pronto! Ouça os testes em: $(Join-Path $pasta 'testes')" -ForegroundColor Green
    Write-Host "  'Hey Jarvis, mudar voz para Dora/Alex/Santa' troca entre as 3 vozes." -ForegroundColor Yellow
    Write-Host "  Voz nova: solte um .wav de 10-15 s em vozes_ref\ e aponte no config_voz.json (chatterbox_vozes)." -ForegroundColor Yellow
    Write-Host "  Voltar para o Kokoro: instalar-chatterbox.ps1 -Desligar" -ForegroundColor Yellow
}
catch {
    Write-Host "  Motivo: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    try { Stop-Transcript | Out-Null } catch { }
}
