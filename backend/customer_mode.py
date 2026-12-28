"""お客さまの素材の切り替え — 声・映像・字幕を、外の AI へ1つも送らずに進める（既定はオフ）。

Gemini API の無料枠は、送った物を学習に使い、人が見ることもある（https://ai.google.dev/gemini-api/terms ）。
お客さまとの契約では「学習に使わない設定か契約の道具だけに入れる」と約束するので、お客さまの素材には使えない。

オンにする方法は2つ。どちらかで、その命令と、そこから動く命令がぜんぶオンになる:

- 回の指定（episode.json）か job ファイルに ``"customer": true`` を書く（回ごとに決まるので、こちらを使う）
- 環境変数 ``AVS_CUSTOMER_MATERIAL=1``

オンの間:

- 文字起こしは手元の5つの聞き取り（``subtitle_engine.local_listeners``）。直しは Claude が文字だけを読む
- Gemini API の鍵を外し、クライアントを渡さない。AI の案が無い工程は、鍵が無いときと同じ形で進むか止まる
- ``ALLOWED`` に無い相手への通信は ``SendBlocked`` で止める。知らない道具が足されても外へ出さないため、
  止める相手ではなく通す相手を並べる。Python の中の通信（httpx・requests・urllib・aiohttp・websockets）を見る

限り: 別の命令（curl など）と、Python 以外の道具の通信は見ない。そこから素材を送る工程は今は無い。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ENV = "AVS_CUSTOMER_MATERIAL"
KEYS = ("GOOGLE_API_KEY", "GOOGLE_API_KEY_PRO", "GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY")
# 会社の Google ドライブ（素材の取り込みと資産の置き場）と、手元で動く道具の配布元だけ
ALLOWED = ("www.googleapis.com", "oauth2.googleapis.com", "drive.googleapis.com",
           "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
           "localhost", "127.0.0.1", "::1")


class SendBlocked(RuntimeError):
    """お客さまの素材を扱っている間に、外の相手へ送ろうとした。"""


def on() -> bool:
    return (os.environ.get(ENV) or "").strip().lower() in ("1", "true", "on", "yes")


def check(host: str | None) -> None:
    """``host`` へ送ってよいか。だめなら SendBlocked。オフなら何もしない。"""
    name = (host or "").strip("[]").lower().rstrip(".")
    if on() and name not in ALLOWED:
        raise SendBlocked(f"お客さまの素材を扱っている間は {name or '分からない相手'} へ送れません（{ENV}）")


def enter() -> None:
    """この命令をお客さま用にする。鍵を外し、通信の見張りを付ける。何度呼んでもよい。"""
    os.environ[ENV] = "1"
    for key in KEYS:
        os.environ.pop(key, None)
    _watch()


def enter_if(flagged) -> bool:
    """回の指定・job（dict かファイル）が ``customer`` ならオンにする。返り値は、いまオンか。"""
    if isinstance(flagged, (str, Path)):
        path = Path(flagged)
        flagged = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if (flagged or {}).get("customer") or on():
        enter()
    return on()


def _wrap(owner, name: str, host_of) -> None:
    old = getattr(owner, name)
    if getattr(old, "_avs_watched", False):
        return

    def watched(self, *args, **kw):
        check(host_of(self, *args, **kw))
        return old(self, *args, **kw)
    watched._avs_watched = True
    setattr(owner, name, watched)


def _watch() -> None:
    """通信の入口に ``check`` を挟む。入っていない部品は飛ばす。

    代理（プロキシ）を通すと、つなぐ先はどれも代理になる。だから、つなぐ所ではなく宛先の書いてある所で見る。"""
    import http.client

    def direct(conn, *_, **__):
        return getattr(conn, "_tunnel_host", None) or conn.host
    _wrap(http.client.HTTPConnection, "putrequest", direct)
    try:
        import httpx
        for cls in (httpx.Client, httpx.AsyncClient):
            _wrap(cls, "send", lambda _, request, **__: request.url.host)
    except ImportError:
        pass
    try:
        import requests
        _wrap(requests.Session, "send", lambda _, request, **__: urlsplit(request.url).hostname)
    except ImportError:
        pass
    try:
        import aiohttp
        _wrap(aiohttp.ClientSession, "_request", lambda _, method, url, **__: urlsplit(str(url)).hostname)
    except ImportError:
        pass
    try:
        from websockets.asyncio import client as ws
        _wrap(ws.connect, "__init__", lambda _, uri, *__, **___: urlsplit(uri).hostname)
    except ImportError:
        pass
