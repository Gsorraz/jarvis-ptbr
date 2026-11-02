# Baixa os dois arquivos do Kokoro (modelo 325 MB + vozes 28 MB) para esta pasta - rode uma vez.
# Pode rodar de novo: o que já existe e está completo é pulado.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
$pasta = Split-Path -Parent $MyInvocation.MyCommand.Path
$base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
# nome, tamanho mínimo esperado em bytes (para detectar download cortado)
$arquivos = @(
    @{ Nome = "kokoro-v1.0.onnx"; Min = 300MB },
    @{ Nome = "voices-v1.0.bin";  Min = 20MB }
)
foreach ($a in $arquivos) {
    $destino = Join-Path $pasta $a.Nome
    if ((Test-Path $destino) -and ((Get-Item $destino).Length -ge $a.Min)) {
        Write-Host "Ja existe: $($a.Nome)"
        continue
    }
    Write-Host "Baixando $($a.Nome)..."
    $parcial = "$destino.part"
    Invoke-WebRequest "$base/$($a.Nome)" -OutFile $parcial
    if ((Get-Item $parcial).Length -lt $a.Min) {
        Remove-Item $parcial -Force
        throw "Download de $($a.Nome) veio incompleto. Rode de novo."
    }
    Move-Item $parcial $destino -Force
    Write-Host "OK: $($a.Nome) ($([math]::Round((Get-Item $destino).Length / 1MB)) MB)"
}
Write-Host "Pronto. O Jarvis instala o kokoro-onnx sozinho (uv --with kokoro-onnx)."
