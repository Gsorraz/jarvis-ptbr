<#
  Libera no Firewall do Windows a porta do Jarvis no celular (8765), SÓ para:
    - os aparelhos da sua rede local (LocalSubnet) e
    - a rede do Tailscale (100.64.0.0/10),
  e só nas redes classificadas como "Privada". Nada é aberto para a internet. O acesso ainda exige o código.
  Rode UMA vez, com você na frente do PC (pede permissão de administrador):
      powershell -ExecutionPolicy Bypass -File .\liberar-porta-celular.ps1
  Para desfazer:  Remove-NetFirewallRule -DisplayName "Jarvis celular"
#>
$ErrorActionPreference = 'Stop'
$atual = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $atual.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Pedindo permissão de administrador...' -ForegroundColor Yellow
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    return
}
$porta = 8765
try { $porta = (Get-Content "$env:USERPROFILE\.openjarvis\jarvis-remoto.json" -Raw | ConvertFrom-Json).porta } catch { }
Get-NetFirewallRule -DisplayName 'Jarvis celular' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'Jarvis celular' -Direction Inbound -Protocol TCP -LocalPort $porta `
    -RemoteAddress LocalSubnet, 100.64.0.0/10 -Action Allow -Profile Private | Out-Null
Write-Host "Pronto: porta $porta liberada para a rede local e o Tailscale (só em rede Privada)." -ForegroundColor Green
Get-NetFirewallRule -DisplayName 'Jarvis celular' | Select-Object DisplayName, Enabled, Direction, Action, Profile | Format-List
Read-Host 'Enter para fechar'
