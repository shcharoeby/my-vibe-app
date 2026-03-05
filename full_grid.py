"""
full_grid.py — полный перебор параметров, год-за-годом, с чекпоинтом.

Примеры:
    python full_grid.py
    python full_grid.py --vol 4,8,12 --tunnel 0.5,0.7,0.9 --steps 5,6 --martin 1.3,2.0
    python full_grid.py --years 20 --checkpoint my_run.csv --workers 8
    python full_grid.py --vol 4,8 --tunnel 0.5,0.8 --steps 5 --martin 1.5 --milky 0.15
"""
import argparse
import multiprocessing as mp
import os
import shutil
from datetime import datetime
from itertools import product

import pandas as pd

import engine as eg


def parse_args():
    p = argparse.ArgumentParser(
        description="Полный перебор комбинаций параметров, год-за-годом",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    # Сетка параметров
    g = p.add_argument_group("сетка параметров")
    g.add_argument("--vol",    default="4,8,12,16,20,24,28",
                   help="vol_coef через запятую")
    g.add_argument("--tunnel", default="0.4,0.5,0.6,0.7,0.8,0.9",
                   help="tunnel_coef через запятую")
    g.add_argument("--steps",  default="4,5,6,7,8,9,10,11,12",
                   help="max_steps через запятую")
    g.add_argument("--martin", default="1.3,1.5,1.7,2.0,2.3,2.5,2.7,3.0",
                   help="martin_coef через запятую")
    g.add_argument("--trend",  default="1.0",
                   help="trend_coef через запятую (1.0 = всегда против тренда)")

    # Данные и период
    p.add_argument("--csv",        default=eg.CSV_PATH,             help="Путь к историческим данным")
    p.add_argument("--years",      type=int, default=0,             help="Последние N лет (0 = все)")
    p.add_argument("--checkpoint", default=None, help="Файл чекпоинта (авто: checkpoints/full_grid_TS.csv)")
    p.add_argument("--output",     default=None, help="Файл результатов (авто: results/full_grid_TS.csv)")
    p.add_argument("--workers",    type=int, default=0,             help="Число CPU (0 = авто)")

    # Параметры стратегии
    s = p.add_argument_group("параметры стратегии")
    s.add_argument("--milky",          type=float, default=0.1)
    s.add_argument("--max-torgs",      type=int,   default=4)
    s.add_argument("--no-new-torg",    type=int,   default=7200)
    s.add_argument("--start-diffcoef", type=int,   default=3)
    s.add_argument("--contract-size",  type=int,   default=100_000)

    return p.parse_args()


def _bar(done, total, width=36):
    filled = int(width * done / total)
    return f"[{'█' * filled}{'░' * (width - filled)}] {done:>4}/{total} ({100*done//total:>3}%)"


def main():
    args = parse_args()

    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    date_str = ts[:8]
    os.makedirs("checkpoints", exist_ok=True)
    os.makedirs("results",     exist_ok=True)
    os.makedirs("logs",        exist_ok=True)
    if args.checkpoint is None:
        args.checkpoint = f"checkpoints/full_grid_{ts}.csv"
    if args.output is None:
        args.output = f"results/full_grid_{ts}.csv"

    vol_list    = [int(x)   for x in args.vol.split(",")]
    tunnel_list = [float(x) for x in args.tunnel.split(",")]
    steps_list  = [int(x)   for x in args.steps.split(",")]
    martin_list = [float(x) for x in args.martin.split(",")]
    trend_list  = [float(x) for x in args.trend.split(",")]
    all_combos  = list(product(vol_list, tunnel_list, steps_list, martin_list, trend_list))
    N           = len(all_combos)
    ncpu        = args.workers or min(mp.cpu_count(), 4)

    print(f"Комбинаций: {N}  |  CPU: {ncpu}")
    print(f"Чекпоинт: {args.checkpoint}")

    # Загружаем чекпоинт
    done_keys: set[tuple] = set()
    if os.path.exists(args.checkpoint):
        ck = pd.read_csv(args.checkpoint)
        for row in ck.itertuples():
            done_keys.add((row.year, row.vol_coef, row.tunnel_coef,
                           row.max_steps, row.martin_coef,
                           getattr(row, 'trend_coef', 1.0)))
        completed_years = sorted(ck["year"].unique())
        print(f"Чекпоинт найден: {len(ck):,} записей, лет: {completed_years}\n")
    else:
        print()

    # Загружаем данные
    print("Загружаем CSV...")
    df = pd.read_csv(args.csv, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"]   = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df["year"] = df["dt"].dt.year

    years = sorted(df["year"].unique())
    if args.years:
        years = years[-args.years:]

    print(f"Данные: {df['dt'].iloc[0].date()} → {df['dt'].iloc[-1].date()}"
          f"  ({len(df):,} свечей)  |  лет: {len(years)}\n")

    # Параметры стратегии для воркеров
    eg._kwargs = {
        'milky':           args.milky,
        'max_torgs':       args.max_torgs,
        'no_new_torg_sec': args.no_new_torg,
        'start_diffcoef':  args.start_diffcoef,
        'contract_size':   args.contract_size,
    }

    BAR = "═" * 72
    SEP = "─" * 72
    cum_profit: dict[tuple, float] = {}

    for year in years:
        df_y   = df[df["year"] == year]
        n_bars = len(df_y)

        if n_bars < 500:
            print(f"  Пропускаем {year} — мало данных ({n_bars} свечей)")
            continue

        todo = [c for c in all_combos
                if (year, c[0], c[1], c[2], c[3], c[4]) not in done_keys]

        print(BAR)
        print(f"  {year}  |  {df_y['dt'].iloc[0].date()} → {df_y['dt'].iloc[-1].date()}"
              f"  |  {n_bars:,} свечей")

        if not todo:
            print(f"  Уже в чекпоинте, пропускаем.")
            continue

        # Конвертируем строки текущего года в int-rows
        epoch = eg._EPOCH
        rows_y = [
            (int((r.dt - epoch).total_seconds()),
             r.CLOSE, r.HIGH, r.LOW, r.SPREAD * eg.POINT,
             r.CLOSE, r.CLOSE + r.SPREAD * eg.POINT)
            for r in df_y.itertuples()
        ]

        eg._rows   = rows_y
        ck_rows    = []
        results_y  = {}
        done_count = 0

        with mp.Pool(processes=ncpu) as pool:
            for r in pool.imap(eg.run_one, todo):
                done_count += 1
                c = (r['vol_coef'], r['tunnel_coef'], r['max_steps'], r['martin_coef'], r['trend_coef'])
                results_y[c] = r
                row = {
                    'year':             year,
                    'vol_coef':         r['vol_coef'],
                    'tunnel_coef':      r['tunnel_coef'],
                    'max_steps':        r['max_steps'],
                    'martin_coef':      r['martin_coef'],
                    'trend_coef':       r['trend_coef'],
                    'profit':           r['profit'],
                    'work_amount':      r['work_amount'],
                    'n_torgs':          r['n_torgs'],
                    'n_failed':         r['n_failed'],
                    'n_s0_win':         r['n_s0_win'],
                    'step0_win_pct':    r['step0_win_pct'],
                    'n_pk_entered':     r['n_pk_entered'],
                    'n_pk_better':      r['n_pk_better'],
                    'pk_simple_profit': r['pk_simple_profit'],
                    'pk_actual_profit': r['pk_actual_profit'],
                }
                for i, pct in enumerate(r['torg_pct']):
                    row[f't{i}'] = pct
                ck_rows.append(row)
                if done_count % 200 == 0 or done_count == len(todo):
                    print(f"\r  {_bar(done_count, len(todo))}", end="", flush=True)

        print()  # newline after progress bar

        # Сохраняем в чекпоинт
        write_header = not os.path.exists(args.checkpoint)
        pd.DataFrame(ck_rows).to_csv(
            args.checkpoint, mode="a", index=False, header=write_header
        )

        # Топ-10 за год
        with_wa = [(c, r) for c, r in results_y.items() if r['work_amount'] > 0]
        with_wa.sort(key=lambda x: x[1]['profit'] / x[1]['work_amount'], reverse=True)

        print(SEP)
        print(f"  Топ-10 за {year}:")
        print(f"   {'vol':>3}  {'tun':>5}  {'stp':>3}  {'mrt':>4}  {'trd':>4} | "
              f"{'торгов':>7} {'провал':>7} | {'%год':>7}")
        print("  " + "─" * 60)
        for c, r in with_wa[:10]:
            pct = r['profit'] / r['work_amount'] * 100
            print(f"   {int(c[0]):>3}  {c[1]:>5.2f}  {int(c[2]):>3}  {c[3]:>4.1f}  {c[4]:>4.1f} | "
                  f"{r['n_torgs']:>7} {r['n_failed']:>7} | {pct:>+6.1f}%")

        # Накопленный итог
        for c, r in results_y.items():
            cum_profit[c] = cum_profit.get(c, 0.0) + r['profit']

        best  = max(cum_profit, key=cum_profit.get)
        worst = min(cum_profit, key=cum_profit.get)
        print(f"\n  Накоплено после {year}:")
        print(f"    Лучший: vol={best[0]} tun={best[1]:.2f} stp={best[2]} mrt={best[3]} trd={best[4]}"
              f"   P&L={cum_profit[best]:>+12,.0f}")
        print(f"    Худший: vol={worst[0]} tun={worst[1]:.2f} stp={worst[2]} mrt={worst[3]} trd={worst[4]}"
              f"  P&L={cum_profit[worst]:>+12,.0f}")

    shutil.move(args.checkpoint, args.output)
    with open(f"logs/{date_str}.log", "a") as lf:
        lf.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] full_grid"
                 f"  combos={N}  years={len(years)}  → {args.output}\n")
    print(f"\n\nГотово. Результаты: {args.output}")


if __name__ == "__main__":
    main()
