Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
strPath = fso.GetParentFolderName(WScript.ScriptFullName)
strDesktop = WshShell.SpecialFolders("Desktop")

Set oShortcut = WshShell.CreateShortcut(strDesktop & "\CineWeave Studio.lnk")
oShortcut.TargetPath = strPath & "\CineWeave_Panel.vbs"
oShortcut.WorkingDirectory = strPath
oShortcut.WindowStyle = 1
If fso.FileExists(strPath & "\cineweave.ico") Then
    oShortcut.IconLocation = strPath & "\cineweave.ico"
End If
oShortcut.Description = "Bang Dieu Khien Server CineWeave Studio"
oShortcut.Save

WScript.Echo "DA TAO THANH CONG SHORTCUT TREN DESKTOP!"
