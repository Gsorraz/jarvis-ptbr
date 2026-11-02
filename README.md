# Jarvis em português ("Hey Jarvis")

Assistente de voz **local** para Windows, em português do Brasil, construído em cima do
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (Stanford). Fica ouvindo na bandeja; você diz
**"Hey Jarvis"** (ou só "Jarvis"), fala o pedido e ele responde falando. Tudo roda no próprio PC:
Whisper para ouvir, Kokoro para falar e um modelo do Ollama (ex.: `qwen3.5:9b`) para pensar.

## O que ele faz
- **Comandos de voz**: Spotify (tocar, pular, playlist, volume), controle do PC, ditado, hora e data, clima,
  lembretes, área de transferência, abrir pastas, apps, sites e jogos (Steam/Epic), pesquisa ao vivo.
- **Otimizar o PC**: status (CPU/RAM/GPU/disco), o que está pesando, fechar programas com educação
  (nunca mata processo; pede confirmação), atalhos de janelas, pomodoro, notas e listas, conversões.
- **Pedidos soltos**: quando nenhuma regra entende a frase, o modelo local traduz o pedido para uma lista de
  comandos de um catálogo fechado (`jarvis_ia.py`). Opcionalmente um agente com ferramentas
  ([nanobot](https://github.com/HKUDS/nanobot)) cuida da conversa, com lista branca de ferramentas (`jarvis_agente.py`).
- **Pop-up** com anéis girando quando está ouvindo/falando, sem roubar o foco e escondido quando há jogo em tela cheia.
- **Seguro para quem joga**: com o jogo aberto, nada que mexe em janela é executado; ações destrutivas
  (desligar, reiniciar) pedem confirmação por voz.

## Arquivos principais
| Arquivo | Função |
|---|---|
| `jarvis_escuta.py` | Programa principal: microfone, palavra de ativação, bandeja, LLM |
| `jarvis_chamada.py` | Ativação só por "Jarvis" (sem o "Hey") |
| `jarvis_stt.py` | Reconhecimento de fala (Whisper `large-v3-turbo` na GPU) |
| `jarvis_comandos.py` | Comandos de voz (Spotify, PC, ditado, clima, lembretes, pastas, pesquisa) |
| `jarvis_otimizar.py` | Comandos para otimizar o uso do PC e abrir/fechar jogos |
| `jarvis_extras.py` | Abas do navegador, traduzir/ler seleção, comandos cadastrados em `comandos.json` |
| `jarvis_ia.py` / `jarvis_agente.py` | Interpretação de pedidos soltos pelo modelo local / agente com ferramentas |
| `jarvis_hud.py` | Pop-up animado |
| `jarvis_pastas.py` | Índice das pastas do PC para abrir por voz |
| `vozes/` | Voz Kokoro ONNX (vozes pt-BR Dora, Alex e Santa) |
| `jarvis_calibrar.py` | Mede o microfone e sugere a sensibilidade da ativação |
| `testes_jarvis.py`, `testes/` | Testes de lógica e simulações sem microfone |

## Instalar
Requisitos: Windows 10/11, [Ollama](https://ollama.com) com um modelo baixado, GPU NVIDIA recomendada.
```powershell
.\instalar-openjarvis-ptbr.ps1     # instala o OpenJarvis com voz
.\vozes\baixar_modelo_kokoro.ps1   # baixa os modelos de voz (~337 MB, ficam fora do Git)
.\instalar-hey-jarvis.ps1          # instala o modo "Hey Jarvis" e inicia com o Windows
.\calibrar-voz.ps1                 # opcional: ajusta a sensibilidade ao seu microfone
```
`instalar-hey-jarvis.ps1 -Remover` tira da inicialização. `gerar_exe_launcher.ps1` gera o `Jarvis.exe`.

## Configuração
- Config do OpenJarvis: `%USERPROFILE%\.openjarvis\config.toml` (modelo, voz, idioma).
- Spotify: o Client ID do seu app do Spotify fica em `%USERPROFILE%\.openjarvis\spotify.json` (fora do Git).
- Variáveis úteis: `JARVIS_LIMIAR` (sensibilidade), `JARVIS_AGENTE=0` (desliga o agente), `JARVIS_JOGOS=a,b` (jogos que bloqueiam ações de janela).
