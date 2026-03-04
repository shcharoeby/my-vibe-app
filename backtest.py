"""
Backtest: Swap-Tunnel + Selective Bride strategy
"""

import json
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import pandas as pd

# ── Config ────────────────────────────────────────────────────────────────────

CSV_PATH   = Path("/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv")
LOG_FILE   = Path("torgs_log.jsonl")

POINT           = 0.00001   # 1 point для EURUSD (5 знаков)
START_DIFFCOEF  = 3         # мин. дистанция между тоннелями в спредах
MAX_TORGS       = 5         # макс. активных торгов
MAX_STEPS       = 5         # шаги мартингейла: 0→0.01, 1→0.02, 2→0.04, 3→0.08, 4→0.16
COEF            = 1.0       # мультипликатор объёма
TUNNEL_COEF     = 0.5       # tunnel = (high - low) * tunnelCoef
MARTIN_COEF     = 2.0       # коэффициент изменения тоннеля при переходе на следующий шаг:
                             # tunnel_new = tunnel_prev * 2 / MARTIN_COEF
                             # 2.0 = классический мартингейл (тоннель не меняется)
                             # < 2.0 = тоннель расширяется, > 2.0 = тоннель сужается
MILKY           = 0.1       # порог входа в режим снятия = tunnel * (1 + milky)
NO_NEW_TORG_SEC = 2 * 3600  # 2 часа в секундах
VOL_COEF        = 20        # мин. диапазон = spread * vol_coef

# ── Entities ──────────────────────────────────────────────────────────────────

@dataclass
class Deal:
    deal_id:         str
    torg_id:         str
    step:            int
    type:            str          # BUY | SELL
    volume:          float
    entry_price:     float
    entry_time:      datetime
    close_price:     float = 0.0
    close_time:      Optional[datetime] = None
    profit:          float = 0.0
    status:          str = "active"   # active | closed_loss | closed_profit
    taking_profit:   bool = False
    best_price:      float = 0.0
    observation_end: Optional[datetime] = None


@dataclass
class Torg:
    torg_id:      str
    entry_type:   str
    start_time:   datetime
    low_price:    float
    high_price:   float
    tunnel:       float
    deals:        list = field(default_factory=list)
    total_profit: float = 0.0
    status:       str = "active"   # active | success | failed | terminated
    end_time:     Optional[datetime] = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def next_swap(dt: datetime) -> datetime:
    return (dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

def lot(step: int) -> float:
    return round(0.1 * (2 ** step) * COEF, 8)

CONTRACT_SIZE = 100_000

def calc_profit(deal: Deal, close_price: float) -> float:
    """Approximate USD profit for EURUSD (contract = 100k EUR)"""
    direction = 1 if deal.type == "BUY" else -1
    return direction * (close_price - deal.entry_price) * deal.volume * CONTRACT_SIZE

def save_torg(torg: Torg):
    record = {
        "torg_id":      torg.torg_id,
        "status":       torg.status,
        "start_time":   torg.start_time.isoformat(),
        "end_time":     torg.end_time.isoformat() if torg.end_time else None,
        "entry_type":   torg.entry_type,
        "low_price":    torg.low_price,
        "high_price":   torg.high_price,
        "tunnel":       torg.tunnel,
        "total_profit": round(torg.total_profit, 5),
        "deals": [
            {
                "step":        d.step,
                "type":        d.type,
                "volume":      d.volume,
                "entry_price": d.entry_price,
                "close_price": d.close_price,
                "entry_time":  d.entry_time.isoformat(),
                "close_time":  d.close_time.isoformat() if d.close_time else None,
                "profit":      round(d.profit, 5),
                "status":      d.status,
            }
            for d in torg.deals
        ],
    }
    with open(LOG_FILE, "a") as f:
        f.write(json.dumps(record) + "\n")


# ── Backtester ────────────────────────────────────────────────────────────────

def run_backtest(start_date: str = "2020-01-01", end_date: str = "2026-03-03"):
    print(f"Loading CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df = df[(df["dt"] >= start_date) & (df["dt"] <= end_date)].reset_index(drop=True)
    print(f"Rows: {len(df):,}  ({df['dt'].iloc[0]} → {df['dt'].iloc[-1]})")

    LOG_FILE.unlink(missing_ok=True)

    price_buf: deque      = deque()   # (datetime, close, spread_price)
    active_torgs: list    = []
    completed_torgs: list = []

    swap_time          = next_swap(df["dt"].iloc[0])
    last_analysis_time = None
    last_high          = None
    last_low           = None
    last_tunnel        = None

    for i, row in df.iterrows():
        now          = row["dt"]
        close        = row["CLOSE"]
        candle_high  = row["HIGH"]
        candle_low   = row["LOW"]
        spread_price = row["SPREAD"] * POINT
        bid          = close
        ask          = close + spread_price

        # ── Swap time update ──────────────────────────────────────────────
        if now >= swap_time:
            swap_time = next_swap(now)

        delta_t_s      = (swap_time - now).total_seconds()
        analys_t_s     = delta_t_s / 0.63
        analysis_start = swap_time - timedelta(seconds=analys_t_s)

        # ── Price buffer: добавить и обрезать старое ──────────────────────
        price_buf.append((now, close, spread_price))
        while price_buf and price_buf[0][0] < analysis_start:
            price_buf.popleft()

        # ── Каждые 5 минут: анализ + попытка входа ────────────────────────
        if last_analysis_time is None or (now - last_analysis_time).total_seconds() >= 300:
            last_analysis_time = now

            if len(price_buf) >= 2:
                closes     = [p[1] for p in price_buf]
                last_high   = max(closes)
                last_low    = min(closes)
                last_tunnel = (last_high - last_low) * TUNNEL_COEF

                can_open = (
                    len(active_torgs) < MAX_TORGS
                    and delta_t_s > NO_NEW_TORG_SEC
                    and (last_high - last_low) >= spread_price * VOL_COEF
                )

                if can_open:
                    signal = None
                    if bid >= last_high:
                        signal = "SELL"
                    elif ask <= last_low:
                        signal = "BUY"

                    if signal:
                        center_new = (last_high + last_low) / 2
                        unique = all(
                            abs(center_new - (t.high_price + t.low_price) / 2) >= spread_price * START_DIFFCOEF
                            or abs(last_tunnel - t.tunnel) >= spread_price * START_DIFFCOEF
                            for t in active_torgs
                        )
                        if unique:
                            entry_price = ask if signal == "BUY" else bid
                            torg_id = str(uuid.uuid4())[:8]
                            deal = Deal(
                                deal_id=str(uuid.uuid4())[:8],
                                torg_id=torg_id,
                                step=0,
                                type=signal,
                                volume=lot(0),
                                entry_price=entry_price,
                                entry_time=now,
                            )
                            torg = Torg(
                                torg_id=torg_id,
                                entry_type=signal,
                                start_time=now,
                                low_price=last_low,
                                high_price=last_high,
                                tunnel=last_tunnel,
                                deals=[deal],
                            )
                            active_torgs.append(torg)

        # ── Каждую минуту: управление сделками ────────────────────────────
        torgs_to_close = []

        for torg in active_torgs:
            deal = next((d for d in torg.deals if d.status == "active"), None)
            if deal is None:
                continue

            tunnel = torg.tunnel

            # Направленные цены для этой сделки
            if deal.type == "BUY":
                close_price_now = bid
                profit_distance = bid - deal.entry_price
                # Стоп: цена упала на tunnel ниже входа (используем low свечи)
                stop_hit = candle_low <= deal.entry_price - tunnel
                stop_price = deal.entry_price - tunnel
            else:
                close_price_now = ask
                profit_distance = deal.entry_price - ask
                # Стоп: цена выросла на tunnel выше входа (используем high свечи)
                stop_hit = candle_high >= deal.entry_price + tunnel
                stop_price = deal.entry_price + tunnel

            # ── Тейк-профит (проверяем до стоп-лосса) ────────────────────
            if not stop_hit:

                # Вход в режим снятия профита
                if not deal.taking_profit:
                    if profit_distance >= tunnel * (1 + MILKY):
                        deal.taking_profit   = True
                        deal.best_price      = close_price_now
                        deal.observation_end = now + timedelta(seconds=delta_t_s * 0.37)

                else:
                    # Откат — немедленное закрытие
                    if profit_distance <= tunnel:
                        deal.close_price = close_price_now
                        deal.close_time  = now
                        deal.profit      = calc_profit(deal, close_price_now)
                        deal.status      = "closed_profit"
                        torg.total_profit += deal.profit
                        torg.status       = "success"
                        torg.end_time     = now
                        torgs_to_close.append(torg)
                        continue

                    # Фаза наблюдения: обновляем best_price
                    if now < deal.observation_end:
                        if deal.type == "BUY":
                            deal.best_price = max(deal.best_price, close_price_now)
                        else:
                            deal.best_price = min(deal.best_price, close_price_now)
                    else:
                        # Фаза снятия: закрываем если текущая цена лучше best
                        is_better = (
                            (deal.type == "BUY"  and close_price_now > deal.best_price) or
                            (deal.type == "SELL" and close_price_now < deal.best_price)
                        )
                        if is_better:
                            deal.close_price = close_price_now
                            deal.close_time  = now
                            deal.profit      = calc_profit(deal, close_price_now)
                            deal.status      = "closed_profit"
                            torg.total_profit += deal.profit
                            torg.status       = "success"
                            torg.end_time     = now
                            torgs_to_close.append(torg)
                            continue

            # ── Стоп-лосс ─────────────────────────────────────────────────
            if stop_hit:
                deal.close_price  = stop_price
                deal.close_time   = now
                deal.profit       = calc_profit(deal, stop_price)
                deal.status       = "closed_loss"
                torg.total_profit += deal.profit

                if deal.step < MAX_STEPS - 1:
                    next_step  = deal.step + 1
                    next_type  = "SELL" if deal.type == "BUY" else "BUY"
                    next_entry = ask if next_type == "BUY" else bid
                    torg.tunnel = torg.tunnel * 2 / MARTIN_COEF  # пересчёт тоннеля
                    torg.deals.append(Deal(
                        deal_id=str(uuid.uuid4())[:8],
                        torg_id=torg.torg_id,
                        step=next_step,
                        type=next_type,
                        volume=lot(next_step),
                        entry_price=next_entry,
                        entry_time=now,
                    ))
                else:
                    torg.status   = "failed"
                    torg.end_time = now
                    torgs_to_close.append(torg)

        # Закрываем завершённые торги
        for torg in torgs_to_close:
            if torg in active_torgs:
                active_torgs.remove(torg)
                completed_torgs.append(torg)
                save_torg(torg)

        # Прогресс каждые 100k строк
        if i % 100_000 == 0 and i > 0:
            total_p = sum(t.total_profit for t in completed_torgs)
            print(f"  {now.date()}  done={len(completed_torgs):4d}  active={len(active_torgs)}  P&L={total_p:+.2f}$")

    # Принудительно закрываем оставшиеся активные торги
    last_close = df["CLOSE"].iloc[-1]
    last_dt    = df["dt"].iloc[-1]
    for torg in active_torgs:
        deal = next((d for d in torg.deals if d.status == "active"), None)
        if deal:
            cp = last_close if deal.type == "BUY" else last_close + df["SPREAD"].iloc[-1] * POINT
            deal.close_price = cp
            deal.close_time  = last_dt
            deal.profit      = calc_profit(deal, cp)
            deal.status      = "closed_profit"
            torg.total_profit += deal.profit
        torg.status   = "terminated"
        torg.end_time = last_dt
        save_torg(torg)
        completed_torgs.append(torg)

    # ── Итоговая статистика ───────────────────────────────────────────────────
    total_profit = sum(t.total_profit for t in completed_torgs)
    by_status    = {}
    for t in completed_torgs:
        by_status[t.status] = by_status.get(t.status, 0) + 1

    # Необходимый капитал: худший провальный торг * 5
    failed_torgs = [t for t in completed_torgs if t.status == "failed"]
    if failed_torgs:
        worst_loss   = min(t.total_profit for t in failed_torgs)  # отрицательное число
        work_amount  = abs(worst_loss) * MAX_TORGS
    elif completed_torgs:
        worst_loss   = min(t.total_profit for t in completed_torgs)
        work_amount  = abs(worst_loss) * MAX_TORGS
    else:
        work_amount  = 0.0

    dt_start   = df["dt"].iloc[0]
    dt_end     = df["dt"].iloc[-1]
    days       = max((dt_end - dt_start).total_seconds() / 86400, 1)
    annual_pct = (total_profit / work_amount * 365 / days * 100) if work_amount > 0 else 0

    # Записываем сводку в лог
    summary = {
        "type":              "summary",
        "period_start":      dt_start.isoformat(),
        "period_end":        dt_end.isoformat(),
        "period_days":       round(days, 1),
        "total_torgs":       len(completed_torgs),
        "by_status":         by_status,
        "total_profit_usd":  round(total_profit, 2),
        "work_amount_usd":   round(work_amount, 2),
        "annual_return_pct": round(annual_pct, 2),
    }
    with open(LOG_FILE, "a") as f:
        f.write(json.dumps(summary) + "\n")

    print(f"\n{'='*50}")
    print(f"Период:             {start_date} → {end_date}  ({days:.0f} дней)")
    print(f"Всего торгов:       {len(completed_torgs)}")
    for status, cnt in sorted(by_status.items()):
        print(f"  {status:<12}: {cnt}")
    print(f"Итого P&L:          {total_profit:+.2f} USD")
    print(f"Необходимый капитал:{work_amount:>10,.2f} USD  (худший провал × {MAX_TORGS})")
    print(f"Доходность:         {annual_pct:+.1f}% годовых")
    print(f"Лог:                {LOG_FILE.resolve()}")


if __name__ == "__main__":
    import sys
    start = sys.argv[1] if len(sys.argv) > 1 else "2024-01-01"
    end   = sys.argv[2] if len(sys.argv) > 2 else "2024-12-31"
    run_backtest(start_date=start, end_date=end)
