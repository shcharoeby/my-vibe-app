import MetaTrader5 as mt5
import sys
sys.stdout.reconfigure(encoding='utf-8')

mt5.initialize()
symbols = mt5.symbols_get()
for s in symbols:
    if "EUR" in s.name or "USD" in s.name:
        print(s.name)
mt5.shutdown()
