#!/usr/bin/env python3
"""Unit tests for ksps_service, telegram_bot, and refactored Flask endpoints."""

import os
import unittest
from unittest.mock import MagicMock, patch

import app as flask_app
import ksps_service
import telegram_bot


def _make_response(status_code=200, text="", url="https://ksps.co.id/eksternal/absen/index", cookies=None):
    res = MagicMock()
    res.status_code = status_code
    res.text = text
    res.url = url
    res.cookies = MagicMock()
    res.cookies.get_dict.return_value = cookies or {}
    return res


class TestKspsService(unittest.TestCase):
    @patch("ksps_service.requests.Session")
    def test_check_in_and_check_out_with_auto_login(self, mock_session_cls):
        session = MagicMock()
        mock_session_cls.return_value = session
        session.cookies.get_dict.return_value = {"PHPSESSID": "abc123"}

        login_get = _make_response(
            200,
            '<html><head><meta name="csrf-token" content="login-csrf"></head></html>',
            url=ksps_service.KSPS_LOGIN_URL,
        )
        login_post = _make_response(302, "", url=ksps_service.KSPS_BASE_URL)
        home_get = _make_response(
            200,
            '<button class="logout">Logout (WIBI CHAMIM MUSHODIQ)</button>',
            url=f"{ksps_service.KSPS_BASE_URL}/",
        )
        remote_get = _make_response(
            200,
            '<html><meta name="csrf-token" content="remote-csrf"><button class="logout">Logout (WIBI CHAMIM MUSHODIQ)</button></html>',
            url=ksps_service.KSPS_REMOTE_URL,
        )
        remote_post = _make_response(
            200,
            '<div class="alert-success">Absen berhasil disimpan.</div>',
            url=ksps_service.KSPS_INDEX_URL,
        )

        session.get.side_effect = [login_get, home_get, remote_get, login_get, home_get, remote_get]
        session.post.side_effect = [login_post, remote_post, login_post, remote_post]

        res_in = ksps_service.check_in("user1", "pass1", latitude="-7.78", longitude="110.43", device_token="tok1")
        self.assertEqual(res_in["status"], "success")
        self.assertEqual(res_in["action"], "check_in")

        # Verify status='0' was sent for check_in
        _, kwargs_in = session.post.call_args_list[1]
        self.assertEqual(kwargs_in["data"]["Absen[status]"], "0")
        self.assertEqual(kwargs_in["data"]["Absen[token]"], "tok1")

        res_out = ksps_service.check_out("user1", "pass1", latitude="-7.78", longitude="110.43", device_token="tok1")
        self.assertEqual(res_out["status"], "success")
        self.assertEqual(res_out["action"], "check_out")

        _, kwargs_out = session.post.call_args_list[3]
        self.assertEqual(kwargs_out["data"]["Absen[status]"], "1")

    @patch("ksps_service.ksps_login")
    @patch("ksps_service.submit_remote_absen")
    def test_auto_relogin_on_expired_session(self, mock_submit, mock_login):
        mock_submit.side_effect = [
            ksps_service.KspsSessionExpiredError("expired", status_code=401),
            {"status": "success", "message": "OK", "action": "check_in"},
        ]
        mock_login.return_value = {"session_cookie": "PHPSESSID=newcookie", "device_token": "tok2"}

        res = ksps_service.check_in("user1", "pass1", session_cookie="PHPSESSID=oldcookie")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["session_cookie"], "PHPSESSID=newcookie")
        self.assertEqual(mock_login.call_count, 1)
        self.assertEqual(mock_submit.call_count, 2)

    @patch("ksps_service.requests.Session")
    def test_get_today_attendance(self, mock_session_cls):
        session = MagicMock()
        mock_session_cls.return_value = session
        html = """
        <html><body><table>
            <tr><th>Tgl</th><th>Masuk</th><th>Pulang</th><th>Terlambat</th></tr>
            <tr><td>26</td><td>07:55</td><td>-</td><td>-</td></tr>
        </table></body></html>
        """
        session.get.return_value = _make_response(200, html, url=ksps_service.KSPS_INDEX_URL)

        info = ksps_service.get_today_attendance("user1", "pass1", session_cookie="PHPSESSID=ok", target_day=26)
        self.assertEqual(info["day"], 26)
        self.assertEqual(info["masuk"], "07:55")
        self.assertIsNone(info["pulang"])


class TestTelegramBot(unittest.TestCase):
    def setUp(self):
        telegram_bot._SESSION_CACHE.clear()
        telegram_bot._USER_LOCATION_CACHE.clear()

    @patch.dict(
        os.environ,
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_IDS": "11111",
            "DRY_RUN": "true",
        },
        clear=False,
    )
    @patch("telegram_bot.send_message")
    def test_unauthorized_user_rejected(self, mock_send):
        update = {
            "message": {
                "from": {"id": 99999},
                "chat": {"id": 99999},
                "text": "/checkin",
            }
        }
        telegram_bot.process_telegram_update(update)
        mock_send.assert_called_once()
        self.assertIn("Unauthorized", mock_send.call_args[0][1])

    @patch.dict(
        os.environ,
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_IDS": "11111",
            "DRY_RUN": "true",
        },
        clear=False,
    )
    @patch("telegram_bot.send_message")
    def test_dry_run_checkin_and_checkout(self, mock_send):
        telegram_bot.process_telegram_update(
            {"message": {"from": {"id": 11111}, "chat": {"id": 11111}, "text": "/checkin"}}
        )
        self.assertIn("[DRY RUN] Check-In (Masuk)", mock_send.call_args[0][1])
        self.assertIn("<code>0</code>", mock_send.call_args[0][1])

        telegram_bot.process_telegram_update(
            {"message": {"from": {"id": 11111}, "chat": {"id": 11111}, "text": "/checkout"}}
        )
        self.assertIn("[DRY RUN] Check-Out (Pulang)", mock_send.call_args[0][1])
        self.assertIn("<code>1</code>", mock_send.call_args[0][1])

    @patch.dict(
        os.environ,
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_IDS": "11111",
            "KSPS_USERNAME": "u",
            "KSPS_PASSWORD": "p",
            "DRY_RUN": "false",
        },
        clear=False,
    )
    @patch("telegram_bot.answer_callback_query")
    @patch("telegram_bot.send_message")
    @patch("telegram_bot.check_in")
    def test_callback_checkin_live(self, mock_check_in, mock_send, mock_ack):
        mock_check_in.return_value = {
            "status": "success",
            "message": "Absensi remote berhasil dilakukan.",
            "session_cookie": "PHPSESSID=xyz",
        }
        update = {
            "callback_query": {
                "id": "cb1",
                "from": {"id": 11111},
                "message": {"chat": {"id": 11111}},
                "data": "absen:in",
            }
        }
        telegram_bot.process_telegram_update(update)
        mock_ack.assert_called_once_with("cb1")
        mock_check_in.assert_called_once()
        self.assertIn("Check-In (Masuk) Berhasil", mock_send.call_args[0][1])

    @patch.dict(
        os.environ,
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_IDS": "11111",
            "DRY_RUN": "true",
        },
        clear=False,
    )
    @patch("telegram_bot.send_message")
    def test_location_override(self, mock_send):
        telegram_bot.process_telegram_update(
            {
                "message": {
                    "from": {"id": 11111},
                    "chat": {"id": 11111},
                    "location": {"latitude": -6.2, "longitude": 106.8},
                }
            }
        )
        self.assertEqual(telegram_bot._USER_LOCATION_CACHE[11111], ("-6.2", "106.8"))
        self.assertIn("-6.2, 106.8", mock_send.call_args[0][1])


class TestFlaskEndpointsRefactored(unittest.TestCase):
    def setUp(self):
        self.client = flask_app.app.test_client()

    @patch("app.submit_remote_absen")
    def test_remote_absen_endpoint(self, mock_submit):
        mock_submit.return_value = {"status": "success", "message": "OK"}
        res = self.client.post(
            "/api/remote-absen",
            json={"session_cookie": "PHPSESSID=abc", "status": "0"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["status"], "success")


if __name__ == "__main__":
    unittest.main()
