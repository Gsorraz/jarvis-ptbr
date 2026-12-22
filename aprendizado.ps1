<#
  aprendizado.ps1 - ver, exportar, apagar e resetar o que o Jarvis aprendeu.

  Uso (PowerShell, na pasta do Jarvis ou de qualquer lugar):
    .\aprendizado.ps1                       # resumo: traces, frases da semente, aprendidas, bloqueadas
    .\aprendizado.ps1 ver
    .\aprendizado.ps1 exportar [arquivo]    # traces em JSON (uma linha por pedido); padrão: Documentos\jarvis-traces.jsonl
    .\aprendizado.ps1 semear                # aplica a semente inicial (só se ainda não foi)
    .\aprendizado.ps1 reconstruir           # relê os traces e refaz o que foi aprendido
    .\aprendizado.ps1 apagar traces         # | aprendido | semente | exemplos | correcoes | fatos | espelho | tudo
    .\aprendizado.ps1 resetar [-Fatos]      # zera TUDO o que foi aprendido (com backup). Os fatos só com -Fatos.

  Todo apagar/resetar faz BACKUP antes em %USERPROFILE%\.openjarvis\backups-aprendizado\<data> e pede para você digitar SIM.
  Nunca mexe em: comandos.json, atalhos de voz, lembretes, base de conhecimento, config.toml.
  Não usa uv: roda o Python do OpenJarvis direto (o uv já esvaziou aquele ambiente uma vez).
#>
param(
    [Parameter(Position = 0)][ValidateSet('status', 'ver', 'exportar', 'semear', 'reconstruir', 'apagar', 'resetar', 'ajuda')][string]$Acao = 'ver',
    [Parameter(Position = 1)][string]$Alvo = '',
    [switch]$Fatos
)
$ErrorActionPreference = 'Stop'

$py = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src\.venv\Scripts\python.exe'
$bin = Join-Path $env:LOCALAPPDATA 'OpenJarvis\bin'
$script = Join-Path $bin 'jarvis_aprender.py'
if (-not (Test-Path $script)) { $script = Join-Path $PSScriptRoot 'jarvis_aprender.py' }
if (-not (Test-Path $py)) { Write-Host "Python do OpenJarvis não encontrado em $py" -ForegroundColor Red; exit 1 }
if (-not (Test-Path $script)) { Write-Host "jarvis_aprender.py não encontrado." -ForegroundColor Red; exit 1 }
Set-Location (Split-Path $script)

function Invoke-Aprender([string[]]$argumentos) {
    & $py $script @argumentos | Out-Host   # Out-Host: a saída do Python aparece e só o código de saída é devolvido
    return $LASTEXITCODE
}

function Confirm-Sim([string]$texto) {
    Write-Host $texto -ForegroundColor Yellow
    $r = Read-Host 'Digite SIM para continuar'
    return ($r -eq 'SIM')
}

switch ($Acao) {
    { $_ -in 'status', 'ver' } {
        Invoke-Aprender @('ver') | Out-Null   # o texto já foi para a tela (Out-Host); aqui só descarta o código de saída
        $pasta = Join-Path $env:USERPROFILE '.openjarvis'
        Write-Host ''
        Write-Host 'Arquivos (abra no editor para ler o que foi guardado):' -ForegroundColor Cyan
        foreach ($n in 'jarvis-aprendido.json', 'jarvis-exemplos.json', 'jarvis-correcoes.json', 'jarvis-memoria.json', 'MEMORY.md', 'USER.md', 'SOUL.md', 'traces.db') {
            $p = Join-Path $pasta $n
            if (Test-Path $p) { '  {0,-26} {1,8:N1} KB   {2}' -f $n, ((Get-Item $p).Length / 1KB), $p } else { '  {0,-26} (não existe)' -f $n }
        }
        Write-Host ''
        Write-Host 'Para apagar:  .\aprendizado.ps1 apagar <traces|aprendido|semente|exemplos|correcoes|fatos|espelho|tudo>   |   .\aprendizado.ps1 resetar' -ForegroundColor DarkGray
    }
    'exportar' {
        $dest = if ($Alvo) { $Alvo } else { Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'jarvis-traces.jsonl' }
        Write-Host 'O arquivo terá as frases que você falou ao Jarvis (sem WhatsApp, senhas ou jogo). Guarde com cuidado.' -ForegroundColor Yellow
        $codigo = Invoke-Aprender @('exportar', $dest)
        exit $codigo
    }
    'semear' { exit (Invoke-Aprender @('semear')) }
    'reconstruir' { exit (Invoke-Aprender @('reconstruir')) }
    'apagar' {
        if (-not $Alvo) { Write-Host 'Diga o que apagar: traces | aprendido | semente | exemplos | correcoes | fatos | espelho | tudo' -ForegroundColor Red; exit 2 }
        if (-not (Confirm-Sim "Vou apagar '$Alvo' (faço backup antes).")) { Write-Host 'Cancelado. Nada foi apagado.'; exit 0 }
        exit (Invoke-Aprender @('apagar', $Alvo, '--sim'))
    }
    'resetar' {
        $extra = if ($Fatos) { ' E também os FATOS que você pediu para lembrar.' } else { ' Os fatos que você pediu para lembrar ficam.' }
        if (-not (Confirm-Sim ("Vou zerar tudo o que o Jarvis aprendeu: traces, frases aprendidas e da semente, exemplos confirmados e correções de voz." + $extra + " Faço backup antes."))) {
            Write-Host 'Cancelado. Nada foi apagado.'; exit 0
        }
        $args2 = @('resetar', '--sim'); if ($Fatos) { $args2 += '--fatos' }
        exit (Invoke-Aprender $args2)
    }
    default { Get-Help $MyInvocation.MyCommand.Path | Out-Host }
}
