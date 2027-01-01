
# ==============================================================
# ADVANCED AI TRADING ASSISTANT V4.1
# TRADINGVIEW LIGHT + DERIV MARKET DATA + AI ANALYSIS
# ==============================================================

import json
import time
from pathlib import Path
from datetime import datetime

import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import plotly.graph_objects as go
import websocket

import urllib.parse
import urllib.request

# ==============================================================
# 1. CONFIGURATION
# ==============================================================

st.set_page_config(
    page_title="Advanced AI Trading Assistant",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

DERIV_WS = "wss://api.derivws.com/trading/v1/options/ws/public"

TIMEFRAMES = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400
}

MAX_CANDLES = 2000


# ==============================================================
# 2. PREMIUM LIGHT THEME
# ==============================================================

CSS = """
<style>
.stApp {
    background: #f4f7fc;
    color: #17233c;
}
[data-testid="stSidebar"] {
    background: #eaf0fa;
    border-right: 1px solid #d7e1f0;
}
h1, h2, h3 {
    color: #12366b;
}
.metric-card {
    background: white;
    border: 1px solid #dce5f2;
    border-radius: 12px;
    padding: 14px;
}
.gold-text {
    color: #c79522;
    font-weight: bold;
}
</style>
"""

css_path = Path("assets/style.css")

if css_path.exists():
    st.markdown(
        f"<style>{css_path.read_text(encoding='utf-8')}</style>",
        unsafe_allow_html=True
    )
else:
    st.markdown(CSS, unsafe_allow_html=True)


# ==============================================================
# 3. SESSION STATE
# ==============================================================

defaults = {
    "nav_page": "Dashboard",
    "journal": [],
    "balance": 50.0,
    "selected_symbol": None,
    "timeframe": "M5",
    "candle_count": 500,
    "deriv_connection_error": None,
    "deriv_data_error": None,
    "confirmed_trade": None,
    "trade_alerts_sent": [],
    "notification_history": [],
    "telegram_enabled": True,
    "signal_notification_states": {}}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value



# ==============================================================
# 4. DERIV CONNECTION ENGINE - V4.2
# ==============================================================

def deriv_request(payload, timeout=20):

    ws = None

    expected_type = None

    if "active_symbols" in payload:
        expected_type = "active_symbols"

    elif "ticks_history" in payload:
        expected_type = "candles"

    try:

        ws = websocket.create_connection(
            DERIV_WS,
            timeout=timeout,
            enable_multithread=True
        )

        request = dict(payload)
        request["req_id"] = 1001

        ws.send(json.dumps(request))

        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:

            try:

                raw = ws.recv()

                if not raw:
                    continue

                data = json.loads(raw)

                # Handle API errors
                if data.get("error"):

                    error = data["error"]

                    return {
                        "error": error.get(
                            "message",
                            str(error)
                        ),
                        "details": data
                    }

                # Handle newer API error format
                if data.get("errors"):

                    return {
                        "error": str(data["errors"]),
                        "details": data
                    }

                # Only accept the expected response type
                if data.get("msg_type") == expected_type:

                    return data

            except websocket.WebSocketTimeoutException:
                break

        return {
            "error": (
                f"Timeout waiting for {expected_type} response."
            )
        }

    except Exception as error:

        return {
            "error": (
                f"{type(error).__name__}: {str(error)}"
            )
        }

    finally:

        if ws:

            try:
                ws.close()

            except Exception:
                pass


# ==============================================================
# 5. DERIV SYMBOLS - NEW API RESPONSE FORMAT
# ==============================================================

@st.cache_data(ttl=600, show_spinner=False)
def get_deriv_symbols():

    response = deriv_request({
        "active_symbols": "brief"
    })

    if "error" in response:

        return {}, response["error"]

    active = response.get("active_symbols", [])

    if not isinstance(active, list) or not active:

        return {}, (
            "No active symbols returned. "
            f"Response keys: {list(response.keys())}"
        )

    result = {}

    for item in active:

        if not isinstance(item, dict):
            continue

        # NEW DERIV API FIELD NAMES
        symbol = (
            item.get("underlying_symbol")
            or item.get("symbol")
        )

        name = (
            item.get("underlying_symbol_name")
            or item.get("display_name")
            or symbol
        )

        if symbol:

            result[f"{name} ({symbol})"] = symbol

    if not result:

        sample = active[0] if active else {}

        return {}, (
            "Symbols received but could not be parsed. "
            f"First item fields: {list(sample.keys())}"
        )

    return result, None

# ==============================================================
# 5B. MULTI-MARKET SCANNER SYMBOL FILTER
# ==============================================================

def get_scanner_symbols():

    all_symbols, error = get_deriv_symbols()

    if error or not all_symbols:
        return {}, error

    selected = {}

    for name, symbol in all_symbols.items():

        label = name.upper()
        code = symbol.upper()

        # GOLD
        if "XAUUSD" in code or "GOLD" in label:
            selected[name] = symbol

        # FOREX
        elif "EURUSD" in code:
            selected[name] = symbol

        elif "GBPUSD" in code:
            selected[name] = symbol

        # BITCOIN
        elif "BTCUSD" in code:
            selected[name] = symbol

        # ALL VOLATILITY INDICES
        elif (
            "VOLATILITY" in label
            or code.startswith("R_")
            or code.startswith("1HZ")
        ):
            selected[name] = symbol

    return selected, None

# ==============================================================
# 6. HISTORICAL CANDLES
# ==============================================================

def get_candles(symbol, timeframe, count=500):

    response = deriv_request({
        "ticks_history": symbol,
        "end": "latest",
        "count": min(max(int(count), 50), MAX_CANDLES),
        "style": "candles",
        "granularity": TIMEFRAMES[timeframe]
    })

    if "error" in response:

        st.session_state.deriv_data_error = response["error"]

        return pd.DataFrame()

    candles = response.get("candles", [])

    if not candles:

        st.session_state.deriv_data_error = (
            "Deriv returned no historical candles."
        )

        return pd.DataFrame()

    df = pd.DataFrame(candles)

    required = [
        "epoch", "open", "high", "low", "close"
    ]

    if not all(column in df.columns for column in required):

        st.session_state.deriv_data_error = (
            "Unexpected candle response format."
        )

        return pd.DataFrame()

    for column in required:
        df[column] = pd.to_numeric(
            df[column],
            errors="coerce"
        )

    df = df.dropna(subset=required)

    df["time"] = pd.to_datetime(
        df["epoch"],
        unit="s",
        utc=True
    )

    return df.reset_index(drop=True)


# ==============================================================
# 7. INDICATORS
# ==============================================================

def calculate_indicators(df):

    if df.empty:
        return df

    df = df.copy()

    df["EMA20"] = df["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    df["EMA50"] = df["close"].ewm(
        span=50,
        adjust=False
    ).mean()

    df["EMA200"] = df["close"].ewm(
        span=200,
        adjust=False
    ).mean()

    delta = df["close"].diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / 14,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, 1e-10)

    df["RSI"] = 100 - (100 / (1 + rs))

    df["ATR"] = (
        df["high"] - df["low"]
    ).rolling(14).mean()

    df["Support"] = df["low"].rolling(20).min()
    df["Resistance"] = df["high"].rolling(20).max()

    return df


# ==============================================================
# 8. TRADINGVIEW LIGHTWEIGHT CHART
# ==============================================================

def tradingview_chart(df, symbol, timeframe):

    if df.empty:
        st.warning("No chart data available.")
        return

    candles = []

    for _, row in df.iterrows():

        candles.append({
            "time": int(row["epoch"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"])
        })

    ema20 = []
    ema50 = []
    ema200 = []

    for _, row in df.iterrows():

        if pd.notna(row["EMA20"]):
            ema20.append({
                "time": int(row["epoch"]),
                "value": float(row["EMA20"])
            })

        if pd.notna(row["EMA50"]):
            ema50.append({
                "time": int(row["epoch"]),
                "value": float(row["EMA50"])
            })

        if pd.notna(row["EMA200"]):
            ema200.append({
                "time": int(row["epoch"]),
                "value": float(row["EMA200"])
            })

    payload = json.dumps({
        "candles": candles,
        "ema20": ema20,
        "ema50": ema50,
        "ema200": ema200
    })

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport"
    content="width=device-width, initial-scale=1.0">

    <script src="https://unpkg.com/lightweight-charts@5.0.8/dist/lightweight-charts.standalone.production.js"></script>

    <style>
    * {{ box-sizing: border-box; }}

    body {{
        margin: 0;
        padding: 0;
        background: #ffffff;
        font-family: Arial, sans-serif;
    }}

    #chart {{
        width: 100%;
        height: 510px;
    }}

    #status {{
        padding: 7px 12px;
        font-size: 12px;
        color: #64748b;
        background: #f8fafc;
        border-bottom: 1px solid #e2e8f0;
    }}
    </style>
    </head>

    <body>

    <div id="status">
    {symbol} | {timeframe} | Deriv Market Data
    </div>

    <div id="chart"></div>

    <script>

    const data = {payload};

    const container = document.getElementById("chart");

    const chart = LightweightCharts.createChart(
        container,
        {{
            width: container.clientWidth,
            height: 510,

            layout: {{
                background: {{
                    type: "solid",
                    color: "#ffffff"
                }},
                textColor: "#334155",
                fontSize: 12
            }},

            grid: {{
                vertLines: {{ color: "#eef2f7" }},
                horzLines: {{ color: "#eef2f7" }}
            }},

            crosshair: {{
                mode: LightweightCharts.CrosshairMode.Normal
            }},

            rightPriceScale: {{
                borderColor: "#d9e1ec",
                scaleMargins: {{
                    top: 0.1,
                    bottom: 0.1
                }}
            }},

            timeScale: {{
                borderColor: "#d9e1ec",
                timeVisible: true,
                secondsVisible: false,
                rightOffset: 8,
                barSpacing: 8
            }},

            handleScroll: {{
                mouseWheel: true,
                pressedMouseMove: true,
                horzTouchDrag: true,
                vertTouchDrag: true
            }},

            handleScale: {{
                mouseWheel: true,
                pinch: true,
                axisPressedMouseMove: true
            }}
        }}
    );

    const candleSeries = chart.addSeries(
        LightweightCharts.CandlestickSeries,
        {{
            upColor: "#16a34a",
            downColor: "#dc2626",
            borderUpColor: "#16a34a",
            borderDownColor: "#dc2626",
            wickUpColor: "#16a34a",
            wickDownColor: "#dc2626"
        }}
    );

    candleSeries.setData(data.candles);

    const ema20Series = chart.addSeries(
        LightweightCharts.LineSeries,
        {{
            color: "#2563eb",
            lineWidth: 2,
            title: "EMA20"
        }}
    );

    ema20Series.setData(data.ema20);

    const ema50Series = chart.addSeries(
        LightweightCharts.LineSeries,
        {{
            color: "#d4a017",
            lineWidth: 2,
            title: "EMA50"
        }}
    );

    ema50Series.setData(data.ema50);

    const ema200Series = chart.addSeries(
        LightweightCharts.LineSeries,
        {{
            color: "#9333ea",
            lineWidth: 2,
            title: "EMA200"
        }}
    );

    ema200Series.setData(data.ema200);

    chart.timeScale().fitContent();

    const resizeObserver = new ResizeObserver(entries => {{
        if (entries.length > 0) {{
            chart.applyOptions({{
                width: container.clientWidth
            }});
        }}
    }});

    resizeObserver.observe(container);

    </script>
    </body>
    </html>
    """

    components.html(
        html,
        height=540,
        scrolling=False
    )


# ==============================================================
# 9. MARKET STRUCTURE — HYBRID SMC
# ==============================================================

def market_structure(df):

    if len(df) < 30:
        return {
            "Trend": "Insufficient data",
            "Structure": "WAIT",
            "Swing High": None,
            "Swing Low": None,
            "Equilibrium": None,
            "Price Location": "Unknown"
        }

    recent = df.tail(150).reset_index(drop=True)
    last = recent.iloc[-1]

    pivot_highs = []
    pivot_lows = []

    # Confirmed swing points
    for i in range(2, len(recent) - 2):

        if (
            recent["high"].iloc[i] >
            recent["high"].iloc[i-1]
            and recent["high"].iloc[i] >
            recent["high"].iloc[i-2]
            and recent["high"].iloc[i] >
            recent["high"].iloc[i+1]
            and recent["high"].iloc[i] >
            recent["high"].iloc[i+2]
        ):
            pivot_highs.append(float(recent["high"].iloc[i]))

        if (
            recent["low"].iloc[i] <
            recent["low"].iloc[i-1]
            and recent["low"].iloc[i] <
            recent["low"].iloc[i-2]
            and recent["low"].iloc[i] <
            recent["low"].iloc[i+1]
            and recent["low"].iloc[i] <
            recent["low"].iloc[i+2]
        ):
            pivot_lows.append(float(recent["low"].iloc[i]))

    swing_high = (
        pivot_highs[-1]
        if pivot_highs
        else float(recent["high"].iloc[:-2].max())
    )

    swing_low = (
        pivot_lows[-1]
        if pivot_lows
        else float(recent["low"].iloc[:-2].min())
    )

    previous_high = (
        pivot_highs[-2]
        if len(pivot_highs) >= 2
        else swing_high
    )

    previous_low = (
        pivot_lows[-2]
        if len(pivot_lows) >= 2
        else swing_low
    )

    bullish_break = float(last["close"]) > swing_high
    bearish_break = float(last["close"]) < swing_low

    trend = (
        "Bullish"
        if last["EMA20"] > last["EMA50"]
        else "Bearish"
    )

    if bullish_break:

        structure = (
            "Bullish CHoCH"
            if trend == "Bearish"
            else "Bullish BOS"
        )

    elif bearish_break:

        structure = (
            "Bearish CHoCH"
            if trend == "Bullish"
            else "Bearish BOS"
        )

    else:
        structure = "Range / No confirmed BOS"

    dealing_high = float(recent["high"].max())
    dealing_low = float(recent["low"].min())

    midpoint = (dealing_high + dealing_low) / 2

    location = (
        "Premium"
        if last["close"] > midpoint
        else "Discount"
    )

    return {
        "Trend": trend,
        "Structure": structure,
        "Swing High": swing_high,
        "Swing Low": swing_low,
        "Previous Swing High": previous_high,
        "Previous Swing Low": previous_low,
        "Equilibrium": midpoint,
        "Price Location": location
    }


# ==============================================================
# 10. LIQUIDITY ANALYSIS
# ==============================================================

def liquidity_analysis(df):

    if len(df) < 30:
        return {}

    recent = df.tail(100)
    last = recent.iloc[-1]

    previous_candles = recent.iloc[-21:-1]

    previous_high = float(
        previous_candles["high"].max()
    )

    previous_low = float(
        previous_candles["low"].min()
    )

    sweep_high = (
        float(last["high"]) > previous_high
        and float(last["close"]) < previous_high
    )

    sweep_low = (
        float(last["low"]) < previous_low
        and float(last["close"]) > previous_low
    )

    atr = float(last["ATR"]) if pd.notna(last["ATR"]) else 0

    tolerance = max(atr * 0.15, 0.0000001)

    highs = recent["high"].tail(30)
    lows = recent["low"].tail(30)

    equal_highs = (
        (highs - highs.max()).abs() <= tolerance
    ).sum() >= 2

    equal_lows = (
        (lows - lows.min()).abs() <= tolerance
    ).sum() >= 2

    return {
        "Buy-Side Liquidity": float(
            recent["high"].max()
        ),
        "Sell-Side Liquidity": float(
            recent["low"].min()
        ),
        "Potential Equal Highs": bool(equal_highs),
        "Potential Equal Lows": bool(equal_lows),
        "Possible High Sweep": bool(sweep_high),
        "Possible Low Sweep": bool(sweep_low)
    }


# ==============================================================
# 11. FAIR VALUE GAPS
# ==============================================================

def detect_fvg(df):

    gaps = []

    if len(df) < 3:
        return gaps

    for i in range(2, len(df)):

        first = df.iloc[i - 2]
        middle = df.iloc[i - 1]
        third = df.iloc[i]

        # Bullish FVG
        if float(first["high"]) < float(third["low"]):

            gaps.append({
                "Type": "Bullish FVG",
                "Lower": float(first["high"]),
                "Upper": float(third["low"]),
                "Index": i
            })

        # Bearish FVG
        elif float(first["low"]) > float(third["high"]):

            gaps.append({
                "Type": "Bearish FVG",
                "Lower": float(third["high"]),
                "Upper": float(first["low"]),
                "Index": i
            })

    return gaps[-20:]


# ==============================================================
# 12. CANDLE ANALYSIS + DISPLACEMENT
# ==============================================================

def candle_analysis(df):

    if len(df) < 2:
        return "Insufficient data"

    candle = df.iloc[-1]
    previous = df.iloc[-2]

    body = abs(
        float(candle["close"]) -
        float(candle["open"])
    )

    full_range = (
        float(candle["high"]) -
        float(candle["low"])
    )

    upper_wick = (
        float(candle["high"]) -
        max(
            float(candle["open"]),
            float(candle["close"])
        )
    )

    lower_wick = (
        min(
            float(candle["open"]),
            float(candle["close"])
        ) -
        float(candle["low"])
    )

    if full_range <= 0:
        return "Neutral"

    if body / full_range < 0.1:
        return "Doji"

    if (
        lower_wick > body * 2
        and float(candle["close"]) > float(candle["open"])
    ):
        return "Bullish Rejection / Hammer"

    if (
        upper_wick > body * 2
        and float(candle["close"]) < float(candle["open"])
    ):
        return "Bearish Rejection"

    if (
        float(candle["close"]) > float(candle["open"])
        and float(previous["close"]) < float(previous["open"])
        and float(candle["close"]) > float(previous["open"])
        and float(candle["open"]) < float(previous["close"])
    ):
        return "Bullish Engulfing"

    if (
        float(candle["close"]) < float(candle["open"])
        and float(previous["close"]) > float(previous["open"])
        and float(candle["close"]) < float(previous["open"])
        and float(candle["open"]) > float(previous["close"])
    ):
        return "Bearish Engulfing"

    if float(candle["close"]) > float(candle["open"]):
        return "Bullish Candle"

    return "Bearish Candle"


def detect_displacement(df):

    if len(df) < 25:
        return "Insufficient data"

    last = df.iloc[-1]

    candle_range = (
        float(last["high"]) -
        float(last["low"])
    )

    candle_body = abs(
        float(last["close"]) -
        float(last["open"])
    )

    average_body = (
        df["close"].sub(df["open"]).abs()
        .iloc[-21:-1].mean()
    )

    atr = float(last["ATR"])

    if (
        pd.isna(average_body)
        or pd.isna(atr)
        or average_body <= 0
        or atr <= 0
    ):
        return "No confirmed displacement"

    strong_move = (
        candle_body >= average_body * 1.5
        and candle_range >= atr * 1.2
    )

    if not strong_move:
        return "No confirmed displacement"

    if last["close"] > last["open"]:
        return "Bullish Displacement"

    if last["close"] < last["open"]:
        return "Bearish Displacement"

    return "No confirmed displacement"


# ==============================================================
# 13. ADVANCED HYBRID AI SIGNAL + TRADE SETUP ENGINE
# ==============================================================

def estimate_setup_time(df, target_distance, timeframe):

    if len(df) < 20:
        return "Insufficient data"

    average_range = (
        df["high"].sub(df["low"]).tail(20).mean()
    )

    if pd.isna(average_range) or average_range <= 0:
        return "Unable to estimate"

    expected_movement = average_range * 0.5

    estimated_bars = max(
        1,
        target_distance / expected_movement
    )

    timeframe_seconds = TIMEFRAMES.get(timeframe)

    if not timeframe_seconds:
        return "Unable to estimate"

    estimated_minutes = (
        estimated_bars * timeframe_seconds / 60
    )

    lower = max(1, int(estimated_minutes * 0.75))
    upper = max(lower + 1, int(estimated_minutes * 1.5))

    if upper < 60:
        return f"{lower}-{upper} minutes"

    if lower < 60:
        return (
            f"{lower} minutes - "
            f"{round(upper / 60, 1)} hours"
        )

    return (
        f"{round(lower / 60, 1)}-"
        f"{round(upper / 60, 1)} hours"
    )


def build_trade_setup(df, signal, timeframe):

    if signal not in ["BUY", "SELL"] or len(df) < 30:
        return None

    last = df.iloc[-1]

    entry = float(last["close"])
    atr = float(last["ATR"])

    if pd.isna(atr) or atr <= 0:
        return None

    recent = df.tail(20)
    buffer = atr * 0.2

    if signal == "BUY":

        swing_low = float(recent["low"].min())

        sl = swing_low - buffer

        if sl >= entry:
            sl = entry - atr * 1.2

        risk_distance = entry - sl

        tp1 = entry + risk_distance
        tp2 = entry + risk_distance * 2
        tp3 = entry + risk_distance * 3

    else:

        swing_high = float(recent["high"].max())

        sl = swing_high + buffer

        if sl <= entry:
            sl = entry + atr * 1.2

        risk_distance = sl - entry

        tp1 = entry - risk_distance
        tp2 = entry - risk_distance * 2
        tp3 = entry - risk_distance * 3

    values = [entry, sl, tp1, tp2, tp3]

    if not all(pd.notna(value) for value in values):
        return None

    if signal == "BUY":
        valid = sl < entry < tp1 < tp2 < tp3
    else:
        valid = sl > entry > tp1 > tp2 > tp3

    if not valid:
        return None

    estimated_time = estimate_setup_time(
        df,
        abs(tp2 - entry),
        timeframe
    )

    return {
        "direction": signal,
        "entry": entry,
        "stop_loss": sl,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "risk_distance": risk_distance,
        "risk_reward": "1:1 / 1:2 / 1:3",
        "estimated_time": estimated_time
    }


# ==============================================================
# HYBRID ENTRY READINESS
# ==============================================================

def evaluate_hybrid_entry_readiness(
    df,
    signal,
    structure,
    liquidity,
    fvg_list,
    candle,
    displacement
):

    if signal not in ["BUY", "SELL"]:
        return False, ["No potential BUY/SELL signal"]

    confirmations = []
    reasons = []

    bullish = signal == "BUY"

    # Candle confirmation
    if bullish:
        candle_confirmed = candle in [
            "Bullish Rejection / Hammer",
            "Bullish Engulfing"
        ]
    else:
        candle_confirmed = candle in [
            "Bearish Rejection",
            "Bearish Engulfing"
        ]

    if candle_confirmed:
        confirmations.append("Candle confirmation")
        reasons.append("Candle confirmation passed")

    # Structure confirmation
    structure_text = structure.get("Structure", "")

    if bullish:
        structure_confirmed = structure_text in [
            "Bullish BOS",
            "Bullish CHoCH"
        ]
    else:
        structure_confirmed = structure_text in [
            "Bearish BOS",
            "Bearish CHoCH"
        ]

    if structure_confirmed:
        confirmations.append("Market structure")
        reasons.append("BOS/CHoCH confirmation passed")

    # Liquidity sweep
    if bullish:
        sweep_confirmed = liquidity.get(
            "Possible Low Sweep", False
        )
    else:
        sweep_confirmed = liquidity.get(
            "Possible High Sweep", False
        )

    if sweep_confirmed:
        confirmations.append("Liquidity sweep")
        reasons.append("Liquidity sweep detected")

    # Displacement
    expected_displacement = (
        "Bullish Displacement"
        if bullish
        else "Bearish Displacement"
    )

    displacement_confirmed = (
        displacement == expected_displacement
    )

    if displacement_confirmed:
        confirmations.append("Displacement")
        reasons.append("Displacement detected")

    # FVG retest
    last = df.iloc[-1]

    price_low = float(last["low"])
    price_high = float(last["high"])

    fvg_retest = False

    for gap in fvg_list[-10:]:

        if bullish and gap["Type"] != "Bullish FVG":
            continue

        if not bullish and gap["Type"] != "Bearish FVG":
            continue

        if gap["Index"] >= len(df) - 1:
            continue

        if (
            price_low <= gap["Upper"]
            and price_high >= gap["Lower"]
        ):
            fvg_retest = True
            break

    if fvg_retest:
        confirmations.append("FVG retest")
        reasons.append("Price retested an FVG zone")

    # Entry needs candle confirmation and at least
    # two additional SMC/technical confirmations.
    extra_confirmations = len(confirmations) - (
        1 if candle_confirmed else 0
    )

    ready = (
        candle_confirmed
        and extra_confirmations >= 2
    )

    if not ready:
        reasons.append(
            "Waiting for additional confirmation"
        )

    return ready, reasons


# ==============================================================
# MAIN AI SIGNAL ENGINE
# ==============================================================

def ai_signal(df, timeframe):

    if len(df) < 200:

        return {
            "signal": "WAIT",
            "confidence": 0,
            "score": 0,
            "reasons": [
                "Insufficient historical candles"
            ],
            "setup": None,
            "entry_ready": False,
            "readiness_reasons": []
        }

    last = df.iloc[-1]

    score = 0
    reasons = []

    # ----------------------------------------------------------
    # 1. EMA TREND
    # ----------------------------------------------------------

    if last["EMA20"] > last["EMA50"]:
        score += 1
        reasons.append("EMA20 above EMA50")
    else:
        score -= 1
        reasons.append("EMA20 below EMA50")

    # ----------------------------------------------------------
    # 2. EMA200
    # ----------------------------------------------------------

    if last["close"] > last["EMA200"]:
        score += 1
        reasons.append("Price above EMA200")
    else:
        score -= 1
        reasons.append("Price below EMA200")

    # ----------------------------------------------------------
    # 3. RSI
    # ----------------------------------------------------------

    if 50 < last["RSI"] < 70:
        score += 1
        reasons.append("RSI bullish momentum")

    elif 30 < last["RSI"] < 50:
        score -= 1
        reasons.append("RSI bearish momentum")

    elif last["RSI"] >= 70:
        reasons.append("RSI overbought: caution")

    elif last["RSI"] <= 30:
        reasons.append("RSI oversold: caution")

    # ----------------------------------------------------------
    # 4. MARKET STRUCTURE
    # ----------------------------------------------------------

    structure = market_structure(df)

    structure_text = structure.get("Structure", "")

    if structure_text in [
        "Bullish BOS",
        "Bullish CHoCH"
    ]:
        score += 2
        reasons.append(structure_text)

    elif structure_text in [
        "Bearish BOS",
        "Bearish CHoCH"
    ]:
        score -= 2
        reasons.append(structure_text)

    else:
        reasons.append("No confirmed BOS/CHoCH")

    # ----------------------------------------------------------
    # 5. LIQUIDITY
    # ----------------------------------------------------------

    liquidity = liquidity_analysis(df)

    if liquidity.get("Possible Low Sweep", False):
        score += 2
        reasons.append("Possible sell-side liquidity sweep")

    if liquidity.get("Possible High Sweep", False):
        score -= 2
        reasons.append("Possible buy-side liquidity sweep")

    # ----------------------------------------------------------
    # 6. CANDLE CONFIRMATION
    # ----------------------------------------------------------

    candle = candle_analysis(df)

    if candle in [
        "Bullish Rejection / Hammer",
        "Bullish Engulfing"
    ]:
        score += 1
        reasons.append(candle)

    elif candle in [
        "Bearish Rejection",
        "Bearish Engulfing"
    ]:
        score -= 1
        reasons.append(candle)

    # ----------------------------------------------------------
    # 7. DISPLACEMENT
    # ----------------------------------------------------------

    displacement = detect_displacement(df)

    if displacement == "Bullish Displacement":
        score += 1
        reasons.append(displacement)

    elif displacement == "Bearish Displacement":
        score -= 1
        reasons.append(displacement)

    # ----------------------------------------------------------
    # 8. FVG
    # ----------------------------------------------------------

    fvg_list = detect_fvg(df)

    if fvg_list:

        latest_fvg = fvg_list[-1]

        reasons.append(
            f"Latest zone: {latest_fvg['Type']}"
        )

    # ----------------------------------------------------------
    # 9. POTENTIAL SIGNAL
    # ----------------------------------------------------------

    if score >= 4:
        signal = "BUY"

    elif score <= -4:
        signal = "SELL"

    else:
        signal = "WAIT"

    confidence = min(
        90,
        int(abs(score) * 10 + 20)
    ) if signal != "WAIT" else 0

    # Confidence is a rule-based score, not a
    # statistically calibrated probability.

    # ----------------------------------------------------------
    # 10. TRADE SETUP
    # ----------------------------------------------------------

    setup = build_trade_setup(
        df,
        signal,
        timeframe
    )

    if signal != "WAIT" and setup is None:

        signal = "WAIT"
        confidence = 0

        reasons.append(
            "Setup unavailable: invalid price or ATR"
        )

    # ----------------------------------------------------------
    # 11. ENTRY READINESS
    # ----------------------------------------------------------

    entry_ready, readiness_reasons = (
        evaluate_hybrid_entry_readiness(
            df,
            signal,
            structure,
            liquidity,
            fvg_list,
            candle,
            displacement
        )
    )

    return {
        "signal": signal,
        "confidence": confidence,
        "score": score,
        "reasons": reasons,
        "setup": setup,
        "entry_ready": entry_ready,
        "readiness_reasons": readiness_reasons,
        "structure": structure,
        "liquidity": liquidity,
        "candle": candle,
        "displacement": displacement,
        "fvg": fvg_list
    }


# ==============================================================
# 13B. HYBRID AI NOTIFICATION ENGINE
# WEBSITE + TELEGRAM + ENTRY READY + DUPLICATE PROTECTION
# ==============================================================

def send_telegram_alert(message):

    try:
        token = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = st.secrets.get("TELEGRAM_CHAT_ID", "")

        if not token or not chat_id:
            return False, "Telegram credentials not configured."

        url = f"https://api.telegram.org/bot{token}/sendMessage"

        data = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": message
        }).encode("utf-8")

        request = urllib.request.Request(
            url,
            data=data,
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.loads(
                response.read().decode("utf-8")
            )

        return bool(result.get("ok")), "Telegram request completed."

    except Exception as error:
        return False, str(error)


def dispatch_notification(event, market, timeframe, details):

    message = (
        "ADVANCED AI TRADING ASSISTANT\n"
        f"ALERT: {event}\n"
        f"Market: {market}\n"
        f"Timeframe: {timeframe}\n"
        f"{details}\n"
        f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )

    st.toast(event, icon="🔔")

    if "notification_history" not in st.session_state:
        st.session_state.notification_history = []

    st.session_state.notification_history.insert(0, {
        "Time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Market": market,
        "Timeframe": timeframe,
        "Event": event,
        "Details": details
    })

    telegram_status = "Not sent"

    if st.session_state.get("telegram_enabled", True):

        success, response = send_telegram_alert(message)

        telegram_status = (
            "Sent" if success else f"Failed: {response}"
        )

    return telegram_status


# ==============================================================
# HYBRID ENTRY READINESS
# Uses the same analysis generated by ai_signal()
# ==============================================================

def evaluate_entry_readiness(df, result):

    if df.empty:
        return False, ["No market data available"]

    signal = result.get("signal", "WAIT")

    if signal not in ["BUY", "SELL"]:
        return False, ["No directional signal"]

    setup = result.get("setup")

    if not isinstance(setup, dict):
        return False, ["Trade setup unavailable"]

    required_fields = [
        "direction",
        "entry",
        "stop_loss",
        "tp1",
        "tp2",
        "tp3"
    ]

    if not all(field in setup for field in required_fields):
        return False, ["Incomplete trade setup"]

    try:
        entry = float(setup["entry"])
        sl = float(setup["stop_loss"])
        tp1 = float(setup["tp1"])
        tp2 = float(setup["tp2"])
        tp3 = float(setup["tp3"])

        if not all(
            pd.notna(value)
            for value in [entry, sl, tp1, tp2, tp3]
        ):
            return False, ["Invalid trade price values"]

    except (TypeError, ValueError):
        return False, ["Invalid trade price values"]

    if setup["direction"] != signal:
        return False, ["Trade direction mismatch"]

    if signal == "BUY":
        valid_levels = sl < entry < tp1 < tp2 < tp3
    else:
        valid_levels = sl > entry > tp1 > tp2 > tp3

    if not valid_levels:
        return False, ["Invalid SL or TP arrangement"]

    ready = bool(result.get("entry_ready", False))

    reasons = result.get("readiness_reasons", [])

    if not isinstance(reasons, list):
        reasons = [str(reasons)]

    if not ready and not reasons:
        reasons = ["Waiting for Hybrid SMC confirmation"]

    return ready, reasons


# ==============================================================
# SIGNAL NOTIFICATION PROCESSOR
# ==============================================================

def process_signal_notifications(df, result, market, timeframe):

    if df.empty:
        return False, ["No market data"]

    signal = result.get("signal", "WAIT")

    ready, readiness_reasons = evaluate_entry_readiness(
        df,
        result
    )

    state_key = f"{market}_{timeframe}"

    if "signal_notification_states" not in st.session_state:
        st.session_state.signal_notification_states = {}

    states = st.session_state.signal_notification_states

    previous = states.get(state_key, {
        "signal": "WAIT",
        "ready": False
    })

    previous_signal = previous.get("signal", "WAIT")
    previous_ready = previous.get("ready", False)

    setup = result.get("setup")

    details = (
        f"Signal: {signal}\n"
        f"Confidence Score: {result.get('confidence', 0)}%\n"
        f"AI Score: {result.get('score', 0)}\n"
    )

    if setup:

        details += (
            f"Entry: {setup['entry']:g}\n"
            f"Stop Loss: {setup['stop_loss']:g}\n"
            f"TP1: {setup['tp1']:g}\n"
            f"TP2: {setup['tp2']:g}\n"
            f"TP3: {setup['tp3']:g}\n"
            f"Estimated time to TP2: {setup.get('estimated_time', 'Unknown')}\n"
        )

    # ----------------------------------------------------------
    # 1. POTENTIAL BUY / SELL SIGNAL
    # ----------------------------------------------------------

    signal_changed = (
        signal in ["BUY", "SELL"]
        and signal != previous_signal
    )

    if signal_changed:

        if ready:

            details += (
                "\nENTRY CONFIRMATION:\n"
                + "\n".join(readiness_reasons)
            )

            dispatch_notification(
                f"{signal} SIGNAL - ENTRY READY",
                market,
                timeframe,
                details
            )

        else:

            dispatch_notification(
                f"{signal} POTENTIAL SIGNAL",
                market,
                timeframe,
                details
            )

    # ----------------------------------------------------------
    # 2. ENTRY READY ALERT
    # ----------------------------------------------------------

    elif (
        signal in ["BUY", "SELL"]
        and ready
        and not previous_ready
    ):

        details += (
            "\nENTRY CONFIRMATION:\n"
            + "\n".join(readiness_reasons)
        )

        dispatch_notification(
            f"{signal} ENTRY READY",
            market,
            timeframe,
            details
        )

    # ----------------------------------------------------------
    # 3. UPDATE STATE
    # ----------------------------------------------------------

    states[state_key] = {
        "signal": signal,
        "ready": ready
    }

    st.session_state.signal_notification_states = states

    return ready, readiness_reasons



# ==============================================================
# 13C. MULTI-TRADE CONFIRMATION & MONITORING ENGINE
# ==============================================================

def get_active_trades():

    if "confirmed_trades" not in st.session_state:
        st.session_state.confirmed_trades = []

    return st.session_state.confirmed_trades


def sync_latest_confirmed_trade():

    trades = get_active_trades()

    active = [
        trade for trade in trades
        if trade["status"] == "ACTIVE"
    ]

    if active:
        st.session_state.confirmed_trade = active[-1]

    elif trades:
        st.session_state.confirmed_trade = trades[-1]

    else:
        st.session_state.confirmed_trade = None


# --------------------------------------------------------------
# MONITOR ALL ACTIVE TRADES
# --------------------------------------------------------------

def monitor_confirmed_trade(df=None):

    trades = get_active_trades()

    if not trades:
        return

    if "trade_alerts_sent" not in st.session_state:
        st.session_state.trade_alerts_sent = []

    for trade in trades:

        if trade["status"] != "ACTIVE":
            continue

        try:

            trade_symbol = trade.get("symbol")

            # Reuse current chart data when it matches.
            if (
                df is not None
                and not df.empty
                and trade_symbol == st.session_state.get(
                    "selected_symbol"
                )
            ):
                trade_df = df

            else:

                trade_df = cached_market_data(
                    trade_symbol,
                    trade["timeframe"],
                    st.session_state.get("candle_count", 500)
                )

            if trade_df is None or trade_df.empty:
                continue

            price = float(trade_df.iloc[-1]["close"])

            direction = trade["direction"]

            events = []

            # BUY TRADE
            if direction == "BUY":

                if price <= trade["sl"]:
                    events = ["STOP LOSS HIT"]

                else:

                    if price >= trade["tp1"]:
                        events.append("TP1 HIT")

                    if price >= trade["tp2"]:
                        events.append("TP2 HIT")

                    if price >= trade["tp3"]:
                        events.append("TP3 HIT")

            # SELL TRADE
            elif direction == "SELL":

                if price >= trade["sl"]:
                    events = ["STOP LOSS HIT"]

                else:

                    if price <= trade["tp1"]:
                        events.append("TP1 HIT")

                    if price <= trade["tp2"]:
                        events.append("TP2 HIT")

                    if price <= trade["tp3"]:
                        events.append("TP3 HIT")

            # SEND EACH EVENT ONLY ONCE
            for event in events:

                alert_key = f"{trade['id']}_{event}"

                if alert_key not in st.session_state.trade_alerts_sent:

                    details = (
                        f"Trade ID: {trade['id']}\n"
                        f"Direction: {direction}\n"
                        f"Entry: {trade['entry']:.5f}\n"
                        f"Current price: {price:.5f}\n"
                        f"SL: {trade['sl']:.5f}\n"
                        f"TP1: {trade['tp1']:.5f}\n"
                        f"TP2: {trade['tp2']:.5f}\n"
                        f"TP3: {trade['tp3']:.5f}"
                    )

                    dispatch_notification(
                        event,
                        trade["market"],
                        trade["timeframe"],
                        details
                    )

                    st.session_state.trade_alerts_sent.append(
                        alert_key
                    )

                if event in ["STOP LOSS HIT", "TP3 HIT"]:
                    trade["status"] = "CLOSED"

            trade["last_price"] = price

        except Exception as e:

            trade["monitor_error"] = str(e)

    sync_latest_confirmed_trade()


# --------------------------------------------------------------
# CONFIRM NEW TRADE
# --------------------------------------------------------------

def confirm_trade_setup(setup, market, timeframe):

    if not setup:
        return False

    if "confirmed_trades" not in st.session_state:
        st.session_state.confirmed_trades = []

    # Resolve the actual Deriv symbol.
    trade_symbol = symbols.get(market, market)

    trade_id = (
        f"{trade_symbol}_{timeframe}_"
        f"{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    )

    trade = {
        "id": trade_id,
        "market": market,
        "symbol": trade_symbol,
        "timeframe": timeframe,
        "direction": setup["direction"],
        "entry": float(setup["entry"]),
        "sl": float(setup["stop_loss"]),
        "tp1": float(setup["tp1"]),
        "tp2": float(setup["tp2"]),
        "tp3": float(setup["tp3"]),
        "status": "ACTIVE",
        "confirmed_at": datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    }

    # Add trade without replacing existing active trades.
    st.session_state.confirmed_trades.append(trade)

    sync_latest_confirmed_trade()

    dispatch_notification(
        "ENTRY CONFIRMED",
        market,
        timeframe,
        f"Trade ID: {trade_id}\n"
        f"Direction: {trade['direction']}\n"
        f"Entry: {trade['entry']:.5f}\n"
        f"SL: {trade['sl']:.5f}\n"
        f"TP1: {trade['tp1']:.5f}\n"
        f"TP2: {trade['tp2']:.5f}\n"
        f"TP3: {trade['tp3']:.5f}"
    )

    return True


# --------------------------------------------------------------
# CANCEL TRADE
# --------------------------------------------------------------

def cancel_confirmed_trade(trade_id=None):

    trades = get_active_trades()

    active = [
        trade for trade in trades
        if trade["status"] == "ACTIVE"
    ]

    if not active:
        return False

    # If no ID is supplied, cancel the latest active trade.
    if trade_id is None:
        trade = active[-1]

    else:

        trade = next(
            (
                item for item in active
                if item["id"] == trade_id
            ),
            None
        )

    if trade is None:
        return False

    trade["status"] = "CANCELLED"

    dispatch_notification(
        "TRADE CANCELLED",
        trade["market"],
        trade["timeframe"],
        f"Trade ID: {trade['id']}\n"
        f"Direction: {trade['direction']}\n"
        f"Entry: {trade['entry']:.5f}"
    )

    sync_latest_confirmed_trade()

    return True


# ==============================================================
# 14. CACHED MARKET DATA
# ==============================================================

@st.cache_data(ttl=3, show_spinner=False)
def cached_market_data(symbol, timeframe, count):

    df = get_candles(
        symbol,
        timeframe,
        count
    )

    return calculate_indicators(df)



# ==============================================================
# 14B. MULTI-MARKET AI SCANNER ENGINE
# ==============================================================

def run_multi_market_scanner(markets, timeframe, count):

    scanner_results = {}

    if not markets:
        return scanner_results

    for market_name, market_symbol in markets.items():

        try:

            df = cached_market_data(
                market_symbol,
                timeframe,
                count
            )

            if df is None or df.empty:
                continue

            if len(df) < 50:
                continue

            result = ai_signal(
                df,
                timeframe
            )

            scanner_results[market_symbol] = {
                "market": market_name,
                "symbol": market_symbol,

                # Main AI Signal
                "signal": result.get("signal", "WAIT"),
                "confidence": result.get("confidence", 0),
                "score": result.get("score", 0),

                # Signal Analysis
                "reasons": result.get("reasons", []),
                "setup": result.get("setup"),

                # Entry Readiness
                "entry_ready": result.get("entry_ready", False),
                "readiness_reasons": result.get(
                    "readiness_reasons", []
                ),

                # Hybrid SMC + Technical Data
                "structure": result.get("structure", {}),
                "liquidity": result.get("liquidity", {}),
                "candle": result.get("candle", {}),
                "displacement": result.get("displacement", {}),
                "fvg": result.get("fvg", [])

            }

        except Exception as e:

            scanner_results[market_symbol] = {
                "market": market_name,
                "symbol": market_symbol,
                "signal": "ERROR",
                "confidence": 0,
                "score": 0,
                "reasons": [str(e)],
                "setup": None,
                "entry_ready": False,
                "readiness_reasons": [],
                "structure": {},
                "liquidity": {},
                "candle": {},
                "displacement": {},
                "fvg": []
            }

    return scanner_results



# ==============================================================
# 14C. HYBRID MULTI-MARKET NOTIFICATION ENGINE
# ==============================================================

def process_multi_market_notifications(
    scanner_results,
    timeframe
):

    if "multi_market_signal_states" not in st.session_state:
        st.session_state.multi_market_signal_states = {}

    states = st.session_state.multi_market_signal_states

    for market_symbol, result in scanner_results.items():

        signal = result.get("signal", "WAIT")
        setup = result.get("setup")

        state_key = f"{market_symbol}_{timeframe}"

        previous = states.get(state_key, {
            "signal": "WAIT",
            "ready": False
        })

        previous_signal = previous.get("signal", "WAIT")
        previous_ready = previous.get("ready", False)

        # Reset when signal returns to WAIT
        if signal not in ("BUY", "SELL"):

            states[state_key] = {
                "signal": "WAIT",
                "ready": False
            }

            continue

        # Require complete trade setup
        if not isinstance(setup, dict):
            continue

        required_fields = [
            "direction",
            "entry",
            "stop_loss",
            "tp1",
            "tp2",
            "tp3"
        ]

        if not all(field in setup for field in required_fields):
            continue

        try:

            if setup["direction"] != signal:
                continue

            entry = float(setup["entry"])
            stop_loss = float(setup["stop_loss"])
            tp1 = float(setup["tp1"])
            tp2 = float(setup["tp2"])
            tp3 = float(setup["tp3"])

            values = [
                entry,
                stop_loss,
                tp1,
                tp2,
                tp3
            ]

            if not all(pd.notna(value) for value in values):
                continue

            if signal == "BUY":
                valid_levels = (
                    stop_loss < entry < tp1 < tp2 < tp3
                )
            else:
                valid_levels = (
                    stop_loss > entry > tp1 > tp2 > tp3
                )

            if not valid_levels:
                continue

        except (ValueError, TypeError):
            continue

        # Hybrid readiness from AI engine
        ready = bool(result.get("entry_ready", False))

        reasons = result.get("reasons", [])

        if isinstance(reasons, list):
            reasons_text = "\n".join(
                f"- {reason}" for reason in reasons
            )
        else:
            reasons_text = str(reasons)

        readiness_reasons = result.get(
            "readiness_reasons", []
        )

        if isinstance(readiness_reasons, list):
            readiness_text = "\n".join(
                f"- {reason}" for reason in readiness_reasons
            )
        else:
            readiness_text = str(readiness_reasons)

        market_name = result.get("market", market_symbol)

        details = (
            f"Signal: {signal}\n"
            f"Market: {market_name}\n"
            f"Confidence Score: {result.get('confidence', 0)}%\n"
            f"AI Score: {result.get('score', 0)}\n"
            f"Timeframe: {timeframe}\n\n"

            f"ENTRY: {entry:g}\n"
            f"STOP LOSS: {stop_loss:g}\n"
            f"TP1: {tp1:g}\n"
            f"TP2: {tp2:g}\n"
            f"TP3: {tp3:g}\n\n"

            f"Analysis Reasons:\n{reasons_text}"
        )

        signal_changed = signal != previous_signal

        # ------------------------------------------------------
        # POTENTIAL SIGNAL
        # ------------------------------------------------------

        if signal_changed:

            if ready:

                details += (
                    "\n\nENTRY CONFIRMATION:\n"
                    + readiness_text
                )

                dispatch_notification(
                    f"{signal} - ENTRY READY",
                    market_name,
                    timeframe,
                    details
                )

            else:

                dispatch_notification(
                    f"{signal} POTENTIAL SIGNAL",
                    market_name,
                    timeframe,
                    details
                )

        # ------------------------------------------------------
        # ENTRY READY
        # ------------------------------------------------------

        elif ready and not previous_ready:

            details += (
                "\n\nENTRY CONFIRMATION:\n"
                + readiness_text
            )

            dispatch_notification(
                f"{signal} ENTRY READY",
                market_name,
                timeframe,
                details
            )

        # Save state
        states[state_key] = {
            "signal": signal,
            "ready": ready
        }

    st.session_state.multi_market_signal_states = states


# ==============================================================
# 15. NAVIGATION
# ==============================================================

pages = [
    "Dashboard",
    "Live Market",
    "AI Analysis",
    "Technical Analysis",
    "Risk Management",
    "Trading Journal",
    "Backtesting",
    "Settings"
]

st.sidebar.title("📈 ADVANCED AI")
st.sidebar.caption("Trading Assistant V4.1")

st.session_state.nav_page = st.sidebar.radio(
    "Navigation",
    pages,
    index=pages.index(st.session_state.nav_page)
)

st.sidebar.divider()



# ==============================================================
# 16. DERIV SYMBOL SELECTION + MULTI-MARKET SCANNER
# ==============================================================

with st.spinner("Connecting to Deriv..."):

    symbols, deriv_error = get_deriv_symbols()

if not symbols:

    st.error("Deriv connection or market-data request failed.")

    st.warning(
        "The application could not retrieve market symbols."
    )

    st.code(str(deriv_error))

    st.caption(
        "This diagnostic message helps identify whether "
        "the problem is a timeout, WebSocket connection, "
        "or Deriv API response."
    )

    if st.button("Retry Deriv Connection"):

        st.cache_data.clear()
        st.rerun()

    st.stop()


st.sidebar.success("Deriv Connected")

# --------------------------------------------------------------
# MAIN CHART MARKET SELECTION
# --------------------------------------------------------------

symbol_names = list(symbols.keys())

if st.session_state.selected_symbol not in symbols.values():

    preferred = next(
        (
            name for name in symbol_names
            if "gold" in name.lower()
            or "xau" in name.lower()
        ),
        symbol_names[0]
    )

    st.session_state.selected_symbol = symbols[preferred]


selected_name = st.sidebar.selectbox(
    "Market - Chart",
    symbol_names,
    index=next(
        i for i, name in enumerate(symbol_names)
        if symbols[name] == st.session_state.selected_symbol
    )
)

symbol = symbols[selected_name]

st.session_state.selected_symbol = symbol


# --------------------------------------------------------------
# MULTI-MARKET SCANNER SELECTION
# --------------------------------------------------------------

st.sidebar.divider()

st.sidebar.subheader("AI Multi-Market Scanner")

scanner_symbols, scanner_error = get_scanner_symbols()

if scanner_symbols:

    scanner_options = list(scanner_symbols.keys())

    if "scanner_markets" not in st.session_state:

        st.session_state.scanner_markets = scanner_options.copy()

    else:

        st.session_state.scanner_markets = [
            name
            for name in st.session_state.scanner_markets
            if name in scanner_symbols
        ]

    if not st.session_state.scanner_markets:

        st.session_state.scanner_markets = scanner_options.copy()

    selected_scanner_names = st.sidebar.multiselect(
        "Markets to Monitor",
        options=scanner_options,
        key="scanner_markets"
    )

    selected_scanner_symbols = {
        name: scanner_symbols[name]
        for name in selected_scanner_names
    }

    st.sidebar.caption(
        f"{len(selected_scanner_symbols)} markets selected "
        "for scanner monitoring."
    )

else:

    selected_scanner_symbols = {}

    st.sidebar.warning(
        "Scanner markets unavailable. "
        + str(scanner_error)
    )


# --------------------------------------------------------------
# TIMEFRAME
# --------------------------------------------------------------

timeframe = st.sidebar.selectbox(
    "Timeframe",
    list(TIMEFRAMES.keys()),
    index=list(TIMEFRAMES.keys()).index(
        st.session_state.timeframe
    )
)

st.session_state.timeframe = timeframe


# --------------------------------------------------------------
# HISTORICAL CANDLES
# --------------------------------------------------------------

count = st.sidebar.select_slider(
    "Historical Candles",
    options=[100, 200, 300, 500, 1000, 1500, 2000],
    value=st.session_state.candle_count
)

st.session_state.candle_count = count



# ==============================================================
# 17. COMMON FUNCTIONS
# ==============================================================

def load_data():

    return cached_market_data(
        symbol,
        timeframe,
        count
    )


def show_metrics(df):

    if df.empty:
        st.warning("No data.")
        return

    last = df.iloc[-1]

    c1, c2, c3, c4 = st.columns(4)

    c1.metric("Price", f"{last['close']:.5f}")
    c2.metric("RSI", f"{last['RSI']:.2f}")
    c3.metric("EMA20", f"{last['EMA20']:.5f}")
    c4.metric("ATR", f"{last['ATR']:.5f}")


# ==============================================================
# 18. DASHBOARD
# ==============================================================

if st.session_state.nav_page == "Dashboard":

    st.title("Advanced AI Trading Assistant")

    st.caption(
        "TradingView-style chart | Deriv Data | AI Analysis"
    )

    df = load_data()

    if not df.empty:

        show_metrics(df)

        signal = ai_signal(df, timeframe)

        process_signal_notifications(
            df,
            signal,
            selected_name,
            timeframe
        )

        structure = market_structure(df)

        left, right = st.columns(2)

        with left:

            st.subheader("AI Market Bias")

            if signal["signal"] == "BUY":
                st.success("BUY BIAS")

            elif signal["signal"] == "SELL":
                st.error("SELL BIAS")

            else:
                st.warning("WAIT")

            st.write(
                "Confidence estimate:",
                f"{signal['confidence']}%"
            )

        with right:

            st.subheader("Market Structure")
            st.write(structure)

        tradingview_chart(
            df,
            selected_name,
            timeframe
        )

    else:

        st.warning("Market data unavailable.")

        if st.session_state.deriv_data_error:
            st.code(st.session_state.deriv_data_error)

    st.subheader("Analysis Modules")

    modules = [
        "Market Structure",
        "Liquidity Analysis",
        "Supply & Demand",
        "ICT / Smart Money",
        "Candle Range Theory",
        "Advanced Price Action",
        "Time & Sessions",
        "Multi-Timeframe",
        "Fibonacci",
        "Volume & Behaviour",
        "Fundamental Analysis",
        "Risk & Execution"
    ]

    cols = st.columns(3)

    for i, module in enumerate(modules):

        cols[i % 3].markdown(
            f"**{i + 1}. {module}**"
        )




# ==============================================================
# 19. ADVANCED LIVE MARKET + MULTI-MARKET AI + ACTIVE TRADES
# ==============================================================

elif st.session_state.nav_page == "Live Market":

    st.title("Advanced AI Trading Dashboard")

    st.caption(
        "Deriv Live Data | Hybrid SMC + Technical Analysis "
        "| Multi-Market Scanner"
    )

    st.info(
        "AI monitors multiple markets simultaneously. "
        "All trade entries require your manual confirmation."
    )

    @st.fragment(run_every="15s")
    def live_market():

        # ------------------------------------------------------
        # 1. MULTI-MARKET AI SCANNER
        # ------------------------------------------------------

        st.subheader("Multi-Market AI Scanner")

        scanner_results = run_multi_market_scanner(
            selected_scanner_symbols,
            timeframe,
            count
        )

        if scanner_results:

            other_market_results = {
                market_symbol: result
                for market_symbol, result in scanner_results.items()
                if market_symbol != symbol
            }

            process_multi_market_notifications(
                other_market_results,
                timeframe
            )

            scanner_rows = []

            for market_symbol, result in scanner_results.items():

                scanner_rows.append({
                    "Market": result.get("market", market_symbol),
                    "Symbol": market_symbol,
                    "Signal": result.get("signal", "WAIT"),
                    "Confidence": (
                        f"{result.get('confidence', 0)}%"
                    ),
                    "Score": result.get("score", 0),
                    "Entry Status": (
                        "ENTRY READY"
                        if result.get("entry_ready", False)
                        else "WAITING"
                    )
                })

            st.dataframe(
                pd.DataFrame(scanner_rows),
                use_container_width=True,
                hide_index=True
            )

            # --------------------------------------------------
            # SCANNER SUMMARY
            # --------------------------------------------------

            buy_count = sum(
                1 for r in scanner_results.values()
                if r.get("signal") == "BUY"
            )

            sell_count = sum(
                1 for r in scanner_results.values()
                if r.get("signal") == "SELL"
            )

            ready_count = sum(
                1 for r in scanner_results.values()
                if r.get("entry_ready", False)
            )

            wait_count = sum(
                1 for r in scanner_results.values()
                if r.get("signal") == "WAIT"
            )

            error_count = sum(
                1 for r in scanner_results.values()
                if r.get("signal") == "ERROR"
            )

            a, b, c, d, e = st.columns(5)

            a.metric("BUY", buy_count)
            b.metric("SELL", sell_count)
            c.metric("ENTRY READY", ready_count)
            d.metric("WAIT", wait_count)
            e.metric("ERROR", error_count)

            # --------------------------------------------------
            # INDIVIDUAL MARKET SETUPS
            # --------------------------------------------------

            st.divider()

            st.subheader("Individual Market Setups")

            for market_symbol, result in scanner_results.items():

                signal = result.get("signal", "WAIT")
                setup = result.get("setup")
                entry_ready = bool(
                    result.get("entry_ready", False)
                )

                market_name = result.get(
                    "market",
                    market_symbol
                )

                with st.container(border=True):

                    st.markdown(
                        f"### {market_name}"
                    )

                    st.caption(
                        f"Symbol: {market_symbol} | "
                        f"Timeframe: {timeframe}"
                    )

                    if signal == "BUY":

                        st.success("BUY POTENTIAL SIGNAL")

                    elif signal == "SELL":

                        st.error("SELL POTENTIAL SIGNAL")

                    elif signal == "ERROR":

                        st.error("Market analysis error")

                    else:

                        st.warning("WAIT - No potential setup")

                    x1, x2, x3 = st.columns(3)

                    x1.metric("Signal", signal)

                    x2.metric(
                        "Confidence",
                        f"{result.get('confidence', 0)}%"
                    )

                    x3.metric(
                        "AI Score",
                        result.get("score", 0)
                    )

                    if setup and isinstance(setup, dict):

                        st.divider()

                        st.write(
                            f"**Direction:** "
                            f"{setup.get('direction', signal)}"
                        )

                        p1, p2 = st.columns(2)

                        p1.metric(
                            "Entry",
                            f"{float(setup['entry']):.5f}"
                        )

                        p2.metric(
                            "Stop Loss",
                            f"{float(setup['stop_loss']):.5f}"
                        )

                        p1, p2, p3 = st.columns(3)

                        p1.metric(
                            "TP1",
                            f"{float(setup['tp1']):.5f}"
                        )

                        p2.metric(
                            "TP2",
                            f"{float(setup['tp2']):.5f}"
                        )

                        p3.metric(
                            "TP3",
                            f"{float(setup['tp3']):.5f}"
                        )

                        # --------------------------------------
                        # ENTRY READINESS
                        # --------------------------------------

                        if entry_ready:

                            st.success("ENTRY READY")

                            readiness_reasons = result.get(
                                "readiness_reasons",
                                []
                            )

                            for reason in readiness_reasons:
                                st.write("•", reason)

                            # Check existing active duplicate.
                            trade_symbol = symbols.get(
                                market_name,
                                market_symbol
                            )

                            existing_active = any(
                                trade.get("status") == "ACTIVE"
                                and trade.get("symbol") == trade_symbol
                                and trade.get("timeframe") == timeframe
                                and trade.get("direction") == signal
                                and abs(
                                    float(trade.get("entry", 0))
                                    - float(setup["entry"])
                                ) < 0.0000001
                                for trade in st.session_state.get(
                                    "confirmed_trades",
                                    []
                                )
                            )

                            if existing_active:

                                st.info(
                                    "This setup already has an "
                                    "ACTIVE confirmed trade."
                                )

                            else:

                                st.warning(
                                    "Review all levels before "
                                    "confirming this trade."
                                )

                                if st.button(
                                    f"CONFIRM {signal} - {market_name}",
                                    key=(
                                        f"scanner_confirm_"
                                        f"{market_symbol}_{timeframe}"
                                    ),
                                    type="primary",
                                    use_container_width=True
                                ):

                                    confirmed = confirm_trade_setup(
                                        setup,
                                        market_name,
                                        timeframe
                                    )

                                    if confirmed:

                                        st.success(
                                            f"{market_name} trade "
                                            "confirmed successfully."
                                        )

                                        st.rerun()

                        else:

                            st.warning(
                                "ENTRY NOT READY - "
                                "Waiting for confirmation conditions."
                            )

                            readiness_reasons = result.get(
                                "readiness_reasons",
                                []
                            )

                            for reason in readiness_reasons:
                                st.write("•", reason)

                    else:

                        st.caption(
                            "No valid trade setup available."
                        )

        else:

            st.warning(
                "No scanner results. Select markets in Settings "
                "or the sidebar."
            )

        st.divider()

        # ------------------------------------------------------
        # 2. SELECTED MARKET LIVE CHART
        # ------------------------------------------------------

        st.subheader("Selected Market Chart")

        live_df = load_data()

        if live_df.empty:

            st.error("Market data unavailable.")

            if st.session_state.deriv_data_error:
                st.code(st.session_state.deriv_data_error)

            return

        live_result = ai_signal(
            live_df,
            timeframe
        )

        process_signal_notifications(
            live_df,
            live_result,
            selected_name,
            timeframe
        )

        # ------------------------------------------------------
        # 3. MONITOR ALL CONFIRMED TRADES
        # ------------------------------------------------------

        monitor_confirmed_trade(live_df)

        st.divider()

        # ------------------------------------------------------
        # 4. ACTIVE TRADES DASHBOARD
        # ------------------------------------------------------

        st.subheader("Active Trades Dashboard")

        all_trades = st.session_state.get(
            "confirmed_trades",
            []
        )

        active_trades = [
            trade for trade in all_trades
            if trade.get("status") == "ACTIVE"
        ]

        closed_trades = [
            trade for trade in all_trades
            if trade.get("status") == "CLOSED"
        ]

        cancelled_trades = [
            trade for trade in all_trades
            if trade.get("status") == "CANCELLED"
        ]

        x1, x2, x3 = st.columns(3)

        x1.metric("ACTIVE", len(active_trades))
        x2.metric("CLOSED", len(closed_trades))
        x3.metric("CANCELLED", len(cancelled_trades))

        if active_trades:

            st.subheader("Open Positions")

            for trade in active_trades:

                with st.container(border=True):

                    st.write(
                        f"**{trade['market']} - "
                        f"{trade['direction']}**"
                    )

                    st.caption(
                        f"Symbol: {trade.get('symbol', '')} | "
                        f"Timeframe: {trade['timeframe']} | "
                        f"ID: {trade['id']}"
                    )

                    p1, p2 = st.columns(2)

                    p1.metric(
                        "Entry",
                        f"{trade['entry']:.5f}"
                    )

                    p2.metric(
                        "Current Price",
                        (
                            f"{trade['last_price']:.5f}"
                            if trade.get("last_price") is not None
                            else "Waiting"
                        )
                    )

                    p1, p2 = st.columns(2)

                    p1.metric(
                        "Stop Loss",
                        f"{trade['sl']:.5f}"
                    )

                    p2.metric(
                        "TP1",
                        f"{trade['tp1']:.5f}"
                    )

                    p1, p2 = st.columns(2)

                    p1.metric(
                        "TP2",
                        f"{trade['tp2']:.5f}"
                    )

                    p2.metric(
                        "TP3",
                        f"{trade['tp3']:.5f}"
                    )

                    st.success("TRADE ACTIVE")

                    if trade.get("monitor_error"):

                        st.warning(
                            "Monitoring issue: "
                            + str(trade["monitor_error"])
                        )

                    if st.button(
                        "CANCEL THIS TRADE",
                        key=f"cancel_trade_{trade['id']}",
                        use_container_width=True
                    ):

                        cancelled = cancel_confirmed_trade(
                            trade["id"]
                        )

                        if cancelled:

                            st.success("Trade cancelled.")

                            st.rerun()

        else:

            st.info(
                "No active trades. Confirm an ENTRY READY setup "
                "to add a trade."
            )

        # ------------------------------------------------------
        # 5. TRADE HISTORY
        # ------------------------------------------------------

        st.divider()

        st.subheader("Trade History")

        if all_trades:

            history_rows = []

            for trade in all_trades:

                history_rows.append({
                    "Market": trade.get("market"),
                    "Symbol": trade.get("symbol"),
                    "Direction": trade.get("direction"),
                    "Timeframe": trade.get("timeframe"),
                    "Entry": trade.get("entry"),
                    "Stop Loss": trade.get("sl"),
                    "TP1": trade.get("tp1"),
                    "TP2": trade.get("tp2"),
                    "TP3": trade.get("tp3"),
                    "Status": trade.get("status"),
                    "Confirmed At": trade.get("confirmed_at")
                })

            st.dataframe(
                pd.DataFrame(history_rows),
                use_container_width=True,
                hide_index=True
            )

        else:

            st.info("No confirmed trade history yet.")

        # ------------------------------------------------------
        # 6. CHART METRICS
        # ------------------------------------------------------

        st.divider()

        st.subheader("Market Chart")

        show_metrics(live_df)

        tradingview_chart(
            live_df,
            selected_name,
            timeframe
        )

        st.caption(
            "Last data refresh: "
            + datetime.now().strftime("%H:%M:%S")
        )

        st.warning(
            "AI analysis is rule-based and not a guaranteed "
            "prediction. All entries require manual confirmation. "
            "No broker orders are placed automatically."
        )

    # ----------------------------------------------------------
    # RUN LIVE DASHBOARD
    # ----------------------------------------------------------

    live_market()

    if st.button(
        "REFRESH ALL MARKETS NOW",
        use_container_width=True
    ):

        st.cache_data.clear()
        st.rerun()





# ==============================================================
# 20. AI ANALYSIS - ADVANCED TRADE PLANNER
# ==============================================================

elif st.session_state.nav_page == "AI Analysis":

    st.title("AI Analysis Engine")

    df = load_data()

    if df.empty:

        st.error("Market data unavailable.")

        if st.session_state.deriv_data_error:
            st.code(st.session_state.deriv_data_error)

    else:

        result = ai_signal(df, timeframe)

        process_signal_notifications(
            df,
            result,
            selected_name,
            timeframe
        )

        monitor_confirmed_trade(df)

        # ------------------------------------------------------
        # MARKET SIGNAL
        # ------------------------------------------------------

        st.subheader("Market Signal")

        if result["signal"] == "BUY":
            st.success("BUY POTENTIAL SIGNAL")

        elif result["signal"] == "SELL":
            st.error("SELL POTENTIAL SIGNAL")

        else:
            st.warning("WAIT - No potential setup")

        a, b, c = st.columns(3)

        a.metric("Signal", result["signal"])
        b.metric(
            "Confidence Estimate",
            f"{result['confidence']}%"
        )
        c.metric("Analysis Score", result["score"])

        # ------------------------------------------------------
        # ANALYSIS REASONS
        # ------------------------------------------------------

        st.subheader("Analysis Reasons")

        for reason in result["reasons"]:
            st.write("•", reason)

        setup = result.get("setup")
        entry_ready = bool(result.get("entry_ready", False))

        # ------------------------------------------------------
        # TRADE SETUP PLANNER
        # ------------------------------------------------------

        if setup:

            st.divider()

            st.subheader("Trade Setup Planner")

            st.caption(
                "Technical levels generated by the Hybrid "
                "SMC + Technical Analysis Engine."
            )

            st.write(f"**Direction:** {setup['direction']}")
            st.write(f"**Market:** {selected_name}")
            st.write(f"**Timeframe:** {timeframe}")

            x1, x2 = st.columns(2)

            x1.metric("Entry", f"{setup['entry']:.5f}")
            x2.metric(
                "Stop Loss",
                f"{setup['stop_loss']:.5f}"
            )

            x1, x2, x3 = st.columns(3)

            x1.metric("TP1 - 1:1", f"{setup['tp1']:.5f}")
            x2.metric("TP2 - 1:2", f"{setup['tp2']:.5f}")
            x3.metric("TP3 - 1:3", f"{setup['tp3']:.5f}")

            st.info(
                "Estimated time to TP2: "
                + setup["estimated_time"]
            )

            # --------------------------------------------------
            # ENTRY READINESS
            # --------------------------------------------------

            st.divider()

            st.subheader("Entry Confirmation")

            if entry_ready:

                st.success(
                    "ENTRY READY - Confirmation conditions met."
                )

                readiness_reasons = result.get(
                    "readiness_reasons", []
                )

                for reason in readiness_reasons:
                    st.write("•", reason)

                st.warning(
                    "Review the entry, Stop Loss and Take Profit "
                    "levels before confirming."
                )

                if st.button(
                    "CONFIRM TRADE",
                    type="primary",
                    use_container_width=True,
                    key="confirm_ai_trade"
                ):

                    confirmed = confirm_trade_setup(
                        setup,
                        selected_name,
                        timeframe
                    )

                    if confirmed:
                        st.success(
                            "Trade confirmed and added to "
                            "Active Trades."
                        )

            else:

                st.warning(
                    "ENTRY NOT READY - Wait for additional "
                    "confirmation before entering."
                )

                readiness_reasons = result.get(
                    "readiness_reasons", []
                )

                for reason in readiness_reasons:
                    st.write("•", reason)

                st.caption(
                    "A potential BUY/SELL signal is not "
                    "automatically an entry."
                )

        else:

            st.info(
                "No valid trade setup is currently available."
            )

        # ------------------------------------------------------
        # ACTIVE CONFIRMED TRADES
        # ------------------------------------------------------

        st.divider()

        st.subheader("Active Confirmed Trades")

        active_trades = [
            trade
            for trade in st.session_state.get(
                "confirmed_trades", []
            )
            if trade.get("status") == "ACTIVE"
        ]

        if active_trades:

            for trade in active_trades:

                with st.container(border=True):

                    st.write(
                        f"**{trade['market']} - "
                        f"{trade['direction']}**"
                    )

                    st.caption(
                        f"Timeframe: {trade['timeframe']} | "
                        f"ID: {trade['id']}"
                    )

                    x1, x2 = st.columns(2)

                    x1.metric(
                        "Entry",
                        f"{trade['entry']:.5f}"
                    )

                    x2.metric(
                        "Stop Loss",
                        f"{trade['sl']:.5f}"
                    )

                    x1, x2, x3 = st.columns(3)

                    x1.metric("TP1", f"{trade['tp1']:.5f}")
                    x2.metric("TP2", f"{trade['tp2']:.5f}")
                    x3.metric("TP3", f"{trade['tp3']:.5f}")

                    if st.button(
                        "CANCEL TRADE",
                        key=f"cancel_{trade['id']}",
                        use_container_width=True
                    ):

                        cancelled = cancel_confirmed_trade(
                            trade["id"]
                        )

                        if cancelled:
                            st.success("Trade cancelled.")
                            st.rerun()

        else:

            st.info("No active confirmed trades.")

        # ------------------------------------------------------
        # MARKET STRUCTURE
        # ------------------------------------------------------

        st.divider()

        st.subheader("Market Structure")
        st.json(market_structure(df))

        st.subheader("Liquidity Analysis")
        st.json(liquidity_analysis(df))

        # ------------------------------------------------------
        # CHART
        # ------------------------------------------------------

        tradingview_chart(
            df,
            selected_name,
            timeframe
        )

        st.warning(
            "This is a rule-based analysis engine, not a "
            "guaranteed prediction. Trade confirmation is manual. "
            "No broker order is placed automatically."
        )




# ==============================================================
# 21. TECHNICAL ANALYSIS
# ==============================================================

elif st.session_state.nav_page == "Technical Analysis":

    st.title("Advanced Technical Analysis")

    df = load_data()

    if df.empty:

        st.error("No market data.")

        if st.session_state.deriv_data_error:
            st.code(st.session_state.deriv_data_error)

    else:

        tabs = st.tabs([
            "Structure",
            "Liquidity",
            "ICT / SMC",
            "Price Action",
            "Fibonacci",
            "Supply & Demand",
            "CRT",
            "Sessions",
            "Multi-Timeframe",
            "Volume"
        ])

        with tabs[0]:

            st.subheader("Market Structure")

            st.json(market_structure(df))

            st.write("HH = Higher High | HL = Higher Low")
            st.write("LH = Lower High | LL = Lower Low")
            st.write("BOS = Break of Structure")
            st.write("CHoCH / MSS = Possible market direction change")
            st.write("Internal and External Structure")
            st.write("Premium, Discount and Dealing Range")

        with tabs[1]:

            st.subheader("Liquidity Analysis")

            st.json(liquidity_analysis(df))

            st.write("BSL = Buy-Side Liquidity")
            st.write("SSL = Sell-Side Liquidity")
            st.write("EQH = Equal Highs")
            st.write("EQL = Equal Lows")
            st.write("Previous Day High / Low")
            st.write("Previous Week High / Low")
            st.write("Session High / Low")

            st.info(
                "Hidden liquidity and liquidity engineering "
                "are price-action estimates, not directly "
                "observed hidden order-book data."
            )

        with tabs[2]:

            st.subheader("ICT / Smart Money Concepts")

            gaps = detect_fvg(df)

            if gaps:

                st.dataframe(
                    pd.DataFrame(gaps),
                    use_container_width=True
                )

            else:
                st.info("No FVG found.")

            st.write("Order Blocks")
            st.write("Breaker Blocks")
            st.write("Mitigation Blocks")
            st.write("Rejection Blocks")
            st.write("Inverse FVG")
            st.write("Imbalance")
            st.write("Displacement")
            st.write("Optimal Trade Entry")
            st.write("Consequent Encroachment")

        with tabs[3]:

            st.subheader("Advanced Price Action")

            st.write(
                "Latest Candle:",
                candle_analysis(df)
            )

            st.write(
                "Pin Bar | Engulfing | Doji | Inside Bar"
            )

            st.write(
                "Outside Bar | Momentum | Compression"
            )

            st.write(
                "Breakout & Retest | Failed Breakout"
            )

        with tabs[4]:

            st.subheader("Fibonacci Analysis")

            recent = df.tail(100)

            high = recent["high"].max()
            low = recent["low"].min()

            difference = high - low

            levels = {
                "0.0%": high,
                "23.6%": high - difference * 0.236,
                "38.2%": high - difference * 0.382,
                "50.0%": high - difference * 0.5,
                "61.8%": high - difference * 0.618,
                "70.5%": high - difference * 0.705,
                "78.6%": high - difference * 0.786,
                "100%": low
            }

            st.dataframe(
                pd.DataFrame(
                    list(levels.items()),
                    columns=["Level", "Price"]
                ),
                use_container_width=True
            )

            st.write("OTE: 62%–79% retracement area.")

        with tabs[5]:

            st.subheader("Supply & Demand")

            recent = df.tail(100)

            st.metric(
                "Potential Supply",
                f"{recent['high'].max():.5f}"
            )

            st.metric(
                "Potential Demand",
                f"{recent['low'].min():.5f}"
            )

            st.write("Fresh / Mitigated / Strong / Weak Zones")
            st.write("Rally-Base-Drop | Drop-Base-Rally")
            st.write("Rally-Base-Rally | Drop-Base-Drop")

        with tabs[6]:

            st.subheader("Candle Range Theory")

            last = df.iloc[-1]

            st.write("Candle High:", last["high"])
            st.write("Candle Low:", last["low"])

            st.write(
                "Range:",
                last["high"] - last["low"]
            )

            st.write("Range Manipulation | False Breakout")
            st.write("Reversal Confirmation | CRT Entry")

        with tabs[7]:

            st.subheader("Time & Sessions")

            st.write("Asian Session")
            st.write("London Session")
            st.write("New York Session")
            st.write("Kill Zones")
            st.write("London / New York Open")
            st.write("Daily / Weekly Opening Price")
            st.write("ICT Macros")

            st.info(
                "Session calculations require timezone-aware "
                "session definitions and daylight-saving handling."
            )

        with tabs[8]:

            st.subheader("Multi-Timeframe Analysis")

            st.write("H4: Major direction")
            st.write("H1: Structure and bias")
            st.write("M15: Setup identification")
            st.write("M5: Entry confirmation")
            st.write("M1: Precision entry")

            st.info(
                "Full simultaneous multi-timeframe data analysis "
                "will be implemented in a later development stage."
            )

        with tabs[9]:

            st.subheader("Volume & Market Behaviour")

            st.metric(
                "ATR",
                f"{df['ATR'].iloc[-1]:.5f}"
            )

            st.write("Tick Volume")
            st.write("Volume Spikes")
            st.write("Volume Divergence")
            st.write("Momentum Analysis")
            st.write("Relative Strength / Weakness")

            st.info(
                "Deriv candle range is not the same as "
                "verified traded volume."
            )


# ==============================================================
# 22. RISK MANAGEMENT
# ==============================================================

elif st.session_state.nav_page == "Risk Management":

    st.title("Risk Management Engine")

    balance = st.number_input(
        "Account Balance ($)",
        min_value=1.0,
        value=float(st.session_state.balance)
    )

    risk = st.number_input(
        "Risk Per Trade (%)",
        min_value=0.1,
        max_value=5.0,
        value=0.5
    )

    entry = st.number_input(
        "Entry Price",
        min_value=0.0,
        value=0.0,
        format="%.5f"
    )

    sl = st.number_input(
        "Stop Loss",
        min_value=0.0,
        value=0.0,
        format="%.5f"
    )

    rr = st.selectbox(
        "Risk Reward",
        [1, 2, 3, 4, 5],
        index=1
    )

    if entry > 0 and sl > 0:

        risk_amount = balance * risk / 100
        distance = abs(entry - sl)

        target = (
            entry + distance * rr
            if entry > sl
            else entry - distance * rr
        )

        a, b, c = st.columns(3)

        a.metric("Risk Amount", f"${risk_amount:.2f}")
        b.metric("SL Distance", f"{distance:.5f}")
        c.metric("Estimated TP", f"{target:.5f}")

        st.warning(
            "This is not a broker-accurate lot-size calculator. "
            "Position sizing requires actual instrument "
            "contract specifications."
        )

    st.subheader("Risk Rules")

    st.write("- Risk 0.25%–0.5% per trade.")
    st.write("- Avoid random trades before major news.")
    st.write("- Wait for spread to settle.")
    st.write("- SL at technical invalidation.")
    st.write("- Never increase lot size to recover losses.")
    st.write("- Respect daily drawdown limits.")


# ==============================================================
# 23. TRADING JOURNAL
# ==============================================================

elif st.session_state.nav_page == "Trading Journal":

    st.title("Trading Journal")

    with st.form("journal_form"):

        market = st.text_input("Market", value=symbol)

        direction = st.selectbox(
            "Direction",
            ["BUY", "SELL"]
        )

        result = st.selectbox(
            "Result",
            ["Win", "Loss", "Break Even"]
        )

        pnl = st.number_input(
            "Profit / Loss ($)",
            value=0.0
        )

        notes = st.text_area("Notes")

        submit = st.form_submit_button("Save Trade")

        if submit:

            st.session_state.journal.append({
                "Date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "Market": market,
                "Direction": direction,
                "Result": result,
                "Profit/Loss": pnl,
                "Notes": notes
            })

            st.success("Trade saved.")

    if st.session_state.journal:

        journal_df = pd.DataFrame(
            st.session_state.journal
        )

        st.dataframe(
            journal_df,
            use_container_width=True
        )

        st.download_button(
            "Download CSV",
            journal_df.to_csv(index=False).encode("utf-8"),
            "trading_journal.csv",
            "text/csv"
        )

        st.metric(
            "Total P/L",
            f"${journal_df['Profit/Loss'].sum():.2f}"
        )

    else:
        st.info("No journal entries yet.")


# ==============================================================
# 24. BACKTESTING
# ==============================================================

elif st.session_state.nav_page == "Backtesting":

    st.title("Strategy Backtesting")

    df = load_data()

    if len(df) < 200:

        st.warning("Insufficient historical candles.")

    else:

        test = df.copy()

        test["Position"] = (
            test["EMA20"] > test["EMA50"]
        ).astype(int)

        test["Return"] = test["close"].pct_change()

        test["Strategy"] = (
            test["Position"].shift(1)
            * test["Return"]
        )

        test["Equity"] = (
            1 + test["Strategy"].fillna(0)
        ).cumprod()

        performance = (
            test["Equity"].iloc[-1] - 1
        ) * 100

        st.metric(
            "Historical Strategy Return",
            f"{performance:.2f}%"
        )

        fig = go.Figure()

        fig.add_trace(
            go.Scatter(
                x=test["time"],
                y=test["Equity"],
                name="Strategy Equity"
            )
        )

        fig.update_layout(
            title="EMA Strategy Equity Curve",
            template="plotly_white",
            height=400
        )

        st.plotly_chart(
            fig,
            use_container_width=True
        )

        st.warning(
            "Basic backtest. Spread, commission, slippage "
            "and execution differences are not included."
        )


# ==============================================================
# 25. SETTINGS
# ==============================================================

elif st.session_state.nav_page == "Settings":

    st.title("Application Settings")

    st.success("Data Provider: Deriv")
    st.info("Trading Mode: Manual Confirmation")

    st.write("Chart: TradingView Lightweight Charts")
    st.write("Theme: TradingView Light")
    st.write("Maximum candles:", MAX_CANDLES)

    st.write(
        "Timeframes:",
        ", ".join(TIMEFRAMES.keys())
    )

    st.subheader("Development Modules")

    roadmap = {
        "Market Structure": "Basic",
        "Liquidity Analysis": "Basic",
        "Supply & Demand": "Foundation",
        "ICT / Smart Money": "Foundation",
        "CRT": "Foundation",
        "Advanced Price Action": "Basic",
        "Time & Sessions": "Foundation",
        "Multi-Timeframe": "Next Stage",
        "Fibonacci": "Basic",
        "Volume Analysis": "Foundation",
        "Fundamental Analysis": "External Data Required",
        "Trade Execution & Risk": "Basic"
    }

    st.dataframe(
        pd.DataFrame(
            list(roadmap.items()),
            columns=["Module", "Status"]
        ),
        use_container_width=True
    )

    if st.button("Refresh Deriv Symbols"):
        st.cache_data.clear()
        st.rerun()

    st.divider()

    # TELEGRAM NOTIFICATION CENTER

    st.subheader("Notification Center")

    st.session_state.telegram_enabled = st.toggle(
        "Enable Telegram Alerts",
        value=st.session_state.telegram_enabled
    )

    st.caption(
        "Website alerts remain enabled. Telegram alerts "
        "require valid bot credentials in Streamlit Secrets."
    )

    st.divider()

    st.subheader("Telegram Connection Test")

    token = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = st.secrets.get("TELEGRAM_CHAT_ID", "")

    if token and chat_id:

        st.success("Telegram credentials detected.")

        if st.button("Send Test Telegram Notification"):

            test_message = (
                "🚀 ADVANCED AI TRADING ASSISTANT\n\n"
                "✅ Telegram connection test successful!\n"
                "Your trading notification system is connected.\n\n"
                "Future alerts:\n"
                "• BUY / SELL\n"
                "• ENTRY READY\n"
                "• TP1 / TP2 / TP3\n"
                "• STOP LOSS\n\n"
                "Trading mode: Manual Confirmation"
            )

            try:

                send_telegram_alert(test_message)

                st.success(
                    "Test notification request completed. "
                    "Check your Telegram bot."
                )

            except Exception as e:

                st.error("Telegram test failed.")
                st.code(str(e))

    else:

        st.warning(
            "Telegram credentials not detected. "
            "Check Streamlit Secrets."
        )

    st.divider()

    st.subheader("Notification History")

    history = st.session_state.notification_history

    if history:

        st.dataframe(
            pd.DataFrame(history),
            use_container_width=True
        )

    else:

        st.info("No notifications received yet.")


# ==============================================================
# 26. FOOTER
# ==============================================================

st.divider()

st.caption(
    "ADVANCED AI TRADING ASSISTANT V4.1 | "
    "TRADINGVIEW LIGHT CHART | DERIV DATA"
)

st.caption(
    "Technical analysis is not a guarantee of future results. "
    "Always manage risk."
)


