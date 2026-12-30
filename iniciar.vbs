Option Explicit
Dim fso, shell, base, pythonw, script
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists(base & "\.venv\Scripts\pythonw.exe") Then
    pythonw = base & "\.venv\Scripts\pythonw.exe"
ElseIf fso.FileExists(base & "\runtime\pythonw.exe") Then
    pythonw = base & "\runtime\pythonw.exe"
Else
    MsgBox "O GxGet ainda nao esta instalado. Execute o instalador GxGet-Setup.exe (ou instalar.bat para o modo desenvolvedor).", 16, "GxGet"
    WScript.Quit 1
End If
script = base & "\widget.py"
shell.CurrentDirectory = base
shell.Run """" & pythonw & """ """ & script & """", 0, False