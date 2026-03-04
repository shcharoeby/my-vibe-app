"""
Прогон топ-20 комбинаций из pipeline_results.csv на 5 годах данных
"""
import multiprocessing as mp
from datetime import timedelta

import pandas as pd
import grid_search as gs

CSV_PATH  = gs.CSV_PATH
YEARS     = 5
TOP_N     = 20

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

    results_df = pd.read_csv("pipeline_results.csv").sort_values("annual_pct", ascending=False)
    top20 = results_df.head(TOP_N)
    combos = [(r.vol_coef, r.tunnel_coef, r.max_steps, r.martin_coef)
              for r in top20.itertuples()]

    print(f"Комбинаций: {len(combos)}  |  CPU: {min(mp.cpu_count(), 6)}\n")

    gs._rows = all_rows

    with mp.Pool(processes=min(mp.cpu_count(), 6)) as pool:
        results = list(pool.imap(gs.run_one, combos))

    results.sort(key=lambda x: x["annual_pct"], reverse=True)

    print(f"{'#':>3} {'vol':>4} {'tunnel':>7} {'steps':>6} {'martin':>7} | "
          f"{'торгов':>7} {'провал':>7} | {'P&L':>10} {'капитал':>12} {'% год':>9}")
    print("─" * 83)
    for i, r in enumerate(results, 1):
        print(f"{i:>3} {r['vol_coef']:>4} {r['tunnel_coef']:>7.2f} {r['max_steps']:>6} "
              f"{r['martin_coef']:>7.1f} | {r['n_torgs']:>7} {r['n_failed']:>7} | "
              f"{r['profit']:>+10.2f} {r['work_amount']:>12,.2f} {r['annual_pct']:>+9.1f}%")
    print("─" * 83)
