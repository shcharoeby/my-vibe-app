"""
Прогон топ-10 комбинаций (из 5-летнего теста) на 10 годах данных
"""
import multiprocessing as mp
from datetime import timedelta

import pandas as pd
import grid_search as gs

CSV_PATH = gs.CSV_PATH
YEARS    = 10
TOP_N    = 10

# Топ-10 из 5-летнего прогона (отсортированы по % год)
TOP10_COMBOS = [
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
]

if __name__ == "__main__":
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")

    last_dt  = df["dt"].iloc[-1]
    start_dt = last_dt - timedelta(days=YEARS * 365)
    df = df[df["dt"] >= start_dt].reset_index(drop=True)
    print(f"Период: {df['dt'].iloc[0]} → {df['dt'].iloc[-1]}  ({len(df):,} свечей)")

    all_rows = [
        (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * gs.POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * gs.POINT)
        for r in df.itertuples()
    ]

    print(f"Комбинаций: {len(TOP10_COMBOS)}  |  CPU: {min(mp.cpu_count(), 6)}\n")

    gs._rows = all_rows

    with mp.Pool(processes=min(mp.cpu_count(), 6)) as pool:
        results = list(pool.imap(gs.run_one, TOP10_COMBOS))

    results.sort(key=lambda x: x["annual_pct"], reverse=True)

    print(f"{'#':>3} {'vol':>4} {'tunnel':>7} {'steps':>6} {'martin':>7} | "
          f"{'торгов':>7} {'провал':>7} | {'P&L':>12} {'капитал':>13} {'% год':>9}")
    print("─" * 87)
    for i, r in enumerate(results, 1):
        print(f"{i:>3} {r['vol_coef']:>4} {r['tunnel_coef']:>7.2f} {r['max_steps']:>6} "
              f"{r['martin_coef']:>7.1f} | {r['n_torgs']:>7} {r['n_failed']:>7} | "
              f"{r['profit']:>+12.2f} {r['work_amount']:>13,.2f} {r['annual_pct']:>+9.1f}%")
    print("─" * 87)
