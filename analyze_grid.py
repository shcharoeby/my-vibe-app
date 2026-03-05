"""
analyze_grid.py — постобработка результатов full_grid с эталонным work_amount.

Для каждой комбинации параметров находит максимальный work_amount по всем годам
(эталонный капитал), затем считает % годовых для каждого года через этот эталон.

Использование:
    python analyze_grid.py full_grid_all_years.csv
    python analyze_grid.py full_grid_all_years.csv --top 20 --sort mean
    python analyze_grid.py full_grid_all_years.csv --sort min --output top_stable.csv
"""
import argparse
import sys
import pandas as pd


def main():
    p = argparse.ArgumentParser(
        description="Постобработка full_grid с эталонным work_amount",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("input",  help="CSV с результатами full_grid")
    p.add_argument("--top",        type=int, default=30,  help="Топ-N комбинаций (0 = все)")
    p.add_argument("--sort",       default="mean",
                   help="Критерий сортировки: mean / min / max / pos / step0")
    p.add_argument("--year-start", type=int, default=None, help="Фильтр: начальный год включительно")
    p.add_argument("--year-end",   type=int, default=None, help="Фильтр: конечный год включительно")
    p.add_argument("--output",     default=None,           help="Куда сохранить CSV")
    args = p.parse_args()

    df = pd.read_csv(args.input)
    if args.year_start:
        df = df[df['year'] >= args.year_start]
    if args.year_end:
        df = df[df['year'] <= args.year_end]
    combo_cols = ['vol_coef', 'tunnel_coef', 'max_steps', 'martin_coef']
    if 'trend_coef' in df.columns:
        combo_cols.append('trend_coef')
    years = sorted(df['year'].unique())
    print(f"Загружено: {len(df):,} строк | комбинаций: {df.groupby(combo_cols).ngroups} | лет: {len(years)} ({years[0]}–{years[-1]})")

    # ── Эталонный work_amount ──────────────────────────────────────────────────
    max_wa = (
        df.groupby(combo_cols)['work_amount']
          .max()
          .rename('max_wa')
          .reset_index()
    )
    df = df.merge(max_wa, on=combo_cols)

    # ── % годовых для каждого года через эталонный капитал ────────────────────
    df['annual_pct'] = df.apply(
        lambda r: round(r['profit'] / r['max_wa'] * 100, 2) if r['max_wa'] > 0 else 0.0,
        axis=1,
    )

    # ── Пивот: строки = комбинации, столбцы = годы ────────────────────────────
    pivot = df.pivot_table(
        index=combo_cols,
        columns='year',
        values='annual_pct',
        aggfunc='first',
    ).reset_index()
    pivot.columns.name = None

    yr_cols = [y for y in years if y in pivot.columns]
    n_years = len(yr_cols)
    pivot['mean_pct'] = pivot[yr_cols].mean(axis=1).round(1)
    pivot['min_pct']  = pivot[yr_cols].min(axis=1).round(1)
    pivot['max_pct']  = pivot[yr_cols].max(axis=1).round(1)
    pivot['pos_years'] = (pivot[yr_cols] > 0).sum(axis=1)
    pivot = pivot.merge(max_wa, on=combo_cols)

    # ── step0_win_pct (суммарное по всем годам) ───────────────────────────────
    if 'n_s0_win' in df.columns and 'n_torgs' in df.columns:
        s0 = (
            df.groupby(combo_cols)[['n_s0_win', 'n_torgs']]
              .sum()
              .reset_index()
        )
        s0['step0_win_pct'] = (s0['n_s0_win'] / s0['n_torgs'] * 100).round(1)
        pivot = pivot.merge(s0[combo_cols + ['step0_win_pct']], on=combo_cols)
    else:
        pivot['step0_win_pct'] = float('nan')

    # ── Эффект "избирательной невесты" ────────────────────────────────────────
    # missed = pk_simple - pk_actual (>0 значит невеста отняла профит)
    pk = (
        df.groupby(combo_cols)[['pk_simple_profit', 'pk_actual_profit']]
          .sum()
          .reset_index()
    )
    pk['missed_sum'] = pk['pk_simple_profit'] - pk['pk_actual_profit']
    pivot = pivot.merge(pk[combo_cols + ['missed_sum']], on=combo_cols)
    # % годовых недополученного профита (может быть отрицательным — тогда невеста помогла)
    pivot['missed_pct'] = (pivot['missed_sum'] / pivot['max_wa'] / n_years * 100).round(1)
    # Максимальный потенциал = mean_pct + недополученное (только если >0)
    pivot['max_mean_pct'] = (pivot['mean_pct'] + pivot['missed_pct'].clip(lower=0)).round(1)

    # ── Сортировка ────────────────────────────────────────────────────────────
    sort_col = {
        'mean':  'mean_pct',
        'min':   'min_pct',
        'max':   'max_pct',
        'pos':   'pos_years',
        'step0': 'step0_win_pct',
    }.get(args.sort, 'mean_pct')
    pivot = pivot.sort_values(sort_col, ascending=False).reset_index(drop=True)

    top_df = pivot.head(args.top) if args.top else pivot

    # ── Вывод на экран ────────────────────────────────────────────────────────
    yr_header = "  ".join(f"'{str(y)[2:]:>5}" for y in yr_cols)
    header = (
        f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} "
        f"{'max_wa':>10} {'mean%':>7} {'max%':>7} {'missed%':>8} {'s0win%':>7} {'pos':>4}  ||  {yr_header}"
    )
    sep = "=" * len(header)
    print(sep)
    print(header)
    print("-" * len(header))

    for rank, (_, row) in enumerate(top_df.iterrows(), 1):
        yr_vals = "  ".join(
            f"{row.get(y, float('nan')):>+6.1f}" if not pd.isna(row.get(y, float('nan'))) else "   н/д"
            for y in yr_cols
        )
        missed_str = f"{row.missed_pct:>+6.1f}%" if row.missed_pct >= 0 else f"{row.missed_pct:>+6.1f}%"
        s0_str = f"{row.step0_win_pct:>5.1f}%" if not pd.isna(row.step0_win_pct) else "   н/д"
        line = (
            f"{rank:>3} {int(row.vol_coef):>3} {row.tunnel_coef:>5.2f} "
            f"{int(row.max_steps):>3} {row.martin_coef:>4.1f} "
            f"{row.max_wa:>10,.0f} {row.mean_pct:>+6.1f}% {row.max_mean_pct:>+6.1f}% "
            f"{missed_str:>8} {s0_str:>7} {int(row.pos_years):>4}  ||  {yr_vals}"
        )
        print(line)

    print(sep)
    print(f"Показано: {len(top_df)} из {len(pivot)} комбинаций | сортировка: {sort_col}")

    # ── Сохранение ────────────────────────────────────────────────────────────
    if args.output is None:
        args.output = args.input.replace('.csv', '_analysis.csv')
    pivot.to_csv(args.output, index=False)
    print(f"Полный анализ сохранён: {args.output}")


if __name__ == "__main__":
    main()
