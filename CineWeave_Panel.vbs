Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
strPath = fso.GetParentFolderName(WScript.ScriptFullName)

pythonw = strPath & "\runtime\python\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    If fso.FileExists(strPath & "\..\CineWeaveStudio_v1\runtime\python\pythonw.exe") Then
        pythonw = strPath & "\..\CineWeaveStudio_v1\runtime\python\pythonw.exe"
    Else
        pythonw = "pythonw.exe"
    End If
End If

script = strPath & "\control_panel.py"

WshShell.CurrentDirectory = strPath
WshShell.Run """" & pythonw & """ """ & script & """", 1, False
