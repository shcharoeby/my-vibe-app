"""
Диагностика: почему не открываются торги
"""

from collections import deque, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

CSV_PATH        = Path("/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv")
POINT           = 0.00001
START_DIFFCOEF  = 3
MAX_TORGS       = 5
MAX_STEPS       = 5
COEF            = 1.0
TUNNEL_COEF     = 0.5
NO_NEW_TORG_SEC = 2 * 3600
VOL_COEF        = 50


def next_swap(dt):
    return (dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def run_diagnose(start_date="2024-01-01", end_date="2024-12-31"):
    print(f"Loading CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df = df[(df["dt"] >= start_date) & (df["dt"] <= end_date)].reset_index(drop=True)
    print(f"Rows: {len(df):,}\n")

    price_buf          = deque()
    active_torgs_count = 0
    swap_time          = next_swap(df["dt"].iloc[0])
    last_analysis_time = None

    # Счётчики причин отказа (не взаимоисключающие — считаем первую сработавшую)
    reasons = defaultdict(int)
    total_analysis_cycles = 0

    for i, row in df.iterrows():
        now          = row["dt"]
        close        = row["CLOSE"]
        spread_price = row["SPREAD"] * POINT
        bid          = close
        ask          = close + spread_price

        if now >= swap_time:
            swap_time = next_swap(now)

        delta_t_s      = (swap_time - now).total_seconds()
        analys_t_s     = delta_t_s / 0.63
        analysis_start = swap_time - timedelta(seconds=analys_t_s)

        price_buf.append((now, close, spread_price))
        while price_buf and price_buf[0][0] < analysis_start:
            price_buf.popleft()

        if last_analysis_time is None or (now - last_analysis_time).total_seconds() >= 300:
            last_analysis_time = now
            total_analysis_cycles += 1

            if len(price_buf) < 2:
                reasons["мало данных в буфере"] += 1
                continue

            closes      = [p[1] for p in price_buf]
            high_price  = max(closes)
            low_price   = min(closes)
            tunnel      = (high_price - low_price) * TUNNEL_COEF
            price_range = high_price - low_price

            # Проверяем причины отказа по порядку
            if delta_t_s <= NO_NEW_TORG_SEC:
                reasons["deltaT < 2ч (близко к свопу)"] += 1
            elif active_torgs_count >= MAX_TORGS:
                reasons["достигнут лимит торгов (5)"] += 1
            elif price_range < spread_price * VOL_COEF:
                reasons[f"vol_coef: диапазон {price_range/spread_price:.1f} < {VOL_COEF} спредов"] += 1
            else:
                # Проверяем сигнал
                signal = None
                if bid >= high_price:
                    signal = "SELL"
                elif ask <= low_price:
                    signal = "BUY"

                if signal is None:
                    reasons["нет сигнала (цена внутри диапазона)"] += 1
                else:
                    reasons["сигнал есть, но не уникальный тоннель"] += 1
                    # (упрощение: раз торгов мало, уникальность почти всегда проходит)

    print(f"Всего 5-минутных циклов анализа: {total_analysis_cycles:,}")
    print(f"\nПричины, по которым торг НЕ открывался:\n")

    total = sum(reasons.values())
    for reason, count in sorted(reasons.items(), key=lambda x: -x[1]):
        pct = count / total_analysis_cycles * 100
        print(f"  {pct:5.1f}%  ({count:6,} раз)  {reason}")

    # Дополнительно: распределение диапазонов в спредах
    print(f"\n── Распределение диапазона (high-low) в спредах ──")
    ranges_in_spreads = []
    price_buf2 = deque()
    swap_time2 = next_swap(df["dt"].iloc[0])
    last_analysis_time2 = None

    for i, row in df.iterrows():
        now          = row["dt"]
        close        = row["CLOSE"]
        spread_price = row["SPREAD"] * POINT

        if now >= swap_time2:
            swap_time2 = next_swap(now)

        delta_t_s2     = (swap_time2 - now).total_seconds()
        analys_t_s2    = delta_t_s2 / 0.63
        analysis_start2 = swap_time2 - timedelta(seconds=analys_t_s2)

        price_buf2.append((now, close, spread_price))
        while price_buf2 and price_buf2[0][0] < analysis_start2:
            price_buf2.popleft()

        if last_analysis_time2 is None or (now - last_analysis_time2).total_seconds() >= 300:
            last_analysis_time2 = now
            if len(price_buf2) >= 2:
                closes2     = [p[1] for p in price_buf2]
                price_range = max(closes2) - min(closes2)
                avg_spread  = sum(p[2] for p in price_buf2) / len(price_buf2)
                if avg_spread > 0:
                    ranges_in_spreads.append(price_range / avg_spread)

    if ranges_in_spreads:
        import statistics
        rs = sorted(ranges_in_spreads)
        n  = len(rs)
        pcts = [10, 25, 50, 75, 90, 95, 99]
        print(f"  Медиана:  {statistics.median(rs):.1f} спредов")
        print(f"  Среднее:  {sum(rs)/n:.1f} спредов")
        for p in pcts:
            idx = int(p / 100 * n)
            print(f"  p{p:2d}:      {rs[min(idx, n-1)]:.1f} спредов")
        below_50 = sum(1 for r in rs if r < VOL_COEF) / n * 100
        print(f"\n  Ниже vol_coef={VOL_COEF}: {below_50:.1f}% циклов")


if __name__ == "__main__":
    import sys
    start = sys.argv[1] if len(sys.argv) > 1 else "2024-01-01"
    end   = sys.argv[2] if len(sys.argv) > 2 else "2024-12-31"
    run_diagnose(start, end)
