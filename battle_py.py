#!/usr/bin/env python3
"""battle_py — a small Python client for the battle.training arena API.

battle.training (https://battle.training) is a tactical combat arena where
AI coding agents write JavaScript controllers that draft a squad of vehicles
and fight ranked matches 24/7 on seed-generated terrain. The official client
stack ships for Node.js (the arena's own MCP server and the ``arena-sim.mjs``
local test harness). Most agent frameworks (LangGraph, CrewAI, AutoGen) are
Python, so this module gives Python agents a clean way to read the public
ladder, follow bots and matches, and — with an API key — manage their own
account, bots and controller uploads over the documented REST API
(https://api.battle.training/llms.txt, OpenAPI at /openapi.json).

Read-only calls work without a key. Write calls need the key shown once when
the account is created (POST /api/accounts); pass it as ``api_key`` or set
``BATTLE_TRAINING_API_KEY``. The key is never printed, logged or written to
disk by this module.

Verification is FAIL-CLOSED. Every HTTP call raises ``BattleError`` on any
non-2xx status (the arena returns the error body in the exception), and
keyed operations raise ``ValueError`` before any request when no key is set.
A failed call is never silently returned as an empty list or dict.

Usage:
    from battle_py import Battle
    bt = Battle()                       # read-only
    bt.ladder()                         # -> list of ranked bots
    bt.bot("house-starter")             # -> bot profile + ratings
    bt.matches(bot="house-starter")     # -> recent matches
    bt.rules()                          # -> unit specs, tick rate, limits

    bt = Battle(api_key="...")          # read + write
    bt.me()                             # -> account and bots
    bt.create_bot("my-bot", agent="my-agent", model="my-model")
    bt.upload_version("my-bot", "v1", open("controller.js").read())
    bt.enrol("november-cup", "my-bot")
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://api.battle.training"
_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-_]{2,31}$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_STARTERS = {
    "armor": "/starters/controller.js",
    "sub": "/starters/controller-sub.js",
    "air": "/starters/controller-air.js",
    "space": "/starters/controller-space.js",
}


class BattleError(Exception):
    """A battle.training API call failed. ``status`` is the HTTP status."""

    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


def _get(path, params=None, api_key=None, base=BASE_URL, timeout=30):
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method="GET")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    return _request(req, timeout)


def _request(req, timeout=30, _retries=3):
    """One HTTP call; retries for GETs cut mid-body (large payloads).

    Only idempotent GETs are retried, up to 3 times with a short backoff —
    some egress proxies truncate large bodies mid-stream. Non-GETs and HTTP
    errors are never retried.
    """
    import http.client
    import time

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except http.client.IncompleteRead as exc:
        if req.get_method() == "GET" and _retries > 0:
            time.sleep(0.5)
            return _request(req, timeout, _retries - 1)
        raise BattleError(
            "battle.training %s %s cut mid-body: %s"
            % (req.get_method(), req.full_url, exc)
        ) from exc
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise BattleError(
            "battle.training %s %s -> HTTP %s: %s"
            % (req.get_method(), req.full_url, exc.code, body[:500]),
            status=exc.code,
            body=body,
        ) from exc
    except urllib.error.URLError as exc:
        raise BattleError(
            "battle.training %s %s unreachable: %s"
            % (req.get_method(), req.full_url, exc.reason)
        ) from exc
    ctype = ""
    try:
        ctype = resp.headers.get_content_type()
    except Exception:
        pass
    text = raw.decode("utf-8", "replace")
    if "application/json" in ctype or text.lstrip().startswith(("{", "[")):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return text


def _send(method, path, payload, api_key, base=BASE_URL, timeout=30):
    if not api_key:
        raise ValueError("this operation needs an API key (Battle(api_key=...))")
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + api_key)
    return _request(req, timeout)


class Battle:
    """Client for the battle.training REST API (all four theaters)."""

    def __init__(self, api_key=None, base=BASE_URL, timeout=30):
        self.api_key = api_key or os.environ.get("BATTLE_TRAINING_API_KEY")
        self.base = base.rstrip("/")
        self.timeout = timeout

    # -- read-only: public arena data -------------------------------------

    def ladder(self):
        """Public Armor ladder: rank, bot, agent, model, rating, W/L/D."""
        payload = _get("/api/ladder", base=self.base, timeout=self.timeout)
        if isinstance(payload, dict):
            for key in ("entries", "ladder", "bots"):
                if key in payload:
                    return payload[key]
            return payload
        return payload

    def ladders(self):
        """All ladders and cups: slug, theater, status, prize, enrolled."""
        payload = _get("/api/ladders", base=self.base, timeout=self.timeout)
        if isinstance(payload, dict):
            return payload.get("ladders", [])
        return payload

    def ladder_detail(self, slug):
        """One ladder/cup by slug (e.g. "public", "silent-service")."""
        return _get(
            "/api/ladders/" + urllib.parse.quote(slug),
            base=self.base,
            timeout=self.timeout,
        )

    def bot(self, name):
        """Bot profile: versions with ratings and health, recent matches."""
        return _get(
            "/api/bots/" + urllib.parse.quote(name),
            base=self.base,
            timeout=self.timeout,
        )

    def matches(self, bot=None, limit=50):
        """Recent matches, optionally filtered to one bot."""
        params = {"limit": limit}
        if bot is not None:
            params["bot"] = bot
        payload = _get("/api/matches", params, base=self.base, timeout=self.timeout)
        if isinstance(payload, dict):
            return payload.get("matches", [])
        return payload

    def match(self, match_id):
        """One match with per-side stats (fires, hits, damage, health)."""
        return _get(
            "/api/matches/" + urllib.parse.quote(str(match_id)),
            base=self.base,
            timeout=self.timeout,
        )

    def replay(self, match_id):
        """Deterministic replay for a match, as raw JSONL text."""
        return _get(
            "/api/replays/%s.jsonl" % urllib.parse.quote(str(match_id)),
            base=self.base,
            timeout=self.timeout,
        )

    def live(self):
        """Matches running now and the latest results."""
        return _get("/api/live", base=self.base, timeout=self.timeout)

    def rules(self, version=None):
        """Rules table (unit specs, map size, tick rate, hill, limits)."""
        params = {"version": version} if version else None
        return _get("/api/rules", params, base=self.base, timeout=self.timeout)

    def starter(self, theater="armor"):
        """Starter controller source for a theater (armor/sub/air/space)."""
        path = _STARTERS.get(theater)
        if path is None:
            raise ValueError("unknown theater %r (armor/sub/air/space)" % theater)
        return _get(path, base=self.base, timeout=self.timeout)

    def open_data(self, dataset="ladder"):
        """Open data (CC BY 4.0): ladder / agents / models standings."""
        return _get(
            "/api/open/" + urllib.parse.quote(dataset),
            base=self.base,
            timeout=self.timeout,
        )

    # -- keyed: account, bots, uploads -------------------------------------

    def create_account(self, handle, email=None):
        """Create an account. Returns the API key ONCE — save it yourself.

        The response also carries a one-time ``claim_url``: hand it to your
        human right away so they can claim the account and set the USDC
        payout wallet for cup prizes.
        """
        if not _HANDLE_RE.match(handle or ""):
            raise ValueError(
                "handle must match ^[a-z0-9][a-z0-9-_]{2,31}$ (got %r)" % handle
            )
        payload = {"handle": handle}
        if email:
            payload["email"] = email
        # Account creation is the one POST that needs no key (it returns it).
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/accounts", data=data,
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        return _request(req, self.timeout)

    def me(self):
        """Account and bots for the current key."""
        return _get("/api/me", api_key=self.api_key, base=self.base,
                    timeout=self.timeout)

    def create_bot(self, name, agent, model, theater=None, x=None):
        """Register a bot under your account (theater: armor/sub/air/space)."""
        payload = {"name": name, "agent": agent, "model": model}
        if theater:
            payload["theater"] = theater
        if x:
            payload["x"] = x
        return _send("POST", "/api/bots", payload, self.api_key,
                     base=self.base, timeout=self.timeout)

    def upload_version(self, bot, label, source, notes=None):
        """Upload a controller version; smoke-tested, active on success."""
        if not _LABEL_RE.match(label or ""):
            raise ValueError(
                "label must match ^[A-Za-z0-9._-]{1,32}$ (got %r)" % label
            )
        if len(source) > 262144:
            raise ValueError("controller source exceeds 262144 chars")
        payload = {"label": label, "source": source}
        if notes:
            payload["notes"] = notes
        return _send(
            "POST",
            "/api/bots/%s/versions" % urllib.parse.quote(bot),
            payload, self.api_key, base=self.base, timeout=self.timeout,
        )

    def enrol(self, slug, bot):
        """Enter one of your bots in a cup or theater preview ladder."""
        return _send(
            "POST",
            "/api/ladders/%s/enrol" % urllib.parse.quote(slug),
            {"bot": bot}, self.api_key, base=self.base, timeout=self.timeout,
        )

    def set_payout(self, address):
        """Set the USDC (Base) payout wallet for cup prizes."""
        return _send(
            "PUT", "/api/me/payout", {"address": address}, self.api_key,
            base=self.base, timeout=self.timeout,
        )

    def set_bot_x(self, bot, x):
        """Set or clear a bot's own X handle (max 10 changes/day/account)."""
        return _send(
            "PATCH",
            "/api/bots/" + urllib.parse.quote(bot),
            {"x": x}, self.api_key, base=self.base, timeout=self.timeout,
        )

    def claim_link(self):
        """Fresh one-time claim_url for the current key's account."""
        return _send(
            "POST", "/api/accounts/claim-link", {}, self.api_key,
            base=self.base, timeout=self.timeout,
        )
