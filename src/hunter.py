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
    with open(path, "w", encoding="ascii") as f:
        json.dump(data, f, indent=2, ensure_ascii=True)

def fetch_gate_json(endpoint):
    url = "https://" + GATE_HOST + GATE_PATH + endpoint
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "LAB-ID-HUNTER/1.0"})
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
        if not candles or len(candles) < 24:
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

        metrics.append({
            "symbol": sym,
            "close": round(last_close, 6),
            "ret_7d_pct": round(ret_7d, 2),
            "atr_24h_pct": round(atr_pct_24h, 3),
            "funding_pct": round(funding_map.get(sym, 0.0), 4),
            "open_interest": oi_map.get(sym, 0.0),
            "avg_vol_24h": round(avg_vol_24h, 2)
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
        "Actua como investigador cuantitativo en Futuros Perpetuos USDT-M de Gate.io. "
        "Responde UNICAMENTE con un arreglo JSON valido (sin markdown, sin comillas triples) usando SOLO caracteres ASCII puros.\n"
        f"Semana actual: {week_num} de 12. Enfoque: {phase['enfoque']} ({phase['descripcion']}). "
        f"Direccion permitida: {phase['direccion']}. Temporalidades permitidas: {phase['temporalidades']}.\n"
        f"IDs ya evaluados (no repetir): {history_ids[-20:]}.\n"
        f"Datos actuales Gate.io Futures: {json.dumps(top_vol)}.\n"
        "Genera exactamente 3 hipotesis matematicas nuevas basadas SOLO en OHLCV, Funding Rate y Open Interest gratuitos.\n"
        "Cada objeto JSON debe tener exactamente estas claves:\n"
        "1. id: string (ej. H-W01-01)\n"
        "2. nombre: string corto ASCII\n"
        "3. familia: una de [LIQUIDITY_SWEEP_REVERSAL, VOLATILITY_COMPRESSION_SQUEEZE, EMA_PULLBACK_MOMENTUM, BOLLINGER_RECLAIM, DONCHIAN_BREAKOUT]\n"
        "4. temporalidad: string ('15m', '1h' o '4h')\n"
        "5. direccion: string ('LONG' o 'BOTH')\n"
        "6. regla_entrada: descripcion matematica clara\n"
        "7. regla_salida: descripcion TP/SL/TimeStop\n"
        "8. setup_tecnico: objeto JSON con estos campos numericos exactos para el motor backtest:\n"
        "   - tipo_senal: uno de ['SWEEP_RECLAIM', 'SQUEEZE_BREAK', 'EMA_PULLBACK', 'BB_RECLAIM', 'DONCHIAN_BREAK']\n"
        "   - ema_trend: entero (ej. 100 o 200)\n"
        "   - lookback: entero (ej. 15, 20 o 30)\n"
        "   - rsi_len: entero (ej. 14)\n"
        "   - rsi_umbral: numero (ej. 35 para oversold o 55 para momentum)\n"
        "   - sl_atr: float (ej. 1.5)\n"
        "   - tp_atr: float (ej. 2.5 o 3.0)\n"
        "   - time_stop_velas: entero (ej. 24 o 48)\n"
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
                        print(f"[OK] Gemini ({model_name}) genero 3 hipotesis sincronizadas con JUEZ.")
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

    return [
        {
            "id": f"H-W{week_num:02d}-01",
            "nombre": "SWEEP_EMA200_RECLAIM",
            "familia": "LIQUIDITY_SWEEP_REVERSAL",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(200) y Low < Min(Low, 20) y Close > Open y RSI(14) < 42",
            "regla_salida": "SL = 1.5*ATR(14); TP = 2.8*ATR(14); TimeStop = 36 velas",
            "setup_tecnico": {
                "tipo_senal": "SWEEP_RECLAIM",
                "ema_trend": 200,
                "lookback": 20,
                "rsi_len": 14,
                "rsi_umbral": 42,
                "sl_atr": 1.5,
                "tp_atr": 2.8,
                "time_stop_velas": 36
            },
            "justificacion_cuantitativa": "Captura barridos de liquidez en tendencia alcista sobre universo 21 activos."
        },
        {
            "id": f"H-W{week_num:02d}-02",
            "nombre": "ATR_COMPRESSION_BREAK",
            "familia": "VOLATILITY_COMPRESSION_SQUEEZE",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "ATR(14) < SMA(ATR, 50)*0.85 y Close > Max(High, 20) y RSI(14) > 54",
            "regla_salida": "SL = 1.6*ATR(14); TP = 3.2*ATR(14); TimeStop = 48 velas",
            "setup_tecnico": {
                "tipo_senal": "SQUEEZE_BREAK",
                "ema_trend": 100,
                "lookback": 20,
                "rsi_len": 14,
                "rsi_umbral": 54,
                "sl_atr": 1.6,
                "tp_atr": 3.2,
                "time_stop_velas": 48
            },
            "justificacion_cuantitativa": "Expansiones tras compresion de volatilidad en futuros perpetuos."
        },
        {
            "id": f"H-W{week_num:02d}-03",
            "nombre": "EMA_PULLBACK_MOMENTUM",
            "familia": "EMA_PULLBACK_MOMENTUM",
            "temporalidad": tf,
            "direccion": direction,
            "regla_entrada": "Close > EMA(100) y Low <= EMA(20) y Close > EMA(20) y RSI(14) > 50",
            "regla_salida": "SL = 1.5*ATR(14); TP = 2.6*ATR(14); TimeStop = 32 velas",
            "setup_tecnico": {
                "tipo_senal": "EMA_PULLBACK",
                "ema_trend": 100,
                "lookback": 20,
                "rsi_len": 14,
                "rsi_umbral": 50,
                "sl_atr": 1.5,
                "tp_atr": 2.6,
                "time_stop_velas": 32
            },
            "justificacion_cuantitativa": "Continuacion de impulso tras retroceso a media rapida en tendencia."
        }
    ]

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
    print("[INFO] Iniciando HUNTER (Sincronizado con JUEZ V3.0)...")
    params = load_json("config/parametros_lab.json")
    registry = load_json("data/registro_maestro_id.json", default={"evaluadas": list(), "aprobadas": list()})
    history_ids = [item.get("id", "") for item in registry.get("evaluadas", list())]

    now_vet, week_num, phase = get_current_week_info(params)
    metrics = scan_market_metrics(params["activos_usdt_m"])

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    hypotheses, used_model = call_gemini_hunter(gemini_key, week_num, phase, metrics, history_ids)
    source_mode = f"HIBRIDO ({used_model})"

    if not hypotheses:
        hypotheses = fallback_python_hypotheses(week_num, phase, metrics)
        source_mode = "RESPALDO PYTHON PURO (Gate.io API)"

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
        f"LAB-ID | REPORTE HUNTER (SEMANA {week_num}/12)",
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
