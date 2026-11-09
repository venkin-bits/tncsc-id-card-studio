Option Explicit
Dim shell, fso, root, pythonw, fallback, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = shell.ExpandEnvironmentStrings("%USERPROFILE%") & "\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    MsgBox "The bundled Python runtime is unavailable.", 16, "TNCSC ID Card Studio"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & root & "\app.py" & Chr(34)
shell.Run command, 0, False
