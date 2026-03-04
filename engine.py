"""
engine.py — ядро бэктеста своп-тоннельной стратегии.

Единственная копия алгоритма. Импортируется всеми остальными скриптами.
"""
from collections import deque
from datetime import datetime

# ── Константы по умолчанию ────────────────────────────────────────────────────
CSV_PATH = "/mnt/c/Users/yarkady47-s/Downloads/EURUSD_i_M1_200001030015_202603031236.csv"
POINT    = 0.00001
_EPOCH   = datetime(1970, 1, 1)   # Unix epoch для конвертации datetime → int

# Предвычисленные объёмы по шагам мартингейла: 0.1, 0.2, 0.4, 0.8, ...
_VOLUMES = [0.1 * (2 ** i) for i in range(13)]

# Глобальные буферы для multiprocessing (передаются воркерам через fork)
_rows:   list | None = None
_kwargs: dict        = {}


# ── Загрузка данных ───────────────────────────────────────────────────────────
def load_csv(csv_path: str = CSV_PATH) -> list:
    """Загружает CSV и возвращает список int-rows (Unix timestamp)."""
    import pandas as pd
    df = pd.read_csv(csv_path, sep="\t")
    df.columns = [c.strip("<>") for c in df.columns]
    df["dt"] = pd.to_datetime(df["DATE"] + " " + df["TIME"], format="%Y.%m.%d %H:%M:%S")
    epoch = _EPOCH
    return [
        (int((r.dt - epoch).total_seconds()),
         r.CLOSE, r.HIGH, r.LOW, r.SPREAD * POINT,
         r.CLOSE, r.CLOSE + r.SPREAD * POINT)
        for r in df.itertuples()
    ]


def to_int_rows(rows: list) -> list:
    """Конвертирует datetime-rows в int-rows (на месте, если уже int — возвращает как есть)."""
    if not rows or isinstance(rows[0][0], int):
        return rows
    epoch = _EPOCH
    return [
        (int((r[0] - epoch).total_seconds()), r[1], r[2], r[3], r[4], r[5], r[6])
        for r in rows
    ]


# ── Основная функция бэктеста ─────────────────────────────────────────────────
def backtest(
    vol_coef:    float,
    tunnel_coef: float,
    max_steps:   int,
    martin_coef: float,
    rows:        list,
    *,
    milky:           float = 0.1,
    max_torgs:       int   = 5,
    no_new_torg_sec: int   = 7200,
    start_diffcoef:  int   = 3,
    contract_size:   int   = 100_000,
) -> dict:
    """
    Прогоняет стратегию на переданных данных.

    rows: list of (unix_ts, close, hi, lo, spread_p, bid, ask)
          или (datetime, ...) — конвертируется автоматически.

    Возвращает dict с метриками, включая year_profits и pk-статистику.
    """
    rows = to_int_rows(rows)

    MILKY1   = 1.0 + milky
    INV_063  = 1.0 / 0.63
    COEF_037 = 0.37

    price_buf        = deque()
    active_torgs     = []
    current_profit   = 0.0  # накопленный реализованный P&L (не выведен)
    total_profit     = 0.0  # сумма выведенных прибылей
    min_balance      = 0.0  # минимум current_balance за всё время
    n_torgs          = 0
    n_failed         = 0
    torg_hist        = [0] * (max_torgs + 1)  # кол-во свечей с i активными торгами
    n_pk_entered     = 0
    n_pk_better      = 0
    pk_simple_profit = 0.0
    pk_actual_profit = 0.0
    year_profits: dict[int, float] = {}

    ts0     = rows[0][0]
    swap_ts = (ts0 // 86400 + 1) * 86400
    last_anal = -1

    # Кэш года — обновляется только на границе года, не каждую свечу
    yr           = datetime.utcfromtimestamp(ts0).year
    next_year_ts = int((datetime(yr + 1, 1, 1) - _EPOCH).total_seconds())

    to_close = []  # объявляем один раз, очищаем через .clear()

    for ts, close, hi, lo, spread_p, bid, ask in rows:

        if ts >= next_year_ts:
            yr          += 1
            next_year_ts = int((datetime(yr + 1, 1, 1) - _EPOCH).total_seconds())

        if ts >= swap_ts:
            swap_ts = (ts // 86400 + 1) * 86400

        delta_t    = swap_ts - ts
        anal_start = swap_ts - int(delta_t * INV_063)

        price_buf.append((ts, close))
        while price_buf and price_buf[0][0] < anal_start:
            price_buf.popleft()

        # ── Каждые 5 минут: поиск новых торгов ────────────────────────────
        if last_anal < 0 or ts - last_anal >= 300:
            last_anal = ts

            if len(price_buf) >= 2:
                # Один проход вместо list-comprehension + max() + min()
                it = iter(price_buf)
                _, fc = next(it)
                hi_p = lo_p = fc
                for _, c in it:
                    if c > hi_p:   hi_p = c
                    elif c < lo_p: lo_p = c

                prange = hi_p - lo_p
                tunnel = prange * tunnel_coef

                if (len(active_torgs) < max_torgs
                        and delta_t > no_new_torg_sec
                        and prange >= spread_p * vol_coef):

                    sig = None
                    if bid >= hi_p:   sig = False  # Sell
                    elif ask <= lo_p: sig = True   # Buy

                    if sig is not None:
                        center = (hi_p + lo_p) * 0.5
                        sd     = spread_p * start_diffcoef  # вычисляем один раз
                        unique = all(
                            abs(center - t[1]) >= sd or abs(tunnel - t[2]) >= sd
                            for t in active_torgs
                        )
                        if unique:
                            ep = ask if sig else bid
                            active_torgs.append([
                                {'s': 0, 'b': sig, 'v': 0.1, 'ep': ep,
                                 'pk': False, 'bp': 0.0, 'oe': -1, 'pk_simple_pr': 0.0},
                                center, tunnel, 0.0
                            ])
                            n_torgs += 1

        # ── Каждую минуту: управление сделками ────────────────────────────
        to_close.clear()

        for torg in active_torgs:
            d    = torg[0]
            tn   = torg[2]
            ep   = d['ep']
            is_b = d['b']   # True = Buy, False = Sell

            if is_b:
                cp    = bid
                pdist = bid - ep
                sh    = lo <= ep - tn
                sp    = ep - tn
                dir_  = 1
            else:
                cp    = ask
                pdist = ep - ask
                sh    = hi >= ep + tn - spread_p
                sp    = ep + tn + spread_p
                dir_  = -1

            if not sh:
                if not d['pk']:
                    if pdist >= tn * MILKY1:
                        d['pk']           = True
                        d['bp']           = cp
                        d['oe']           = ts + int(delta_t * COEF_037)
                        d['pk_simple_pr'] = pdist * d['v'] * contract_size
                        n_pk_entered     += 1
                        pk_simple_profit += d['pk_simple_pr']
                else:
                    if pdist <= tn:
                        pr = dir_ * (cp - ep) * d['v'] * contract_size
                        current_profit           += pr
                        torg[3]                  += pr
                        year_profits[yr]          = year_profits.get(yr, 0.0) + pr
                        pk_actual_profit         += pr
                        if pr > d['pk_simple_pr']:
                            n_pk_better += 1
                        to_close.append(torg)
                        continue
                    if ts < d['oe']:
                        if is_b:
                            if cp > d['bp']: d['bp'] = cp
                        else:
                            if cp < d['bp']: d['bp'] = cp
                    else:
                        if (is_b and cp > d['bp']) or (not is_b and cp < d['bp']):
                            pr = dir_ * (cp - ep) * d['v'] * contract_size
                            current_profit           += pr
                            torg[3]                  += pr
                            year_profits[yr]          = year_profits.get(yr, 0.0) + pr
                            pk_actual_profit         += pr
                            if pr > d['pk_simple_pr']:
                                n_pk_better += 1
                            to_close.append(torg)
                            continue

            if sh:
                pr = dir_ * (sp - ep) * d['v'] * contract_size
                current_profit   += pr
                torg[3]          += pr
                year_profits[yr]  = year_profits.get(yr, 0.0) + pr

                if d['s'] < max_steps - 1:
                    ns  = d['s'] + 1
                    nt  = not is_b
                    nep = ask if nt else bid
                    torg[2] = torg[2] * 2.0 / martin_coef
                    torg[0] = {'s': ns, 'b': nt, 'v': _VOLUMES[ns],
                               'ep': nep, 'pk': False, 'bp': 0.0, 'oe': -1,
                               'pk_simple_pr': 0.0}
                else:
                    n_failed += 1
                    to_close.append(torg)

        if to_close:
            for t in to_close:
                active_torgs.remove(t)

        # ── Баланс: unrealized MTM + вывод прибыли ────────────────────────
        open_mtm = 0.0
        for torg in active_torgs:
            d_t = torg[0]
            cp_t = bid if d_t['b'] else ask
            open_mtm += (cp_t - d_t['ep']) * d_t['v'] * contract_size * (1 if d_t['b'] else -1)

        current_balance = current_profit + open_mtm
        if current_balance > 0.0:
            total_profit   += current_balance
            current_profit -= current_balance   # current_balance → 0
        if current_balance < min_balance:
            min_balance = current_balance

        # Гистограмма активных торгов
        n_active = len(active_torgs)
        if n_active <= max_torgs:
            torg_hist[n_active] += 1

    # Закрыть оставшиеся по последней цене
    for torg in active_torgs:
        d    = torg[0]
        ep   = d['ep']
        is_b = d['b']
        cp   = bid if is_b else ask
        dir_ = 1   if is_b else -1
        current_profit += dir_ * (cp - ep) * d['v'] * contract_size

    # Финальный вывод (open_mtm = 0, все позиции закрыты)
    if current_profit > 0.0:
        total_profit  += current_profit
        current_profit = 0.0
    if current_profit < min_balance:
        min_balance = current_profit

    net_profit  = total_profit + current_profit   # current_profit ≤ 0 если потери
    work_amount = abs(min_balance)
    days        = max((rows[-1][0] - rows[0][0]) / 86400.0, 1.0)
    annual_pct  = (net_profit / work_amount * 365.0 / days * 100.0) if work_amount > 0 else 0.0

    total_candles = sum(torg_hist)
    torg_pct = [
        round(100.0 * torg_hist[i] / total_candles, 1) if total_candles else 0.0
        for i in range(max_torgs + 1)
    ]

    return {
        'vol_coef':         vol_coef,
        'tunnel_coef':      tunnel_coef,
        'max_steps':        max_steps,
        'martin_coef':      martin_coef,
        'n_torgs':          n_torgs,
        'n_failed':         n_failed,
        'profit':           round(net_profit, 2),
        'work_amount':      round(work_amount, 2),
        'annual_pct':       round(annual_pct, 2),
        'year_profits':     year_profits,
        'torg_pct':         torg_pct,   # [%t0, %t1, ..., %t{max_torgs}]
        'n_pk_entered':     n_pk_entered,
        'n_pk_better':      n_pk_better,
        'pk_simple_profit': round(pk_simple_profit, 2),
        'pk_actual_profit': round(pk_actual_profit, 2),
    }


# ── Обёртка для multiprocessing ───────────────────────────────────────────────
def run_one(params: tuple) -> dict:
    """Pool.imap-обёртка. Берёт _rows и _kwargs из глобальных переменных (fork)."""
    vol, tun, steps, martin = params
    return backtest(float(vol), float(tun), int(steps), float(martin), _rows, **_kwargs)
