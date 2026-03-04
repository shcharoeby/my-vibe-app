"""
20-летний бэктест топ-18 комбинаций с погодовым P&L.
Запускается последовательно, прогресс виден в реальном времени.
"""
from collections import deque
from datetime import timedelta

import pandas as pd

CSV_PATH        = "/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv"
YEARS           = 20
POINT           = 0.00001
START_DIFFCOEF  = 3
MAX_TORGS       = 5
MILKY           = 0.1
NO_NEW_TORG_SEC = 2 * 3600
CONTRACT_SIZE   = 100_000

TOP18 = [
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
    (6, 0.70, 5, 1.5),
    (4, 0.70, 5, 1.5),
    (6, 0.90, 5, 1.6),
    (4, 0.90, 5, 1.6),
    (3, 0.90, 5, 1.6),
    (5, 0.90, 5, 1.6),
    (7, 0.60, 5, 1.3),
    (6, 0.60, 5, 1.3),
]


def next_swap(dt):
    return (dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def backtest_yearly(vol_coef, tunnel_coef, max_steps, martin_coef, rows):
    price_buf      = deque()
    active_torgs   = []
    swap_time      = next_swap(rows[0][0])
    last_anal_time = None
    total_profit     = 0.0
    n_torgs          = 0
    n_failed         = 0
    worst_loss       = 0.0
    year_profits     = {}
    n_pk_entered     = 0
    n_pk_better      = 0
    pk_simple_profit = 0.0
    pk_actual_profit = 0.0

    def add_profit(pr, yr):
        nonlocal total_profit
        total_profit += pr
        year_profits[yr] = year_profits.get(yr, 0.0) + pr

    for now, close, hi, lo, spread_p, bid, ask in rows:
        yr = now.year

        if now >= swap_time:
            swap_time = next_swap(now)

        delta_t_s  = (swap_time - now).total_seconds()
        anal_start = swap_time - timedelta(seconds=delta_t_s / 0.63)

        price_buf.append((now, close))
        while price_buf and price_buf[0][0] < anal_start:
            price_buf.popleft()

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
                            active_torgs.append([
                                {'s': 0, 't': sig, 'v': 0.1, 'ep': ep,
                                 'pk': False, 'bp': 0.0, 'oe': None},
                                center, tunnel, 0.0
                            ])
                            n_torgs += 1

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
                        add_profit(pr, yr)
                        torg[3] += pr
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
                            add_profit(pr, yr)
                            torg[3] += pr
                            pk_actual_profit += pr
                            if pr > d['pk_simple_pr']:
                                n_pk_better += 1
                            to_close.append(torg)
                            continue

            if sh:
                pr = dir_ * (sp - d['ep']) * d['v'] * CONTRACT_SIZE
                add_profit(pr, yr)
                torg[3] += pr

                if d['s'] < max_steps - 1:
                    ns  = d['s'] + 1
                    nt  = "S" if d['t'] == "B" else "B"
                    nep = ask if nt == "B" else bid
                    torg[2] = torg[2] * 2 / martin_coef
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

    work_amount = abs(worst_loss) * MAX_TORGS if worst_loss < 0 else 0.0
    days        = max((rows[-1][0] - rows[0][0]).total_seconds() / 86400, 1)
    annual_pct  = (total_profit / work_amount * 365 / days * 100) if work_amount > 0 else 0.0

    return {
        'vol_coef':         vol_coef,
        'tunnel_coef':      tunnel_coef,
        'max_steps':        max_steps,
        'martin_coef':      martin_coef,
        'n_torgs':          n_torgs,
        'n_failed':         n_failed,
        'profit':           round(total_profit, 2),
        'work_amount':      round(work_amount, 2),
        'annual_pct':       round(annual_pct, 2),
        'year_profits':     year_profits,
        'n_pk_entered':     n_pk_entered,
        'n_pk_better':      n_pk_better,
        'pk_simple_profit': round(pk_simple_profit, 2),
        'pk_actual_profit': round(pk_actual_profit, 2),
    }


if __name__ == "__main__":
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")

    last_dt  = df["dt"].iloc[-1]
    start_dt = last_dt - timedelta(days=YEARS * 365)
    df = df[df["dt"] >= start_dt].reset_index(drop=True)
    print(f"Период: {df['dt'].iloc[0]} → {df['dt'].iloc[-1]}  ({len(df):,} свечей)\n")

    all_rows = [
        (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * POINT)
        for r in df.itertuples()
    ]

    all_years   = sorted({r[0].year for r in all_rows})
    all_results = []

    print(f"Запускаем {len(TOP18)} комбинаций на {YEARS} годах...\n")

    for i, (vol, tun, steps, martin) in enumerate(TOP18, 1):
        print(f"[{i:>2}/18] vol={vol}, tunnel={tun:.2f}, steps={steps}, martin={martin} ...",
              end="", flush=True)

        r  = backtest_yearly(vol, tun, steps, martin, all_rows)
        wa = r['work_amount']
        yp = r['year_profits']
        year_pcts = {y: round(yp.get(y, 0.0) / wa * 100, 1) if wa > 0 else 0.0
                     for y in all_years}
        r['year_pcts'] = year_pcts
        all_results.append(r)

        pos = sum(1 for v in year_pcts.values() if v > 0)
        neg = sum(1 for v in year_pcts.values() if v < 0)
        print(f"  {r['annual_pct']:>+6.1f}%/год  (+ {pos} лет | - {neg} лет)")

    # ── Итоговые таблицы ──────────────────────────────────────────────────────
    yr_hdr = "  ".join(f"'{str(y)[2:]:>4}" for y in all_years)

    W = 78 + len(yr_hdr)
    print("\n" + "=" * W)
    print("ИТОГОВАЯ ТАБЛИЦА — % по каждому году  (относительно рабочего капитала)")
    print("=" * W)

    # Шапка
    head1 = f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | {'торгов':>7} {'провал':>7} | {'P&L':>10} {'капитал':>10} {'%год':>6} || "
    print(head1 + yr_hdr)
    print("-" * W)

    for i, r in enumerate(all_results, 1):
        base = (
            f"{i:>3} {r['vol_coef']:>3} {r['tunnel_coef']:>5.2f} "
            f"{r['max_steps']:>3} {r['martin_coef']:>4.1f} | "
            f"{r['n_torgs']:>7} {r['n_failed']:>7} | "
            f"{r['profit']:>+10.0f} {r['work_amount']:>10,.0f} "
            f"{r['annual_pct']:>+5.1f}% || "
        )
        yp_str = "  ".join(f"{r['year_pcts'][y]:>+5.1f}" for y in all_years)
        print(base + yp_str)

    print("=" * W)

    # Краткая сводка: сколько прибыльных лет у каждой комбинации
    print("\n── Прибыльных лет из", len(all_years), "──")
    for i, r in enumerate(all_results, 1):
        pos = sum(1 for v in r['year_pcts'].values() if v > 0)
        neg = sum(1 for v in r['year_pcts'].values() if v < 0)
        bar = "█" * pos + "░" * neg
        print(f"  {i:>2}: vol={r['vol_coef']}, tun={r['tunnel_coef']:.2f}  "
              f"{bar}  {pos}/{len(all_years)} прибыльных")

    # ── Анализ milky-логики ────────────────────────────────────────────────────
    print("\n\n── Анализ логики снятия профита (milky) ──")
    print(f"{'#':>3} {'vol':>3} {'tun':>5} {'stp':>3} {'mrt':>4} | "
          f"{'pk-вход':>8} {'лучше%':>7} | "
          f"{'простой P&L':>13} {'реальный P&L':>13} {'эффект':>10}")
    print("─" * 75)
    for i, r in enumerate(all_results, 1):
        pk  = r['n_pk_entered']
        bet = r['n_pk_better']
        pct = bet / pk * 100 if pk > 0 else 0.0
        eff = r['pk_actual_profit'] - r['pk_simple_profit']
        print(f"{i:>3} {r['vol_coef']:>3} {r['tunnel_coef']:>5.2f} "
              f"{r['max_steps']:>3} {r['martin_coef']:>4.1f} | "
              f"{pk:>8} {pct:>6.1f}% | "
              f"{r['pk_simple_profit']:>+13,.0f} {r['pk_actual_profit']:>+13,.0f} "
              f"{eff:>+10,.0f}")
    print("─" * 75)
    print("  эффект = реальный P&L pk-сделок минус теоретический простой P&L")
