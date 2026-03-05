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
_VOLUMES = [0.1 * (2 ** i) for i in range(20)]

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
    max_torgs:       int   = 4,
    no_new_torg_sec: int   = 7200,
    start_diffcoef:  int   = 3,
    contract_size:   int   = 100_000,
    trend_coef:      float = 1.0,
) -> dict:
    """
    Прогоняет стратегию на переданных данных.

    rows: list of (unix_ts, close, hi, lo, spread_p, bid, ask)
          или (datetime, ...) — конвертируется автоматически.

    Возвращает dict с метриками, включая year_profits и pk-статистику.

    Поля торга (list-индексы вместо dict для скорости):
      S=0  B=1  V=2  EP=3  PK=4  BP=5  OE=6  PKS=7  CTR=8  TN=9  CUM=10
    """
    rows = to_int_rows(rows)

    MILKY1   = 1.0 + milky
    INV_063  = 1.0 / 0.63
    COEF_037 = 0.37

    # Локальные алиасы индексов торга (LOAD_FAST быстрее LOAD_GLOBAL)
    S, B, V, EP, PK, BP, OE, PKS, CTR, TN, CUM = range(11)

    active_torgs     = []
    current_profit   = 0.0  # накопленный реализованный P&L (не выведен)
    total_profit     = 0.0  # сумма выведенных прибылей
    min_balance      = 0.0  # минимум current_balance за всё время
    n_torgs          = 0
    n_failed         = 0
    n_s0_win         = 0   # закрыты с профитом на шаге 0 (без мартингейла)
    torg_hist        = [0] * (max_torgs + 1)
    n_pk_entered     = 0
    n_pk_better      = 0
    pk_simple_profit = 0.0
    pk_actual_profit = 0.0
    year_profits: dict[int, float] = {}

    ts0     = rows[0][0]
    swap_ts = (ts0 // 86400 + 1) * 86400
    last_anal = -1

    # Кэш года — обновляется только на границе года
    yr           = datetime.utcfromtimestamp(ts0).year
    next_year_ts = int((datetime(yr + 1, 1, 1) - _EPOCH).total_seconds())

    # Оптим. 1: предвыделенный буфер вместо list.clear() каждую свечу
    tc   = [None] * (max_torgs + 1)
    tc_n = 0

    # Оптим. 2: монотонные deques для O(1) max/min вместо O(n) скана
    # max_dq — (ts, close) монотонно убывающий, front = текущий максимум
    # min_dq — (ts, close) монотонно возрастающий, front = текущий минимум
    max_dq = deque()
    min_dq = deque()
    # win_dq — обычный FIFO (ts, close), front = начало окна анализа (close_anal_start)
    win_dq = deque()

    for ts, close, hi, lo, spread_p, bid, ask in rows:

        if ts >= next_year_ts:
            yr          += 1
            next_year_ts = int((datetime(yr + 1, 1, 1) - _EPOCH).total_seconds())

        if ts >= swap_ts:
            swap_ts = (ts // 86400 + 1) * 86400

        delta_t    = swap_ts - ts
        anal_start = swap_ts - int(delta_t * INV_063)

        # ── Обновление монотонных deques ──────────────────────────────────
        # Выброс устаревших из начала
        while max_dq and max_dq[0][0] < anal_start:
            max_dq.popleft()
        while min_dq and min_dq[0][0] < anal_start:
            min_dq.popleft()
        while win_dq and win_dq[0][0] < anal_start:
            win_dq.popleft()
        # Добавление новой свечи (поддержание монотонности с конца)
        while max_dq and max_dq[-1][1] <= close:
            max_dq.pop()
        max_dq.append((ts, close))
        while min_dq and min_dq[-1][1] >= close:
            min_dq.pop()
        min_dq.append((ts, close))
        win_dq.append((ts, close))

        # ── Каждые 5 минут: поиск новых торгов ────────────────────────────
        n_active = len(active_torgs)

        if last_anal < 0 or ts - last_anal >= 300:
            last_anal = ts

            # Оптим. 3: проверяем лимиты ДО чтения из deques
            if n_active < max_torgs and delta_t > no_new_torg_sec:
                hi_p = max_dq[0][1]   # O(1)
                lo_p = min_dq[0][1]   # O(1)

                prange = hi_p - lo_p
                tunnel = prange * tunnel_coef

                if prange >= spread_p * vol_coef:
                    sig = None
                    if bid >= hi_p:
                        # disp: доля пути от начала окна до hi_p относительно prange
                        # disp ≈ 1.0 → весь период шли вверх → тренд → BUY
                        # disp < trend_coef → спайк вверх → контртренд → SELL
                        disp = (close - win_dq[0][1]) / prange if win_dq else 0.0
                        sig = True if disp >= trend_coef else False
                    elif ask <= lo_p:
                        disp = (win_dq[0][1] - close) / prange if win_dq else 0.0
                        sig = False if disp >= trend_coef else True

                    if sig is not None:
                        center = (hi_p + lo_p) * 0.5
                        sd     = spread_p * start_diffcoef
                        unique = all(
                            abs(center - t[CTR]) >= sd or abs(tunnel - t[TN]) >= sd
                            for t in active_torgs
                        )
                        if unique:
                            ep = ask if sig else bid
                            # Оптим. 4: flat list вместо dict (нет хэширования строк)
                            active_torgs.append(
                                [0, sig, 0.1, ep, False, 0.0, -1, 0.0, center, tunnel, 0.0]
                            )
                            n_active += 1
                            n_torgs  += 1

        # ── Каждую минуту: управление сделками ────────────────────────────
        tc_n = 0

        for torg in active_torgs:
            tn   = torg[TN]
            ep   = torg[EP]
            is_b = torg[B]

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
                if not torg[PK]:
                    if pdist >= tn * MILKY1:
                        torg[PK]  = True
                        torg[BP]  = cp
                        torg[OE]  = ts + int(delta_t * COEF_037)
                        torg[PKS] = pdist * torg[V] * contract_size
                        n_pk_entered     += 1
                        pk_simple_profit += torg[PKS]
                else:
                    if pdist <= tn:
                        pr = dir_ * (cp - ep) * torg[V] * contract_size
                        current_profit           += pr
                        torg[CUM]                += pr
                        year_profits[yr]          = year_profits.get(yr, 0.0) + pr
                        pk_actual_profit         += pr
                        if pr > torg[PKS]:
                            n_pk_better += 1
                        if torg[S] == 0:
                            n_s0_win += 1
                        tc[tc_n] = torg; tc_n += 1
                        continue
                    if ts < torg[OE]:
                        if is_b:
                            if cp > torg[BP]: torg[BP] = cp
                        else:
                            if cp < torg[BP]: torg[BP] = cp
                    else:
                        if (is_b and cp > torg[BP]) or (not is_b and cp < torg[BP]):
                            pr = dir_ * (cp - ep) * torg[V] * contract_size
                            current_profit           += pr
                            torg[CUM]                += pr
                            year_profits[yr]          = year_profits.get(yr, 0.0) + pr
                            pk_actual_profit         += pr
                            if pr > torg[PKS]:
                                n_pk_better += 1
                            if torg[S] == 0:
                                n_s0_win += 1
                            tc[tc_n] = torg; tc_n += 1
                            continue

            if sh:
                pr = dir_ * (sp - ep) * torg[V] * contract_size
                current_profit  += pr
                torg[CUM]       += pr
                year_profits[yr] = year_profits.get(yr, 0.0) + pr

                if torg[S] < max_steps - 1:
                    ns       = torg[S] + 1
                    nt       = not is_b
                    torg[TN] = tn * 2.0 / martin_coef
                    torg[S]  = ns
                    torg[B]  = nt
                    torg[V]  = _VOLUMES[ns]
                    torg[EP] = ask if nt else bid
                    torg[PK] = False
                    torg[BP] = 0.0
                    torg[OE] = -1
                    torg[PKS]= 0.0
                else:
                    n_failed += 1
                    tc[tc_n] = torg; tc_n += 1

        if tc_n:
            for i in range(tc_n):
                active_torgs.remove(tc[i])

        # ── Баланс: unrealized MTM + вывод прибыли ────────────────────────
        open_mtm = 0.0
        for torg in active_torgs:
            cp_t = bid if torg[B] else ask
            open_mtm += (cp_t - torg[EP]) * torg[V] * contract_size * (1 if torg[B] else -1)

        current_balance = current_profit + open_mtm
        if current_balance > 0.0:
            total_profit   += current_balance
            current_profit -= current_balance
        if current_balance < min_balance:
            min_balance = current_balance

        # Гистограмма активных торгов
        n_at = len(active_torgs)
        if n_at <= max_torgs:
            torg_hist[n_at] += 1

    # Закрыть оставшиеся по последней цене
    for torg in active_torgs:
        is_b = torg[B]
        cp   = bid if is_b else ask
        dir_ = 1   if is_b else -1
        current_profit += dir_ * (cp - torg[EP]) * torg[V] * contract_size

    # Финальный вывод (open_mtm = 0, все позиции закрыты)
    if current_profit > 0.0:
        total_profit  += current_profit
        current_profit = 0.0
    if current_profit < min_balance:
        min_balance = current_profit

    net_profit  = total_profit + current_profit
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
        'trend_coef':       trend_coef,
        'n_torgs':          n_torgs,
        'n_failed':         n_failed,
        'n_s0_win':         n_s0_win,
        'step0_win_pct':    round(n_s0_win / n_torgs * 100.0, 1) if n_torgs > 0 else 0.0,
        'profit':           round(net_profit, 2),
        'work_amount':      round(work_amount, 2),
        'annual_pct':       round(annual_pct, 2),
        'year_profits':     year_profits,
        'torg_pct':         torg_pct,
        'n_pk_entered':     n_pk_entered,
        'n_pk_better':      n_pk_better,
        'pk_simple_profit': round(pk_simple_profit, 2),
        'pk_actual_profit': round(pk_actual_profit, 2),
    }


# ── Обёртка для multiprocessing ───────────────────────────────────────────────
def run_one(params: tuple) -> dict:
    """Pool.imap-обёртка. Берёт _rows и _kwargs из глобальных переменных (fork)."""
    vol, tun, steps, martin, trend = params
    return backtest(float(vol), float(tun), int(steps), float(martin), _rows,
                    trend_coef=float(trend), **_kwargs)
