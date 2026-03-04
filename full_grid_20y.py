"""
Полный перебор 3,024 комбинаций на 20 годах данных (год-за-годом).

Параметры:
  vol_coef    : 4, 8, 12, 16, 20, 24, 28
  tunnel_coef : 0.4, 0.5, 0.6, 0.7, 0.8, 0.9
  max_steps   : 4..12
  martin_coef : 1.3, 1.5, 1.7, 2.0, 2.3, 2.5, 2.7, 3.0

Оптимизация: время хранится как int (секунды от эпохи), все datetime-операции
заменены целочисленной арифметикой — ускорение ~5-8x по сравнению с наивным вариантом.

Чекпоинт: результаты сохраняются после каждого года. Если скрипт прерван —
при повторном запуске он продолжит с непосчитанных лет.
"""
import multiprocessing as mp
import os
from collections import deque
from itertools import product

import pandas as pd

# ── Константы стратегии ───────────────────────────────────────────────────────
CSV_PATH        = "/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv"
POINT           = 0.00001
START_DIFFCOEF  = 3
MAX_TORGS       = 5
MILKY1          = 1.0 + 0.1        # 1 + MILKY
NO_NEW_TORG_S   = 2 * 3600         # 7200 сек
CONTRACT_SIZE   = 100_000
INV_063         = 1.0 / 0.63       # ~1.5873
COEF_037        = 0.37

CHECKPOINT  = "full_grid_20y_checkpoint.csv"
RESULT_FILE = "full_grid_20y_results.csv"
NCPU        = mp.cpu_count()

VOL_COEFS    = [4, 8, 12, 16, 20, 24, 28]
TUNNEL_COEFS = [0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
MAX_STEPS    = list(range(4, 13))   # 4..12
MARTIN_COEFS = [1.3, 1.5, 1.7, 2.0, 2.3, 2.5, 2.7, 3.0]

ALL_COMBOS = list(product(VOL_COEFS, TUNNEL_COEFS, MAX_STEPS, MARTIN_COEFS))
N = len(ALL_COMBOS)

# Глобальный буфер (int-timestamp) — копируется в воркеры через fork
_int_rows = None   # list of (ts:int, close, hi, lo, spread_p, bid, ask)


# ── Оптимизированный backtest (целочисленные timestamp'ы) ─────────────────────
def backtest_int(vol_coef, tunnel_coef, max_steps, martin_coef):
    rows        = _int_rows
    price_buf   = deque()
    active_torgs = []

    ts0      = rows[0][0]
    swap_ts  = (ts0 // 86400 + 1) * 86400   # следующая полночь
    last_anal = -1
    total_pnl = 0.0
    n_torgs   = 0
    n_failed  = 0
    worst_loss       = 0.0
    n_pk_entered     = 0
    n_pk_better      = 0
    pk_simple_profit = 0.0
    pk_actual_profit = 0.0

    for ts, close, hi, lo, spread_p, bid, ask in rows:

        if ts >= swap_ts:
            swap_ts = (ts // 86400 + 1) * 86400

        delta_t    = swap_ts - ts
        anal_start = swap_ts - int(delta_t * INV_063)

        price_buf.append((ts, close))
        while price_buf and price_buf[0][0] < anal_start:
            price_buf.popleft()

        # ── Каждые 5 минут ────────────────────────────────────────────────
        if last_anal < 0 or ts - last_anal >= 300:
            last_anal = ts

            if len(price_buf) >= 2:
                closes  = [p[1] for p in price_buf]
                hi_p    = max(closes)
                lo_p    = min(closes)
                prange  = hi_p - lo_p
                tunnel  = prange * tunnel_coef

                if (len(active_torgs) < MAX_TORGS
                        and delta_t > NO_NEW_TORG_S
                        and prange >= spread_p * vol_coef):

                    sig = None
                    if bid >= hi_p:   sig = "S"
                    elif ask <= lo_p: sig = "B"

                    if sig:
                        center = (hi_p + lo_p) * 0.5
                        unique = all(
                            abs(center - t[1]) >= spread_p * START_DIFFCOEF
                            or abs(tunnel - t[2]) >= spread_p * START_DIFFCOEF
                            for t in active_torgs
                        )
                        if unique:
                            ep = ask if sig == "B" else bid
                            active_torgs.append([
                                {'s': 0, 't': sig, 'v': 0.1, 'ep': ep,
                                 'pk': False, 'bp': 0.0, 'oe': -1},
                                center, tunnel, 0.0
                            ])
                            n_torgs += 1

        # ── Каждую минуту: управление сделками ────────────────────────────
        to_close = []
        for torg in active_torgs:
            d  = torg[0]
            tn = torg[2]

            if d['t'] == "B":
                cp    = bid
                pdist = bid - d['ep']
                sh    = lo <= d['ep'] - tn
                sp    = d['ep'] - tn
                dir_  = 1
            else:
                cp    = ask
                pdist = d['ep'] - ask
                sh    = hi >= d['ep'] + tn - spread_p   # ask HIGH >= ep+tn
                sp    = d['ep'] + tn + spread_p          # exit at ask
                dir_  = -1

            if not sh:
                if not d['pk']:
                    if pdist >= tn * MILKY1:
                        d['pk'] = True
                        d['bp'] = cp
                        d['oe'] = ts + int(delta_t * COEF_037)
                        d['pk_simple_pr'] = pdist * d['v'] * CONTRACT_SIZE
                        n_pk_entered     += 1
                        pk_simple_profit += d['pk_simple_pr']
                else:
                    if pdist <= tn:
                        pr = dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE
                        total_pnl += pr
                        torg[3]   += pr
                        pk_actual_profit += pr
                        if pr > d['pk_simple_pr']:
                            n_pk_better += 1
                        to_close.append(torg)
                        continue
                    if ts < d['oe']:
                        if dir_ == 1:
                            if cp > d['bp']: d['bp'] = cp
                        else:
                            if cp < d['bp']: d['bp'] = cp
                    else:
                        if (dir_ == 1 and cp > d['bp']) or (dir_ == -1 and cp < d['bp']):
                            pr = dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE
                            total_pnl += pr
                            torg[3]   += pr
                            pk_actual_profit += pr
                            if pr > d['pk_simple_pr']:
                                n_pk_better += 1
                            to_close.append(torg)
                            continue

            if sh:
                pr = dir_ * (sp - d['ep']) * d['v'] * CONTRACT_SIZE
                total_pnl += pr
                torg[3]   += pr

                if d['s'] < max_steps - 1:
                    ns  = d['s'] + 1
                    nt  = "S" if d['t'] == "B" else "B"
                    nep = ask if nt == "B" else bid
                    torg[2] = torg[2] * 2 / martin_coef
                    torg[0] = {'s': ns, 't': nt, 'v': 0.1 * (2 ** ns),
                               'ep': nep, 'pk': False, 'bp': 0.0, 'oe': -1}
                else:
                    n_failed += 1
                    if torg[3] < worst_loss:
                        worst_loss = torg[3]
                    to_close.append(torg)

        for t in to_close:
            active_torgs.remove(t)

    # Закрыть оставшиеся по последней цене
    for torg in active_torgs:
        d    = torg[0]
        cp   = bid if d['t'] == "B" else ask
        dir_ = 1   if d['t'] == "B" else -1
        total_pnl += dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE

    work_amount = abs(worst_loss) * MAX_TORGS if worst_loss < 0 else 0.0
    days        = max((rows[-1][0] - rows[0][0]) / 86400.0, 1.0)
    annual_pct  = (total_pnl / work_amount * 365.0 / days * 100) if work_amount > 0 else 0.0

    return {
        'vol_coef':         vol_coef,
        'tunnel_coef':      tunnel_coef,
        'max_steps':        max_steps,
        'martin_coef':      martin_coef,
        'n_torgs':          n_torgs,
        'n_failed':         n_failed,
        'profit':           round(total_pnl, 2),
        'work_amount':      round(work_amount, 2),
        'annual_pct':       round(annual_pct, 2),
        'n_pk_entered':     n_pk_entered,
        'n_pk_better':      n_pk_better,
        'pk_simple_profit': round(pk_simple_profit, 2),
        'pk_actual_profit': round(pk_actual_profit, 2),
    }


def _run_indexed(args):
    idx, params = args
    return idx, backtest_int(*params)


def _progress_bar(done, total, width=36):
    filled = done * width // max(total, 1)
    return f"[{'█'*filled}{'░'*(width-filled)}] {done:>4}/{total} ({done*100//max(total,1):>2}%)"


# ── Основная программа ────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"Комбинаций: {N}  |  CPU: {NCPU}")
    print(f"Чекпоинт: {CHECKPOINT}\n")

    # Загружаем CSV
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"]   = pd.to_datetime(df["DATE"] + " " + df["TIME"],
                                format="%Y.%m.%d %H:%M:%S")
    df["year"] = df["dt"].dt.year
    all_years  = sorted(df["year"].unique())
    print(f"Данные: {df['dt'].iloc[0].date()} → {df['dt'].iloc[-1].date()}"
          f"  ({len(df):,} свечей)  |  лет: {len(all_years)}\n")

    # ── Чекпоинт ─────────────────────────────────────────────────────────────
    done_years: set = set()
    ckpt_data: dict = {}     # {year: list of N dicts}

    if os.path.exists(CHECKPOINT):
        print(f"Найден чекпоинт, загружаем...")
        ck_df = pd.read_csv(CHECKPOINT)
        for year, grp in ck_df.groupby("year"):
            year = int(year)
            recs = grp.sort_values("combo_idx").to_dict("records")
            if len(recs) == N:
                ckpt_data[year] = recs
                done_years.add(year)
        print(f"  Уже посчитано лет: {sorted(done_years)}\n")

    # ── Накопительные данные ──────────────────────────────────────────────────
    cum_profit   = [0.0] * N
    cum_worst_wa = [0.0] * N   # max work_amount за все годы
    cum_days     = 0.0
    year_profit  = {i: {} for i in range(N)}   # {combo_idx: {year: raw_profit}}

    for year, recs in ckpt_data.items():
        df_y   = df[df["year"] == year]
        days_y = max((df_y["dt"].iloc[-1] - df_y["dt"].iloc[0]).total_seconds() / 86400, 1)
        cum_days += days_y
        for rec in recs:
            i = int(rec["combo_idx"])
            cum_profit[i]   += rec["profit"]
            cum_worst_wa[i]  = max(cum_worst_wa[i], rec["work_amount"])
            year_profit[i][year] = rec["profit"]

    # ── Эпоха для int-timestamp: первая полночь в данных ─────────────────────
    from datetime import datetime
    epoch_dt = df["dt"].iloc[0].replace(hour=0, minute=0, second=0, microsecond=0)

    # ── Основной цикл по годам ────────────────────────────────────────────────
    for year in all_years:
        if year in done_years:
            print(f"  {year}: пропускаем (уже в чекпоинте)")
            continue

        df_y   = df[df["year"] == year]
        n_bars = len(df_y)
        if n_bars < 500:
            print(f"  {year}: пропускаем (мало данных: {n_bars} свечей)")
            continue

        # Конвертируем datetime → int-секунды от epoch_dt
        rows_y = [
            (int((r.dt - epoch_dt).total_seconds()),
             r.CLOSE, r.HIGH, r.LOW,
             r.SPREAD * POINT,
             r.CLOSE,
             r.CLOSE + r.SPREAD * POINT)
            for r in df_y.itertuples()
        ]
        days_y = max((rows_y[-1][0] - rows_y[0][0]) / 86400.0, 1.0)
        cum_days += days_y

        # ── Параллельный прогон ───────────────────────────────────────────────
        print(f"\n{'═'*72}")
        print(f"  {year}  |  {df_y['dt'].iloc[0].date()} → {df_y['dt'].iloc[-1].date()}"
              f"  |  {n_bars:,} свечей")
        print(f"{'─'*72}")

        _int_rows      = rows_y  # noqa: F841 — читается воркерами через fork
        indexed_combos = [(i, c) for i, c in enumerate(ALL_COMBOS)]
        year_results   = [None] * N
        done_count     = 0

        with mp.Pool(processes=NCPU) as pool:
            for idx, r in pool.imap_unordered(_run_indexed, indexed_combos, chunksize=16):
                year_results[idx] = r
                done_count += 1
                if done_count % 200 == 0 or done_count == N:
                    print(f"\r  {_progress_bar(done_count, N)}", end="", flush=True)

        print()  # newline

        # ── Обновляем накопительные данные и чекпоинт ────────────────────────
        ck_rows = []
        for i, r in enumerate(year_results):
            cum_profit[i]   += r["profit"]
            cum_worst_wa[i]  = max(cum_worst_wa[i], r["work_amount"])
            year_profit[i][year] = r["profit"]
            ck_rows.append({
                "year": year, "combo_idx": i,
                "vol_coef": ALL_COMBOS[i][0], "tunnel_coef": ALL_COMBOS[i][1],
                "max_steps": ALL_COMBOS[i][2], "martin_coef": ALL_COMBOS[i][3],
                "profit":      r["profit"],
                "work_amount": r["work_amount"],
                "n_torgs":     r["n_torgs"],
                "n_failed":    r["n_failed"],
            })

        write_header = not os.path.exists(CHECKPOINT)
        pd.DataFrame(ck_rows).to_csv(CHECKPOINT, mode="a", index=False, header=write_header)

        # ── Топ-10 за этот год ────────────────────────────────────────────────
        sorted_year = sorted(range(N),
                             key=lambda i: year_results[i]["annual_pct"],
                             reverse=True)
        print(f"\n  Топ-10 за {year}:")
        print(f"  {'vol':>4} {'tun':>5} {'stp':>4} {'mrt':>4} | "
              f"{'торгов':>7} {'провал':>7} | {'%год':>8}")
        print(f"  {'─'*52}")
        for i in sorted_year[:10]:
            r   = year_results[i]
            pct = f"{r['annual_pct']:>+7.1f}%" if r["work_amount"] > 0 else "    н/д"
            print(f"  {r['vol_coef']:>4} {r['tunnel_coef']:>5.2f} {r['max_steps']:>4} "
                  f"{r['martin_coef']:>4.1f} | {r['n_torgs']:>7} {r['n_failed']:>7} | {pct}")

        # Накопленный лидер
        best_i  = max(range(N), key=lambda i: cum_profit[i])
        worst_i = min(range(N), key=lambda i: cum_profit[i])
        v,t,s,m   = ALL_COMBOS[best_i]
        vw,tw,sw,mw = ALL_COMBOS[worst_i]
        print(f"\n  Накоплено после {year}:")
        print(f"    Лучший: vol={v} tun={t:.2f} stp={s} mrt={m}"
              f"   P&L={cum_profit[best_i]:>+12,.0f}")
        print(f"    Худший: vol={vw} tun={tw:.2f} stp={sw} mrt={mw}"
              f"   P&L={cum_profit[worst_i]:>+12,.0f}")

        done_years.add(year)

    # ── Финальная сводная таблица ─────────────────────────────────────────────
    proc_years = sorted(done_years & set(all_years))
    print(f"\n\n{'='*80}")
    print(f"ИТОГ ЗА {len(proc_years)} ЛЕТ  ({proc_years[0]}–{proc_years[-1]})")
    print(f"  Суммарных дней: {cum_days:.0f}  |  Комбинаций: {N}")
    print(f"{'='*80}\n")

    final_rows = []
    for i, (vol, tun, stp, mrt) in enumerate(ALL_COMBOS):
        wa  = cum_worst_wa[i]
        pct = (cum_profit[i] / wa * 365.0 / cum_days * 100) if (wa > 0 and cum_days > 0) else 0.0
        row = {
            "vol_coef": vol, "tunnel_coef": tun,
            "max_steps": stp, "martin_coef": mrt,
            "total_profit": round(cum_profit[i], 2),
            "work_amount":  round(wa, 2),
            "annual_pct":   round(pct, 2),
        }
        for y in proc_years:
            row[f"pct_{y}"] = round(year_profit[i].get(y, 0.0) / wa * 100 if wa > 0 else 0.0, 1)
        final_rows.append(row)

    final_df = pd.DataFrame(final_rows).sort_values("annual_pct", ascending=False)
    final_df.to_csv(RESULT_FILE, index=False)
    print(f"Сохранено в {RESULT_FILE}\n")

    # Топ-30 в консоль
    yr_hdr = "  ".join(f"'{str(y)[2:]}" for y in proc_years)
    h = (f"{'#':>4} {'vol':>4} {'tun':>5} {'stp':>4} {'mrt':>4} | "
         f"{'P&L':>12} {'капитал':>10} {'%год':>7} | " + yr_hdr)
    print(h)
    print("─" * len(h))
    for rank, row in enumerate(final_df.head(30).itertuples(), 1):
        base = (f"{rank:>4} {row.vol_coef:>4} {row.tunnel_coef:>5.2f} "
                f"{row.max_steps:>4} {row.martin_coef:>4.1f} | "
                f"{row.total_profit:>+12,.0f} {row.work_amount:>10,.0f} "
                f"{row.annual_pct:>+6.1f}% | ")
        yr_str = "  ".join(f"{getattr(row, f'pct_{y}', 0.0):>+5.1f}" for y in proc_years)
        print(base + yr_str)
    print("─" * len(h))
    print(f"\nПолные результаты: {RESULT_FILE}")
    print(f"Чекпоинт:          {CHECKPOINT}")
