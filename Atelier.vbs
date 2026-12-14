Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywExe = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Python\bin\pythonw.exe"
If Not fso.FileExists(pywExe) Then pywExe = "pythonw.exe"
WshShell.Run """" & pywExe & """ """ & repoDir & "\app.py""", 1, False
