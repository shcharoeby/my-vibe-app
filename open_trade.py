import MetaTrader5 as mt5
import sys

sys.stdout.reconfigure(encoding='utf-8')

SYMBOL = "EURUSD_i"
TARGET_MARGIN_USD = 10.0

if not mt5.initialize():
    print(f"ERROR: {mt5.last_error()}")
    quit()

# Получаем информацию о символе
symbol_info = mt5.symbol_info(SYMBOL)
if symbol_info is None:
    print(f"Symbol {SYMBOL} not found")
    mt5.shutdown()
    quit()

if not symbol_info.visible:
    mt5.symbol_select(SYMBOL, True)

# Текущая цена
tick = mt5.symbol_info_tick(SYMBOL)
ask = tick.ask
bid = tick.bid

# Рассчитываем лот для ~$10 маржи (при плече 1:100)
# margin = lot * contract_size * price / leverage
# lot = margin * leverage / (contract_size * price)
account = mt5.account_info()
leverage = account.leverage if account.leverage > 0 else 100

lot = (TARGET_MARGIN_USD * leverage) / (symbol_info.trade_contract_size * ask)
# Округляем до шага лота
lot_step = symbol_info.volume_step
lot = round(round(lot / lot_step) * lot_step, 8)
lot = max(lot, symbol_info.volume_min)
lot = min(lot, symbol_info.volume_max)

print(f"Symbol:    {SYMBOL}")
print(f"Ask price: {ask}")
print(f"Leverage:  1:{leverage}")
print(f"Lot size:  {lot} (min: {symbol_info.volume_min}, step: {lot_step})")
print(f"~Margin:   ${TARGET_MARGIN_USD}")

# Формируем запрос на открытие сделки
request = {
    "action":    mt5.TRADE_ACTION_DEAL,
    "symbol":    SYMBOL,
    "volume":    lot,
    "type":      mt5.ORDER_TYPE_BUY,
    "price":     ask,
    "deviation": 20,
    "magic":     123456,
    "comment":   "vibe-bot buy",
    "type_time": mt5.ORDER_TIME_GTC,
    "type_filling": mt5.ORDER_FILLING_FOK,
}

result = mt5.order_send(request)

if result.retcode == mt5.TRADE_RETCODE_DONE:
    print(f"\nСделка открыта успешно!")
    print(f"Ticket:  #{result.order}")
    print(f"Volume:  {result.volume} lot")
    print(f"Price:   {result.price}")
else:
    print(f"\nОШИБКА: retcode={result.retcode}, comment={result.comment}")

mt5.shutdown()
