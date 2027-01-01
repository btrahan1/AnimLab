Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Projects\AnimLab"
WshShell.Run "pythonw.exe C:\Projects\AnimLab\server.py", 0, False
WScript.Sleep 1200
WshShell.Run "http://127.0.0.1:5600"
