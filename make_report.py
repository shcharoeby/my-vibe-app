"""
make_report.py — HTML-отчёт топ-N комбинаций с цветовой раскраской по годам.

Использование:
    python make_report.py full_grid_all_years_analysis.csv
    python make_report.py full_grid_all_years_analysis.csv --top 100 --sort mean
"""
import argparse
import math
import pandas as pd


def pct_cell(val):
    """Возвращает <td> с цветом фона по значению %."""
    if pd.isna(val):
        return '<td class="na">—</td>'
    v = float(val)
    if v >= 100:
        bg, fg = "#1a7a1a", "#ffffff"
    elif v >= 50:
        bg, fg = "#2ea82e", "#ffffff"
    elif v >= 20:
        bg, fg = "#5dc45d", "#000000"
    elif v >= 5:
        bg, fg = "#a8e6a8", "#000000"
    elif v >= 0:
        bg, fg = "#d6f0d6", "#000000"
    elif v >= -20:
        bg, fg = "#f9d6d6", "#000000"
    elif v >= -50:
        bg, fg = "#f0a0a0", "#000000"
    elif v >= -80:
        bg, fg = "#e05555", "#ffffff"
    else:
        bg, fg = "#9e1a1a", "#ffffff"
    sign = "+" if v >= 0 else ""
    return f'<td style="background:{bg};color:{fg}">{sign}{v:.1f}%</td>'


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input", help="CSV из analyze_grid.py")
    p.add_argument("--top",    type=int,   default=100)
    p.add_argument("--sort",   default="mean", help="mean / min / pos")
    p.add_argument("--output", default=None)
    args = p.parse_args()

    df = pd.read_csv(args.input)

    combo_cols = ['vol_coef', 'tunnel_coef', 'max_steps', 'martin_coef']
    if 'trend_coef' in df.columns:
        combo_cols.append('trend_coef')
    sort_col = {'mean': 'mean_pct', 'min': 'min_pct', 'pos': 'pos_years'}.get(args.sort, 'mean_pct')
    df = df.sort_values(sort_col, ascending=False).reset_index(drop=True)

    year_cols = sorted([c for c in df.columns if str(c).isdigit()], key=int)
    top = df if args.top == 0 else df.head(args.top)

    if args.output is None:
        args.output = args.input.replace('.csv', f'_top{args.top}.html')

    # ── Цветовая легенда ──────────────────────────────────────────────────────
    legend_items = [
        ("#1a7a1a", "#fff",  "≥ 100%"),
        ("#2ea82e", "#fff",  "50–100%"),
        ("#5dc45d", "#000",  "20–50%"),
        ("#a8e6a8", "#000",  "5–20%"),
        ("#d6f0d6", "#000",  "0–5%"),
        ("#f9d6d6", "#000",  "0 – -20%"),
        ("#f0a0a0", "#000",  "-20 – -50%"),
        ("#e05555", "#fff",  "-50 – -80%"),
        ("#9e1a1a", "#fff",  "< -80%"),
    ]
    legend_html = "".join(
        f'<span style="background:{bg};color:{fg};padding:2px 8px;'
        f'border-radius:3px;margin:2px;display:inline-block;font-size:11px">{label}</span>'
        for bg, fg, label in legend_items
    )

    # ── Заголовки годов ───────────────────────────────────────────────────────
    yr_headers = "".join(
        f"<th class='yr'>'{str(y)[2:]}</th>" for y in year_cols
    )

    # ── Строки таблицы ────────────────────────────────────────────────────────
    rows_html = []
    for rank, (_, row) in enumerate(top.iterrows(), 1):
        wa         = row['max_wa']
        wa_str     = f"{wa:,.0f}"
        mean_v     = row['mean_pct']
        min_v      = row['min_pct']
        pos_v      = int(row['pos_years'])
        missed_v   = row.get('missed_pct', 0.0)
        maxmean_v  = row.get('max_mean_pct', mean_v)
        s0win_v    = row.get('step0_win_pct', float('nan'))

        mean_sign    = "+" if mean_v   >= 0 else ""
        min_sign     = "+" if min_v    >= 0 else ""
        missed_sign  = "+" if missed_v >= 0 else ""
        maxmean_sign = "+" if maxmean_v >= 0 else ""

        def color_cell_val(v):
            if v >= 20:    return "#5dc45d", "#000"
            elif v >= 5:   return "#a8e6a8", "#000"
            elif v >= 0:   return "#d6f0d6", "#000"
            elif v >= -20: return "#f9d6d6", "#000"
            else:          return "#f0a0a0", "#000"

        mean_bg,    mean_fg    = color_cell_val(mean_v)
        maxmean_bg, maxmean_fg = color_cell_val(maxmean_v)
        # missed: зелёный = невеста мешала (есть потенциал), синий = невеста помогла
        if missed_v > 5:    missed_bg, missed_fg = "#f9d6d6", "#000"
        elif missed_v < -5: missed_bg, missed_fg = "#cfe8ff", "#000"
        else:               missed_bg, missed_fg = "#2a2a3e", "#a6adc8"

        yr_cells = "".join(pct_cell(row.get(y)) for y in year_cols)

        rows_html.append(f"""
        <tr>
          <td class="rank">{rank}</td>
          <td class="param">{int(row.vol_coef)}</td>
          <td class="param">{row.tunnel_coef:.2f}</td>
          <td class="param">{int(row.max_steps)}</td>
          <td class="param">{row.martin_coef:.1f}</td>
          <td class="wa">{wa_str}</td>
          <td style="background:{mean_bg};color:{mean_fg};font-weight:bold">
            {mean_sign}{mean_v:.1f}%
          </td>
          <td style="background:{maxmean_bg};color:{maxmean_fg};font-weight:bold">
            {maxmean_sign}{maxmean_v:.1f}%
          </td>
          <td style="background:{missed_bg};color:{missed_fg}">
            {missed_sign}{missed_v:.1f}%
          </td>
          <td class="s0win">{"н/д" if pd.isna(s0win_v) else f"{s0win_v:.1f}%"}</td>
          <td class="pos">{pos_v}/{len(year_cols)}</td>
          {yr_cells}
        </tr>""")

    rows_joined = "\n".join(rows_html)

    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>Grid Search — Топ {args.top} | сортировка: {sort_col}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI', Arial, sans-serif;
    background: #1e1e2e;
    color: #cdd6f4;
    padding: 20px;
    font-size: 12px;
  }}
  h1 {{
    font-size: 18px;
    font-weight: 600;
    color: #cba6f7;
    margin-bottom: 6px;
  }}
  .subtitle {{
    color: #a6adc8;
    margin-bottom: 12px;
    font-size: 12px;
  }}
  .legend {{
    margin-bottom: 14px;
  }}
  .legend-label {{
    font-size: 11px;
    color: #a6adc8;
    margin-bottom: 4px;
  }}
  .table-wrap {{
    overflow-x: auto;
    border-radius: 8px;
    box-shadow: 0 4px 24px rgba(0,0,0,0.4);
  }}
  table {{
    border-collapse: collapse;
    white-space: nowrap;
    background: #181825;
    min-width: 100%;
  }}
  thead th {{
    background: #313244;
    color: #cba6f7;
    font-weight: 600;
    padding: 8px 6px;
    text-align: center;
    position: sticky;
    top: 0;
    z-index: 2;
    border-bottom: 2px solid #45475a;
  }}
  thead th.yr {{
    font-size: 11px;
    color: #a6adc8;
    min-width: 52px;
  }}
  tbody tr {{
    border-bottom: 1px solid #313244;
    transition: background 0.15s;
  }}
  tbody tr:hover td {{
    filter: brightness(1.15);
  }}
  tbody td {{
    padding: 5px 6px;
    text-align: center;
  }}
  td.rank {{
    color: #6c7086;
    font-size: 11px;
    width: 32px;
  }}
  td.param {{
    color: #89dceb;
    font-weight: 500;
  }}
  td.wa {{
    color: #f9e2af;
    font-size: 11px;
  }}
  td.pos {{
    color: #a6e3a1;
    font-weight: 600;
  }}
  td.s0win {{
    color: #89dceb;
    font-weight: 500;
  }}
  td.na {{
    color: #45475a;
  }}
  .sticky-col {{
    position: sticky;
    left: 0;
    background: #313244;
    z-index: 1;
  }}
  .footer {{
    margin-top: 12px;
    color: #585b70;
    font-size: 11px;
  }}
</style>
</head>
<body>
<h1>Grid Search — Топ {args.top} комбинаций</h1>
<div class="subtitle">
  Сортировка: <strong style="color:#89dceb">{sort_col}</strong> &nbsp;|&nbsp;
  Всего комбинаций: <strong>{len(df):,}</strong> &nbsp;|&nbsp;
  Годов: <strong>{len(year_cols)}</strong> ({year_cols[0]}–{year_cols[-1]}) &nbsp;|&nbsp;
  Эталонный work_amount = max(work_amount) по всем годам комбинации
</div>
<div class="legend">
  <div class="legend-label">Цветовая шкала % годовых:</div>
  {legend_html}
</div>
<div class="table-wrap">
<table>
  <thead>
    <tr>
      <th>#</th>
      <th>vol</th>
      <th>tun</th>
      <th>stp</th>
      <th>mrt</th>
      <th>max_wa ($)</th>
      <th>mean%</th>
      <th title="mean% + недополученный % (если невеста мешала)">max_mean%</th>
      <th title="(pk_simple - pk_actual) / max_wa / лет × 100">missed%</th>
      <th title="% торгов закрытых с профитом на шаге 0 (без мартингейла)">s0win%</th>
      <th>прибыл.</th>
      {yr_headers}
    </tr>
  </thead>
  <tbody>
    {rows_joined}
  </tbody>
</table>
</div>
<div class="footer">
  % годовых = profit_year / max_wa × 100 &nbsp;|&nbsp;
  max_wa = максимальный work_amount за все годы &nbsp;|&nbsp;
  missed% = (pk_simple − pk_actual) / max_wa / лет × 100 &nbsp;|&nbsp;
  <span style="color:#f9d6d6">розовый missed%</span> = невеста отнимала профит &nbsp;|&nbsp;
  <span style="color:#cfe8ff">голубой missed%</span> = невеста помогала
</div>
</body>
</html>"""

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Отчёт сохранён: {args.output}")


if __name__ == "__main__":
    main()
