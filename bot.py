import os
import re
import time
import httpx
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes

# --- CONFIGURATION ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
FOOTER_HANDLE = "@YourUsername"
STAR_PRICE_USD = 0.015  # Telegram Stars base value (~$0.015/Star)

# Map common shorthand aliases to CoinGecko IDs
COIN_ALIASES = {
    "t": "the-open-network",
    "ton": "the-open-network",
    "gram": "the-open-network",
    "btc": "bitcoin",
    "eth": "ethereum",
    "sol": "solana",
    "bnb": "binancecoin",
    "doge": "dogecoin",
    "xrp": "ripple",
    "trx": "tron",
    "ltc": "litecoin",
    "not": "notcoin",
    "usdt": "tether",
    "usdc": "usd-coin",
}

# Cache: { "key": (price_in_usd, timestamp) }
price_cache = {}
CACHE_TTL = 60  # Refresh live market prices every 60 seconds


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


async def get_usd_price(unit: str) -> tuple[float | None, str]:
    """
    Returns (price_in_usd, display_label) for any fiat, Star, or cryptocurrency.
    Uses CoinGecko live market data for all cryptos.
    """
    unit = unit.lower().strip()

    # 1. Fiat & Telegram Stars
    if unit in ("$", "usd", "usdt"):
        return 1.0, "USDT"
    if unit in ("inr", "rs", "₹"):
        usd_inr = await fetch_usd_inr()
        return 1.0 / usd_inr, "INR"
    if unit in ("s", "star", "stars"):
        return STAR_PRICE_USD, "STAR"

    # 2. Check cache for crypto
    now = time.time()
    cache_key = COIN_ALIASES.get(unit, unit)
    if cache_key in price_cache and now - price_cache[cache_key][1] < CACHE_TTL:
        return price_cache[cache_key][0], unit.upper()

    # 3. Fetch live crypto price from CoinGecko (by ID if known, otherwise by symbol)
    url = "https://api.coingecko.com/api/v3/simple/price"
    if unit in COIN_ALIASES:
        params = {"ids": COIN_ALIASES[unit], "vs_currencies": "usd"}
    else:
        params = {"symbols": unit, "vs_currencies": "usd"}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=params)
            data = resp.json()
            if not data:
                return None, unit.upper()

            # Grab the first matching coin's USD price
            coin_data = next(iter(data.values()))
            if "usd" not in coin_data:
                return None, unit.upper()

            price_usd = float(coin_data["usd"])
            price_cache[cache_key] = (price_usd, now)
            return price_usd, unit.upper()
    except Exception as e:
        print(f"Error fetching live price for {unit}: {e}")
        return None, unit.upper()


def format_num(val: float) -> str:
    """Formats numbers cleanly (more decimals for tiny crypto amounts like BTC)."""
    if val == 0:
        return "0.00"
    if val < 0.01:
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return f"{val:.2f}"


async def convert_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip().lower()

    # Pattern A: Direct pair conversion (e.g., "0.5 eth to sol", "1000 inr to btc")
    pair_match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*([a-z$₹]+)\s+(?:to|in)\s+([a-z$₹]+)", text
    )
    if pair_match:
        amount = float(pair_match.group(1))
        from_unit = pair_match.group(2)
        to_unit = pair_match.group(3)

        from_usd, from_label = await get_usd_price(from_unit)
        to_usd, to_label = await get_usd_price(to_unit)

        if from_usd is None or to_usd is None:
            return

        converted = (amount * from_usd) / to_usd
        reply_text = (
            f"🔄 <b>{format_num(amount)} {from_label}</b> = "
            f"<code>{format_num(converted)}</code> <b>{to_label}</b>\n"
            f"<blockquote><b>Bot by : {FOOTER_HANDLE}</b></blockquote>"
        )
        await update.message.reply_text(
            reply_text,
            parse_mode="HTML",
            reply_to_message_id=update.message.message_id,
        )
        return

    # Pattern B: Single currency input (e.g., "6.5$", "9t", "500inr", "0.5 eth", "2 sol")
    single_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z$₹]+)", text)
    if not single_match:
        return

    amount = float(single_match.group(1))
    unit = single_match.group(2)

    input_usd_price, input_label = await get_usd_price(unit)
    if input_usd_price is None:
        return  # Ignore unrecognized words so the bot doesn't spam normal chat

    ton_usd, _ = await get_usd_price("ton")
    usd_inr = await fetch_usd_inr()

    if ton_usd is None:
        return

    usd_value = amount * input_usd_price
    gram_val = usd_value / ton_usd
    inr_val = usd_value * usd_inr
    star_val = usd_value / STAR_PRICE_USD

    # If the user entered an extra crypto (like BTC, ETH, SOL), show it at the top
    header = ""
    if unit not in ("$", "usd", "usdt", "t", "ton", "gram", "inr", "rs", "₹", "s", "star", "stars"):
        header = f"🪙 <b>{input_label}  :</b> <code>{format_num(amount)}</code>\n"

    reply_text = (
        f"{header}"
        f"💎 <b>Gram :</b> <code>{format_num(gram_val)}</code>\n"
        f"💲 <b>USDT :</b> <code>{format_num(usd_value)}</code>\n"
        f"🇮🇳 <b>INR  :</b> <code>{format_num(inr_val)}</code>\n"
        f"⭐ <b>STAR :</b> <code>{format_num(star_val)}</code>\n"
        f"<blockquote><b>Bot by : {FOOTER_HANDLE}</b></blockquote>"
    )

    await update.message.reply_text(
        reply_text,
        parse_mode="HTML",
        reply_to_message_id=update.message.message_id,
    )


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, convert_message))
    print("Live multi-currency converter bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
