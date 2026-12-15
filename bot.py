import os
import re
import time
import httpx
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

# --- CONFIGURATION ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
FOOTER_HANDLE = "@Seventerz"
COMMUNITY_HANDLE = "@chtgc"
STAR_PRICE_USD = 0.015  # 1 Telegram Star ≈ $0.015

# Your Telegram Premium Custom Emoji IDs
EMOJI = {
    "gram": '<tg-emoji emoji-id="5427168083074628963">💎</tg-emoji>',
    "usdt": '<tg-emoji emoji-id="5197434882321567830">💵</tg-emoji>',
    "inr":  '<tg-emoji emoji-id="5199552030615558774">🪙</tg-emoji>',
    "star": '<tg-emoji emoji-id="5438496463044752972">⭐️</tg-emoji>',
    "sol":  '<tg-emoji emoji-id="5202113974312653146">🪙</tg-emoji>',
    "btc":  '<tg-emoji emoji-id="5379773896352355687">🪙</tg-emoji>',
}

# Case-insensitive aliases mapped to CoinGecko IDs
COIN_ALIASES = {
    # TON / Gram
    "t": "the-open-network",
    "g": "the-open-network",
    "ton": "the-open-network",
    "gram": "the-open-network",
    "grams": "the-open-network",
    # Solana
    "sol": "solana",
    "solana": "solana",
    # Bitcoin
    "btc": "bitcoin",
    "bitcoin": "bitcoin",
    # Ethereum
    "eth": "ethereum",
    "ethereum": "ethereum",
    # Other popular cryptos
    "bnb": "binancecoin",
    "doge": "dogecoin",
    "dogecoin": "dogecoin",
    "xrp": "ripple",
    "trx": "tron",
    "tron": "tron",
    "ltc": "litecoin",
    "litecoin": "litecoin",
    "not": "notcoin",
    "notcoin": "notcoin",
    "usdc": "usd-coin",
}

# Friendly display labels & emoji keys for known coins
DISPLAY_INFO = {
    "the-open-network": ("Gram", "gram"),
    "solana": ("SOL", "sol"),
    "bitcoin": ("BTC", "btc"),
    "ethereum": ("ETH", None),
    "binancecoin": ("BNB", None),
    "dogecoin": ("DOGE", None),
    "ripple": ("XRP", None),
    "tron": ("TRX", None),
    "litecoin": ("LTC", None),
    "notcoin": ("NOT", None),
    "usd-coin": ("USDC", None),
}

USD_ALIASES = {"$", "usd", "usdt", "dollar", "dollars"}
INR_ALIASES = {"inr", "rs", "₹", "rupee", "rupees"}
STAR_ALIASES = {"s", "star", "stars"}
TON_ALIASES = {"t", "g", "ton", "gram", "grams"}

# Cache: { "key": (price_in_usd, timestamp) }
price_cache = {}
CACHE_TTL = 60  # Refresh live market data every 60 seconds


def get_icon(emoji_key: str | None) -> str:
    """Returns the custom premium emoji tag if available, else a default coin icon."""
    if emoji_key and emoji_key in EMOJI:
        return EMOJI[emoji_key]
    return "🪙"


async def fetch_usd_inr() -> float:
    """Fetches live USD to INR rate via Tether/INR on CoinGecko."""
    now = time.time()
    if "usd_inr" in price_cache and now - price_cache["usd_inr"][1] < CACHE_TTL:
        return price_cache["usd_inr"][0]

    url = "https://api.coingecko.com/api/v3/simple/price"
    params = {"ids": "tether", "vs_currencies": "inr"}
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(url, params=params)
        data = resp.json()
        rate = float(data["tether"]["inr"])
        price_cache["usd_inr"] = (rate, now)
        return rate


async def get_usd_price(unit: str) -> tuple[float | None, str, str | None]:
    """
    Returns (price_in_usd, display_label, emoji_key) for any supported currency.
    """
    unit = unit.lower().strip()

    # 1. Core Fiat & Telegram Stars
    if unit in USD_ALIASES:
        return 1.0, "USDT", "usdt"
    if unit in INR_ALIASES:
        usd_inr = await fetch_usd_inr()
        return 1.0 / usd_inr, "INR", "inr"
    if unit in STAR_ALIASES:
        return STAR_PRICE_USD, "STAR", "star"

    # 2. Resolve CoinGecko ID & display info
    now = time.time()
    cg_id = COIN_ALIASES.get(unit)
    cache_key = cg_id if cg_id else unit

    if cg_id and cg_id in DISPLAY_INFO:
        label, emoji_key = DISPLAY_INFO[cg_id]
    else:
        label, emoji_key = unit.upper(), None

    if cache_key in price_cache and now - price_cache[cache_key][1] < CACHE_TTL:
        return price_cache[cache_key][0], label, emoji_key

    # 3. Fetch live market price from CoinGecko
    url = "https://api.coingecko.com/api/v3/simple/price"
    params = {"ids": cg_id, "vs_currencies": "usd"} if cg_id else {"symbols": unit, "vs_currencies": "usd"}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=params)
            data = resp.json()
            if not data:
                return None, label, emoji_key

            coin_data = next(iter(data.values()))
            if "usd" not in coin_data:
                return None, label, emoji_key

            price_usd = float(coin_data["usd"])
            price_cache[cache_key] = (price_usd, now)
            return price_usd, label, emoji_key
    except Exception as e:
        print(f"Error fetching live price for {unit}: {e}")
        return None, label, emoji_key


def format_num(val: float) -> str:
    """Formats numbers cleanly (more decimals for tiny crypto amounts like BTC)."""
    if val == 0:
        return "0.00"
    if val < 0.01:
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return f"{val:.2f}"


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Beautiful welcome message when someone starts the bot."""
    welcome_text = (
        f"{EMOJI['gram']} <b>Welcome to the Live Converter Bot!</b>\n"
        f"<i>Exclusively made for {COMMUNITY_HANDLE}</i>\n\n"
        f"Send any amount to get instant live market conversions:\n"
        f"{EMOJI['gram']} <code>4t</code> / <code>4g</code> / <code>4 ton</code>\n"
        f"{EMOJI['usdt']} <code>10$</code> / <code>10 usdt</code> / <code>10 dollar</code>\n"
        f"{EMOJI['inr']} <code>500 inr</code> / <code>500 rs</code>\n"
        f"{EMOJI['star']} <code>400 star</code> / <code>400s</code>\n"
        f"{EMOJI['sol']} <code>2 sol</code>  •  {EMOJI['btc']} <code>0.01 btc</code>\n\n"
        f"🔄 <b>Direct Pairs:</b> <code>2 sol to btc</code> or <code>1000 inr to ton</code>\n"
        f"<blockquote><b>Bot by : {FOOTER_HANDLE}</b></blockquote>"
    )
    await update.message.reply_text(welcome_text, parse_mode="HTML")


async def convert_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip().lower()

    # Pattern A: Direct pair conversion (e.g., "4 sol to btc", "1000 inr to ton")
    pair_match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*([a-z$₹]+)\s+(?:to|in)\s+([a-z$₹]+)", text
    )
    if pair_match:
        amount = float(pair_match.group(1))
        from_unit = pair_match.group(2)
        to_unit = pair_match.group(3)

        from_usd, from_label, from_emoji = await get_usd_price(from_unit)
        to_usd, to_label, to_emoji = await get_usd_price(to_unit)

        if from_usd is None or to_usd is None:
            return

        converted = (amount * from_usd) / to_usd
        reply_text = (
            f"{get_icon(from_emoji)} <code> {from_label} : </code> <code>{format_num(amount)}</code>\n"
            f"{get_icon(to_emoji)} <code> {to_label} : </code> <code>{format_num(converted)}</code>\n"
            f"<blockquote><b>Bot by : {FOOTER_HANDLE}</b></blockquote>"
        )
        await update.message.reply_text(
            reply_text,
            parse_mode="HTML",
            reply_to_message_id=update.message.message_id,
        )
        return

    # Pattern B: Single currency input (e.g., "4t", "4G", "6.5$", "4 Dollar", "2 sol", "0.5 btc")
    single_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z$₹]+)", text)
    if not single_match:
        return

    amount = float(single_match.group(1))
    unit = single_match.group(2)

    input_usd_price, input_label, input_emoji = await get_usd_price(unit)
    if input_usd_price is None:
        return

    ton_usd, _, _ = await get_usd_price("ton")
    usd_inr = await fetch_usd_inr()

    if ton_usd is None:
        return

    usd_value = amount * input_usd_price
    gram_val = usd_value / ton_usd
    inr_val = usd_value * usd_inr
    star_val = usd_value / STAR_PRICE_USD

    # If the user entered an extra crypto (like SOL, BTC, ETH), display it at the top with its custom emoji
    header = ""
    if unit not in (USD_ALIASES | INR_ALIASES | STAR_ALIASES | TON_ALIASES):
        padded_label = f"{input_label:<4}"
        header = f"{get_icon(input_emoji)} <code> {padded_label} : </code> <code>{format_num(amount)}</code>\n"

    reply_text = (
        f"{header}"
        f"{EMOJI['gram']} <code> Gram : </code> <code>{format_num(gram_val)}</code>\n"
        f"{EMOJI['usdt']} <code> USDT : </code> <code>{format_num(usd_value)}</code>\n"
        f"{EMOJI['inr']} <code> INR  : </code> <code>{format_num(inr_val)}</code>\n"
        f"{EMOJI['star']} <code> STAR : </code> <code>{format_num(star_val)}</code>\n"
        f"<blockquote><b>Bot by : {FOOTER_HANDLE}</b></blockquote>"
    )

    await update.message.reply_text(
        reply_text,
        parse_mode="HTML",
        reply_to_message_id=update.message.message_id,
    )


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN environment variable is missing!")

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, convert_message))
    print("Live multi-currency converter bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
