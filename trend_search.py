"""
trend_search.py — подбор оптимального trend_coef.

Берёт топ-N комбинаций по году, прогоняет их с разными trend_coef,
сравнивает step0_win_pct и annual_pct.

Использование:
    python trend_search.py                         # топ-100 за 2025
    python trend_search.py --year 2024 --top 50
    python trend_search.py --trend 0.3,0.5,0.7,1.0
"""
import argparse
import multiprocessing as mp
from datetime import datetime

import pandas as pd

import engine as eg

_EPOCH = eg._EPOCH


def parse_args():
    p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--grid",    default="full_grid_all_years.csv", help="CSV с результатами full_grid")
    p.add_argument("--year",    type=int, default=2025,            help="Год для отбора топ-комбинаций")
    p.add_argument("--top",     type=int, default=100,             help="Сколько лучших комбинаций взять")
    p.add_argument("--trend",   default="0.3,0.4,0.5,0.6,0.7,0.8,0.9,1.0",
                   help="Значения trend_coef через запятую")
    p.add_argument("--workers", type=int, default=0,               help="Число CPU (0 = авто)")
    p.add_argument("--output",  default=None,                      help="Куда сохранить детальный CSV")
    return p.parse_args()


def main():
    args = parse_args()
    trend_coefs = [float(x) for x in args.trend.split(",")]
    ncpu = args.workers or min(mp.cpu_count(), 6)

    # ── Топ-N комбинаций за нужный год ────────────────────────────────────────
    df = pd.read_csv(args.grid)
    combo_cols = ['vol_coef', 'tunnel_coef', 'max_steps', 'martin_coef']
    df_year = df[df['year'] == args.year].copy()
    if df_year.empty:
        print(f"Нет данных за {args.year} в {args.grid}")
        return

    df_year['annual_pct'] = df_year.apply(
        lambda r: r['profit'] / r['work_amount'] * 100 if r['work_amount'] > 0 else 0.0, axis=1)
    df_year = df_year.sort_values('annual_pct', ascending=False).head(args.top)
    top_combos = [tuple(row) for row in df_year[combo_cols].itertuples(index=False, name=None)]
    print(f"Топ-{len(top_combos)} комбинаций за {args.year}  |  "
          f"trend_coef: {trend_coefs}  |  CPU: {ncpu}")
    print(f"Всего прогонов: {len(top_combos) * len(trend_coefs)}")

    # ── Загрузка данных нужного года ──────────────────────────────────────────
    print("Загружаем CSV...")
    all_rows = eg.load_csv()
    ts_start = int((datetime(args.year,     1, 1) - _EPOCH).total_seconds())
    ts_end   = int((datetime(args.year + 1, 1, 1) - _EPOCH).total_seconds())
    rows_year = [r for r in all_rows if ts_start <= r[0] < ts_end]
    print(f"Данные {args.year}: {len(rows_year):,} свечей\n")

    # ── Формируем все задачи: (vol, tun, stp, mrt, trend) ────────────────────
    tasks = [
        (vol, tun, stp, mrt, tc)
        for (vol, tun, stp, mrt) in top_combos
        for tc in trend_coefs
    ]

    eg._rows   = rows_year
    eg._kwargs = {}   # стандартные параметры стратегии

    with mp.Pool(processes=ncpu) as pool:
        results = list(pool.imap(eg.run_one, tasks, chunksize=8))

    # ── Собираем таблицу ──────────────────────────────────────────────────────
    rows_out = []
    for r in results:
        rows_out.append({
            'vol_coef':       r['vol_coef'],
            'tunnel_coef':    r['tunnel_coef'],
            'max_steps':      r['max_steps'],
            'martin_coef':    r['martin_coef'],
            'trend_coef':     r['trend_coef'],
            'annual_pct':     r['annual_pct'],
            'step0_win_pct':  r['step0_win_pct'],
            'n_torgs':        r['n_torgs'],
            'n_s0_win':       r['n_s0_win'],
            'n_failed':       r['n_failed'],
            'profit':         r['profit'],
            'work_amount':    r['work_amount'],
        })
    out_df = pd.DataFrame(rows_out)

    # ── Сводка по trend_coef ──────────────────────────────────────────────────
    summary = (
        out_df.groupby('trend_coef')
              .agg(
                  avg_step0_win_pct=('step0_win_pct', 'mean'),
                  avg_annual_pct   =('annual_pct',    'mean'),
                  avg_n_torgs      =('n_torgs',       'mean'),
                  avg_n_failed     =('n_failed',      'mean'),
              )
              .reset_index()
              .sort_values('trend_coef')
    )

    print("=" * 72)
    print(f"{'trend_coef':>10}  {'avg step0_win%':>14}  {'avg annual%':>11}  "
          f"{'avg торгов':>10}  {'avg провалов':>12}")
    print("-" * 72)
    best_tc = summary.loc[summary['avg_step0_win_pct'].idxmax(), 'trend_coef']
    for _, row in summary.iterrows():
        marker = " ◄ лучший" if row.trend_coef == best_tc else ""
        print(f"  {row.trend_coef:>8.1f}  {row.avg_step0_win_pct:>13.1f}%  "
              f"{row.avg_annual_pct:>+10.1f}%  "
              f"{row.avg_n_torgs:>10.1f}  {row.avg_n_failed:>12.2f}{marker}")
    print("=" * 72)
    print(f"\nЛучший trend_coef по step0_win_pct: {best_tc}")

    # ── Топ-10 комбинаций при лучшем trend_coef ───────────────────────────────
    best_df = (out_df[out_df['trend_coef'] == best_tc]
               .sort_values('step0_win_pct', ascending=False)
               .head(10))
    print(f"\nТоп-10 комбинаций при trend_coef={best_tc} (по step0_win_pct):")
    print(f"  {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4}  "
          f"{'step0_win%':>10}  {'annual%':>8}  {'торгов':>7}  {'провалов':>9}")
    print("  " + "─" * 60)
    for _, r in best_df.iterrows():
        print(f"  {int(r.vol_coef):>3} {r.tunnel_coef:>5.2f} {int(r.max_steps):>3} "
              f"{r.martin_coef:>4.1f}  {r.step0_win_pct:>9.1f}%  "
              f"{r.annual_pct:>+7.1f}%  {int(r.n_torgs):>7}  {r.n_failed:>9.0f}")

    # ── Сохранение ────────────────────────────────────────────────────────────
    if args.output is None:
        args.output = f"trend_search_{args.year}.csv"
    out_df.to_csv(args.output, index=False)
    print(f"\nДетальные результаты: {args.output}")


if __name__ == "__main__":
    main()
