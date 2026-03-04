"""
Multi-stage parameter search pipeline
"""
import multiprocessing as mp
from collections import deque
from datetime import timedelta
from itertools import product

import pandas as pd
import grid_search as gs

CSV_PATH = gs.CSV_PATH

STAGES = [
    {"days": 7,   "keep": 1000},
    {"days": 14,  "keep": 500},
    {"days": 28,  "keep": 200},
    {"days": 90,  "keep": 100},
    {"days": 182, "keep": 50},
    {"days": 730, "keep": None},  # финал — показываем топ-25
]


def run_one(params):
    return gs.backtest(*params)


def run_stage(combos, all_rows, last_dt, days, stage_num, total_stages):
    start_dt   = last_dt - timedelta(days=days)
    rows_slice = [(dt, c, h, l, sp, b, a) for dt, c, h, l, sp, b, a in all_rows if dt >= start_dt]
    ncpu       = min(mp.cpu_count(), 6)

    print(f"\n── Этап {stage_num}/{total_stages}: последние {days} дн. "
          f"| {len(rows_slice):,} свечей | {len(combos)} комбинаций | {ncpu} CPU")

    # Устанавливаем данные ДО создания Pool — воркеры получат через fork/CoW
    gs._rows = rows_slice

    with mp.Pool(processes=ncpu) as pool:
        results = []
        done = 0
        total = len(combos)
        for r in pool.imap_unordered(run_one, combos):
            results.append(r)
            done += 1
            if done % 100 == 0 or done == total:
                print(f"   {done}/{total}", flush=True)

    results.sort(key=lambda x: x['annual_pct'], reverse=True)
    return results


def print_table(results, title, top=None):
    rows = results[:top] if top else results
    print(f"\n{title}")
    print(f"{'vol':>4} {'tunnel':>7} {'steps':>6} {'martin':>7} │ {'торгов':>7} {'провал':>7} │"
          f" {'P&L':>10} {'капитал':>10} {'% год':>9}")
    print('─' * 76)
    for r in rows:
        print(
            f"{r['vol_coef']:>4} {r['tunnel_coef']:>7.2f} {r['max_steps']:>6} {r['martin_coef']:>7.1f} │"
            f" {r['n_torgs']:>7} {r['n_failed']:>7} │"
            f" {r['profit']:>+10.2f} {r['work_amount']:>10,.2f} {r['annual_pct']:>+9.1f}%"
        )


if __name__ == "__main__":
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df = df[df["dt"] >= "2023-01-01"].reset_index(drop=True)
    print(f"Загружено {len(df):,} строк  ({df['dt'].iloc[0]} → {df['dt'].iloc[-1]})")

    last_dt = df["dt"].iloc[-1]

    all_rows = [
        (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * gs.POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * gs.POINT)
        for r in df.itertuples()
    ]

    all_combos = list(product(gs.VOL_COEFS, gs.TUNNEL_COEFS, gs.MAX_STEPS_LIST, gs.MARTIN_COEFS))
    print(f"Всего комбинаций: {len(all_combos)}")

    combos = all_combos
    final_results = None

    for i, stage in enumerate(STAGES, 1):
        results  = run_stage(combos, all_rows, last_dt, stage["days"], i, len(STAGES))
        keep     = stage["keep"]
        is_final = keep is None

        if is_final:
            final_results = results
        else:
            top_results = results[:keep]
            combos = [(r['vol_coef'], r['tunnel_coef'], r['max_steps'], r['martin_coef'])
                      for r in top_results]
            passed = sum(1 for r in top_results if r['annual_pct'] > 0)
            print(f"   → оставляем {keep}: лучший {results[0]['annual_pct']:+.1f}%  "
                  f"худший в топе {top_results[-1]['annual_pct']:+.1f}%  "
                  f"в плюсе {passed}/{keep}")

    # ── Финальные результаты ─────────────────────────────────────────────────
    print(f"\n{'='*76}")
    print("ФИНАЛ: топ-25 по тесту за 2 года")
    print('='*76)
    print_table(final_results, f"Результаты (2 года, {STAGES[-1]['days']} дней)", top=25)
    print('='*76)

    pd.DataFrame(final_results).to_csv("pipeline_results.csv", index=False)
    print("\nВсе финальные результаты → pipeline_results.csv")
