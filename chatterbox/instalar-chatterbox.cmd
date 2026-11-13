@echo off
title Instalando a voz Chatterbox PT-BR do Jarvis
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar-chatterbox.ps1" %*
echo.
echo Pode fechar esta janela.
pause >nul
