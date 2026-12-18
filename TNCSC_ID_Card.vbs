Option Explicit
Dim shell, fso, root, pythonw, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = root & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    MsgBox "TNCSC ID Card Studio is not set up yet." & vbCrLf & vbCrLf & _
           "Double-click Setup.bat in this folder once, then open the app again.", 48, "TNCSC ID Card Studio"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & root & "\app.py" & Chr(34)
shell.Run command, 0, False
