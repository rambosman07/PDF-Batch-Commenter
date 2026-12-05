Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonwPath = scriptDir & "\.venv\Scripts\pythonw.exe"
appPath = scriptDir & "\app.py"

Set shell = CreateObject("WScript.Shell")
shell.Run """" & pythonwPath & """ """ & appPath & """", 0, False
