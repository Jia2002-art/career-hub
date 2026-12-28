' Career Hub 一键无黑框启动脚本（本地 Web + 系统托盘 + 全局快捷键 Ctrl+Alt+J）
' 双击即可运行；如已在运行则直接打开浏览器，不会重复启动。日志写入 data\server.log。

Option Explicit

Dim shell, fso, rootDir, pyw, execObj, line, candidate
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
rootDir = fso.GetParentFolderName(WScript.ScriptFullName)

' 优先从 PATH 查找 pythonw.exe，其次查找 python.exe 同级目录的 pythonw.exe
pyw = ""
On Error Resume Next
Set execObj = shell.Exec("where pythonw.exe")
If Err.Number = 0 Then
    Do While Not execObj.StdOut.AtEndOfStream
        line = Trim(execObj.StdOut.ReadLine())
        If Len(line) > 0 And fso.FileExists(line) Then
            pyw = line
            Exit Do
        End If
    Loop
End If
Err.Clear

If pyw = "" Then
    Set execObj = shell.Exec("where python.exe")
    If Err.Number = 0 Then
        Do While Not execObj.StdOut.AtEndOfStream
            line = Trim(execObj.StdOut.ReadLine())
            If Len(line) > 0 Then
                candidate = fso.BuildPath(fso.GetParentFolderName(line), "pythonw.exe")
                If fso.FileExists(candidate) Then
                    pyw = candidate
                    Exit Do
                End If
            End If
        Loop
    End If
End If
On Error GoTo 0

If pyw = "" Then
    MsgBox "未找到 pythonw.exe，请先安装 Python 或使用 Start-Career-Hub.bat 启动。", vbExclamation, "Career Hub"
    WScript.Quit 1
End If

shell.CurrentDirectory = rootDir
shell.Run """" & pyw & """ """ & fso.BuildPath(rootDir, "run.py") & """ tray", 0, False
