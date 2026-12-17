Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\dell\.gemini\antigravity\scratch\xolia_trading_bot"
WshShell.Run "C:\Users\dell\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe main.py", 0, False
