# Teste de voz do Jarvis: mede o microfone e a SUA voz e recomenda o nível de sensibilidade.
#   powershell -ExecutionPolicy Bypass -File .\calibrar-voz.ps1            (usa o microfone)
#   powershell -ExecutionPolicy Bypass -File .\calibrar-voz.ps1 --simular  (voz sintética, sem microfone)
# O Jarvis em execução fica pausado sozinho enquanto o teste roda. Com jogo aberto o teste não roda.
$ErrorActionPreference = 'Stop'
$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
if (-not (Test-Path $uv)) { $uv = 'uv' }
$src = Join-Path $env:LOCALAPPDATA 'OpenJarvis\src'
$env:PYTHONUTF8 = '1'
& $uv run --project $src --with 'openwakeword==0.6.0' --with pystray --with pillow --with ddgs --with kokoro-onnx python -I (Join-Path $aqui 'jarvis_calibrar.py') @args
exit $LASTEXITCODE
