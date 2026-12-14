import importlib, sys
mods = ['pandas','numpy','openpyxl','requests','matplotlib','PIL','tkinter','bs4','lxml','yfinance','playwright','selenium']
for m in mods:
    try:
        importlib.import_module(m)
        print(m, 'OK')
    except Exception as e:
        print(m, 'MISSING', type(e).__name__)
print('EXE', sys.executable)
print('VER', sys.version)
