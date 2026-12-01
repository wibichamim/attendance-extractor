"""
Shared KSPS Attendance Service
==============================
Lightweight, framework-agnostic functions for authenticating with ksps.co.id,
submitting remote check-in/check-out punches, and reading today's attendance.
Only depends on `requests` and `beautifulsoup4` so it can run in serverless
environments (e.g., Vercel) without heavy Excel/PDF/Flask dependencies.
"""

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

KSPS_BASE_URL = "https://ksps.co.id/eksternal"
KSPS_LOGIN_URL = f"{KSPS_BASE_URL}/site/login"
KSPS_REMOTE_URL = f"{KSPS_BASE_URL}/absen/remote"
KSPS_INDEX_URL = f"{KSPS_BASE_URL}/absen/index"

DEFAULT_LATITUDE = "-7.7837217165"
DEFAULT_LONGITUDE = "110.4329516476"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
AUTHORIZED_DISPLAY_NAME = "WIBI CHAMIM MUSHODIQ"
WIB_TZ = timezone(timedelta(hours=7))


class KspsError(Exception):
    """Base exception for KSPS service errors."""

    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class KspsAuthError(KspsError):
    """Raised when login credentials are invalid or user is unauthorized."""


class KspsSessionExpiredError(KspsError):
    """Raised when the KSPS session cookie is expired or invalid."""


class KspsNetworkError(KspsError):
    """Raised when ksps.co.id cannot be reached."""


class KspsAbsenError(KspsError):
    """Raised when ksps.co.id rejects the attendance submission."""


def _base_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def get_stored_device_tokens() -> dict:
    """Load saved device tokens from device_tokens.json."""
    path = os.path.join(_base_dir(), "device_tokens.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_device_token(username: str, token: str) -> None:
    """Persist a device token for the given username in device_tokens.json."""
    if not username:
        return
    path = os.path.join(_base_dir(), "device_tokens.json")
    tokens = get_stored_device_tokens()
    tokens[str(username)] = token
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(tokens, f, indent=2)
    except Exception as e:
        logger.error("Failed to save device tokens: %s", e)


def resolve_device_token(username: Optional[str] = None, explicit_token: Optional[str] = None) -> str:
    """Return an explicit token, env var override, user-specific stored token, or default stored token."""
    if explicit_token:
        return str(explicit_token)
    env_token = os.environ.get("KSPS_DEVICE_TOKEN", "").strip()
    if env_token:
        return env_token
    tokens = get_stored_device_tokens()
    if username and str(username) in tokens:
        return tokens[str(username)]
    if "default" in tokens:
        return tokens["default"]
    if tokens:
        return list(tokens.values())[0]
    return ""


def _build_session_from_cookie_str(session_cookie: str) -> tuple[requests.Session, dict[str, str]]:
    cookies: dict[str, str] = {}
    for item in session_cookie.split(";"):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            cookies[k] = v

    session = requests.Session()
    for k, v in cookies.items():
        session.cookies.set(k, v, domain="ksps.co.id")
    return session, cookies


def _extract_csrf_token(soup: BeautifulSoup, fallback_cookies: Optional[dict[str, str]] = None) -> str:
    csrf_meta = soup.find("meta", {"name": "csrf-token"})
    if csrf_meta and csrf_meta.get("content"):
        return csrf_meta["content"]

    csrf_input = soup.find("input", {"name": "_csrf-absen-bisnis"})
    if csrf_input and csrf_input.get("value"):
        return csrf_input["value"]

    if fallback_cookies:
        return fallback_cookies.get("_csrf-absen-bisnis", "")
    return ""


def _is_login_page(response: requests.Response, soup: BeautifulSoup) -> bool:
    url_lower = (response.url or "").lower()
    if "/site/login" in url_lower:
        return True
    if soup.find("input", {"name": "LoginForm[username]"}):
        return True
    return False


def ksps_login(username: str, password: str) -> dict:
    """Authenticate with ksps.co.id and return session cookie string and profile info."""
    if not username or not password:
        raise KspsAuthError("Username and password are required", status_code=400)

    headers = {"User-Agent": DEFAULT_USER_AGENT}

    try:
        session = requests.Session()
        logger.info("Fetching login page to extract CSRF token...")
        get_res = session.get(KSPS_LOGIN_URL, headers=headers, timeout=15)

        if get_res.status_code != 200:
            raise KspsError(
                f"Failed to load login page: HTTP {get_res.status_code}",
                status_code=get_res.status_code,
            )

        soup = BeautifulSoup(get_res.text, "html.parser")
        csrf_token = _extract_csrf_token(soup)
        if not csrf_token:
            logger.warning("CSRF token not found, trying without it.")

        login_data = {
            "_csrf-absen-bisnis": csrf_token,
            "LoginForm[username]": username,
            "LoginForm[password]": password,
            "LoginForm[rememberMe]": "1",
        }

        logger.info("Submitting credentials to login endpoint for user: %s", username)
        post_res = session.post(
            KSPS_LOGIN_URL,
            data=login_data,
            headers=headers,
            timeout=20,
            allow_redirects=False,
        )

        cookie_dict = session.cookies.get_dict()
        logger.info(
            "Response status: %s, Cookies retrieved: %s",
            post_res.status_code,
            list(cookie_dict.keys()),
        )

        is_success = False
        if post_res.status_code in (302, 301):
            is_success = True
        elif "_identity-absen-bisnis" in cookie_dict or "PHPSESSID" in cookie_dict:
            if "login-form" not in post_res.text and "LoginForm" not in post_res.text:
                is_success = True

        if not is_success:
            raise KspsAuthError(
                "Authentication failed. Please verify your username and password, or check if the KSPS server is accessible.",
                status_code=401,
            )

        session_cookie_str = "; ".join(f"{name}={val}" for name, val in cookie_dict.items())

        display_name = username
        try:
            home_res = session.get(f"{KSPS_BASE_URL}/", headers=headers, timeout=10)
            if home_res.status_code == 200:
                home_soup = BeautifulSoup(home_res.text, "html.parser")
                logout_btn = home_soup.find("button", class_="logout")
                if logout_btn:
                    btn_text = logout_btn.get_text()
                    if "Logout (" in btn_text:
                        display_name = btn_text.split("Logout (")[1].replace(")", "").strip()
        except Exception as e:
            logger.warning("Could not fetch profile display name: %s", e)

        stored_tokens = get_stored_device_tokens()
        device_token = stored_tokens.get(str(username), "")

        return {
            "status": "success",
            "message": "Login successful",
            "display_name": display_name,
            "session_cookie": session_cookie_str,
            "username": username,
            "device_token": device_token,
        }

    except KspsError:
        raise
    except requests.exceptions.RequestException as e:
        logger.error("Network error during login request: %s", e)
        raise KspsNetworkError(f"Failed to connect to ksps.co.id: {str(e)}", status_code=502) from e
    except Exception as e:
        logger.error("Unexpected error in login: %s", e, exc_info=True)
        raise KspsError(f"An unexpected login error occurred: {str(e)}", status_code=500) from e


def _check_authorized_user(session: requests.Session, soup: BeautifulSoup, headers: dict) -> bool:
    logout_btn = soup.find("button", class_="logout")
    if logout_btn and AUTHORIZED_DISPLAY_NAME in logout_btn.get_text():
        return True

    try:
        test_res = session.get(f"{KSPS_BASE_URL}/", headers=headers, timeout=10)
        if test_res.status_code == 200:
            test_soup = BeautifulSoup(test_res.text, "html.parser")
            test_btn = test_soup.find("button", class_="logout")
            if test_btn and AUTHORIZED_DISPLAY_NAME in test_btn.get_text():
                return True
    except Exception:
        pass

    return False


def _parse_remote_response(post_res: requests.Response) -> tuple[str, str]:
    post_soup = BeautifulSoup(post_res.text, "html.parser")
    alert_success = post_soup.find("div", class_="alert-success")
    alert_danger = post_soup.find("div", class_="alert-danger")
    alert_warning = post_soup.find("div", class_="alert-warning")

    error_msg = ""
    success_msg = ""

    yii_errors = []
    for error_div in post_soup.find_all(class_=["help-block", "help-block-error", "invalid-feedback"]):
        txt = error_div.get_text(strip=True)
        if txt:
            yii_errors.append(txt)

    for fg in post_soup.find_all(class_="has-error"):
        lbl = fg.find("label")
        lbl_txt = lbl.get_text(strip=True) if lbl else ""
        help_blk = fg.find(class_=["help-block", "help-block-error"])
        help_txt = help_blk.get_text(strip=True) if help_blk else ""
        if help_txt:
            yii_errors.append(f"{lbl_txt}: {help_txt}" if lbl_txt else help_txt)

    if yii_errors:
        error_msg = " | ".join(set(yii_errors))
        logger.warning("Yii2 validation errors extracted: %s", error_msg)

    if alert_success:
        btn = alert_success.find("button", class_="close")
        if btn:
            btn.decompose()
        success_msg = alert_success.get_text(strip=True)

    if alert_danger:
        btn = alert_danger.find("button", class_="close")
        if btn:
            btn.decompose()
        error_msg = alert_danger.get_text(strip=True)
    elif alert_warning:
        btn = alert_warning.find("button", class_="close")
        if btn:
            btn.decompose()
        error_msg = alert_warning.get_text(strip=True)

    if "/absen/index" in (post_res.url or ""):
        success_msg = success_msg or "Absensi remote berhasil dilakukan."
    elif "/absen/remote" in (post_res.url or ""):
        if not error_msg:
            error_msg = (
                "Absensi remote gagal. Halaman form dimuat kembali "
                "(kemungkinan parameter atau batas waktu salah)."
            )
    else:
        if not error_msg and not success_msg:
            success_msg = "Absensi remote dikirim."

    if post_res.status_code != 200:
        error_msg = error_msg or f"HTTP Error {post_res.status_code} saat mengirim absensi."

    return success_msg, error_msg


def submit_remote_absen(
    session_cookie: str,
    status: str = "0",
    latitude: str = DEFAULT_LATITUDE,
    longitude: str = DEFAULT_LONGITUDE,
    device_token: str = "",
    save_diagnostic_html: bool = False,
) -> dict:
    """Submit remote check-in ('0') or check-out ('1') to ksps.co.id."""
    if not session_cookie:
        raise KspsSessionExpiredError("Session cookie is required", status_code=400)

    headers = {"User-Agent": DEFAULT_USER_AGENT}
    session, cookies = _build_session_from_cookie_str(session_cookie)

    try:
        logger.info("Fetching remote page to retrieve CSRF token...")
        get_res = session.get(KSPS_REMOTE_URL, headers=headers, timeout=15)

        if get_res.status_code != 200:
            raise KspsError(
                f"Failed to load remote page: HTTP {get_res.status_code}",
                status_code=get_res.status_code,
            )

        soup = BeautifulSoup(get_res.text, "html.parser")
        if _is_login_page(get_res, soup):
            raise KspsSessionExpiredError("KSPS session expired.", status_code=401)

        if not _check_authorized_user(session, soup, headers):
            logger.warning("Unauthorized user attempted remote punch.")
            raise KspsAuthError(
                "Akses ditolak. Fitur ini hanya untuk pengguna terotorisasi.",
                status_code=403,
            )

        csrf_token = _extract_csrf_token(soup, fallback_cookies=cookies)
        logger.info("Retrieved CSRF token for remote attendance: %s...", csrf_token[:10])

        post_data = {
            "_csrf-absen-bisnis": csrf_token,
            "Absen[lintang]": str(latitude),
            "Absen[bujur]": str(longitude),
            "Absen[token]": str(device_token),
            "Absen[status]": str(status),
        }

        logger.info(
            "Submitting remote attendance: status=%s, lat=%s, lng=%s",
            status,
            latitude,
            longitude,
        )
        post_res = session.post(KSPS_REMOTE_URL, data=post_data, headers=headers, timeout=15)
        logger.info("POST response status: %s", post_res.status_code)

        if save_diagnostic_html and post_res.status_code == 200:
            error_file_path = os.path.join(_base_dir(), "remote_response_error.html")
            try:
                with open(error_file_path, "w", encoding="utf-8") as f:
                    f.write(post_res.text)
            except Exception as ex:
                logger.error("Failed to save diagnostic HTML file: %s", ex)

        post_soup = BeautifulSoup(post_res.text, "html.parser")
        if _is_login_page(post_res, post_soup):
            raise KspsSessionExpiredError("KSPS session expired during submission.", status_code=401)

        success_msg, error_msg = _parse_remote_response(post_res)
        if error_msg:
            raise KspsAbsenError(error_msg, status_code=400)

        return {
            "status": "success",
            "message": success_msg or "Absensi remote berhasil.",
            "action": "check_in" if str(status) == "0" else "check_out",
            "latitude": str(latitude),
            "longitude": str(longitude),
        }

    except KspsError:
        raise
    except requests.exceptions.RequestException as e:
        logger.error("Network error during remote attendance request: %s", e)
        raise KspsNetworkError(f"Failed to connect to ksps.co.id: {str(e)}", status_code=502) from e
    except Exception as e:
        logger.error("Error performing remote attendance: %s", e, exc_info=True)
        raise KspsError(f"Internal server error: {str(e)}", status_code=500) from e


def _punch_with_auto_login(
    status: str,
    username: str,
    password: str,
    latitude: Optional[str] = None,
    longitude: Optional[str] = None,
    device_token: Optional[str] = None,
    session_cookie: Optional[str] = None,
) -> dict:
    """Execute check-in/check-out with automatic login and single retry on expired session."""
    lat = str(latitude or os.environ.get("KSPS_DEFAULT_LAT") or DEFAULT_LATITUDE)
    lng = str(longitude or os.environ.get("KSPS_DEFAULT_LNG") or DEFAULT_LONGITUDE)
    active_cookie = session_cookie
    resolved_token = resolve_device_token(username=username, explicit_token=device_token)

    if not active_cookie:
        login_res = ksps_login(username, password)
        active_cookie = login_res["session_cookie"]
        if not resolved_token and login_res.get("device_token"):
            resolved_token = login_res["device_token"]

    try:
        result = submit_remote_absen(
            session_cookie=active_cookie,
            status=status,
            latitude=lat,
            longitude=lng,
            device_token=resolved_token,
        )
        result["session_cookie"] = active_cookie
        return result
    except KspsSessionExpiredError:
        logger.info("Session expired; re-authenticating and retrying punch...")
        login_res = ksps_login(username, password)
        active_cookie = login_res["session_cookie"]
        if not resolved_token and login_res.get("device_token"):
            resolved_token = login_res["device_token"]
        result = submit_remote_absen(
            session_cookie=active_cookie,
            status=status,
            latitude=lat,
            longitude=lng,
            device_token=resolved_token,
        )
        result["session_cookie"] = active_cookie
        return result


def check_in(
    username: str,
    password: str,
    latitude: Optional[str] = None,
    longitude: Optional[str] = None,
    device_token: Optional[str] = None,
    session_cookie: Optional[str] = None,
) -> dict:
    """Submit a KSPS Check-In (Masuk, status='0')."""
    return _punch_with_auto_login(
        status="0",
        username=username,
        password=password,
        latitude=latitude,
        longitude=longitude,
        device_token=device_token,
        session_cookie=session_cookie,
    )


def check_out(
    username: str,
    password: str,
    latitude: Optional[str] = None,
    longitude: Optional[str] = None,
    device_token: Optional[str] = None,
    session_cookie: Optional[str] = None,
) -> dict:
    """Submit a KSPS Check-Out (Pulang, status='1')."""
    return _punch_with_auto_login(
        status="1",
        username=username,
        password=password,
        latitude=latitude,
        longitude=longitude,
        device_token=device_token,
        session_cookie=session_cookie,
    )


def get_today_attendance(
    username: str,
    password: str,
    session_cookie: Optional[str] = None,
    target_day: Optional[int] = None,
) -> dict:
    """Fetch today's (or target_day's) Check-In/Check-Out status from ksps.co.id."""
    now_wib = datetime.now(WIB_TZ)
    day_num = target_day if target_day is not None else now_wib.day
    headers = {"User-Agent": DEFAULT_USER_AGENT}

    active_cookie = session_cookie
    if not active_cookie:
        login_res = ksps_login(username, password)
        active_cookie = login_res["session_cookie"]

    def _fetch_html(cookie_str: str) -> BeautifulSoup:
        session, _ = _build_session_from_cookie_str(cookie_str)
        res = session.get(KSPS_INDEX_URL, headers=headers, timeout=15)
        if res.status_code != 200:
            raise KspsError(f"Failed to fetch attendance page: HTTP {res.status_code}", res.status_code)
        soup = BeautifulSoup(res.text, "html.parser")
        if _is_login_page(res, soup):
            raise KspsSessionExpiredError("KSPS session expired.", status_code=401)
        return soup

    try:
        soup = _fetch_html(active_cookie)
    except KspsSessionExpiredError:
        login_res = ksps_login(username, password)
        active_cookie = login_res["session_cookie"]
        soup = _fetch_html(active_cookie)

    table = soup.find("table")
    if not table:
        return {
            "day": day_num,
            "date_str": now_wib.strftime("%Y-%m-%d"),
            "masuk": None,
            "pulang": None,
            "keterangan": "Tabel absensi tidak ditemukan.",
            "session_cookie": active_cookie,
        }

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 3:
            continue
        day_text = tds[0].get_text(strip=True)
        match = re.match(r"^(\d{1,2})\b", day_text)
        if not match or int(match.group(1)) != day_num:
            continue

        masuk = tds[1].get_text(strip=True) if len(tds) > 1 else None
        pulang = tds[2].get_text(strip=True) if len(tds) > 2 else None
        terlambat = tds[3].get_text(strip=True) if len(tds) > 3 else None

        masuk = None if not masuk or masuk == "-" else masuk
        pulang = None if not pulang or pulang == "-" else pulang
        keterangan = None
        if terlambat and terlambat != "-" and not re.match(r"^\s*\d+\s*(Menit)?\s*$", terlambat, re.I):
            keterangan = terlambat

        return {
            "day": day_num,
            "date_str": now_wib.strftime("%Y-%m-%d"),
            "masuk": masuk,
            "pulang": pulang,
            "keterangan": keterangan,
            "session_cookie": active_cookie,
        }

    return {
        "day": day_num,
        "date_str": now_wib.strftime("%Y-%m-%d"),
        "masuk": None,
        "pulang": None,
        "keterangan": None,
        "session_cookie": active_cookie,
    }
