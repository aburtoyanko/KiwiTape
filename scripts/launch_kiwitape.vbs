' Lanzador silencioso de KiwiTape (sin parpadeo de ventana CMD y arranque directo)
Option Explicit

Dim fso, sh, scriptDir, rootDir, pywPath, batPath, candidates, c, winDir, localApp

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
batPath = rootDir & "\Iniciar_KiwiTape.bat"
winDir = sh.ExpandEnvironmentStrings("%WINDIR%")
localApp = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")

' 1. Si existe el ejecutable compilado KiwiTape.exe en la misma carpeta, lanzarlo directo
If fso.FileExists(rootDir & "\KiwiTape.exe") Then
    sh.CurrentDirectory = rootDir
    sh.Run """" & rootDir & "\KiwiTape.exe""", 1, False
    WScript.Quit 0
End If

' 2. Buscar pythonw.exe / pyw.exe y lanzar main.py directamente (sin pre-chequeo lento)
'    Si faltan dependencias en un PC nuevo, main.py delega automaticamente a Iniciar_KiwiTape.bat.
candidates = Array( _
    rootDir & "\.venv\Scripts\pythonw.exe", _
    localApp & "\Python\bin\pythonw.exe", _
    winDir & "\pyw.exe", _
    localApp & "\Microsoft\WindowsApps\pyw.exe", _
    localApp & "\Microsoft\WindowsApps\pythonw.exe" _
)

pywPath = ""
For Each c In candidates
    If fso.FileExists(c) Then
        pywPath = c
        Exit For
    End If
Next

If pywPath <> "" Then
    sh.CurrentDirectory = rootDir
    ' Usar 1 (SW_SHOWNORMAL): pythonw.exe no abre consola CMD y evita que Windows herede SW_HIDE en la ventana GUI
    sh.Run """" & pywPath & """ """ & rootDir & "\main.py""", 1, False
    WScript.Quit 0
End If

' 3. Fallback: primera ejecucion sin Python instalado -> mostrar ventana de configuracion
sh.CurrentDirectory = rootDir
sh.Run """" & batPath & """", 1, False
