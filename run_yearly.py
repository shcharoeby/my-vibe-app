"""
Год-за-годом бэктест 18 комбинаций.
  - CSV загружается один раз в pandas
  - Каждый год обрабатывается отдельно (18 комбинаций параллельно)
  - После каждого года — таблица результатов + накопленный итог
  - В конце — сводная таблица за весь период

Примечание: открытые позиции принудительно закрываются на конец каждого года,
поэтому результаты могут незначительно отличаться от непрерывного 20-летнего прогона.
"""
import multiprocessing as mp
from datetime import datetime

import pandas as pd
import grid_search as gs

CSV_PATH = gs.CSV_PATH
NCPU     = min(mp.cpu_count(), 6)

TOP18 = [
    (5, 0.80, 5, 1.5),
    (6, 0.80, 5, 1.5),
    (8, 0.80, 5, 1.5),
    (7, 0.80, 5, 1.5),
    (3, 0.80, 5, 1.5),
    (4, 0.80, 5, 1.5),
    (9, 0.70, 5, 1.5),
    (8, 0.70, 5, 1.5),
    (5, 0.70, 5, 1.5),
    (7, 0.70, 5, 1.5),
    (6, 0.70, 5, 1.5),
    (4, 0.70, 5, 1.5),
    (6, 0.90, 5, 1.6),
    (4, 0.90, 5, 1.6),
    (3, 0.90, 5, 1.6),
    (5, 0.90, 5, 1.6),
    (7, 0.60, 5, 1.3),
    (6, 0.60, 5, 1.3),
]
N = len(TOP18)


def _annual_pct(profit, work_amount, days):
    if work_amount > 0 and days > 0:
        return round(profit / work_amount * 365 / days * 100, 1)
    return 0.0


if __name__ == "__main__":
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df["year"] = df["dt"].dt.year

    years = sorted(df["year"].unique())
    print(f"Данные: {df['dt'].iloc[0].date()} → {df['dt'].iloc[-1].date()}"
          f"  ({len(df):,} свечей)  |  лет: {len(years)}\n")

    # Накопительные структуры
    cum_profit    = [0.0] * N          # суммарный P&L каждой комбинации
    cum_worst     = [0.0] * N          # наихудший worst_loss (отриц.) за всё время
    cum_days      = 0                  # суммарное кол-во дней
    year_pct_map  = {i: {} for i in range(N)}  # {combo_idx: {year: pct}}

    HDR = (f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | "
           f"{'торгов':>7} {'провал':>7} | {'P&L':>10} {'кап':>10} {'%год':>7}")
    SEP = "─" * len(HDR)
    BAR = "═" * len(HDR)

    for year in years:
        df_y = df[df["year"] == year]
        n_bars = len(df_y)
        if n_bars < 500:
            print(f"  Пропускаем {year} — мало данных ({n_bars} свечей)")
            continue

        # Конвертируем только текущий год
        rows_y = [
            (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * gs.POINT,
             r.CLOSE, r.CLOSE + r.SPREAD * gs.POINT)
            for r in df_y.itertuples()
        ]
        days_y = max((rows_y[-1][0] - rows_y[0][0]).total_seconds() / 86400, 1)
        cum_days += days_y

        # Параллельный прогон 18 комбинаций
        gs._rows = rows_y
        with mp.Pool(processes=NCPU) as pool:
            results = list(pool.imap(gs.run_one, TOP18))

        # Обновляем накопительные данные
        for i, r in enumerate(results):
            cum_profit[i] += r["profit"]
            wl = -(r["work_amount"] / gs.MAX_TORGS) if r["work_amount"] > 0 else 0.0
            if wl < cum_worst[i]:
                cum_worst[i] = wl
            year_pct_map[i][year] = r["annual_pct"]

        # ── Таблица за год ────────────────────────────────────────────────
        print(BAR)
        print(f"  {year}  |  {df_y['dt'].iloc[0].date()} → {df_y['dt'].iloc[-1].date()}"
              f"  |  {n_bars:,} свечей  |  {days_y:.0f} дней")
        print(HDR)
        print(SEP)
        for i, r in enumerate(results, 1):
            pct_str = f"{r['annual_pct']:>+6.1f}%" if r['work_amount'] > 0 else "  н/д  "
            print(f"{i:>3} {r['vol_coef']:>3} {r['tunnel_coef']:>5.2f} "
                  f"{r['max_steps']:>3} {r['martin_coef']:>4.1f} | "
                  f"{r['n_torgs']:>7} {r['n_failed']:>7} | "
                  f"{r['profit']:>+10.0f} {r['work_amount']:>10,.0f} {pct_str}")

        # ── Накопленный итог после этого года ────────────────────────────
        print(SEP)
        best_i  = max(range(N), key=lambda i: cum_profit[i])
        worst_i = min(range(N), key=lambda i: cum_profit[i])
        print(f"  Накоплено после {year}:"
              f"  лучший #{best_i+1} P&L={cum_profit[best_i]:>+10,.0f}"
              f"  |  худший #{worst_i+1} P&L={cum_profit[worst_i]:>+10,.0f}")

    # ── Итоговая сводная таблица ──────────────────────────────────────────
    print("\n\n" + "=" * 100)
    print("ИТОГ ЗА ВЕСЬ ПЕРИОД")
    print("=" * 100)
    print(f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | "
          f"{'P&L':>12} {'капитал':>12} {'%год':>8} | "
          + "  ".join(f"'{str(y)[2:]:>4}" for y in years))
    print("-" * 100)

    # Сортируем по суммарному P&L
    order = sorted(range(N), key=lambda i: cum_profit[i], reverse=True)

    for i in order:
        vol, tun, stp, mrt = TOP18[i]
        wa  = abs(cum_worst[i]) * gs.MAX_TORGS
        pct = _annual_pct(cum_profit[i], wa, cum_days)
        row = (f"{i+1:>3} {vol:>3} {tun:>5.2f} {stp:>3} {mrt:>4.1f} | "
               f"{cum_profit[i]:>+12,.0f} {wa:>12,.0f} {pct:>+7.1f}% | ")
        yr_cols = "  ".join(
            f"{year_pct_map[i].get(y, 0):>+5.1f}" for y in years
        )
        print(row + yr_cols)

    print("=" * 100)
