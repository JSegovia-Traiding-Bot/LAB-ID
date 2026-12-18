import json
import math
import os
import random
import time
from datetime import datetime, timezone, timedelta
import urllib.request

VET_TZ = timezone(timedelta(hours=-4))
GATE_HOST = "api" + ".gateio.ws"
GATE_PATH = "/api/v4/futures/usdt"
TELEGRAM_HOST = "api" + ".telegram.org"

TF_SECONDS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}

def load_json(path, default=None):
    if not os.path.exists(path):
        return default if default is not None else {}
    with open(path, "r", encoding="ascii", errors="ignore") as f:
        return json.load(f)

def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="ascii", errors="ignore") as f:
        json.dump(data, f, indent=2, ensure_ascii=True)

def save_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="ascii", errors="ignore") as f:
        f.write(text)

def fetch_gate_candles_history(contract, interval, max_batches=12):
    step = TF_SECONDS.get(interval, 3600)
    limit = 1000
    end_ts = int(time.time())
    all_candles = {}

    for _ in range(max_batches):
        start_ts = end_ts - (limit * step)
        url = (
            f"https://{GATE_HOST}{GATE_PATH}/candlesticks"
            f"?contract={contract}&interval={interval}&from={start_ts}&to={end_ts}"
        )
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "LAB-ID-JUEZ/3.1"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                batch = json.loads(resp.read().decode("ascii", errors="ignore"))
                if not batch or len(batch) < 10:
                    break
                for c in batch:
                    ts = int(c["t"])
                    all_candles[ts] = {
                        "t": ts,
                        "o": float(c["o"]),
                        "h": float(c["h"]),
                        "l": float(c["l"]),
                        "c": float(c["c"]),
                        "v": float(c["v"])
                    }
                oldest_ts = min(int(c["t"]) for c in batch)
                if oldest_ts >= end_ts:
                    break
                end_ts = oldest_ts - step
                time.sleep(0.12)
        except Exception:
            break

    sorted_ts = sorted(all_candles.keys())
    return [all_candles[t] for t in sorted_ts]

def compute_indicators(candles, ema_len=100, lookback=20, rsi_len=14):
    n = len(candles)
    closes = [c["c"] for c in candles]
    highs = [c["h"] for c in candles]
    lows = [c["l"] for c in candles]
    opens = [c["o"] for c in candles]
    vols = [c["v"] for c in candles]

    ema = [0.0] * n
    ema20 = [0.0] * n
    atr = [0.0] * n
    rsi = [50.0] * n
    bb_low = [0.0] * n
    lowest_prev = [0.0] * n
    highest_prev = [0.0] * n
    vol_sma20 = [0.0] * n
    vol_delta = [0.0] * n

    alpha_t = 2.0 / (ema_len + 1.0)
    alpha_20 = 2.0 / 21.0
    ema[0] = closes[0]
    ema20[0] = closes[0]

    tr_vals = [0.0] * n
    gains = [0.0] * n
    losses = [0.0] * n

    for i in range(n):
        rng = highs[i] - lows[i]
        if rng > 0:
            vol_delta[i] = vols[i] * ((2.0 * closes[i] - highs[i] - lows[i]) / rng)
        if i >= 20:
            vol_sma20[i] = sum(vols[i - 20:i]) / 20.0

    for i in range(1, n):
        ema[i] = closes[i] * alpha_t + ema[i - 1] * (1.0 - alpha_t)
        ema20[i] = closes[i] * alpha_20 + ema20[i - 1] * (1.0 - alpha_20)
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        tr_vals[i] = tr
        diff = closes[i] - closes[i - 1]
        gains[i] = diff if diff > 0 else 0.0
        losses[i] = -diff if diff < 0 else 0.0

    warmup = max(ema_len, lookback, rsi_len, 50)
    for i in range(warmup, n):
        atr[i] = sum(tr_vals[i - 13:i + 1]) / 14.0
        avg_g = sum(gains[i - rsi_len + 1:i + 1]) / rsi_len
        avg_l = sum(losses[i - rsi_len + 1:i + 1]) / rsi_len
        rs = (avg_g / avg_l) if avg_l > 0 else 100.0
        rsi[i] = 100.0 - (100.0 / (1.0 + rs))

        win_c = closes[i - lookback:i]
        mean_c = sum(win_c) / lookback
        var_c = sum((x - mean_c) ** 2 for x in win_c) / lookback
        bb_low[i] = mean_c - 2.0 * math.sqrt(var_c)

        lowest_prev[i] = min(lows[i - lookback:i])
        highest_prev[i] = max(highs[i - lookback:i])

    return {
        "o": opens, "h": highs, "l": lows, "c": closes, "v": vols,
        "t": [c["t"] for c in candles],
        "ema": ema, "ema20": ema20, "atr": atr, "rsi": rsi,
        "bb_low": bb_low, "lowest_prev": lowest_prev, "highest_prev": highest_prev,
        "vol_sma20": vol_sma20, "vol_delta": vol_delta
    }

def calc_window_poc(ind, end_idx, lookback, bins=12):
    start_idx = max(0, end_idx - lookback)
    win_l = ind["l"][start_idx:end_idx]
    win_h = ind["h"][start_idx:end_idx]
    if not win_l:
        return ind["c"][end_idx]
    p_min = min(win_l)
    p_max = max(win_h)
    span = p_max - p_min
    if span <= 0:
        return ind["c"][end_idx]
    step = span / float(bins)
    hist = [0.0] * bins
    for k in range(start_idx, end_idx):
        typical = (ind["h"][k] + ind["l"][k] + ind["c"][k]) / 3.0
        b = int((typical - p_min) / step)
        if b >= bins:
            b = bins - 1
        elif b < 0:
            b = 0
        hist[b] += ind["v"][k]
    best_bin = max(range(bins), key=lambda x: hist[x])
    return p_min + (best_bin + 0.5) * step

def simulate_strategy(ind, setup, start_idx, end_idx, fee_rt_pct=0.15, param_scale=1.0):
    tipo = setup.get("tipo_senal", "SWEEP_RECLAIM")
    lookback = max(5, int(setup.get("lookback", 20)))
    rsi_u = float(setup.get("rsi_umbral", 45))
    smc_u = float(setup.get("smc_umbral", 0.35))
    sl_mult = float(setup.get("sl_atr", 1.5)) * param_scale
    tp_mult = float(setup.get("tp_atr", 2.8)) * param_scale
    t_stop = max(6, int(int(setup.get("time_stop_velas", 24)) * param_scale))

    trades = list()
    i = max(start_idx, 205)
    while i < end_idx - 1:
        c_i = ind["c"][i]
        o_i = ind["o"][i]
        h_i = ind["h"][i]
        l_i = ind["l"][i]
        v_i = ind["v"][i]
        ema_i = ind["ema"][i]
        atr_i = ind["atr"][i]
        rsi_i = ind["rsi"][i]

        if atr_i <= 0 or c_i <= 0:
            i += 1
            continue

        signal = False

        if tipo == "FVG_RETEST":
            if c_i > ema_i and c_i > o_i and rsi_i <= rsi_u:
                min_gap = max(0.15, smc_u) * atr_i
                search_start = max(3, i - min(lookback, 15))
                for k in range(i - 1, search_start - 1, -1):
                    fvg_bot = ind["h"][k - 2]
                    fvg_top = ind["l"][k]
                    if (fvg_top - fvg_bot) >= min_gap:
                        if l_i <= fvg_top and c_i > fvg_bot:
                            signal = True
                        break

        elif tipo == "OB_MITIGATION":
            if c_i > ema_i and c_i > o_i and rsi_i <= rsi_u:
                min_imp = max(0.8, smc_u) * atr_i
                search_start = max(2, i - lookback)
                for k in range(i - 2, search_start - 1, -1):
                    if ind["c"][k] < ind["o"][k]:
                        imp_body = ind["c"][k + 1] - ind["o"][k + 1]
                        if imp_body >= min_imp and ind["c"][k + 1] > ind["h"][k]:
                            ob_high = ind["h"][k]
                            ob_low = ind["l"][k]
                            if l_i <= ob_high and c_i > ob_low:
                                signal = True
                            break

        elif tipo == "VOL_DELTA_ABS":
            rng = h_i - l_i
            vsma = ind["vol_sma20"][i]
            if rng > 0 and vsma > 0 and v_i > 0:
                lower_wick = min(o_i, c_i) - l_i
                wick_ratio = lower_wick / rng
                delta_ratio = ind["vol_delta"][i] / v_i
                min_delta = min(0.60, max(0.10, smc_u))
                signal = (
                    (c_i > ema_i)
                    and (v_i > vsma * 1.25)
                    and (delta_ratio >= min_delta)
                    and (wick_ratio >= 0.40)
                    and (rsi_i <= rsi_u)
                )

        elif tipo == "POC_RECLAIM":
            if c_i > ema_i and c_i > o_i and rsi_i <= rsi_u:
                poc_val = calc_window_poc(ind, i, lookback, bins=12)
                if l_i < poc_val and c_i > poc_val:
                    signal = True

        elif tipo == "SWEEP_RECLAIM":
            signal = (l_i < ind["lowest_prev"][i]) and (c_i > ind["lowest_prev"][i]) and (c_i > ema_i) and (rsi_i < rsi_u)

        elif tipo == "EMA_PULLBACK":
            signal = (c_i > ema_i) and (l_i <= ema_i or l_i <= ind["ema20"][i]) and (c_i > o_i) and (rsi_i >= rsi_u)

        elif tipo == "BB_RECLAIM":
            signal = (ind["l"][i - 1] < ind["bb_low"][i - 1]) and (c_i > ind["bb_low"][i]) and (c_i > ema_i) and (rsi_i < rsi_u)

        elif tipo == "SQUEEZE_BREAK":
            atr_prev = sum(ind["atr"][i - 30:i]) / 30.0
            signal = (atr_i < atr_prev * 0.90) and (c_i > ind["highest_prev"][i]) and (rsi_i >= rsi_u)

        else:
            signal = (c_i > ind["highest_prev"][i]) and (c_i > ema_i)

        if signal:
            entry = ind["o"][i + 1]
            if entry <= 0:
                i += 1
                continue
            sl_price = entry - (sl_mult * atr_i)
            tp_price = entry + (tp_mult * atr_i)
            exit_price = entry
            exit_reason = "TIME_STOP"
            exit_idx = min(end_idx - 1, i + 1 + t_stop)

            for j in range(i + 1, exit_idx + 1):
                if ind["l"][j] <= sl_price:
                    exit_price = sl_price
                    exit_reason = "SL"
                    exit_idx = j
                    break
                if ind["h"][j] >= tp_price:
                    exit_price = tp_price
                    exit_reason = "TP"
                    exit_idx = j
                    break
                if j == exit_idx:
                    exit_price = ind["c"][j]

            gross_pct = ((exit_price - entry) / entry) * 100.0
            net_pct = gross_pct - fee_rt_pct
            trades.append({
                "ts": ind["t"][exit_idx],
                "net_pct": net_pct,
                "reason": exit_reason
            })
            i = exit_idx + 1
        else:
            i += 1

    return trades

def calc_metrics(trades):
    if not trades:
        return {"n": 0, "pf": 0.0, "wr": 0.0, "pnl": 0.0, "max_dd": 0.0, "tp_pct": 0.0, "sl_pct": 0.0, "ts_pct": 0.0}
    wins = [t["net_pct"] for t in trades if t["net_pct"] > 0]
    losses = [-t["net_pct"] for t in trades if t["net_pct"] <= 0]
    sum_w = sum(wins)
    sum_l = sum(losses)
    pf = (sum_w / sum_l) if sum_l > 0 else (9.99 if sum_w > 0 else 0.0)
    wr = (len(wins) / len(trades)) * 100.0
    pnl = sum(t["net_pct"] for t in trades)

    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in trades:
        eq += t["net_pct"]
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd

    n = len(trades)
    tp_c = sum(1 for t in trades if t["reason"] == "TP")
    sl_c = sum(1 for t in trades if t["reason"] == "SL")
    ts_c = sum(1 for t in trades if t["reason"] == "TIME_STOP")

    return {
        "n": n,
        "pf": round(pf, 3),
        "wr": round(wr, 2),
        "pnl": round(pnl, 2),
        "max_dd": round(max_dd, 2),
        "tp_pct": round((tp_c / n) * 100.0, 1),
        "sl_pct": round((sl_c / n) * 100.0, 1),
        "ts_pct": round((ts_c / n) * 100.0, 1)
    }

def block_bootstrap_mc(trades, iterations=10000, block_size=25):
    n = len(trades)
    if n < 10:
        return {"median_pnl": 0.0, "p5_pnl": -99.0, "dd_p95": 99.0}
    rets = [t["net_pct"] for t in trades]
    b_size = min(block_size, max(5, n // 4))
    num_blocks = max(1, n // b_size)

    final_pnls = list()
    max_dds = list()
    rng = random.Random(42)

    for _ in range(iterations):
        sample = list()
        for _ in range(num_blocks):
            start = rng.randint(0, n - b_size)
            sample.extend(rets[start:start + b_size])
        eq = 0.0
        peak = 0.0
        mdd = 0.0
        for r in sample:
            eq += r
            if eq > peak:
                peak = eq
            if (peak - eq) > mdd:
                mdd = peak - eq
        final_pnls.append(eq)
        max_dds.append(mdd)

    final_pnls.sort()
    max_dds.sort()
    return {
        "median_pnl": round(final_pnls[int(0.50 * iterations)], 2),
        "p5_pnl": round(final_pnls[int(0.05 * iterations)], 2),
        "dd_p95": round(max_dds[int(0.95 * iterations)], 2)
    }

def evaluate_btc_regime(trades, btc_1d_candles):
    if not btc_1d_candles or len(btc_1d_candles) < 200 or not trades:
        return {"ALCISTA": 0.0, "BAJISTA": 0.0}
    closes = [c["c"] for c in btc_1d_candles]
    ts_list = [c["t"] for c in btc_1d_candles]
    ema200 = [0.0] * len(closes)
    ema200[0] = closes[0]
    alpha = 2.0 / 201.0
    for i in range(1, len(closes)):
        ema200[i] = closes[i] * alpha + ema200[i - 1] * (1.0 - alpha)

    bull_pnl = 0.0
    bear_pnl = 0.0
    idx = 0
    for t in trades:
        while idx + 1 < len(ts_list) and ts_list[idx + 1] <= t["ts"]:
            idx += 1
        if closes[idx] >= ema200[idx]:
            bull_pnl += t["net_pct"]
        else:
            bear_pnl += t["net_pct"]
    return {"ALCISTA": round(bull_pnl, 2), "BAJISTA": round(bear_pnl, 2)}

def build_pine_condition(tipo):
    if tipo == "FVG_RETEST":
        return "fvgGap = low[1] - high[3]\nlongCond = barstate.isconfirmed and close > emaVal and close > open and fvgGap >= smcUmb * atrVal and low <= low[1] and close > high[3] and rsiVal <= rsiUmb"
    if tipo == "OB_MITIGATION":
        return "obBear = close[2] < open[2] and (close[1] - open[1]) >= smcUmb * atrVal and close[1] > high[2]\nlongCond = barstate.isconfirmed and close > emaVal and close > open and obBear and low <= high[2] and close > low[2] and rsiVal <= rsiUmb"
    if tipo == "VOL_DELTA_ABS":
        return "rng = high - low\ndeltaRatio = rng > 0 ? ((2.0 * close - high - low) / rng) : 0.0\nwickRatio = rng > 0 ? ((math.min(open, close) - low) / rng) : 0.0\nlongCond = barstate.isconfirmed and close > emaVal and volume > ta.sma(volume, 20) * 1.25 and deltaRatio >= smcUmb and wickRatio >= 0.40 and rsiVal <= rsiUmb"
    if tipo == "POC_RECLAIM":
        return "pocApprox = ta.vwma(hlc3, lookback)\nlongCond = barstate.isconfirmed and close > emaVal and close > open and low < pocApprox and close > pocApprox and rsiVal <= rsiUmb"
    return "lowPrev = ta.lowest(low, lookback)[1]\nlongCond = barstate.isconfirmed and close > emaVal and low < lowPrev and close > lowPrev and rsiVal < rsiUmb"

def generate_sop_artifacts(hyp, audit_res, now_vet):
    bot_dir = f"candidatas_aprobadas/BOT_{hyp['id']}_{hyp['nombre']}"
    setup = hyp.get("setup_tecnico", {})
    flota_str = ", ".join(audit_res["flota_is"])
    pine_cond_block = build_pine_condition(setup.get("tipo_senal", "SWEEP_RECLAIM"))

    pine_code = (
        "//@version=6\n"
        f"strategy('{hyp['id']} {hyp['nombre']}', overlay=true, initial_capital=100, default_qty_type=strategy.percent_of_equity, default_qty_value=10, commission_type=strategy.commission.percent, commission_value=0.075)\n"
        f"emaLen = input.int({setup.get('ema_trend', 100)}, 'EMA Trend')\n"
        f"lookback = input.int({setup.get('lookback', 20)}, 'Lookback')\n"
        f"rsiLen = input.int({setup.get('rsi_len', 14)}, 'RSI Len')\n"
        f"rsiUmb = input.float({setup.get('rsi_umbral', 45)}, 'RSI Umbral')\n"
        f"smcUmb = input.float({setup.get('smc_umbral', 0.35)}, 'SMC Umbral')\n"
        f"slAtr = input.float({setup.get('sl_atr', 1.5)}, 'SL ATR')\n"
        f"tpAtr = input.float({setup.get('tp_atr', 2.8)}, 'TP ATR')\n"
        "emaVal = ta.ema(close, emaLen)\n"
        "atrVal = ta.atr(14)\n"
        "rsiVal = ta.rsi(close, rsiLen)\n"
        f"{pine_cond_block}\n"
        "if (longCond and strategy.position_size == 0)\n"
        "    strategy.entry('LONG', strategy.long)\n"
        "    strategy.exit('EXIT', 'LONG', stop=close - slAtr * atrVal, limit=close + tpAtr * atrVal)\n"
    )
    save_text(f"{bot_dir}/01_CODIGO_TRADINGVIEW.pine", pine_code)

    report_txt = (
        "================================================================================\n"
        f"REPORTE OFICIAL AUDITORIA V3.0 BLINDADA - {hyp['id']} ({hyp['nombre']})\n"
        f"Fecha Dictamen: {now_vet.strftime('%Y-%m-%d %H:%M VET')} | Veredicto: {audit_res['veredicto']}\n"
        "Fuente Datos: Gate.io Futures Perpetuos USDT-M (100% Futuros)\n"
        "================================================================================\n"
        f"Flota Ganadora (Seleccionada SOLO en 60% IS): {flota_str}\n"
        f"Metricas OOS Ciego (40% final - Estres 0.15%): N={audit_res['oos_stress']['n']} | PF={audit_res['oos_stress']['pf']} | WR={audit_res['oos_stress']['wr']}% | PnL={audit_res['oos_stress']['pnl']}%\n"
        f"Metricas OOS Base (0.10%): PF={audit_res['oos_base']['pf']} | PnL={audit_res['oos_base']['pnl']}%\n"
        f"Haircut 50% Live Esperado: PnL_OOS_Realista={round(audit_res['oos_stress']['pnl'] * 0.5, 2)}%\n"
        f"Desglose Salidas OOS: TP={audit_res['oos_stress']['tp_pct']}% | SL={audit_res['oos_stress']['sl_pct']}% | TimeStop={audit_res['oos_stress']['ts_pct']}%\n"
        f"Plato Estabilidad (+-20%): PF_Min={audit_res['plato_pf_min']}\n"
        f"Block Monte Carlo (10,000 iter): Mediana={audit_res['mc']['median_pnl']}% | P5={audit_res['mc']['p5_pnl']}% | DD_P95={audit_res['mc']['dd_p95']}%\n"
        f"Regimen BTC 1D (PnL OOS): Alcista={audit_res['regimen_btc']['ALCISTA']}% | Bajista={audit_res['regimen_btc']['BAJISTA']}%\n"
        "================================================================================\n"
    )
    save_text(f"{bot_dir}/04_REPORTE_BACKTEST_Y_FLOTAS.txt", report_txt)
    save_text(f"{bot_dir}/05_FICHA_TECNICA_ESTRATEGIA.txt", json.dumps(hyp, indent=2, ensure_ascii=True))
    save_text(f"{bot_dir}/06_LLAVE_MEMORIA_{hyp['id']}.txt", f"BOT APROBADO VEREDICTO A | {hyp['id']} | FLOTA: {flota_str}\n")
    save_text(f"{bot_dir}/02_MOTOR_COLAB_BACKTEST.py", "# Motor estandar Gate.io Futures USDT-M - Ver src/juez.py\n")
    save_text(f"{bot_dir}/03_BOT_GITHUB_SHADOW.py", "# Plantilla Shadow Gate.io Futures USDT-M pendiente asignacion de capital\n")

def audit_single_hypothesis(hyp, indicators_cache, btc_1d_candles):
    setup = hyp.get("setup_tecnico", {})
    flota_is = list()
    is_trades_all = list()
    oos_stress_trades = list()
    oos_base_trades = list()

    for sym, ind in indicators_cache.items():
        total_bars = len(ind["c"])
        if total_bars < 400:
            continue
        split_idx = int(total_bars * 0.60)
        is_tr = simulate_strategy(ind, setup, 205, split_idx, fee_rt_pct=0.15, param_scale=1.0)
        m_is = calc_metrics(is_tr)
        if m_is["n"] >= 8 and m_is["pf"] >= 1.25 and m_is["pnl"] > 0:
            flota_is.append(sym)
            is_trades_all.extend(is_tr)
            oos_tr_s = simulate_strategy(ind, setup, split_idx, total_bars, fee_rt_pct=0.15, param_scale=1.0)
            oos_tr_b = simulate_strategy(ind, setup, split_idx, total_bars, fee_rt_pct=0.10, param_scale=1.0)
            oos_stress_trades.extend(oos_tr_s)
            oos_base_trades.extend(oos_tr_b)

    oos_stress_trades.sort(key=lambda x: x["ts"])
    oos_base_trades.sort(key=lambda x: x["ts"])

    m_is_total = calc_metrics(is_trades_all)
    m_oos_s = calc_metrics(oos_stress_trades)
    m_oos_b = calc_metrics(oos_base_trades)

    plato_pfs = list()
    for scale in (0.80, 1.20):
        p_trades = list()
        for sym in flota_is:
            ind = indicators_cache[sym]
            split_idx = int(len(ind["c"]) * 0.60)
            p_trades.extend(simulate_strategy(ind, setup, split_idx, len(ind["c"]), fee_rt_pct=0.15, param_scale=scale))
        plato_pfs.append(calc_metrics(p_trades)["pf"])
    plato_pf_min = min(plato_pfs) if plato_pfs else 0.0

    mc_res = block_bootstrap_mc(oos_stress_trades, iterations=10000, block_size=25)
    reg_btc = evaluate_btc_regime(oos_stress_trades, btc_1d_candles)

    total_pnl = m_is_total["pnl"] + m_oos_s["pnl"]
    oos_share = (m_oos_s["pnl"] / total_pnl) if total_pnl > 0 else 0.0

    reasons = list()
    if len(flota_is) == 0:
        reasons.append("Sin activos ganadores en IS (PF>=1.25)")
    if m_oos_s["n"] < 150:
        reasons.append(f"Muestra OOS insuficiente ({m_oos_s['n']}<150)")
    if m_oos_s["pf"] < 1.25:
        reasons.append(f"PF OOS estres 0.15% bajo ({m_oos_s['pf']}<1.25)")
    if m_oos_s["pnl"] <= 0 or oos_share < 0.30:
        reasons.append("Fallo OOS ciego (<30% PnL total o negativo)")
    if plato_pf_min < 1.18:
        reasons.append(f"Inestable en plato +-20% (PF_min={plato_pf_min})")
    if mc_res["p5_pnl"] <= 0:
        reasons.append(f"Monte Carlo P5 negativo ({mc_res['p5_pnl']}%)")

    if not reasons:
        veredicto = "A"
    elif m_oos_s["pf"] >= 1.15 and m_oos_s["pnl"] > 0 and len(flota_is) >= 2:
        veredicto = "B+"
    elif m_is_total["pf"] >= 1.25 and m_oos_s["pnl"] > 0:
        veredicto = "B"
    else:
        veredicto = "C"

    return {
        "veredicto": veredicto,
        "flota_is": flota_is,
        "is_total": m_is_total,
        "oos_stress": m_oos_s,
        "oos_base": m_oos_b,
        "plato_pf_min": plato_pf_min,
        "mc": mc_res,
        "regimen_btc": reg_btc,
        "motivos_rechazo": reasons
    }

def send_telegram(token, chat_id, text):
    if not token or not chat_id:
        return
    url = "https://" + TELEGRAM_HOST + "/bot" + token + "/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("ascii", errors="ignore")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[OK] Telegram JUEZ enviado. HTTP {resp.status}")
    except Exception as e:
        print(f"[ERROR] Telegram JUEZ fallo: {e}")

def main():
    print("[INFO] Iniciando JUEZ V3.1 SMC - Tribunal Auditoria Blindada...")
    now_vet = datetime.now(VET_TZ)
    params = load_json("config/parametros_lab.json")
    pending = load_json("data/hipotesis_pendientes.json")
    registry = load_json("data/registro_maestro_id.json", default={"evaluadas": list(), "aprobadas": list()})

    if not pending or pending.get("estado") != "PENDIENTE_JUEZ":
        print("[INFO] No hay hipotesis pendientes en el buzon.")
        return

    contracts = params["activos_usdt_m"]
    print("[INFO] Descargando termometro macro BTC_USDT 1D...")
    btc_1d = fetch_gate_candles_history("BTC_USDT", "1d", max_batches=3)

    raw_candles_by_tf = {}
    for hyp in pending.get("hipotesis", list()):
        tf = hyp.get("temporalidad", "1h")
        if tf not in raw_candles_by_tf:
            batches = 12 if tf in ("1h", "4h") else 8
            print(f"[INFO] Descargando historico Gate.io Futures USDT-M ({tf}) para 21 activos...")
            tf_raw = {}
            for sym in contracts:
                candles = fetch_gate_candles_history(sym, tf, max_batches=batches)
                if candles and len(candles) >= 400:
                    tf_raw[sym] = candles
            raw_candles_by_tf[tf] = tf_raw

    ind_cache = {}
    report_lines = [
        f"LAB-ID | DICTAMEN DEL JUEZ V3.1 SMC (SEMANA {pending.get('semana')}/12)",
        f"Fecha: {now_vet.strftime('%Y-%m-%d %H:%M VET')}",
        "Auditoria: 21 Activos | IS-Only 60/40 | Estres 0.15% | MC 10k",
        "----------------------------------------"
    ]

    for hyp in pending.get("hipotesis", list()):
        tf = hyp.get("temporalidad", "1h")
        setup = hyp.get("setup_tecnico", {})
        ema_len = int(setup.get("ema_trend", 100))
        lookback = int(setup.get("lookback", 20))
        rsi_len = int(setup.get("rsi_len", 14))
        cache_key = (tf, ema_len, lookback, rsi_len)

        if cache_key not in ind_cache:
            ind_cache[cache_key] = {
                sym: compute_indicators(c_list, ema_len=ema_len, lookback=lookback, rsi_len=rsi_len)
                for sym, c_list in raw_candles_by_tf.get(tf, {}).items()
            }

        res = audit_single_hypothesis(hyp, ind_cache[cache_key], btc_1d)
        ver = res["veredicto"]
        oos_s = res["oos_stress"]

        record = {
            "id": hyp.get("id"),
            "nombre": hyp.get("nombre"),
            "fecha_vet": now_vet.strftime("%Y-%m-%d %H:%M VET"),
            "veredicto": ver,
            "flota_is": res["flota_is"],
            "oos_pf_stress": oos_s["pf"],
            "oos_trades": oos_s["n"],
            "oos_pnl_pct": oos_s["pnl"],
            "mc_p5": res["mc"]["p5_pnl"],
            "mc_dd_p95": res["mc"]["dd_p95"],
            "motivos": res["motivos_rechazo"]
        }
        registry["evaluadas"].append(record)

        if ver == "A":
            registry["aprobadas"].append(record)
            generate_sop_artifacts(hyp, res, now_vet)

        report_lines.append(f"[{hyp.get('id')}] {hyp.get('nombre')} -> VEREDICTO: {ver}")
        report_lines.append(f"   Flota IS: {len(res['flota_is'])}/21 | OOS N={oos_s['n']} | PF(0.15%)={oos_s['pf']} | PnL={oos_s['pnl']}%")
        report_lines.append(f"   Plato +-20% PF_min={res['plato_pf_min']} | MC P5={res['mc']['p5_pnl']}% | DD_P95={res['mc']['dd_p95']}%")
        if res["motivos_rechazo"]:
            report_lines.append(f"   Fallo: {res['motivos_rechazo']}")

    pending["estado"] = "AUDITADO_JUEZ"
    pending["fecha_auditoria_vet"] = now_vet.strftime("%Y-%m-%d %H:%M VET")
    save_json("data/hipotesis_pendientes.json", pending)
    save_json("data/registro_maestro_id.json", registry)

    report_lines.append("----------------------------------------")
    report_lines.append("Registro maestro actualizado en data/registro_maestro_id.json")

    send_telegram(
        os.environ.get("TELEGRAM_TOKEN", "").strip(),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        "\n".join(report_lines)
    )

if __name__ == "__main__":
    main()
