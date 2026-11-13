<#
  Acesso de FORA DE CASA ao Jarvis do celular, pela VPN privada Tailscale (nada é aberto na internet).
  Rode UMA vez, com você na frente do PC (vai pedir permissão de administrador e abrir o login do Tailscale no navegador):
      powershell -ExecutionPolicy Bypass -File .\configurar-tailscale.ps1
  O que faz:
   1) instala o Tailscale no PC (winget), se ainda não estiver;
   2) cria UMA regra de firewall: porta 8765 (TCP) só para endereços 100.64.0.0/10 (a rede do Tailscale). A rede local continua
      coberta pela regra que o Windows cria quando você liga o acesso pelo celular;
   3) mostra o endereço 100.x.x.x do PC para digitar no app.
  Para desfazer: Remove-NetFirewallRule -DisplayName "Jarvis celular (Tailscale)"   e desinstale o Tailscale pelo Windows.
#>
$ErrorActionPreference = 'Stop'
$atual = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $atual.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Pedindo permissão de administrador...' -ForegroundColor Yellow
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    return
}
$ts = "$env:ProgramFiles\Tailscale\tailscale.exe"
if (-not (Test-Path $ts)) {
    Write-Host 'Instalando o Tailscale (winget)...' -ForegroundColor Cyan
    winget install --id Tailscale.Tailscale -e --accept-package-agreements --accept-source-agreements
    if (-not (Test-Path $ts)) { throw 'O Tailscale não foi instalado. Baixe em https://tailscale.com/download e rode este script de novo.' }
}
$porta = 8765
try { $porta = (Get-Content "$env:USERPROFILE\.openjarvis\jarvis-remoto.json" -Raw | ConvertFrom-Json).porta } catch { }
if (-not (Get-NetFirewallRule -DisplayName 'Jarvis celular (Tailscale)' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName 'Jarvis celular (Tailscale)' -Direction Inbound -Protocol TCP -LocalPort $porta `
        -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null
    Write-Host "Regra de firewall criada: porta $porta só para o Tailscale (100.64.0.0/10)." -ForegroundColor Green
} else { Write-Host 'A regra de firewall já existia.' -ForegroundColor Green }
Write-Host 'Entre na MESMA conta do celular (a janela de login do Tailscale vai abrir)...' -ForegroundColor Cyan
& $ts up
$ip = (& $ts ip -4 | Select-Object -First 1)
Write-Host ''
Write-Host "Pronto. No app do Jarvis (celular com o Tailscale ligado) use o endereço:  ${ip}:${porta}" -ForegroundColor Green
Write-Host 'O código é o mesmo de sempre (diga: Jarvis, mostra o código do celular).'
Read-Host 'Enter para fechar'
