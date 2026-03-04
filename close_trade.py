import MetaTrader5 as mt5
import sys

sys.stdout.reconfigure(encoding='utf-8')

TICKET = 321708281

if not mt5.initialize():
    print(f"ERROR: {mt5.last_error()}")
    quit()

# Находим открытую позицию по тикету
position = mt5.positions_get(ticket=TICKET)
if not position:
    print(f"Позиция #{TICKET} не найдена. Error: {mt5.last_error()}")
    mt5.shutdown()
    quit()

pos = position[0]
print(f"Закрываем: #{pos.ticket} {pos.symbol} {pos.volume} lot @ {pos.price_open}")
print(f"Текущий P&L: {pos.profit:.2f} USD")

tick = mt5.symbol_info_tick(pos.symbol)
close_price = tick.bid  # закрываем BUY по BID

request = {
    "action":       mt5.TRADE_ACTION_DEAL,
    "symbol":       pos.symbol,
    "volume":       pos.volume,
    "type":         mt5.ORDER_TYPE_SELL,
    "position":     pos.ticket,
    "price":        close_price,
    "deviation":    20,
    "magic":        123456,
    "comment":      "vibe-bot close",
    "type_time":    mt5.ORDER_TIME_GTC,
    "type_filling": mt5.ORDER_FILLING_FOK,
}

result = mt5.order_send(request)

if result.retcode == mt5.TRADE_RETCODE_DONE:
    print(f"\nСделка закрыта успешно!")
    print(f"Цена закрытия: {result.price}")
    print(f"P&L: {pos.profit:.2f} USD")
else:
    print(f"\nОШИБКА: retcode={result.retcode}, comment={result.comment}")

mt5.shutdown()
