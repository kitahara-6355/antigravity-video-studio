"""美麗チャンネルのコメントを読み、朝の報告に出す（2026-12-17 北原さん依頼）。

第1回のプレゼント応募はスクリーンショットから手で数えた。第2回（12/20 公開）からは、
返事が要りそうなコメントと応募者を毎朝の報告に出す。

    python -m backend.youtube_comments check                  # 鍵の権限だけ見る（外に出ない）
    python -m backend.youtube_comments report                 # 朝の報告に貼る節を出す
    python -m backend.youtube_comments report --lottery <動画ID> --json out.json

読む口は2つ。鍵（OAuth）があればそれを、無ければ API キーを使う（2026-12-17 北原さん「Claude Code でできないか」）。

- **API キー（PC 不要）:** 公開のコメントは API キーだけで読める。キーは YouTube Data API v3 専用の
  `YOUTUBE_API_KEY`（無ければ `GOOGLE_API_KEY`）。avs-prod-free のキーは Gemini 専用で YouTube に
  使えない（2026-12-17 北原さん確認）。キーは `X-Goog-Api-Key` ヘッダーで送る（URL に載せない）。
  チャンネルは第1回の動画（ewgmcL0LtdI）から引く。
  承認待ち（保留）のコメントは見えない。キーが YouTube Data API を許していないと 403 で止まる。
- **鍵（OAuth）:** 投稿の鍵とは別の `AVS_YOUTUBE_COMMENTS_TOKEN_JSON`（youtube.force-ssl）。
今の投稿の鍵（youtube だけ）では commentThreads.list が 403 になる（2026-12-10 実測）。
force-ssl はスマホの機器向けの許可では取れないので、PC のブラウザで1回だけ許可する:
`python scripts/google_oauth_login.py --youtube-comments`。

歯止め:

- **読むだけ。** 返信・削除・非表示・スパム報告などの書き込みは呼ばない
  （backend/tests/test_publish_scheduler.py の「書き込みを呼ばない」テストが止める）
- 北原さん本人（@hirobrand）とチャンネル自身のコメントは、応募者にも返事の候補にも入れない
- 費用は 0 円（YouTube Data API は無料。1回あたり十数ユニット・1日の枠は 10,000）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    from backend.services.google_oauth import (
        YOUTUBE_COMMENTS_SCOPES,
        YOUTUBE_COMMENTS_TOKEN_JSON_ENV,
        GoogleAuthError,
        load_credentials,
        read_token_info,
        token_scopes,
        youtube_comments_token_path,
    )
except ImportError:  # backend/ を直接 sys.path に載せている経路向け
    from services.google_oauth import (  # type: ignore[no-redef]
        YOUTUBE_COMMENTS_SCOPES,
        YOUTUBE_COMMENTS_TOKEN_JSON_ENV,
        GoogleAuthError,
        load_credentials,
        read_token_info,
        token_scopes,
        youtube_comments_token_path,
    )

JST = timezone(timedelta(hours=9))
# YouTube 専用のキーを先に読む（2026-12-17 北原さん）。avs-prod-free のキーはサービスアカウントに
# 結びついていて Gemini にしか使えないため、YouTube Data API v3 専用のキーを別に作った。
# クラウドでは Network secrets が youtube.googleapis.com あての X-Goog-Api-Key に差し込む。
API_KEY_ENVS = ("YOUTUBE_API_KEY", "GOOGLE_API_KEY")
API_KEY_ENV = API_KEY_ENVS[0]
API_KEY_HEADER = "X-Goog-Api-Key"
SEED_VIDEO_ID = "ewgmcL0LtdI"    # 美麗チャンネル 第1回（チャンネル ID を引くのに使う）
DEFAULT_VIDEOS = 10            # 新しい順に見る動画の本数
DEFAULT_SINCE_HOURS = 24       # 「きのうから」の幅
MAX_PAGES_PER_VIDEO = 10       # 1本あたり最大 1,000 件
TEXT_PREVIEW = 60              # 報告に出す本文の長さ
LIST_NAMES_UP_TO = 30          # 応募者の名前を報告に並べる上限
# 北原さん本人のアカウント（2026-12-15「@hirobrandは私です」）。抽選から外す
DEFAULT_EXCLUDE_HANDLES = ("@hirobrand",)
# 説明やタイトルにこの言葉があれば、プレゼント（コメントで応募）の回とみなす
LOTTERY_WORDS = ("プレゼント", "抽選")
# 返事を考えたいコメントの目印（質問・お願い）
QUESTION_MARKS = ("?", "？")
QUESTION_WORDS = (
    "教えて", "どこで", "どこの", "どうやって", "どうすれば", "いつ", "ですか", "ますか",
    "でしょうか", "知りたい", "お願い", "希望", "リクエスト", "してほしい", "して欲しい",
)


@dataclass
class Video:
    video_id: str
    title: str
    published_at: str
    is_lottery: bool = False


@dataclass
class Comment:
    comment_id: str
    video_id: str
    author: str
    author_channel_id: str
    text: str
    published_at: str
    reply_count: int = 0
    owner_replied: bool = False
    own: bool = False              # チャンネル自身・北原さん本人
    entrant: bool = False          # プレゼントの回への応募
    needs_reply: bool = False      # 質問・お願いで、まだチャンネルから返事が無い

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}&lc={self.comment_id}"


@dataclass
class Snapshot:
    channel_id: str
    fetched_at: str
    videos: list[Video] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)   # 読めなかった動画（理由つき）
    via: str = "oauth"                                    # oauth / api_key


# ---------------------------------------------------------------- 判定（外に出ない）

def is_lottery_video(title: str, description: str) -> bool:
    text = f"{title}\n{description}"
    return any(w in text for w in LOTTERY_WORDS)


def looks_like_question(text: str) -> bool:
    return any(m in text for m in QUESTION_MARKS) or any(w in text for w in QUESTION_WORDS)


def _norm_handle(name: str) -> str:
    return name.strip().lower()


def classify(comments: Iterable[Comment], *, channel_id: str, lottery_ids: Iterable[str],
             exclude_handles: Sequence[str] = DEFAULT_EXCLUDE_HANDLES) -> list[Comment]:
    """own / entrant / needs_reply を付ける。応募は1人1回（同じ人の2件目は数えない）。"""
    excluded = {_norm_handle(h) for h in exclude_handles}
    lottery = set(lottery_ids)
    seen: set[tuple[str, str]] = set()
    out = []
    for c in sorted(comments, key=lambda c: c.published_at):
        c.own = (bool(channel_id) and c.author_channel_id == channel_id) or \
            _norm_handle(c.author) in excluded
        if not c.own and c.video_id in lottery:
            who = (c.video_id, c.author_channel_id or c.author)
            if who not in seen:
                seen.add(who)
                c.entrant = True
        c.needs_reply = (not c.own) and (not c.owner_replied) and looks_like_question(c.text)
        out.append(c)
    return out


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _jst(s: str) -> str:
    return _parse_time(s).astimezone(JST).strftime("%m/%d %H:%M")


def _preview(text: str) -> str:
    one = " ".join(text.split())
    return one if len(one) <= TEXT_PREVIEW else one[:TEXT_PREVIEW] + "…"


def render_report(snap: Snapshot, *, since_hours: int = DEFAULT_SINCE_HOURS,
                  now: datetime | None = None) -> str:
    """朝の報告に貼る節（Markdown）。返事の候補 → 応募 → 新着 → 読めなかった動画の順。"""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=since_hours)
    titles = {v.video_id: v.title for v in snap.videos}
    others = [c for c in snap.comments if not c.own]
    new = [c for c in others if _parse_time(c.published_at) >= since]
    needs = sorted((c for c in others if c.needs_reply), key=lambda c: c.published_at, reverse=True)

    lines = [f"## YouTubeのコメント（美麗チャンネル・新しい動画{len(snap.videos)}本・"
             f"{now.astimezone(JST).strftime('%m/%d %H:%M')} 時点）", ""]
    if needs:
        lines.append(f"- 返事を考えたいコメント（質問・お願いで、まだ返事なし）: {len(needs)}件")
        for i, c in enumerate(needs, 1):
            lines.append(f"  {i}. 「{_preview(c.text)}」 {c.author}（{titles.get(c.video_id, c.video_id)}・"
                         f"{_jst(c.published_at)}） {c.url}")
    else:
        lines.append("- 返事を考えたいコメント: なし")

    for v in snap.videos:
        if not v.is_lottery:
            continue
        entrants = [c for c in snap.comments if c.video_id == v.video_id and c.entrant]
        fresh = [c for c in entrants if _parse_time(c.published_at) >= since]
        lines.append(f"- プレゼント応募「{v.title}」: {len(entrants)}人"
                     f"（{since_hours}時間で +{len(fresh)}人・北原さん本人は除く）")
        if entrants and len(entrants) <= LIST_NAMES_UP_TO:
            lines.append("  " + "、".join(c.author for c in entrants))

    rest = [c for c in new if not c.needs_reply and not c.entrant]
    lines.append(f"- {since_hours}時間で増えたコメント（上のほか）: {len(rest)}件")
    for c in sorted(rest, key=lambda c: c.published_at, reverse=True)[:5]:
        lines.append(f"  - 「{_preview(c.text)}」 {c.author} {c.url}")
    if snap.via == "api_key":
        lines.append("- 読み方: APIキー（公開のコメントだけ。承認待ちのコメントは Studio で見る）")
    if snap.unreadable:
        lines.append("- 読めなかった動画: " + "、".join(snap.unreadable))
    if snap.channel_id:
        lines.append(f"- コメントの一覧（Studio）: https://studio.youtube.com/channel/{snap.channel_id}/comments/inbox")
    return "\n".join(lines) + "\n"


def to_json(snap: Snapshot) -> dict[str, Any]:
    data = asdict(snap)
    for c, row in zip(snap.comments, data["comments"]):
        row["url"] = c.url
    return data


# ---------------------------------------------------------------- 読み取り（API）

def build_youtube() -> Any:
    creds = load_credentials(YOUTUBE_COMMENTS_SCOPES, json_env=YOUTUBE_COMMENTS_TOKEN_JSON_ENV,
                             token_file=youtube_comments_token_path())   # 鍵が無ければここで止まる
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def api_key_from_env(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """(変数名, キー) を返す。YOUTUBE_API_KEY が先。どちらも無ければ ("", "")。"""
    env = os.environ if environ is None else environ
    for name in API_KEY_ENVS:
        value = env.get(name, "")
        if value:
            return name, value
    return "", ""


class _KeyHeaderHttp:
    """キーを URL の ?key= ではなくヘッダー（X-Goog-Api-Key）で送る。

    URL に載せるとログに残りやすく、クラウドの差し込みもヘッダーで受ける形にそろえる。"""

    def __init__(self, api_key: str, inner: Any = None):
        if inner is None:
            import httplib2
            inner = httplib2.Http()
        self._key = api_key
        self._inner = inner

    def request(self, uri, method="GET", body=None, headers=None, *args, **kwargs):
        headers = dict(headers or {})
        headers[API_KEY_HEADER] = self._key
        return self._inner.request(uri, method, body, headers, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def build_youtube_with_key(api_key: str, http: Any = None) -> Any:
    """公開のデータだけを読む口（PC の許可が要らない）。キーはヘッダーで送る。"""
    from googleapiclient.discovery import build
    return build("youtube", "v3", http=_KeyHeaderHttp(api_key, http), cache_discovery=False,
                 static_discovery=True)


def channel_of_video(yt: Any, video_id: str = SEED_VIDEO_ID) -> str:
    items = yt.videos().list(part="snippet", id=video_id).execute().get("items") or []
    if not items:
        raise GoogleAuthError(f"動画 {video_id} が見つからず、チャンネルを特定できません")
    return items[0]["snippet"]["channelId"]


def has_comments_token() -> bool:
    return bool(os.environ.get(YOUTUBE_COMMENTS_TOKEN_JSON_ENV)) or youtube_comments_token_path().exists()


def _status_of(err: Exception) -> str:
    status = getattr(getattr(err, "resp", None), "status", None)
    return f"HTTP {status}" if status else type(err).__name__


def _comment_from_thread(item: Mapping[str, Any], channel_id: str) -> Comment:
    sn = item["snippet"]
    top = sn["topLevelComment"]
    ts = top["snippet"]
    replies = (item.get("replies") or {}).get("comments") or []
    owner_replied = any(
        ((r.get("snippet") or {}).get("authorChannelId") or {}).get("value") == channel_id
        for r in replies
    )
    return Comment(
        comment_id=top["id"],
        video_id=sn.get("videoId") or ts.get("videoId", ""),
        author=ts.get("authorDisplayName", ""),
        author_channel_id=(ts.get("authorChannelId") or {}).get("value", ""),
        text=ts.get("textOriginal") or ts.get("textDisplay", ""),
        published_at=ts.get("publishedAt", ""),
        reply_count=int(sn.get("totalReplyCount", 0)),
        owner_replied=owner_replied,
    )


def fetch_snapshot(yt: Any, *, videos: int = DEFAULT_VIDEOS, lottery: Sequence[str] = (),
                   exclude_handles: Sequence[str] = DEFAULT_EXCLUDE_HANDLES,
                   channel_id: str | None = None,
                   now: datetime | None = None) -> Snapshot:
    """チャンネルの新しい動画から、コメントを読んで判定まで済ませる。読むだけ。

    channel_id を渡したら API キーの口（公開データ）、渡さなければ鍵の持ち主のチャンネル。
    """
    now = now or datetime.now(timezone.utc)
    if channel_id:
        ch = yt.channels().list(part="id,contentDetails", id=channel_id).execute()
    else:
        ch = yt.channels().list(part="id,contentDetails", mine=True).execute()
    items = ch.get("items") or []
    if not items:
        raise GoogleAuthError("鍵のアカウントにチャンネルがありません。"
                              "許可のときに美麗チャンネル（ブランドアカウント）を選んでください")
    via = "api_key" if channel_id else "oauth"
    channel_id = items[0]["id"]
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    snap = Snapshot(channel_id=channel_id, fetched_at=now.isoformat(),
                    via=via)

    pl = yt.playlistItems().list(part="snippet,contentDetails,status", playlistId=uploads,
                                 maxResults=50).execute()
    lottery_ids = set(lottery)
    for it in pl.get("items") or []:
        if (it.get("status") or {}).get("privacyStatus") == "private":
            continue  # 予約中・非公開はコメントが付かない
        if len(snap.videos) >= max(videos, 1):
            break  # 本数は公開中の動画で数える（予約が並んでも、公開済みの回を見落とさない）
        sn = it.get("snippet") or {}
        vid = (it.get("contentDetails") or {}).get("videoId") or \
            (sn.get("resourceId") or {}).get("videoId", "")
        v = Video(video_id=vid, title=sn.get("title", vid),
                  published_at=(it.get("contentDetails") or {}).get("videoPublishedAt")
                  or sn.get("publishedAt", ""))
        v.is_lottery = vid in lottery_ids or is_lottery_video(v.title, sn.get("description", ""))
        if v.is_lottery:
            lottery_ids.add(vid)
        snap.videos.append(v)

    raw: list[Comment] = []
    for v in snap.videos:
        token = None
        try:
            for _ in range(MAX_PAGES_PER_VIDEO):
                kw: dict[str, Any] = dict(part="snippet,replies", videoId=v.video_id,
                                          maxResults=100, textFormat="plainText", order="time")
                if token:
                    kw["pageToken"] = token
                resp = yt.commentThreads().list(**kw).execute()
                raw.extend(_comment_from_thread(t, channel_id) for t in resp.get("items") or [])
                token = resp.get("nextPageToken")
                if not token:
                    break
        except Exception as e:  # noqa: BLE001 — コメント無効の動画などは飛ばして続ける
            snap.unreadable.append(f"{v.title}（{_status_of(e)}）")
    snap.comments = classify(raw, channel_id=channel_id, lottery_ids=lottery_ids,
                             exclude_handles=exclude_handles)
    return snap


def check_scope(info: Mapping[str, Any]) -> None:
    missing = set(YOUTUBE_COMMENTS_SCOPES) - token_scopes(dict(info))
    if missing:
        raise GoogleAuthError(
            f"鍵に足りない権限があります: {sorted(missing)}。"
            "PC で python scripts/google_oauth_login.py --youtube-comments を実行して作り直してください")


# ---------------------------------------------------------------- CLI

def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="美麗チャンネルのコメントを読み、朝の報告に出す（読むだけ）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="鍵の権限だけ見る（外に出ない）")
    r = sub.add_parser("report", help="朝の報告に貼る節を出す")
    r.add_argument("--videos", type=int, default=DEFAULT_VIDEOS, help="新しい順に見る動画の本数（最大50）")
    r.add_argument("--since-hours", type=int, default=DEFAULT_SINCE_HOURS)
    r.add_argument("--lottery", action="append", default=[],
                   help="プレゼントの回の動画ID（説明に「プレゼント」「抽選」があれば指定しなくてよい）")
    r.add_argument("--exclude-handle", action="append", default=None,
                   help="応募にも返事の候補にも入れないハンドル（既定 @hirobrand）")
    r.add_argument("--json", type=Path, default=None, help="全コメントと判定を JSON で保存する先")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    key_env, api_key = api_key_from_env()
    if args.cmd == "check":
        if has_comments_token():
            info, source, _ = read_token_info(YOUTUBE_COMMENTS_TOKEN_JSON_ENV, youtube_comments_token_path())
            check_scope(info)
            print(f"OK: 鍵 {source} に {', '.join(YOUTUBE_COMMENTS_SCOPES)}")
            return 0
        if not api_key:
            raise GoogleAuthError(f"鍵（{YOUTUBE_COMMENTS_TOKEN_JSON_ENV}）も API キー（{' / '.join(API_KEY_ENVS)}）もありません")
        ch = channel_of_video(build_youtube_with_key(api_key))   # 1ユニット。キーで YouTube が読めるか
        print(f"OK: API キー {key_env} でチャンネル {ch} を読めます（公開のコメントだけ）")
        return 0
    common = dict(videos=args.videos, lottery=args.lottery,
                  exclude_handles=tuple(args.exclude_handle or DEFAULT_EXCLUDE_HANDLES))
    if has_comments_token() or not api_key:
        snap = fetch_snapshot(build_youtube(), **common)
    else:
        yt = build_youtube_with_key(api_key)
        snap = fetch_snapshot(yt, channel_id=channel_of_video(yt), **common)
    print(render_report(snap, since_hours=args.since_hours), end="")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(to_json(snap), ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def _cli(argv: list[str] | None = None) -> int:
    try:
        return main(argv)
    except GoogleAuthError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
