"""
run.py — универсальный запуск бэктеста по файлу с комбинациями.

Формат файла комбинаций (CSV):
    vol_coef,tunnel_coef,max_steps,martin_coef
    5,0.80,5,1.5
    6,0.80,5,1.5

Примеры:
    python run.py --combos top18.csv --years 20
    python run.py --combos top18.csv --start 2010-01-01 --end 2026-01-01 --yearly
    python run.py --combos top18.csv --years 5 --milky 0.15 --max-torgs 3 --output results.csv
"""
import argparse
import multiprocessing as mp
import os
from datetime import datetime

import pandas as pd

import engine as eg


def parse_args():
    p = argparse.ArgumentParser(
        description="Запуск бэктеста по файлу комбинаций",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    # Входные данные
    p.add_argument("--combos",  required=True, help="CSV с комбинациями параметров")
    p.add_argument("--csv",     default=eg.CSV_PATH, help="Путь к историческим данным")

    # Период (взаимоисключающие)
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument("--years", type=int, help="Последние N лет от конца данных")
    grp.add_argument("--start", metavar="YYYY-MM-DD", help="Начало периода (требует --end)")
    p.add_argument("--end",   metavar="YYYY-MM-DD", default=None, help="Конец периода (с --start)")

    # Вывод
    p.add_argument("--yearly",  action="store_true", help="Показать %% по каждому году")
    p.add_argument("--top",     type=int, default=0,  help="Показать только топ-N (0 = все)")
    p.add_argument("--output",  default=None,          help="Файл результатов (авто: results/run_TS.csv)")
    p.add_argument("--milky-analysis", action="store_true",
                   help="Показать анализ логики снятия профита")

    # Параметры стратегии
    s = p.add_argument_group("параметры стратегии")
    s.add_argument("--milky",           type=float, default=0.1,     help="Порог входа в pk-режим")
    s.add_argument("--max-torgs",       type=int,   default=4,       help="Макс. одновременных торгов")
    s.add_argument("--no-new-torg",     type=int,   default=7200,    help="Секунд до свопа без новых торгов")
    s.add_argument("--start-diffcoef",  type=int,   default=3,       help="Мин. дистанция между тоннелями (спредов)")
    s.add_argument("--contract-size",   type=int,   default=100_000, help="Размер контракта")
    s.add_argument("--trend-coef",      type=float, default=1.0,     help="Порог тренда для входа по тренду (1.0 = всегда против)")
    s.add_argument("--workers",         type=int,   default=0,       help="Число CPU (0 = авто)")

    return p.parse_args()


def filter_rows(all_rows, args):
    """Обрезает данные по периоду из аргументов."""
    if args.years:
        last_ts  = all_rows[-1][0]
        start_ts = last_ts - args.years * 365 * 86400
        return [r for r in all_rows if r[0] >= start_ts]

    epoch    = eg._EPOCH
    start_dt = datetime.strptime(args.start, "%Y-%m-%d")
    start_ts = int((start_dt - epoch).total_seconds())
    rows = [r for r in all_rows if r[0] >= start_ts]

    if args.end:
        end_dt = datetime.strptime(args.end, "%Y-%m-%d")
        end_ts = int((end_dt - epoch).total_seconds())
        rows   = [r for r in rows if r[0] <= end_ts]

    return rows


def print_results(results, args, all_years):
    yr_hdr = ("  " + "  ".join(f"'{str(y)[2:]:>4}" for y in all_years)) if args.yearly else ""
    W = 72 + len(yr_hdr)

    print("=" * W)
    head = (f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | "
            f"{'торгов':>7} {'провал':>7} | "
            f"{'P&L':>10} {'капитал':>10} {'%год':>6}")
    print(head + ("  ||" + yr_hdr if args.yearly else ""))
    print("-" * W)

    for i, r in enumerate(results, 1):
        wa   = r['work_amount']
        base = (f"{i:>3} {r['vol_coef']:>3} {r['tunnel_coef']:>5.2f} "
                f"{r['max_steps']:>3} {r['martin_coef']:>4.1f} | "
                f"{r['n_torgs']:>7} {r['n_failed']:>7} | "
                f"{r['profit']:>+10.0f} {wa:>10,.0f} "
                f"{r['annual_pct']:>+5.1f}%")
        if args.yearly:
            yp = r['year_profits']
            cols = "  " + "  ".join(
                f"{yp.get(y, 0.0) / wa * 100:>+5.1f}" if wa > 0 else "  н/д"
                for y in all_years
            )
            print(base + "  ||" + cols)
        else:
            print(base)

    print("=" * W)


def print_milky(results):
    print("\n── Анализ логики снятия профита (milky) ──")
    print(f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | "
          f"{'pk-вход':>8} {'лучше%':>7} | "
          f"{'простой P&L':>13} {'реальный P&L':>13} {'эффект':>10}")
    print("─" * 78)
    for i, r in enumerate(results, 1):
        pk  = r['n_pk_entered']
        pct = r['n_pk_better'] / pk * 100 if pk > 0 else 0.0
        eff = r['pk_actual_profit'] - r['pk_simple_profit']
        print(f"{i:>3} {r['vol_coef']:>3} {r['tunnel_coef']:>5.2f} "
              f"{r['max_steps']:>3} {r['martin_coef']:>4.1f} | "
              f"{pk:>8} {pct:>6.1f}% | "
              f"{r['pk_simple_profit']:>+13,.0f} {r['pk_actual_profit']:>+13,.0f} "
              f"{eff:>+10,.0f}")
    print("  эффект = реальный − простой (>0 означает что логика помогает)")


def main():
    args = parse_args()

    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    date_str = ts[:8]
    os.makedirs("results", exist_ok=True)
    os.makedirs("logs",    exist_ok=True)
    if args.output is None:
        args.output = f"results/run_{ts}.csv"

    # Загружаем комбинации
    combos_df = pd.read_csv(args.combos)
    if 'trend_coef' not in combos_df.columns:
        combos_df['trend_coef'] = args.trend_coef
    combos = list(combos_df[['vol_coef', 'tunnel_coef', 'max_steps',
                              'martin_coef', 'trend_coef']].itertuples(index=False, name=None))
    print(f"Комбинаций: {len(combos)}")

    # Загружаем данные
    print(f"Загружаем CSV...")
    all_rows = eg.load_csv(args.csv)

    # Фильтруем по периоду
    rows = filter_rows(all_rows, args)
    if not rows:
        print("Нет данных за указанный период.")
        return

    dt_start = datetime.utcfromtimestamp(rows[0][0])
    dt_end   = datetime.utcfromtimestamp(rows[-1][0])
    print(f"Период: {dt_start.date()} → {dt_end.date()}  ({len(rows):,} свечей)\n")

    # Устанавливаем глобалы для воркеров (до создания Pool — fork наследует)
    eg._rows   = rows
    eg._kwargs = {
        'milky':           args.milky,
        'max_torgs':       args.max_torgs,
        'no_new_torg_sec': args.no_new_torg,
        'start_diffcoef':  args.start_diffcoef,
        'contract_size':   args.contract_size,
    }

    ncpu = args.workers or min(mp.cpu_count(), 6)
    with mp.Pool(processes=ncpu) as pool:
        results = list(pool.imap(eg.run_one, combos))

    # Сортируем и обрезаем
    results.sort(key=lambda r: r['annual_pct'], reverse=True)
    if args.top:
        results = results[:args.top]

    all_years = sorted({y for r in results for y in r['year_profits']})

    print_results(results, args, all_years)

    if args.milky_analysis:
        print_milky(results)

    # Сохранение
    out = []
    for r in results:
        row = {k: v for k, v in r.items() if k != 'year_profits'}
        if args.yearly:
            wa = r['work_amount']
            for y in all_years:
                row[str(y)] = (
                    round(r['year_profits'].get(y, 0.0) / wa * 100, 1)
                    if wa > 0 else 0.0
                )
        out.append(row)
    pd.DataFrame(out).to_csv(args.output, index=False)
    print(f"\nРезультаты сохранены: {args.output}")
    with open(f"logs/{date_str}.log", "a") as lf:
        lf.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] run"
                 f"  combos={len(combos)}  period={dt_start.date()}→{dt_end.date()}"
                 f"  → {args.output}\n")


if __name__ == "__main__":
    main()
