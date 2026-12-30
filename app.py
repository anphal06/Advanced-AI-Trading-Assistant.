
from pathlib import Path
from datetime import datetime, timezone
import json

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import websocket


# =====================================================
# 1. APPLICATION CONFIGURATION
# =====================================================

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

DEFAULT_CANDLES = 500
MAX_CANDLES = 2000


# =====================================================
# 2. SESSION STATE
# =====================================================

if "nav_page" not in st.session_state:
    st.session_state.nav_page = "Dashboard"

if "journal" not in st.session_state:
    st.session_state.journal = []

if "balance" not in st.session_state:
    st.session_state.balance = 50.0


# =====================================================
# 3. PREMIUM LIGHT THEME
# =====================================================

CSS_PATH = Path(__file__).parent / "assets" / "style.css"

if CSS_PATH.exists():
    css = CSS_PATH.read_text(encoding="utf-8")
    st.markdown(
        f"<style>{css}</style>",
        unsafe_allow_html=True
    )
else:
    st.markdown("""
    <style>
    .stApp {
        background: #F4F7FC;
        color: #172554;
    }
    [data-testid="stSidebar"] {
        background: #172554;
    }
    [data-testid="stSidebar"] * {
        color: white;
    }
    h1, h2, h3 {
        color: #172554;
    }
    [data-testid="stMetric"] {
        background: white;
        border: 1px solid #E2E8F0;
        padding: 18px;
        border-radius: 14px;
    }
    [data-testid="stMetricValue"] {
        color: #2563EB;
        font-weight: 800;
    }
    .stButton button {
        background: #2563EB;
        color: white;
        border-radius: 10px;
    }
    </style>
    """, unsafe_allow_html=True)


# =====================================================
# 4. DERIV WEBSOCKET ENGINE
# =====================================================

def deriv_request(payload):

    ws = None

    try:
        ws = websocket.create_connection(
            DERIV_WS,
            timeout=15
        )

        ws.send(json.dumps(payload))

        for _ in range(15):

            response = json.loads(ws.recv())

            if response.get("error"):
                raise RuntimeError(
                    response["error"].get(
                        "message", "Deriv API error"
                    )
                )

            if (
                response.get("active_symbols")
                or response.get("candles")
                or response.get("history")
                or response.get("tick")
            ):
                return response

        raise RuntimeError("No market data response received.")

    finally:
        if ws:
            ws.close()


@st.cache_data(ttl=600)
def get_deriv_symbols():

    response = deriv_request({
        "active_symbols": "brief"
    })

    symbols = []

    for item in response.get("active_symbols", []):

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
            symbols.append({
                "symbol": symbol,
                "name": name
            })

    return symbols


@st.cache_data(ttl=5)
def get_candles(symbol, timeframe, count):

    response = deriv_request({
        "ticks_history": symbol,
        "end": "latest",
        "count": int(count),
        "style": "candles",
        "granularity": TIMEFRAMES[timeframe]
    })

    candles = response.get("candles")

    if candles is None:
        candles = response.get(
            "history", {}
        ).get("candles", [])

    if not candles:
        raise RuntimeError(
            "No historical candles returned for this market."
        )

    df = pd.DataFrame(candles)

    required = ["epoch", "open", "high", "low", "close"]

    if not all(column in df.columns for column in required):
        raise RuntimeError("Unexpected candle data format.")

    for column in ["open", "high", "low", "close"]:
        df[column] = pd.to_numeric(
            df[column], errors="coerce"
        )

    df["time"] = pd.to_datetime(
        df["epoch"], unit="s", utc=True
    )

    df = df.dropna(
        subset=["open", "high", "low", "close"]
    )

    return df.tail(count).reset_index(drop=True)


# =====================================================
# 5. TECHNICAL INDICATORS
# =====================================================

def calculate_indicators(df):

    df = df.copy()

    df["EMA20"] = df["close"].ewm(
        span=20, adjust=False
    ).mean()

    df["EMA50"] = df["close"].ewm(
        span=50, adjust=False
    ).mean()

    df["EMA200"] = df["close"].ewm(
        span=200, adjust=False
    ).mean()

    delta = df["close"].diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1/14, adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1/14, adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))

    df["RSI"] = 100 - (100 / (1 + rs))

    df["Support"] = df["low"].rolling(
        20
    ).min()

    df["Resistance"] = df["high"].rolling(
        20
    ).max()

    return df


# =====================================================
# 6. AI RULE-BASED SIGNAL ENGINE
# =====================================================

def generate_signal(df):

    if len(df) < 50:
        return {
            "signal": "WAIT",
            "reason": "Not enough candles for analysis."
        }

    latest = df.iloc[-1]

    ema20 = latest["EMA20"]
    ema50 = latest["EMA50"]
    rsi = latest["RSI"]

    if pd.isna(rsi):
        return {
            "signal": "WAIT",
            "reason": "Waiting for indicator data."
        }

    if ema20 > ema50 and 50 < rsi < 70:

        return {
            "signal": "BUY",
            "reason": "Bullish EMA structure with RSI confirmation."
        }

    if ema20 < ema50 and 30 < rsi < 50:

        return {
            "signal": "SELL",
            "reason": "Bearish EMA structure with RSI confirmation."
        }

    return {
        "signal": "WAIT",
        "reason": "No complete EMA and RSI confirmation."
    }


# =====================================================
# 7. MARKET STRUCTURE
# =====================================================

def market_structure(df):

    if len(df) < 25:
        return "Insufficient data"

    latest = df.iloc[-1]

    previous_high = df["high"].iloc[-21:-1].max()
    previous_low = df["low"].iloc[-21:-1].min()

    if latest["close"] > previous_high:
        return "Bullish BOS"

    if latest["close"] < previous_low:
        return "Bearish BOS"

    if latest["EMA20"] > latest["EMA50"]:
        return "Bullish Structure"

    if latest["EMA20"] < latest["EMA50"]:
        return "Bearish Structure"

    return "Range / Consolidation"


def detect_fvg(df):

    gaps = []

    for i in range(2, len(df)):

        previous_high = df.iloc[i-2]["high"]
        previous_low = df.iloc[i-2]["low"]

        current_high = df.iloc[i]["high"]
        current_low = df.iloc[i]["low"]

        if current_low > previous_high:

            gaps.append({
                "type": "Bullish FVG",
                "low": previous_high,
                "high": current_low
            })

        elif current_high < previous_low:

            gaps.append({
                "type": "Bearish FVG",
                "low": current_high,
                "high": previous_low
            })

    return gaps[-5:]


# =====================================================
# 8. CANDLESTICK CHART
# =====================================================

def create_chart(df, show_ema=True):

    fig = go.Figure()

    fig.add_trace(
        go.Candlestick(
            x=df["time"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="Price"
        )
    )

    if show_ema:

        fig.add_trace(
            go.Scatter(
                x=df["time"],
                y=df["EMA20"],
                name="EMA 20",
                line=dict(color="#2563EB", width=1.5)
            )
        )

        fig.add_trace(
            go.Scatter(
                x=df["time"],
                y=df["EMA50"],
                name="EMA 50",
                line=dict(color="#D9A441", width=1.5)
            )
        )

    fig.update_layout(
        height=550,
        template="plotly_white",
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(
            orientation="h",
            y=1.02,
            x=0
        )
    )

    return fig


# =====================================================
# 9. MARKET SELECTION
# =====================================================

def market_options():

    try:
        symbols = get_deriv_symbols()

        if not symbols:
            return {}, "No active symbols returned."

        options = {
            f'{item["name"]} ({item["symbol"]})':
            item["symbol"]
            for item in symbols
        }

        return options, None

    except Exception as error:

        return {}, str(error)


# =====================================================
# 10. SIDEBAR NAVIGATION
# =====================================================

st.sidebar.title("📈 ADVANCED AI")
st.sidebar.caption("TRADING ASSISTANT V2")
st.sidebar.divider()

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

selected_page = st.sidebar.radio(
    "Choose your workspace",
    pages,
    key="nav_page"
)

st.sidebar.divider()

st.sidebar.success("Deriv Public Data Mode")

st.sidebar.caption(
    "Manual Trade Confirmation Only"
)


# =====================================================
# 11. HEADER
# =====================================================

st.title("📈 Advanced AI Trading Assistant")

st.caption(
    "Deriv Market Intelligence • Technical Analysis "
    "• AI Signals • Risk Management"
)

st.write(
    datetime.now().strftime(
        "📅 %d %B %Y  |  %H:%M:%S"
    )
)

st.divider()


# =====================================================
# 12. LOAD MARKETS
# =====================================================

market_map, market_error = market_options()

market_names = list(market_map.keys())

if market_names:
    default_market = next(
        (
            name for name in market_names
            if any(
                word in name.lower()
                for word in ["gold", "xau"]
            )
        ),
        market_names[0]
    )
else:
    default_market = None


def market_selector(key="market_selector"):

    if not market_names:
        st.error(
            "Deriv symbols are unavailable. "
            "Check your internet connection or API response."
        )
        if market_error:
            st.caption(market_error)
        return None

    return st.selectbox(
        "Select Market",
        market_names,
        index=market_names.index(default_market),
        key=key
    )


# =====================================================
# 13. DASHBOARD
# =====================================================

if selected_page == "Dashboard":

    st.subheader("Trading Overview")

    st.write(
        "Welcome to your Advanced AI Trading Workspace."
    )

    c1, c2, c3, c4 = st.columns(4)

    c1.metric("Broker", "Deriv")
    c2.metric(
        "Market Data",
        "Connected" if market_names else "Offline"
    )
    c3.metric("AI Engine", "Rule-Based V1")
    c4.metric("Execution", "Manual")

    st.divider()

    st.markdown("### 📊 Market Watch")

    if market_names:

        categories = {
            "Gold": [],
            "Synthetic Indices": [],
            "Crypto": [],
            "Forex": []
        }

        for name in market_names:

            lower = name.lower()

            if "gold" in lower or "xau" in lower:
                categories["Gold"].append(name)

            elif "volatility" in lower or "step" in lower:
                categories["Synthetic Indices"].append(name)

            elif "bitcoin" in lower or "crypto" in lower:
                categories["Crypto"].append(name)

            elif "forex" in lower or "usd" in lower:
                categories["Forex"].append(name)

        cols = st.columns(4)

        for col, (category, items) in zip(
            cols, categories.items()
        ):

            with col:
                with st.container(border=True):
                    st.markdown(f"**{category}**")
                    st.metric(
                        "Available Markets",
                        len(items)
                    )

        st.caption(
            f"Total active Deriv symbols: {len(market_names)}"
        )

    else:
        st.warning(
            "Market Watch is waiting for Deriv data."
        )

    st.divider()

    st.markdown("### 🧠 AI System Overview")

    c1, c2 = st.columns(2)

    with c1:
        with st.container(border=True):
            st.markdown("#### Technical Analysis")
            st.write("✓ EMA and RSI")
            st.write("✓ Market Structure")
            st.write("✓ Support and Resistance")
            st.write("✓ FVG Detection")
            st.write("✓ Multi-Timeframe Selection")

    with c2:
        with st.container(border=True):
            st.markdown("#### AI Signal Engine")
            st.write("✓ BUY / SELL / WAIT")
            st.write("✓ Trend Confirmation")
            st.write("✓ Risk Calculation")
            st.write("✓ Manual Confirmation")
            st.write("⏳ Machine Learning: Future Stage")

    st.divider()

    st.markdown("### ⚡ Trading Workspace")

    st.write(
        "Use the navigation menu to open Live Market, "
        "AI Analysis, Technical Analysis and other tools."
    )


# =====================================================
# 14. LIVE MARKET
# =====================================================

elif selected_page == "Live Market":

    st.subheader("📡 Deriv Live Market")

    st.caption(
        "Live market view with periodically refreshed "
        "historical candles and latest available price."
    )

    selected = market_selector("live_market")

    col1, col2 = st.columns(2)

    with col1:
        timeframe = st.selectbox(
            "Timeframe",
            list(TIMEFRAMES.keys()),
            index=1,
            key="live_tf"
        )

    with col2:
        count = st.selectbox(
            "Historical Candles",
            [100, 300, 500, 1000, 1500, 2000],
            index=2,
            key="live_count"
        )

    if st.button("🔄 Refresh Live Market", use_container_width=True):

        get_candles.clear()

    if selected:

        symbol = market_map[selected]

        try:

            df = get_candles(
                symbol,
                timeframe,
                count
            )

            df = calculate_indicators(df)

            latest = df.iloc[-1]

            c1, c2, c3 = st.columns(3)

            c1.metric(
                "Latest Available Price",
                f'{latest["close"]:.5f}'
            )

            c2.metric(
                "Timeframe",
                timeframe
            )

            c3.metric(
                "Candles Loaded",
                len(df)
            )

            st.plotly_chart(
                create_chart(df),
                use_container_width=True
            )

            st.caption(
                "Data source: Deriv public market data. "
                "Refresh to request updated candles."
            )

        except Exception as error:

            st.error(f"Market data error: {error}")


# =====================================================
# 15. AI ANALYSIS
# =====================================================

elif selected_page == "AI Analysis":

    st.subheader("🧠 AI Signal Engine")

    selected = market_selector("ai_market")

    timeframe = st.selectbox(
        "Analysis Timeframe",
        list(TIMEFRAMES.keys()),
        index=1,
        key="ai_tf"
    )

    if selected:

        symbol = market_map[selected]

        try:

            df = get_candles(
                symbol,
                timeframe,
                500
            )

            df = calculate_indicators(df)

            result = generate_signal(df)

            signal = result["signal"]

            if signal == "BUY":
                st.success("AI SIGNAL: BUY")

            elif signal == "SELL":
                st.error("AI SIGNAL: SELL")

            else:
                st.warning("AI SIGNAL: WAIT")

            st.write(result["reason"])

            latest = df.iloc[-1]

            c1, c2, c3 = st.columns(3)

            c1.metric(
                "Current Available Price",
                f'{latest["close"]:.5f}'
            )

            c2.metric(
                "RSI (14)",
                f'{latest["RSI"]:.2f}'
            )

            c3.metric(
                "Trend",
                "Bullish" if latest["EMA20"] > latest["EMA50"]
                else "Bearish"
            )

            st.plotly_chart(
                create_chart(df),
                use_container_width=True
            )

            st.info(
                "Signals are rule-based analysis, not guaranteed "
                "trading outcomes. Confirm manually before trading."
            )

        except Exception as error:

            st.error(f"AI analysis error: {error}")


# =====================================================
# 16. TECHNICAL ANALYSIS
# =====================================================

elif selected_page == "Technical Analysis":

    st.subheader("📊 Technical Analysis")

    selected = market_selector("technical_market")

    col1, col2 = st.columns(2)

    with col1:
        timeframe = st.selectbox(
            "Timeframe",
            list(TIMEFRAMES.keys()),
            index=1,
            key="technical_tf"
        )

    with col2:
        candles_count = st.selectbox(
            "Candles",
            [100, 300, 500, 1000, 2000],
            index=2,
            key="technical_count"
        )

    if selected:

        symbol = market_map[selected]

        try:

            df = get_candles(
                symbol,
                timeframe,
                candles_count
            )

            df = calculate_indicators(df)

            latest = df.iloc[-1]

            st.markdown("### Market Structure")

            structure = market_structure(df)

            st.info(structure)

            c1, c2, c3 = st.columns(3)

            c1.metric(
                "Support",
                f'{latest["Support"]:.5f}'
            )

            c2.metric(
                "Resistance",
                f'{latest["Resistance"]:.5f}'
            )

            c3.metric(
                "RSI",
                f'{latest["RSI"]:.2f}'
            )

            st.plotly_chart(
                create_chart(df),
                use_container_width=True
            )

            st.markdown("### Liquidity & Imbalance")

            fvg_list = detect_fvg(df)

            if fvg_list:

                for gap in reversed(fvg_list):

                    st.write(
                        f'{gap["type"]}: '
                        f'{gap["low"]:.5f} - '
                        f'{gap["high"]:.5f}'
                    )

            else:
                st.caption("No recent FVG detected.")

            st.markdown("### Technical Tools")

            st.write(
                "• BOS: Break of Structure"
            )

            st.write(
                "• CHoCH: Change of Character"
            )

            st.write(
                "• OB: Order Block - requires further confirmation"
            )

            st.write(
                "• Liquidity: Previous highs and lows"
            )

            st.write(
                "• FVG: Three-candle imbalance detection"
            )

            st.caption(
                "Structure and FVG detections are simplified "
                "rule-based tools. Confirm with price action."
            )

        except Exception as error:

            st.error(f"Technical analysis error: {error}")


# =====================================================
# 17. RISK MANAGEMENT
# =====================================================

elif selected_page == "Risk Management":

    st.subheader("🛡️ Risk Management")

    balance = st.number_input(
        "Account Balance ($)",
        min_value=1.0,
        value=float(st.session_state.balance),
        step=5.0
    )

    st.session_state.balance = balance

    risk_percent = st.selectbox(
        "Risk Percentage",
        [0.25, 0.5, 1.0, 1.5, 2.0]
    )

    entry = st.number_input(
        "Entry Price",
        min_value=0.0,
        value=0.0,
        format="%.5f"
    )

    stop_loss = st.number_input(
        "Stop Loss Price",
        min_value=0.0,
        value=0.0,
        format="%.5f"
    )

    take_profit = st.number_input(
        "Take Profit Price",
        min_value=0.0,
        value=0.0,
        format="%.5f"
    )

    risk_amount = balance * risk_percent / 100

    st.metric(
        "Maximum Risk Amount",
        f"${risk_amount:.2f}"
    )

    if entry > 0 and stop_loss > 0:

        distance = abs(entry - stop_loss)

        if distance > 0:

            approximate_units = risk_amount / distance

            st.metric(
                "Approximate Position Units",
                f"{approximate_units:.4f}"
            )

            st.caption(
                "This is a mathematical price-distance estimate, "
                "NOT a broker lot-size calculation. Actual lot size "
                "depends on the instrument's contract specifications."
            )

            if take_profit > 0:

                reward_distance = abs(
                    take_profit - entry
                )

                rr = reward_distance / distance

                st.metric(
                    "Risk / Reward",
                    f"1 : {rr:.2f}"
                )

    st.info(
        "Never increase risk to recover previous losses. "
        "Confirm contract size, spread and slippage before trading."
    )


# =====================================================
# 18. TRADING JOURNAL
# =====================================================

elif selected_page == "Trading Journal":

    st.subheader("📔 Trading Journal")

    with st.form("journal_form"):

        market = st.text_input("Market")

        direction = st.selectbox(
            "Direction",
            ["BUY", "SELL"]
        )

        entry = st.number_input(
            "Entry Price",
            min_value=0.0
        )

        exit_price = st.number_input(
            "Exit Price",
            min_value=0.0
        )

        result = st.number_input(
            "Profit / Loss ($)",
            value=0.0
        )

        notes = st.text_area(
            "Trade Notes"
        )

        submitted = st.form_submit_button(
            "Save Trade",
            use_container_width=True
        )

        if submitted:

            st.session_state.journal.append({
                "Date": datetime.now().strftime(
                    "%Y-%m-%d %H:%M"
                ),
                "Market": market,
                "Direction": direction,
                "Entry": entry,
                "Exit": exit_price,
                "P/L ($)": result,
                "Notes": notes
            })

            st.success("Trade saved in this session.")

    st.divider()

    if st.session_state.journal:

        journal_df = pd.DataFrame(
            st.session_state.journal
        )

        st.dataframe(
            journal_df,
            use_container_width=True,
            hide_index=True
        )

        csv = journal_df.to_csv(
            index=False
        ).encode("utf-8")

        st.download_button(
            "Download Trading Journal CSV",
            data=csv,
            file_name="trading_journal.csv",
            mime="text/csv"
        )

    else:

        st.info("No trades recorded yet.")


# =====================================================
# 19. BACKTESTING
# =====================================================

elif selected_page == "Backtesting":

    st.subheader("🧪 Strategy Backtesting")

    selected = market_selector("backtest_market")

    timeframe = st.selectbox(
        "Backtesting Timeframe",
        list(TIMEFRAMES.keys()),
        index=1,
        key="backtest_tf"
    )

    count = st.selectbox(
        "Historical Candles",
        [300, 500, 1000, 2000],
        index=2,
        key="backtest_count"
    )

    if selected:

        if st.button(
            "Run EMA Strategy Backtest",
            use_container_width=True
        ):

            try:

                df = get_candles(
                    market_map[selected],
                    timeframe,
                    count
                )

                df = calculate_indicators(df)

                df["position"] = (
                    df["EMA20"] > df["EMA50"]
                ).astype(int)

                df["market_return"] = (
                    df["close"].pct_change()
                )

                df["strategy_return"] = (
                    df["position"].shift(1)
                    * df["market_return"]
                )

                df["equity"] = (
                    1 + df["strategy_return"].fillna(0)
                ).cumprod()

                total_return = (
                    df["equity"].iloc[-1] - 1
                ) * 100

                trades = (
                    df["position"].diff().abs().fillna(0).sum()
                )

                c1, c2 = st.columns(2)

                c1.metric(
                    "Strategy Return",
                    f"{total_return:.2f}%"
                )

                c2.metric(
                    "Position Changes",
                    int(trades)
                )

                fig = go.Figure()

                fig.add_trace(
                    go.Scatter(
                        x=df["time"],
                        y=df["equity"],
                        name="Strategy Equity"
                    )
                )

                fig.update_layout(
                    template="plotly_white",
                    height=400
                )

                st.plotly_chart(
                    fig,
                    use_container_width=True
                )

                st.warning(
                    "Educational backtest only. "
                    "Excludes spread, commission, slippage "
                    "and other execution costs."
                )

            except Exception as error:

                st.error(f"Backtesting error: {error}")


# =====================================================
# 20. SETTINGS
# =====================================================

elif selected_page == "Settings":

    st.subheader("⚙️ Application Settings")

    st.markdown("### Broker")

    st.write("Selected Provider: Deriv")

    st.write("Connection Type: Public Market Data")

    st.markdown("### Trading Preferences")

    execution = st.selectbox(
        "Execution Mode",
        ["Manual Confirmation"]
    )

    preferred_timeframe = st.selectbox(
        "Preferred Timeframe",
        list(TIMEFRAMES.keys()),
        index=1
    )

    st.markdown("### System Information")

    st.write("Application: Advanced AI Trading Assistant V2")

    st.write("Theme: Premium Light - Blue + Gold")

    st.write("AI Engine: Rule-Based V1")

    st.write("Machine Learning: Future Development Stage")

    st.write("Auto Trading: Disabled")

    if st.button(
        "Refresh Deriv Market Symbols",
        use_container_width=True
    ):

        get_deriv_symbols.clear()
        get_candles.clear()

        st.success(
            "Market symbol cache cleared. Reload the page."
        )

    st.info(
        "Public market data does not provide private account "
        "balance or account trading access. Those require "
        "a separate authenticated connection."
    )


# =====================================================
# 21. FOOTER
# =====================================================

st.divider()

st.caption(
    "Advanced AI Trading Assistant V2 | "
    "Deriv Market Data | Rule-Based AI | "
    "Manual Trade Confirmation Only"
)
