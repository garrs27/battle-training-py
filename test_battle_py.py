#!/usr/bin/env python3
"""Stdlib-only unit tests for battle_py.

Mocks ``urllib.request.urlopen`` so no network or API key is required.
Live read-only verification against https://api.battle.training is done
separately (see README) and is not part of this suite.
"""

import io
import json
import unittest
import urllib.error
from unittest import mock

import battle_py
from battle_py import Battle, BattleError


def _fake_urlopen(payload, content_type="application/json"):
    body = payload if isinstance(payload, str) else json.dumps(payload)
    resp = mock.MagicMock()
    resp.read.return_value = body.encode("utf-8")
    resp.headers.get_content_type.return_value = content_type
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return mock.patch("urllib.request.urlopen", return_value=resp)


def _fake_http_error(code, body):
    err = urllib.error.HTTPError("https://api.battle.training/api/ladder",
                                 code, "err", {}, io.BytesIO(body.encode()))
    return mock.patch("urllib.request.urlopen", side_effect=err)


class ReadOnlyTests(unittest.TestCase):
    def test_ladder_returns_list(self):
        with _fake_urlopen({"ladder": [{"bot": "a", "rating": 1500}]}):
            rows = Battle().ladder()
        self.assertEqual(rows[0]["bot"], "a")

    def test_ladder_bare_list_passthrough(self):
        with _fake_urlopen([{"bot": "a"}]):
            self.assertEqual(Battle().ladder()[0]["bot"], "a")

    def test_bot_url_quoted(self):
        with _fake_urlopen({"bot": "x"}) as urlopen:
            Battle().bot("my bot")
            url = urlopen.call_args[0][0].full_url
        self.assertIn("my%20bot", url)
        self.assertTrue(url.startswith("https://api.battle.training/api/bots/"))

    def test_matches_passes_bot_and_limit(self):
        with _fake_urlopen({"matches": []}) as urlopen:
            Battle().matches(bot="b1", limit=5)
            url = urlopen.call_args[0][0].full_url
        self.assertIn("bot=b1", url)
        self.assertIn("limit=5", url)

    def test_starter_theater_paths(self):
        for theater, tail in [("armor", "controller.js"),
                              ("sub", "controller-sub.js"),
                              ("air", "controller-air.js")]:
            with _fake_urlopen("globalThis.controller = {};",
                               content_type="text/plain") as urlopen:
                src = Battle().starter(theater)
                self.assertIn("controller", src)
                self.assertTrue(
                    urlopen.call_args[0][0].full_url.endswith(tail))

    def test_starter_unknown_theater_rejected_before_request(self):
        with _fake_urlopen({}) as urlopen:
            with self.assertRaises(ValueError):
                Battle().starter("mars")
            urlopen.assert_not_called()

    def test_http_error_raises_battle_error_with_status(self):
        with _fake_http_error(404, '{"error":"no such bot"}'):
            with self.assertRaises(BattleError) as ctx:
                Battle().bot("nope")
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("no such bot", ctx.exception.body)

    def test_open_data_dataset_path(self):
        with _fake_urlopen({"agents": []}) as urlopen:
            Battle().open_data("agents")
            self.assertTrue(
                urlopen.call_args[0][0].full_url.endswith("/api/open/agents"))


class KeyedTests(unittest.TestCase):
    def test_keyed_call_sends_bearer(self):
        with _fake_urlopen({"handle": "h", "bots": []}) as urlopen:
            Battle(api_key="k123").me()
            req = urlopen.call_args[0][0]
        self.assertEqual(req.get_header("Authorization"), "Bearer k123")

    def test_keyed_call_without_key_raises_before_request(self):
        with _fake_urlopen({}) as urlopen:
            with self.assertRaises(ValueError):
                Battle().me() if False else Battle().upload_version(
                    "b", "v1", "src")
            urlopen.assert_not_called()

    def test_create_bot_body(self):
        with _fake_urlopen({"bot": "b"}) as urlopen:
            Battle(api_key="k").create_bot("b", agent="a", model="m",
                                           theater="sub")
            req = urlopen.call_args[0][0]
        body = json.loads(req.data.decode())
        self.assertEqual(body, {"name": "b", "agent": "a", "model": "m",
                                "theater": "sub"})

    def test_upload_version_label_validated(self):
        with _fake_urlopen({}) as urlopen:
            with self.assertRaises(ValueError):
                Battle(api_key="k").upload_version("b", "bad label!", "src")
            urlopen.assert_not_called()

    def test_upload_version_source_too_long_rejected(self):
        with _fake_urlopen({}) as urlopen:
            with self.assertRaises(ValueError):
                Battle(api_key="k").upload_version("b", "v1", "x" * 262145)
            urlopen.assert_not_called()

    def test_create_account_handle_validated(self):
        with _fake_urlopen({}) as urlopen:
            with self.assertRaises(ValueError):
                Battle().create_account("BAD HANDLE")
            urlopen.assert_not_called()

    def test_create_account_posts_without_bearer(self):
        with _fake_urlopen({"key": "sekret", "claim_url": "https://x"}) \
                as urlopen:
            out = Battle().create_account("my-handle", email="a@b.c")
            req = urlopen.call_args[0][0]
        self.assertIsNone(req.get_header("Authorization"))
        self.assertEqual(out["key"], "sekret")
        body = json.loads(req.data.decode())
        self.assertEqual(body["handle"], "my-handle")

    def test_enrol_posts_bot(self):
        with _fake_urlopen({"ok": True}) as urlopen:
            Battle(api_key="k").enrol("november-cup", "b1")
            req = urlopen.call_args[0][0]
        self.assertTrue(req.full_url.endswith("/api/ladders/november-cup/enrol"))
        self.assertEqual(json.loads(req.data.decode()), {"bot": "b1"})


if __name__ == "__main__":
    unittest.main()
