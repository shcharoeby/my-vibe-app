import MetaTrader5 as mt5
import sys

sys.stdout.reconfigure(encoding='utf-8')

print(f"MetaTrader5 package: {mt5.__version__}")

if not mt5.initialize():
    print(f"ERROR: {mt5.last_error()}")
    quit()

print("MT5 connected OK!")

info = mt5.terminal_info()
print(f"Terminal:      {info.name}")
print(f"Broker:        {info.company}")
print(f"Trade allowed: {info.trade_allowed}")
print(f"Path:          {info.path}")

account = mt5.account_info()
if account:
    print(f"\nAccount:  {account.login}")
    print(f"Name:     {account.name}")
    print(f"Server:   {account.server}")
    print(f"Currency: {account.currency}")
    print(f"Balance:  {account.balance}")
    print(f"Equity:   {account.equity}")
else:
    print(f"\nNot logged in or demo. Error: {mt5.last_error()}")

mt5.shutdown()
