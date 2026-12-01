#!/usr/bin/env python3
"""
Telegram Attendance Bot
=======================
Handles /start, /help, /checkin, /checkout, /status, inline buttons,
and optional Telegram location messages.

Works in two modes:
1. Serverless webhook via `process_telegram_update(update)` (used by api/telegram.py on Vercel).
2. Local long-polling via `python3 telegram_bot.py` (for local testing or always-on daemon).
"""

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from ksps_service import (
    DEFAULT_LATITUDE,
    DEFAULT_LONGITUDE,
    KspsError,
    check_in,
    check_out,
    get_today_attendance,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

WIB_TZ = timezone(timedelta(hours=7))

# In-memory caches (warm across polling iterations and warm serverless invocations)
_SESSION_CACHE: dict[str, str] = {}
_USER_LOCATION_CACHE: dict[int, tuple[str, str]] = {}


def _get_bot_token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def _get_allowed_user_ids() -> set[int]:
    raw = os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "").strip()
    if not raw:
        return set()
    allowed: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            allowed.add(int(part))
    return allowed


def _is_user_authorized(user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    allowed = _get_allowed_user_ids()
    if not allowed:
        logger.warning("TELEGRAM_ALLOWED_USER_IDS is empty; rejecting all users by default.")
        return False
    return int(user_id) in allowed


def _is_dry_run() -> bool:
    return os.environ.get("DRY_RUN", "false").strip().lower() in ("1", "true", "yes", "on")


def _get_ksps_credentials() -> tuple[str, str]:
    username = os.environ.get("KSPS_USERNAME", "").strip()
    password = os.environ.get("KSPS_PASSWORD", "").strip()
    return username, password


def _get_coordinates(user_id: Optional[int]) -> tuple[str, str]:
    if user_id is not None and int(user_id) in _USER_LOCATION_CACHE:
        return _USER_LOCATION_CACHE[int(user_id)]
    lat = os.environ.get("KSPS_DEFAULT_LAT", DEFAULT_LATITUDE).strip() or DEFAULT_LATITUDE
    lng = os.environ.get("KSPS_DEFAULT_LNG", DEFAULT_LONGITUDE).strip() or DEFAULT_LONGITUDE
    return lat, lng


def _menu_reply_markup() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Check-In (Masuk)", "callback_data": "absen:in"},
                {"text": "Check-Out (Pulang)", "callback_data": "absen:out"},
            ],
            [
                {"text": "Today's Status", "callback_data": "absen:status"},
            ],
        ]
    }


def _tg_api_call(method: str, payload: dict) -> dict:
    token = _get_bot_token()
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN is not set.")
        return {"ok": False, "description": "TELEGRAM_BOT_TOKEN not configured"}

    url = f"https://api.telegram.org/bot{token}/{method}"
    try:
        res = requests.post(url, json=payload, timeout=15)
        return res.json()
    except Exception as e:
        logger.error("Telegram API call %s failed: %s", method, e)
        return {"ok": False, "description": str(e)}


def send_message(chat_id: int, text: str, reply_markup: Optional[dict] = None) -> dict:
    payload: dict = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return _tg_api_call("sendMessage", payload)


def answer_callback_query(callback_query_id: str, text: str = "") -> dict:
    payload: dict = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
    return _tg_api_call("answerCallbackQuery", payload)


def _handle_punch(chat_id: int, user_id: int, action: str) -> None:
    username, password = _get_ksps_credentials()
    lat, lng = _get_coordinates(user_id)
    now_str = datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S WIB")
    label = "Check-In (Masuk)" if action == "in" else "Check-Out (Pulang)"

    if _is_dry_run():
        status_code = "0" if action == "in" else "1"
        send_message(
            chat_id,
            (
                f"<b>[DRY RUN] {label}</b>\n"
                f"Status: <code>{status_code}</code>\n"
                f"Coordinates: <code>{lat}, {lng}</code>\n"
                f"Time: {now_str}\n\n"
                "No request was sent to ksps.co.id."
            ),
            reply_markup=_menu_reply_markup(),
        )
        return

    if not username or not password:
        send_message(
            chat_id,
            "KSPS credentials are missing. Set <code>KSPS_USERNAME</code> and <code>KSPS_PASSWORD</code>.",
        )
        return

    cached_cookie = _SESSION_CACHE.get(username)
    try:
        if action == "in":
            res = check_in(
                username=username,
                password=password,
                latitude=lat,
                longitude=lng,
                session_cookie=cached_cookie,
            )
        else:
            res = check_out(
                username=username,
                password=password,
                latitude=lat,
                longitude=lng,
                session_cookie=cached_cookie,
            )

        if res.get("session_cookie"):
            _SESSION_CACHE[username] = res["session_cookie"]

        send_message(
            chat_id,
            (
                f"<b>{label} Berhasil</b>\n"
                f"Pesan: {res.get('message', 'OK')}\n"
                f"Koordinat: <code>{lat}, {lng}</code>\n"
                f"Waktu: {now_str}"
            ),
            reply_markup=_menu_reply_markup(),
        )
    except KspsError as e:
        send_message(
            chat_id,
            f"<b>{label} Gagal</b>\nError: {e.message}",
            reply_markup=_menu_reply_markup(),
        )
    except Exception as e:
        logger.exception("Unexpected error during %s", label)
        send_message(
            chat_id,
            f"<b>{label} Gagal</b>\nUnexpected error: {e}",
            reply_markup=_menu_reply_markup(),
        )


def _handle_status(chat_id: int) -> None:
    username, password = _get_ksps_credentials()
    if not username or not password:
        send_message(
            chat_id,
            "KSPS credentials are missing. Set <code>KSPS_USERNAME</code> and <code>KSPS_PASSWORD</code>.",
        )
        return

    cached_cookie = _SESSION_CACHE.get(username)
    try:
        info = get_today_attendance(
            username=username,
            password=password,
            session_cookie=cached_cookie,
        )
        if info.get("session_cookie"):
            _SESSION_CACHE[username] = info["session_cookie"]

        masuk = info.get("masuk") or "-"
        pulang = info.get("pulang") or "-"
        ket = info.get("keterangan")
        lines = [
            f"<b>Status Absensi ({info.get('date_str')})</b>",
            f"Masuk: <code>{masuk}</code>",
            f"Pulang: <code>{pulang}</code>",
        ]
        if ket:
            lines.append(f"Keterangan: {ket}")
        send_message(chat_id, "\n".join(lines), reply_markup=_menu_reply_markup())
    except KspsError as e:
        send_message(chat_id, f"Gagal mengambil status: {e.message}")


def process_telegram_update(update: dict) -> None:
    """Process a single Telegram Update dict (from webhook or polling)."""
    if not isinstance(update, dict):
        return

    if "callback_query" in update:
        cq = update["callback_query"]
        cq_id = cq.get("id", "")
        from_user = cq.get("from", {})
        user_id = from_user.get("id")
        message = cq.get("message", {})
        chat_id = message.get("chat", {}).get("id")
        data = cq.get("data", "")

        if not _is_user_authorized(user_id):
            logger.warning("Unauthorized callback from user_id=%s", user_id)
            answer_callback_query(cq_id, "Unauthorized user.")
            return

        answer_callback_query(cq_id)
        if chat_id is None:
            return

        if data == "absen:in":
            _handle_punch(chat_id, user_id, "in")
        elif data == "absen:out":
            _handle_punch(chat_id, user_id, "out")
        elif data == "absen:status":
            _handle_status(chat_id)
        return

    message = update.get("message")
    if not message:
        return

    from_user = message.get("from", {})
    user_id = from_user.get("id")
    chat_id = message.get("chat", {}).get("id")
    if chat_id is None:
        return

    if not _is_user_authorized(user_id):
        logger.warning("Unauthorized message from user_id=%s", user_id)
        send_message(chat_id, "Unauthorized. Your Telegram user ID is not allowed.")
        return

    # Optional Telegram Location pin override
    location = message.get("location")
    if location and "latitude" in location and "longitude" in location:
        lat = str(location["latitude"])
        lng = str(location["longitude"])
        _USER_LOCATION_CACHE[int(user_id)] = (lat, lng)
        send_message(
            chat_id,
            f"Koordinat diperbarui sementara ke <code>{lat}, {lng}</code>.",
            reply_markup=_menu_reply_markup(),
        )
        return

    text = (message.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

    if cmd in ("/start", "/help"):
        lat, lng = _get_coordinates(user_id)
        mode_note = " (DRY RUN)" if _is_dry_run() else ""
        send_message(
            chat_id,
            (
                f"<b>KSPS Attendance Bot{mode_note}</b>\n"
                "Gunakan tombol di bawah atau perintah:\n"
                "/checkin — Check-In (Masuk)\n"
                "/checkout — Check-Out (Pulang)\n"
                "/status — Cek absensi hari ini\n\n"
                f"Koordinat aktif: <code>{lat}, {lng}</code>\n"
                "Kirim pin lokasi Telegram kapan saja untuk mengubah koordinat."
            ),
            reply_markup=_menu_reply_markup(),
        )
    elif cmd == "/checkin":
        _handle_punch(chat_id, user_id, "in")
    elif cmd == "/checkout":
        _handle_punch(chat_id, user_id, "out")
    elif cmd == "/status":
        _handle_status(chat_id)
    else:
        send_message(
            chat_id,
            "Perintah tidak dikenal. Gunakan /start untuk melihat menu.",
            reply_markup=_menu_reply_markup(),
        )


def run_polling() -> None:
    """Run local long-polling loop for development or standalone daemon usage."""
    token = _get_bot_token()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN environment variable is required.")

    logger.info("Starting Telegram bot in long-polling mode (DRY_RUN=%s)...", _is_dry_run())
    offset = 0
    while True:
        try:
            url = f"https://api.telegram.org/bot{token}/getUpdates"
            res = requests.get(url, params={"timeout": 30, "offset": offset}, timeout=35)
            data = res.json()
            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = max(offset, upd["update_id"] + 1)
                    process_telegram_update(upd)
            else:
                logger.warning("getUpdates error: %s", data)
                time.sleep(3)
        except KeyboardInterrupt:
            logger.info("Stopping Telegram bot polling.")
            break
        except Exception as e:
            logger.error("Polling error: %s", e)
            time.sleep(3)


if __name__ == "__main__":
    run_polling()
