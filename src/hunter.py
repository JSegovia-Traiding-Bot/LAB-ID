import json
import os
import time
from datetime import datetime, timezone, timedelta
import urllib.request
import urllib.error

VET_TZ = timezone(timedelta(hours=-4))
GATE_HOST = "api" + ".gateio.ws"
GATE_PATH = "/api/v4/futures/usdt"
GEMINI_HOST = "generativelanguage" + ".googleapis.com"
TELEGRAM_HOST = "api" + ".telegram.org"

def load_json(path, default=None):
    if not os.path.exists(path):
        return default if default is not None else {}
    with open(path, "r", encoding="ascii", errors="ignore") as f:
        return json.load(f)

def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="ascii", errors="ignore") as f:
        json.dump(data, f, indent=2, ensure_ascii=True)

def fetch_gate_json(endpoint):
    url = "https://" + GATE_HOST + GATE_PATH + endpoint
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "LAB-ID-HUNTER/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("ascii", errors="ignore"))
    except Exception as e:
        print(f"[WARN] Error Gate.io {endpoint}: {e}")
        return None

def get_current_week_info(params):
    now_vet = datetime.now(VET_TZ)
    start_dt = datetime.strptime(params["fecha_inicio_fase5"], "%Y-%m-%d").replace(tzinfo=VET_TZ)
    days_elapsed = max(0, (now_vet - start_dt).days)
    week_num = min(params["horizonte_semanas"], (days_elapsed // 7) + 1)

    cal = params["calendario_investigacion"]
    if week_num <= 4:
        phase = cal["semanas_1_4"]
    elif week_num <= 8:
        phase = cal["semanas_5_8"]
    else:
        phase = cal["semanas_9_12"]
    return now_vet, week_num, phase

def compute_window_poc(highs, lows, closes, vols, bins=12):
    p_min = min(lows)
    p_max = max(highs)
    span = p_max - p_min
    if span <= 0:
        return closes[-1]
    step = span / float(bins)
    hist = [0.0] * bins
    for h, l, c, v in zip(highs, lows, closes, vols):
        typical = (h + l + c) / 3.0
        idx = int((typical - p_min) / step)
        if idx >= bins:
            idx = bins - 1
        elif idx < 0:
            idx = 0
        hist[idx] += v
    best_bin = max(range(bins), key=lambda k: hist[k])
    return p_min + (best_bin + 0.5) * step

def scan_market_metrics(contracts):
    contracts_info = fetch_gate_json("/contracts") or list()
    funding_map = {}
    oi_map = {}
    for item in contracts_info:
        name = item.get("name")
        if name:
            try:
                funding_map[name] = float(item.get("funding_rate", 0.0)) * 100.0
                oi_map[name] = float(item.get("position_size", 0.0))
            except (ValueError, TypeError):
                pass

    metrics = list()
    for sym in contracts:
        candles = fetch_gate_json(f"/candlesticks?contract={sym}&interval=1h&limit=168")
        if not candles or len(candles) < 30:
            continue
        closes = [float(c["c"]) for c in candles]
        highs = [float(c["h"]) for c in candles]
        lows = [float(c["l"]) for c in candles]
        vols = [float(c["v"]) for c in candles]

        last_close = closes[-1]
        ret_7d = ((last_close - closes[0]) / closes[0]) * 100.0 if closes[0] > 0 else 0.0
        tr_list = [(highs[i] - lows[i]) / closes[i] * 100.0 for i in range(-24, 0) if closes[i] > 0]
        atr_pct_24h = sum(tr_list) / len(tr_list) if tr_list else 0.0
        avg_vol_24h = sum(vols[-24:]) / 24.0

        delta_24h = 0.0
        vol_24h_sum = 0.0
        for i in range(-24, 0):
            rng = highs[i] - lows[i]
            v_i = vols[i]
            vol_24h_sum += v_i
            if rng > 0:
                delta_24h += v_i * ((2.0 * closes[i] - highs[i] - lows[i]) / rng)
        delta_pct_24h = (delta_24h / vol_24h_sum) * 100.0 if vol_24h_sum > 0 else 0.0

        poc_168h = compute_window_poc(highs, lows, closes, vols, bins=12)
        poc_dist_pct = ((last_close - poc_168h) / poc_168h) * 100.0 if poc_168h > 0 else 0.0

        metrics.append({
            "symbol": sym,
            "close": round(last_close, 6),
            "ret_7d_pct": round(ret_7d, 2),
            "atr_24h_pct": round(atr_pct_24h, 3),
            "funding_pct": round(funding_map.get(sym, 0.0), 4),
            "open_interest": oi_map.get(sym, 0.0),
            "avg_vol_24h": round(avg_vol_24h, 2),
            "vol_delta_24h_pct": round(delta_pct_24h, 2),
            "poc_dist_pct": round(poc_dist_pct, 2)
        })
        time.sleep(0.15)
    return metrics

def get_candidate_gemini_models(api_key):
    list_url = "https://" + GEMINI_HOST + "/v1beta/models?key=" + api_key
    req = urllib.request.Request(list_url, headers={"Accept": "application/json"})
    blocked = ("embedding", "tts", "audio", "vision", "image", "aqa", "learnlm")
    priority = [
        "models/gemini-3.5-flash-lite",
        "models/gemini-3.5-flash",
        "models/gemini-2.5-flash-lite",
        "models/gemini-2.0-flash"
    ]
    candidates = list()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("ascii", errors="ignore"))
            models = data.get("models", list())
            valid = list()
            for m in models:
                name = m.get("name", "")
                low_name = name.lower()
                methods = m.get("supportedGenerationMethods", list())
                if "generateContent" in methods and "gemini" in low_name and not any(b in low_name for b in blocked):
                    valid.append(name)
            for p in priority:
                if p in valid and p not in candidates:
                    candidates.append(p)
            for v in valid:
                if ("flash" in v.lower() or "pro" in v.lower()) and v not in candidates:
                    candidates.append(v)
    except Exception as e:
        print(f"[WARN] No se pudo listar modelos Gemini: {e}")

    if not candidates:
        candidates = ["models/gemini-3.5-flash-lite", "models/gemini-2.5-flash-lite"]
    return candidates[:4]

def call_gemini_hunter(api_key, week_num, phase, metrics, history_ids):
    if not api_key:
        return None, "NINGUNO"

    models_queue = get_candidate_gemini_models(api_key)
    top_vol = sorted(metrics, key=lambda x: x["atr_24h_pct"], reverse=True)[:8]

    prompt = (
        "Actua como investigador cuantitativo institucional (SMC + Microestructura) en Futuros Perpetuos USDT-M de Gate.io. "
        "Responde UNICAMENTE con un arreglo JSON valido (sin markdown, sin comillas triples) usando SOLO caracteres ASCII puros.\n"
        f"Semana actual: {week_num} de 12. Enfoque: {phase['enfoque']} ({phase['descripcion']}). "
        f"Direccion permitida: {phase['direccion']}. Temporalidades permitidas: {phase['temporalidades']}.\n"
        f"IDs ya evaluados (no repetir): {history_ids[-20:]}.\n"
        f"Datos actuales Gate.io Futures (incluye vol_delta_24h_pct y poc_dist_pct): {json.dumps(top_vol)}.\n"
        "Genera exactamente 3 hipotesis matematicas nuevas basadas en OHLCV, Volumen, FVG, Order Blocks, Volume Delta o POC. "
        "Incluye al menos 2 hipotesis de familias institucionales SMC.\n"
        "Cada objeto JSON debe tener exactamente estas claves:\n"
        "1. id: string (ej. H-W01-01)\n"
        "2. nombre: string corto ASCII\n"
        "3. familia: una de [FVG_IMBALANCE, INSTITUTIONAL_ORDER_BLOCK, VOLUME_DELTA_ABSORPTION, POC_VOLUME_PROFILE, "
        "LIQUIDITY_SWEEP_REVERSAL, VOLATILITY_COMPRESSION_SQUEEZE, EMA_PULLBACK_MOMENTUM, BOLLINGER_RECLAIM, DONCHIAN_BREAKOUT]\n"
        "4. temporalidad: string ('15m', '1h' o '4h')\n"
        "5. direccion: string ('LONG' o 'BOTH')\n"
        "6. regla_entrada: descripcion matematica clara verificable con OHLCV + Volumen\n"
        "7. regla_salida: descripcion TP/SL/TimeStop\n"
        "8. setup_tecnico: objeto JSON con estos campos numericos exactos para el motor backtest:\n"
        "   - tipo_senal: uno de ['FVG_RETEST', 'OB_MITIGATION', 'VOL_DELTA_ABS', 'POC_RECLAIM', "
        "'SWEEP_RECLAIM', 'SQUEEZE_BREAK', 'EMA_PULLBACK', 'BB_RECLAIM', 'DONCHIAN_BREAK']\n"
        "   - ema_trend: entero (ej. 100 o 200)\n"
        "   - lookback: entero (ej. 20, 30 o 50)\n"
        "   - rsi_len: entero (ej. 14)\n"
        "   - rsi_umbral: numero (ej. 45 para pullback/SMC o 55 para momentum)\n"
        "   - smc_umbral: float (ej. 0.35 para FVG/ATR, 1.2 para impulso OB/ATR, 0.25 para delta ratio, 1.3 para vol mult)\n"
        "   - sl_atr: float (ej. 1.5)\n"
        "   - tp_atr: float (ej. 2.8 o 3.0)\n"
        "   - time_stop_velas: entero (ej. 24, 36 o 48)\n"
        "9. justificacion_cuantitativa: 1 frase corta ASCII."
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"}
    }
    encoded_payload = json.dumps(payload).encode("ascii")

    for round_num in range(1, 3):
        for model_name in models_queue:
            print(f"[INFO] Intento {round_num}/2 con modelo: {model_name}")
            url = "https://" + GEMINI_HOST + "/v1beta/" + model_name + ":generateContent?key=" + api_key
            req = urllib.request.Request(url, data=encoded_payload, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    body = json.loads(resp.read().decode("ascii", errors="ignore"))
                    raw_text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if raw_text.startswith("```"):
                        raw_text = raw_text.strip("`").replace("json\n", "", 1).strip()
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, list) and len(parsed) >= 3 and "setup_tecnico" in parsed[0]:
                        print(f"[OK] Gemini ({model_name}) genero 3 hipotesis SMC sincronizadas con JUEZ.")
                        return parsed[:3], model_name
            except urllib.error.HTTPError as e:
                err_msg = e.read().decode("ascii", errors="ignore")
                print(f"[WARN] {model_name} HTTP {e.code}: {err_msg[:140]}")
                time.sleep(3)
            except Exception as e:
                print(f"[WARN] {model_name} error: {e}")
                time.sleep(3)
        if round_num < 2:
            time.sleep(8)

    return None, "NINGUNO"

def fallback_python_hypotheses(week_num, phase, metrics):
    tf = phase["temporalidades"][0] if isinstance(phase["temporalidades"], list) else "1h"
    direction = phase["direccion"] if phase["direccion"] != "BOTH" else "LONG"

    pool = [
        {
            "id": f"H-W{week_num:02d}-01",
            "nombre": "SMC_FVG_BULLISH_RETEST",
            "familia": "FVG_IMBALANCE",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(200) y FVG alcista >= 0.35*ATR y Low <= FVG_Top y Close > FVG_Bot y RSI(14) < 58",
            "regla_salida": "SL = 1.5*ATR(14); TP = 2.8*ATR(14); TimeStop = 36 velas",
            "setup_tecnico": {
                "tipo_senal": "FVG_RETEST",
                "ema_trend": 200,
                "lookback": 20,
                "rsi_len": 14,
                "rsi_umbral": 58,
                "smc_umbral": 0.35,
                "sl_atr": 1.5,
                "tp_atr": 2.8,
                "time_stop_velas": 36
            },
            "justificacion_cuantitativa": "Mitigacion de desequilibrios institucionales FVG a favor de tendencia."
        },
        {
            "id": f"H-W{week_num:02d}-02",
            "nombre": "SMC_ORDER_BLOCK_MITIGATION",
            "familia": "INSTITUTIONAL_ORDER_BLOCK",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(100) y retroceso a ultima vela bajista previa a impulso > 1.2*ATR en ventana 25",
            "regla_salida": "SL = 1.6*ATR(14); TP = 3.0*ATR(14); TimeStop = 40 velas",
            "setup_tecnico": {
                "tipo_senal": "OB_MITIGATION",
                "ema_trend": 100,
                "lookback": 25,
                "rsi_len": 14,
                "rsi_umbral": 55,
                "smc_umbral": 1.20,
                "sl_atr": 1.6,
                "tp_atr": 3.0,
                "time_stop_velas": 40
            },
            "justificacion_cuantitativa": "Entrada institucional en mitigacion de Order Block alcista validado por desplazamiento."
        },
        {
            "id": f"H-W{week_num:02d}-03",
            "nombre": "SMC_VOL_DELTA_ABSORPTION",
            "familia": "VOLUME_DELTA_ABSORPTION",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(100) y Vol > 1.3*SMA(Vol,20) y Delta_Ratio > 0.25 y Mecha_Inf >= 45% rango",
            "regla_salida": "SL = 1.5*ATR(14); TP = 2.7*ATR(14); TimeStop = 32 velas",
            "setup_tecnico": {
                "tipo_senal": "VOL_DELTA_ABS",
                "ema_trend": 100,
                "lookback": 20,
                "rsi_len": 14,
                "rsi_umbral": 52,
                "smc_umbral": 0.25,
                "sl_atr": 1.5,
                "tp_atr": 2.7,
                "time_stop_velas": 32
            },
            "justificacion_cuantitativa": "Captura absorcion compradora con delta de volumen positivo y rechazo inferior."
        },
        {
            "id": f"H-W{week_num:02d}-04",
            "nombre": "SMC_POC_VALUE_RECLAIM",
            "familia": "POC_VOLUME_PROFILE",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(200) y Low < POC(40) y Close > POC(40) y RSI(14) < 55",
            "regla_salida": "SL = 1.5*ATR(14); TP = 2.8*ATR(14); TimeStop = 36 velas",
            "setup_tecnico": {
                "tipo_senal": "POC_RECLAIM",
                "ema_trend": 200,
                "lookback": 40,
                "rsi_len": 14,
                "rsi_umbral": 55,
                "smc_umbral": 1.0,
                "sl_atr": 1.5,
                "tp_atr": 2.8,
                "time_stop_velas": 36
            },
            "justificacion_cuantitativa": "Recuperacion institucional sobre el nodo de maximo volumen (POC) en ventana."
        }
    ]
    shift = (week_num - 1) % len(pool)
    rotated = pool[shift:] + pool[:shift]
    selected = rotated[:3]
    for idx, item in enumerate(selected, 1):
        item["id"] = f"H-W{week_num:02d}-0{idx}"
    return selected

def send_telegram(token, chat_id, text):
    if not token or not chat_id:
        return
    url = "https://" + TELEGRAM_HOST + "/bot" + token + "/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("ascii", errors="ignore")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[OK] Telegram enviado. HTTP {resp.status}")
    except Exception as e:
        print(f"[ERROR] Telegram fallo: {e}")

def main():
    print("[INFO] Iniciando HUNTER V2.0 SMC (Sincronizado con JUEZ V3.0)...")
    params = load_json("config/parametros_lab.json")
    registry = load_json("data/registro_maestro_id.json", default={"evaluadas": list(), "aprobadas": list()})
    history_ids = [item.get("id", "") for item in registry.get("evaluadas", list())]

    now_vet, week_num, phase = get_current_week_info(params)
    metrics = scan_market_metrics(params["activos_usdt_m"])

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    hypotheses, used_model = call_gemini_hunter(gemini_key, week_num, phase, metrics, history_ids)
    source_mode = f"HIBRIDO SMC ({used_model})"

    if not hypotheses:
        hypotheses = fallback_python_hypotheses(week_num, phase, metrics)
        source_mode = "RESPALDO PYTHON SMC PURO (Gate.io API)"

    output_bundle = {
        "timestamp_vet": now_vet.strftime("%Y-%m-%d %H:%M VET"),
        "semana": week_num,
        "enfoque": phase["enfoque"],
        "modo_generacion": source_mode,
        "estado": "PENDIENTE_JUEZ",
        "hipotesis": hypotheses
    }
    save_json("data/hipotesis_pendientes.json", output_bundle)
    print("[OK] Archivo data/hipotesis_pendientes.json guardado.")

    lines = [
        f"LAB-ID | REPORTE HUNTER SMC (SEMANA {week_num}/12)",
        f"Fecha: {now_vet.strftime('%Y-%m-%d %H:%M VET')}",
        f"Enfoque: {phase['enfoque']}",
        f"Motor: {source_mode}",
        f"Universo: 21 activos Gate.io USDT-M (Auditoria 84M V3.0)",
        "----------------------------------------"
    ]
    for idx, h in enumerate(hypotheses, 1):
        lines.append(f"{idx}. [{h.get('id')}] {h.get('nombre')}")
        lines.append(f"   TF: {h.get('temporalidad')} | Dir: {h.get('direccion')} | Tipo: {h.get('setup_tecnico', {}).get('tipo_senal')}")
        lines.append(f"   Entrada: {h.get('regla_entrada')}")
        lines.append(f"   Salida: {h.get('regla_salida')}")
    lines.append("----------------------------------------")
    lines.append("Estado: Listas en buzon para auditoria del JUEZ (19:00 VET).")

    send_telegram(
        os.environ.get("TELEGRAM_TOKEN", "").strip(),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        "\n".join(lines)
    )

if __name__ == "__main__":
    main()
