"""
Grid search: vol_coef × tunnel_coef × max_steps  (594 combinations)
"""
import multiprocessing as mp
from collections import deque
from datetime import timedelta
from itertools import product

import pandas as pd

CSV_PATH   = "/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv"
START_DATE = "2025-09-01"
END_DATE   = "2026-03-01"

POINT           = 0.00001
START_DIFFCOEF  = 3
MAX_TORGS       = 5
COEF            = 1.0
MILKY           = 0.1
NO_NEW_TORG_SEC = 2 * 3600
CONTRACT_SIZE   = 100_000
MARTIN_COEF     = 2.0       # tunnel_new = tunnel_prev * 2 / MARTIN_COEF при каждом шаге

VOL_COEFS      = [3, 4, 5, 6, 7, 8, 9]
TUNNEL_COEFS   = [0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00]
MAX_STEPS_LIST = [4, 5, 6]
MARTIN_COEFS   = [1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7]

# Глобальный буфер данных — копируется в воркеры через fork
_rows = None



def next_swap(dt):
    return (dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def backtest(vol_coef, tunnel_coef, max_steps, martin_coef):
    rows           = _rows
    price_buf      = deque()
    active_torgs   = []   # каждый torg = [deal, center, tunnel, torg_profit]
    swap_time      = next_swap(rows[0][0])
    last_anal_time = None
    total_profit     = 0.0
    n_torgs          = 0
    n_failed         = 0
    worst_loss       = 0.0  # наибольший убыток одного провального торга (отриц. число)
    n_pk_entered     = 0    # сколько торгов вошли в режим снятия профита
    n_pk_better      = 0    # сколько из них закрылись лучше порогового профита
    pk_simple_profit = 0.0  # суммарный профит если бы закрывали сразу по порогу
    pk_actual_profit = 0.0  # фактический профит pk-торгов

    for now, close, hi, lo, spread_p, bid, ask in rows:

        if now >= swap_time:
            swap_time = next_swap(now)

        delta_t_s  = (swap_time - now).total_seconds()
        anal_start = swap_time - timedelta(seconds=delta_t_s / 0.63)

        price_buf.append((now, close))
        while price_buf and price_buf[0][0] < anal_start:
            price_buf.popleft()

        # ── Каждые 5 минут ───────────────────────────────────────────────
        if last_anal_time is None or (now - last_anal_time).total_seconds() >= 300:
            last_anal_time = now

            if len(price_buf) >= 2:
                closes      = [p[1] for p in price_buf]
                high_p      = max(closes)
                low_p       = min(closes)
                price_range = high_p - low_p
                tunnel      = price_range * tunnel_coef

                if (len(active_torgs) < MAX_TORGS
                        and delta_t_s > NO_NEW_TORG_SEC
                        and price_range >= spread_p * vol_coef):

                    sig = None
                    if bid >= high_p:   sig = "S"
                    elif ask <= low_p:  sig = "B"

                    if sig:
                        center = (high_p + low_p) / 2
                        unique = all(
                            abs(center - t[1]) >= spread_p * START_DIFFCOEF
                            or abs(tunnel - t[2]) >= spread_p * START_DIFFCOEF
                            for t in active_torgs
                        )
                        if unique:
                            ep = ask if sig == "B" else bid
                            # torg: [deal, center, tunnel, torg_profit]
                            active_torgs.append([
                                {'s': 0, 't': sig, 'v': 0.1, 'ep': ep,
                                 'pk': False, 'bp': 0.0, 'oe': None},
                                center, tunnel, 0.0
                            ])
                            n_torgs += 1

        # ── Каждую минуту: управление сделками ───────────────────────────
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
                    if pdist >= tn * (1 + MILKY):
                        d['pk'] = True
                        d['bp'] = cp
                        d['oe'] = now + timedelta(seconds=delta_t_s * 0.37)
                        d['pk_simple_pr'] = pdist * d['v'] * CONTRACT_SIZE
                        n_pk_entered     += 1
                        pk_simple_profit += d['pk_simple_pr']
                else:
                    if pdist <= tn:
                        pr = dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE
                        total_profit += pr
                        torg[3]      += pr
                        pk_actual_profit += pr
                        if pr > d['pk_simple_pr']:
                            n_pk_better += 1
                        to_close.append(torg)
                        continue
                    if now < d['oe']:
                        if dir_ == 1:
                            if cp > d['bp']: d['bp'] = cp
                        else:
                            if cp < d['bp']: d['bp'] = cp
                    else:
                        if (dir_ == 1 and cp > d['bp']) or (dir_ == -1 and cp < d['bp']):
                            pr = dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE
                            total_profit += pr
                            torg[3]      += pr
                            pk_actual_profit += pr
                            if pr > d['pk_simple_pr']:
                                n_pk_better += 1
                            to_close.append(torg)
                            continue

            if sh:
                pr = dir_ * (sp - d['ep']) * d['v'] * CONTRACT_SIZE
                total_profit += pr
                torg[3]      += pr

                if d['s'] < max_steps - 1:
                    ns  = d['s'] + 1
                    nt  = "S" if d['t'] == "B" else "B"
                    nep = ask if nt == "B" else bid
                    torg[2] = torg[2] * 2 / martin_coef  # пересчёт тоннеля
                    torg[0] = {'s': ns, 't': nt, 'v': 0.1 * (2 ** ns),
                               'ep': nep, 'pk': False, 'bp': 0.0, 'oe': None}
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
        total_profit += dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE

    # Необходимый капитал: худший провал * MAX_TORGS
    work_amount = abs(worst_loss) * MAX_TORGS if worst_loss < 0 else 0.0

    days       = max((rows[-1][0] - rows[0][0]).total_seconds() / 86400, 1)
    annual_pct = (total_profit / work_amount * 365 / days * 100) if work_amount > 0 else 0.0

    return {
        'vol_coef':        vol_coef,
        'tunnel_coef':     tunnel_coef,
        'max_steps':       max_steps,
        'martin_coef':     martin_coef,
        'n_torgs':         n_torgs,
        'n_failed':        n_failed,
        'profit':          round(total_profit, 2),
        'work_amount':     round(work_amount, 2),
        'annual_pct':      round(annual_pct, 2),
        'n_pk_entered':    n_pk_entered,
        'n_pk_better':     n_pk_better,
        'pk_simple_profit': round(pk_simple_profit, 2),
        'pk_actual_profit': round(pk_actual_profit, 2),
    }


def run_one(params):
    return backtest(*params)


if __name__ == "__main__":
    print("Loading CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    df = df[(df["dt"] >= START_DATE) & (df["dt"] <= END_DATE)].reset_index(drop=True)
    print(f"Rows: {len(df):,}  ({df['dt'].iloc[0]} → {df['dt'].iloc[-1]})")

    # Конвертируем в список кортежей для быстрой итерации
    rows = [
        (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * POINT)
        for r in df.itertuples()
    ]

    combos = list(product(VOL_COEFS, TUNNEL_COEFS, MAX_STEPS_LIST, MARTIN_COEFS))
    ncpu   = min(mp.cpu_count(), 6)
    print(f"Combinations: {len(combos)}  |  CPU cores: {ncpu}\n")

    # Устанавливаем глобальный буфер ДО создания Pool — воркеры
    # получат его через fork/CoW без pickle-копирования
    _rows = rows

    with mp.Pool(processes=ncpu) as pool:
        done    = 0
        results = []
        for r in pool.imap_unordered(run_one, combos):
            results.append(r)
            done += 1
            if done % 50 == 0:
                print(f"  {done}/{len(combos)} готово...")

    results.sort(key=lambda x: x['annual_pct'], reverse=True)

    # ── Топ-10 ────────────────────────────────────────────────────────────────
    header = f"{'vol':>4} {'tunnel':>7} {'steps':>6} {'martin':>7} │ {'торгов':>7} {'провал':>7} │ {'P&L':>10} {'капитал':>12} {'% год':>9}"
    print(f"\n{'='*80}")
    print("ТОП-10 по доходности (% годовых)")
    print('='*80)
    print(header)
    print('─'*80)
    for r in results[:10]:
        print(
            f"{r['vol_coef']:>4} {r['tunnel_coef']:>7.1f} {r['max_steps']:>6} {r['martin_coef']:>7.1f} │"
            f" {r['n_torgs']:>7} {r['n_failed']:>7} │"
            f" {r['profit']:>+10.2f} {r['work_amount']:>12,.2f} {r['annual_pct']:>+9.1f}%"
        )
    print('='*80)

    # Сохраняем все результаты в CSV
    pd.DataFrame(results).sort_values('annual_pct', ascending=False).to_csv(
        "grid_results.csv", index=False
    )
    print(f"\nВсе результаты сохранены в grid_results.csv")
