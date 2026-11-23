Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
strPath = fso.GetParentFolderName(WScript.ScriptFullName)

pythonw = strPath & "\venv\Scripts\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    If fso.FileExists(strPath & "\runtime\python\pythonw.exe") Then
        pythonw = strPath & "\runtime\python\pythonw.exe"
    Else
        pythonw = "pythonw.exe"
    End If
End If

script = strPath & "\control_panel.py"

WshShell.CurrentDirectory = strPath
WshShell.Run """" & pythonw & """ """ & script & """", 1, False
