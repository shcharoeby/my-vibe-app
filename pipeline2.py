"""
Pipeline v2 — 7 этапов + финал на ~10 годах
vol_coef: 3..9 | tunnel_coef: 0.60..1.00 (шаг 0.05) | max_steps: 4..6 | martin_coef: 1.1..1.7
Итого: 7 × 9 × 3 × 7 = 1323 комбинации
"""
import multiprocessing as mp
from collections import deque
from datetime import timedelta
from itertools import product

import pandas as pd

CSV_PATH = "/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv"

POINT           = 0.00001
START_DIFFCOEF  = 3
MAX_TORGS       = 5
MILKY           = 0.1
NO_NEW_TORG_SEC = 2 * 3600
CONTRACT_SIZE   = 100_000

VOL_COEFS      = [3, 4, 5, 6, 7, 8, 9]
TUNNEL_COEFS   = [0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00]
MAX_STEPS_LIST = [4, 5, 6]
MARTIN_COEFS   = [1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7]

STAGES = [
    {"days": 7,   "keep": 1000, "label": "7 дней"},
    {"days": 14,  "keep": 500,  "label": "14 дней"},
    {"days": 28,  "keep": 200,  "label": "28 дней"},
    {"days": 90,  "keep": 100,  "label": "90 дней"},
    {"days": 182, "keep": 50,   "label": "полгода"},
    {"days": 730, "keep": 25,   "label": "2 года"},
]
FINAL_DAYS = 3650  # ≈ 10 лет (365 × 10)

# Глобал — устанавливается в родителе ДО fork'а пула, воркеры наследуют через CoW
_rows = None


def next_swap(dt):
    return (dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def backtest(vol_coef, tunnel_coef, max_steps, martin_coef):
    rows           = _rows
    price_buf      = deque()
    active_torgs   = []
    swap_time      = next_swap(rows[0][0])
    last_anal_time = None
    total_profit   = 0.0
    n_torgs        = 0
    n_failed       = 0
    worst_loss     = 0.0
    bid = ask = 0.0

    for now, close, hi, lo, spread_p, bid, ask in rows:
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
                    if bid >= high_p:  sig = "S"
                    elif ask <= low_p: sig = "B"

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
                sh    = hi >= d['ep'] + tn
                sp    = d['ep'] + tn
                dir_  = -1

            if not sh:
                if not d['pk']:
                    if pdist >= tn * (1 + MILKY):
                        d['pk'] = True
                        d['bp'] = cp
                        d['oe'] = now + timedelta(seconds=delta_t_s * 0.37)
                else:
                    if pdist <= tn:
                        pr = dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE
                        total_profit += pr
                        torg[3]      += pr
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

    # Принудительное закрытие оставшихся торгов
    for torg in active_torgs:
        d    = torg[0]
        cp   = bid if d['t'] == "B" else ask
        dir_ = 1   if d['t'] == "B" else -1
        total_profit += dir_ * (cp - d['ep']) * d['v'] * CONTRACT_SIZE

    work_amount = abs(worst_loss) * MAX_TORGS if worst_loss < 0 else 0.0
    days        = max((rows[-1][0] - rows[0][0]).total_seconds() / 86400, 1)
    annual_pct  = (total_profit / work_amount * 365 / days * 100) if work_amount > 0 else 0.0

    return {
        'vol_coef':    vol_coef,
        'tunnel_coef': tunnel_coef,
        'max_steps':   max_steps,
        'martin_coef': martin_coef,
        'n_torgs':     n_torgs,
        'n_failed':    n_failed,
        'profit':      round(total_profit, 2),
        'work_amount': round(work_amount, 2),
        'annual_pct':  round(annual_pct, 2),
    }


def run_one(params):
    return backtest(*params)


def run_stage(combos, all_rows, last_dt, days, stage_num, total_stages, label=""):
    """Устанавливает _rows в родителе ПЕРЕД созданием пула — воркеры наследуют через fork."""
    global _rows
    start_dt = last_dt - timedelta(days=days)
    _rows    = [r for r in all_rows if r[0] >= start_dt]
    ncpu     = mp.cpu_count()

    lbl = label or f"последние {days} дн."
    print(f"\n── Этап {stage_num}/{total_stages}: {lbl} "
          f"| {len(_rows):,} свечей | {len(combos)} комбинаций | {ncpu} CPU", flush=True)

    with mp.Pool(processes=ncpu) as pool:
        results  = []
        done     = 0
        total    = len(combos)
        interval = 1 if total <= 100 else 50
        for r in pool.imap_unordered(run_one, combos):
            results.append(r)
            done += 1
            if done % interval == 0 or done == total:
                print(f"   {done}/{total}", flush=True)

    results.sort(key=lambda x: x['annual_pct'], reverse=True)
    return results


def print_table(results, title=""):
    if title:
        print(f"\n{title}")
    print(f"{'#':>3} {'vol':>4} {'tunnel':>7} {'steps':>6} {'martin':>7} │ "
          f"{'торгов':>7} {'провал':>7} │ {'P&L':>10} {'капитал':>10} {'% год':>9}")
    print('─' * 83)
    for i, r in enumerate(results, 1):
        print(
            f"{i:>3} {r['vol_coef']:>4} {r['tunnel_coef']:>7.2f} {r['max_steps']:>6}"
            f" {r['martin_coef']:>7.1f} │"
            f" {r['n_torgs']:>7} {r['n_failed']:>7} │"
            f" {r['profit']:>+10.2f} {r['work_amount']:>10,.2f} {r['annual_pct']:>+9.1f}%"
        )


if __name__ == "__main__":
    print("Загружаем CSV...")
    df = pd.read_csv(CSV_PATH, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    # Грузим с 2005 — хватит для 20-летнего теста (2006-03 → 2026-03)
    df = df[df["dt"] >= "2005-01-01"].reset_index(drop=True)
    print(f"Загружено {len(df):,} строк  ({df['dt'].iloc[0]} → {df['dt'].iloc[-1]})")

    last_dt = df["dt"].iloc[-1]

    print("Конвертируем в список кортежей...")
    all_rows = [
        (r.dt, r.CLOSE, r.HIGH, r.LOW, r.SPREAD * POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * POINT)
        for r in df.itertuples()
    ]
    del df  # освобождаем память DataFrame

    total_stages = len(STAGES) + 1  # 6 основных + финал 10 лет
    all_combos   = list(product(VOL_COEFS, TUNNEL_COEFS, MAX_STEPS_LIST, MARTIN_COEFS))
    print(f"Всего комбинаций: {len(all_combos)}  |  Этапов: {total_stages}\n")

    combos = all_combos
    top_25 = None

    for i, stage in enumerate(STAGES, 1):
        results     = run_stage(combos, all_rows, last_dt, stage["days"], i, total_stages, stage["label"])
        keep        = stage["keep"]
        top_results = results[:keep]
        passed      = sum(1 for r in top_results if r['annual_pct'] > 0)

        combos = [(r['vol_coef'], r['tunnel_coef'], r['max_steps'], r['martin_coef'])
                  for r in top_results]

        print(f"   → оставляем {keep}: лучший {results[0]['annual_pct']:+.1f}%  "
              f"худший в топе {top_results[-1]['annual_pct']:+.1f}%  "
              f"в плюсе {passed}/{keep}", flush=True)

        if i == len(STAGES):
            top_25 = top_results

    # ── Показываем топ-25 из 2-летнего теста ─────────────────────────────────
    print(f"\n{'='*83}")
    print("ТОП-25 по тесту за 2 года:")
    print('='*83)
    print_table(top_25)
    print('='*83)

    # ── Этап 7: положительные из топ-25 на ~10 годах ─────────────────────────
    positive_combos = [(r['vol_coef'], r['tunnel_coef'], r['max_steps'], r['martin_coef'])
                       for r in top_25 if r['annual_pct'] > 0]

    print(f"\nПоложительных из топ-25 для финального теста (~10 лет): {len(positive_combos)}", flush=True)

    if positive_combos:
        final = run_stage(
            positive_combos, all_rows, last_dt, FINAL_DAYS,
            total_stages, total_stages, "~10 лет"
        )
        print(f"\n{'='*83}")
        print("ФИНАЛ — тест на ~10 годах:")
        print('='*83)
        pos_final = [r for r in final if r['annual_pct'] > 0]
        print(f"Протестировано: {len(final)}  |  В плюсе: {len(pos_final)}")
        print_table(final, "Все результаты (10 лет):")
        print('='*83)
        pd.DataFrame(final).to_csv("pipeline2_results.csv", index=False)
        print("\nРезультаты → pipeline2_results.csv")
    else:
        print("Нет положительных комбинаций для финального теста на 20 годах.")
