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
FOOTER_USERNAME = "chtgc"
COMMUNITY_HANDLE = "@chtgc"
STAR_PRICE_USD = 0.015  # 1 Telegram Star ≈ $0.015

# Telegram Premium Custom Emoji IDs (id, fallback_emoji)
EMOJI = {
    "gram": ("6016957815409611126", "💎"),
    "usdt": ("6019401754880250005", "💸"),
    "inr":  ("5445353829304387411", "💳"),
    "star": ("6019523345404400152", "⭐️"),
    "sol":  ("5202113974312653146", "🪙"),
    "btc":  ("5379773896352355687", "🪙"),
}

# Case-insensitive aliases mapped to CoinGecko IDs
COIN_ALIASES = {
    "t": "the-open-network",
    "g": "the-open-network",
    "ton": "the-open-network",
    "gram": "the-open-network",
    "grams": "the-open-network",
    "sol": "solana",
    "solana": "solana",
    "btc": "bitcoin",
    "bitcoin": "bitcoin",
    "eth": "ethereum",
    "ethereum": "ethereum",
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

ALL_KNOWN_UNITS = set(COIN_ALIASES.keys()) | USD_ALIASES | INR_ALIASES | STAR_ALIASES

MULTIPLIERS = {
    "k": 1_000,
    "m": 1_000_000,
    "mil": 1_000_000,
    "million": 1_000_000,
    "b": 1_000_000_000,
    "bil": 1_000_000_000,
    "billion": 1_000_000_000,
}

price_cache = {}
CACHE_TTL = 60


def parse_amount_and_unit(num_str: str, rest: str) -> tuple[float, str] | None:
    """
    Parses shorthand multipliers like '50k inr', '50 k inr', '40m$', '40 mil star', '5 btc'.
    Prevents splitting coins like 'btc' or 'bnb' into multiplier 'b' + 'tc'/'nb'.
    """
    amount = float(num_str)
    rest = rest.strip()

    # If the whole remainder is already a known currency (e.g., "btc", "bnb", "ton", "$"), use it directly
    if rest in ALL_KNOWN_UNITS:
        return amount, rest

    # Check for a multiplier prefix (longest first so 'mil' matches before 'm')
    mult_match = re.fullmatch(r"(million|billion|mil|bil|k|m|b)\s*([a-z$₹]+)", rest)
    if mult_match:
        mult_key = mult_match.group(1)
        unit = mult_match.group(2)
        return amount * MULTIPLIERS[mult_key], unit

    # Fallback for any unlisted coin ticker (e.g., "100 pepe")
    if re.fullmatch(r"[a-z$₹]+", rest):
        return amount, rest

    return None


def build_row_block(emoji_key: str | None, label: str, value_str: str) -> dict:
    """Builds a single rich_message row: [Red Emoji Pill] [Black Label Pill] [Green Number Pill]."""
    if emoji_key and emoji_key in EMOJI:
        emoji_id, fallback = EMOJI[emoji_key]
        icon_text = {
            "type": "custom_emoji",
            "custom_emoji_id": emoji_id,
            "alternative_text": fallback,
        }
    else:
        icon_text = "🪙"

    padded_label = f"{label:<4}"

    return {
        "type": "paragraph",
        "text": [
            {
                "type": "button",
                "button": {
                    "text": icon_text,
                    "style": "danger",
                    "copy_text": {"text": label},
                },
            },
            {
                "type": "code",
                "text": f" {padded_label} : ",
            },
            {
                "type": "button",
                "button": {
                    "text": value_str,
                    "style": "success",
                    "copy_text": {"text": value_str},
                },
            },
        ],
    }


def build_footer_block() -> dict:
    """Builds the quoted 'Bot by : @chtgc' footer."""
    return {
        "type": "blockquote",
        "blocks": [
            {
                "type": "paragraph",
                "text": [
                    {"type": "bold", "text": "Bot by"},
                    " : ",
                    {
                        "type": "mention",
                        "text": f"@{FOOTER_USERNAME}",
                        "username": FOOTER_USERNAME,
                    },
                ],
            }
        ],
    }


async def send_rich_message(chat_id: int, blocks: list, reply_to_message_id: int | None = None):
    """Sends a Bot API 10.3 Rich Message directly via Telegram's sendRichMessage endpoint."""
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendRichMessage"
    payload = {
        "chat_id": chat_id,
        "rich_message": {"blocks": blocks},
    }
    if reply_to_message_id:
        payload["reply_parameters"] = {"message_id": reply_to_message_id}

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=payload)
        data = resp.json()
        if not data.get("ok"):
            print(f"sendRichMessage error: {data}")


async def fetch_usd_inr() -> float:
    now = time.time()
    if "usd_inr" in price_cache and now - price_cache["usd_inr"][1] < CACHE_TTL:
        return price_cache["usd_inr"][0]

    url = "https://api.coingecko.com/api/v3/simple/price"
    params = {"ids": "tether", "vs_currencies": "inr"}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params=params)
            data = resp.json()
            if "tether" in data and "inr" in data["tether"]:
                rate = float(data["tether"]["inr"])
                price_cache["usd_inr"] = (rate, now)
                return rate
    except Exception as e:
        print(f"Error fetching USD/INR rate: {e}")

    return price_cache["usd_inr"][0] if "usd_inr" in price_cache else 85.0


async def get_usd_price(unit: str) -> tuple[float | None, str, str | None]:
    unit = unit.lower().strip()

    if unit in USD_ALIASES:
        return 1.0, "USDT", "usdt"
    if unit in INR_ALIASES:
        usd_inr = await fetch_usd_inr()
        return 1.0 / usd_inr, "INR", "inr"
    if unit in STAR_ALIASES:
        return STAR_PRICE_USD, "STAR", "star"

    now = time.time()
    cg_id = COIN_ALIASES.get(unit)
    cache_key = cg_id if cg_id else unit

    if cg_id and cg_id in DISPLAY_INFO:
        label, emoji_key = DISPLAY_INFO[cg_id]
    else:
        label, emoji_key = unit.upper(), None

    if cache_key in price_cache and now - price_cache[cache_key][1] < CACHE_TTL:
        return price_cache[cache_key][0], label, emoji_key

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
    if val == 0:
        return "0.00"
    if val < 0.01:
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return f"{val:.2f}"


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gram_id, gram_fb = EMOJI["gram"]
    usdt_id, usdt_fb = EMOJI["usdt"]
    inr_id, inr_fb = EMOJI["inr"]
    star_id, star_fb = EMOJI["star"]
    sol_id, sol_fb = EMOJI["sol"]
    btc_id, btc_fb = EMOJI["btc"]

    welcome_text = (
        f'<tg-emoji emoji-id="{gram_id}">{gram_fb}</tg-emoji> <b>Welcome to the Live Converter Bot!</b>\n'
        f"<i>Exclusively made for {COMMUNITY_HANDLE}</i>\n\n"
        f"Send any amount to get instant live market conversions:\n"
        f'<tg-emoji emoji-id="{gram_id}">{gram_fb}</tg-emoji> <code>4t</code> / <code>4g</code> / <code>4 ton</code>\n'
        f'<tg-emoji emoji-id="{usdt_id}">{usdt_fb}</tg-emoji> <code>10$</code> / <code>50k$</code> / <code>40m usdt</code>\n'
        f'<tg-emoji emoji-id="{inr_id}">{inr_fb}</tg-emoji> <code>500 inr</code> / <code>50 k rs</code>\n'
        f'<tg-emoji emoji-id="{star_id}">{star_fb}</tg-emoji> <code>400 star</code> / <code>40 mil star</code>\n'
        f'<tg-emoji emoji-id="{sol_id}">{sol_fb}</tg-emoji> <code>2 sol</code>  •  '
        f'<tg-emoji emoji-id="{btc_id}">{btc_fb}</tg-emoji> <code>0.01 btc</code>\n\n'
        f"🔄 <b>Direct Pairs:</b> <code>2 sol to btc</code> or <code>50k inr to ton</code>\n"
        f"<blockquote><b>Bot by : @{FOOTER_USERNAME}</b></blockquote>"
    )
    await update.message.reply_text(welcome_text, parse_mode="HTML")


async def convert_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip().lower()
    chat_id = update.effective_chat.id
    msg_id = update.message.message_id

    # Pattern A: Direct pair conversion (e.g., "50k inr to ton", "40 mil star to usd")
    pair_match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*([a-z$₹\s]+?)\s+(?:to|in)\s+([a-z$₹]+)", text
    )
