' Silent router launcher - no window
' Called by 启动聚合路由.bat; can also be double-clicked
Option Explicit

Dim fso, ws, toolDir, userProfile, py, script, cmdLine, Q
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")

Q = Chr(34)
toolDir = fso.GetParentFolderName(WScript.ScriptFullName)
userProfile = ws.ExpandEnvironmentStrings("%USERPROFILE%")
' 1) project-bundled runtime, 2) legacy Codex-sandbox path, 3) system python
py = toolDir & "\runtime\python\python.exe"
If Not fso.FileExists(py) Then
    py = userProfile & "\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
End If
If Not fso.FileExists(py) Then
    py = "python"
End If

script = toolDir & "\codex_switcher.py"
' 0 = hidden window, False = do not wait
cmdLine = Q & py & Q & " " & Q & script & Q & " router --start"
ws.Run cmdLine, 0, False
