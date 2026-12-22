' Lanzador silencioso de KiwiTape (sin parpadeo de ventana CMD en Windows)
Option Explicit

Dim fso, sh, scriptDir, rootDir, pywPath, batPath, cmd, candidates, c, found, winDir, localApp

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
batPath = rootDir & "\Iniciar_KiwiTape.bat"
winDir = sh.ExpandEnvironmentStrings("%WINDIR%")
localApp = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")

' Si existe el ejecutable compilado KiwiTape.exe en la misma carpeta, lanzarlo directo
If fso.FileExists(rootDir & "\KiwiTape.exe") Then
    sh.CurrentDirectory = rootDir
    sh.Run """" & rootDir & "\KiwiTape.exe""", 1, False
    WScript.Quit 0
End If

' Buscar pythonw.exe / pyw.exe para iniciar main.py sin abrir consola CMD
candidates = Array( _
    rootDir & "\.venv\Scripts\pythonw.exe", _
    winDir & "\pyw.exe", _
    localApp & "\Python\bin\pythonw.exe", _
    localApp & "\Microsoft\WindowsApps\pyw.exe" _
)

pywPath = ""
For Each c In candidates
    If fso.FileExists(c) Then
        pywPath = c
        Exit For
    End If
Next

' Verificar rapidamente si Python ya tiene las librerias y FFmpeg; si faltan, abrir Iniciar_KiwiTape.bat para el bootstrap
If pywPath <> "" Then
    Dim checkCode
    sh.CurrentDirectory = rootDir
    checkCode = sh.Run("""" & pywPath & """ -c ""import fastapi, uvicorn, yt_dlp, mutagen, PIL, rapidfuzz, ytmusicapi, requests, webview, cryptography, segno; from core.downloader import find_ffmpeg_dir; import sys; sys.exit(0 if find_ffmpeg_dir() else 1)""", 0, True)
    If checkCode = 0 Then
        sh.Run """" & pywPath & """ """ & rootDir & "\main.py""", 0, False
        WScript.Quit 0
    End If
End If

' Fallback: primera ejecucion (descarga automatica de Python/FFmpeg) -> mostrar ventana de progreso
sh.CurrentDirectory = rootDir
sh.Run """" & batPath & """", 1, False
