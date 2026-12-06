Option Explicit
Dim sh, fs, path, py, runSetup, q, code, runEnv, data, scratch
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
q = Chr(34)
path = fs.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = path
data = path & "\data"
scratch = data & "\tmp"
If Not fs.FolderExists(data) Then fs.CreateFolder(data)
If Not fs.FolderExists(scratch) Then fs.CreateFolder(scratch)
Set runEnv = sh.Environment("Process")
runEnv("TEMP") = scratch
runEnv("TMP") = scratch
runEnv("PIP_CACHE_DIR") = data & "\pip_cache"
py = path & "\.venv\Scripts\pythonw.exe"
runSetup = True
If fs.FileExists(py) Then
    code = sh.Run(q & path & "\.venv\Scripts\python.exe" & q & " -c " & q & "import websockets, fastapi, uvicorn, pandas, yfinance, exchange_calendars, yaml, requests, socks; assert tuple(map(int, uvicorn.__version__.split('.')[:2])) >= (0, 55)" & q, 0, True)
    runSetup = (code <> 0)
End If
If runSetup Then
    code = sh.Run("cmd.exe /d /c start_wave_desk.bat --desktop-install", 0, True)
    If code <> 0 Then
        MsgBox "Setup failed. Check Python 3.10+ and the network, then open start_wave_desk.bat to see details.", 16, "WaveDesk"
        WScript.Quit code
    End If
End If
sh.Run q & py & q & " " & q & path & "\desktop_app.py" & q, 1, False
