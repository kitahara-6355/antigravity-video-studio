"""美麗チャンネルへの予約投稿（2026-11-28 北原さん決定・第2回から自動化）。

設計: Claude Docs「YouTube投稿の自動化 設計（第2回から）」。
本編1本とショート8本を、YouTube Data API で非公開＋公開日時（予約）としてアップし、
再生リストとサムネを入れる。費用は 0 円（API は無料・請求先なしの avs-prod-free-kb）。

    python -m backend.youtube_publish check                       # 鍵の権限だけ見る（外に出ない）
    python -m backend.youtube_publish plan <回フォルダ> --main-at 2026-12-20T20:00 --deadline 2027-01-03
    python -m backend.youtube_publish run  <回フォルダ> --main-at ... --deadline ... --yes

<回フォルダ> に置くもの（第1回の形をそのまま使う）:

- `本編_貼り付け用_*.txt` … ■ タイトル / ■ 説明 / ■ タグ
- `投稿文.txt` … ■ NN ファイル名 ごとに【タイトル】【説明】
- 本編の mp4（`--main` で指定。既定は `*_投稿用.mp4`）、ショートの mp4（投稿文.txt のファイル名）
- サムネ（`--thumb`、無ければ入れない）

API で入らないもの（関連動画・リミックス・チャプター自動などのオフ・終了画面）は、
実行の最後に Studio の手作業一覧として出す。

歯止め:

- `run` は `--yes` が無いと下書き（plan）を出すだけ。北原さんが表を見て OK を出してから `--yes`
- 一度上げたファイルは記録（`<回フォルダ>/youtube_upload_log.json`）を見て二度上げない
- 公開日時が過去・タイトル 100 字超・説明 5000 バイト超・`<` `>` 入りは上げる前に止める
"""

from __future__ import annotations

import argparse
import glob
import json
import mimetypes
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    from backend.services.google_oauth import (
        YOUTUBE_CHANNEL_TOKEN_ENVS,
        YOUTUBE_SCOPES,
        YOUTUBE_TOKEN_JSON_ENV,
        GoogleAuthError,
        load_credentials,
        read_token_info,
        token_scopes,
        youtube_token_path,
    )
except ImportError:  # backend/ を直接 sys.path に載せている経路向け
    from services.google_oauth import (  # type: ignore[no-redef]
        YOUTUBE_CHANNEL_TOKEN_ENVS,
        YOUTUBE_SCOPES,
        YOUTUBE_TOKEN_JSON_ENV,
        GoogleAuthError,
        load_credentials,
        read_token_info,
        token_scopes,
        youtube_token_path,
    )

JST = timezone(timedelta(hours=9))
TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
TAGS_MAX_CHARS = 500
DEFAULT_CATEGORY = "27"  # 教育（YouTube の videoCategories・JP）
DEFAULT_PLAYLIST_TITLE = "美麗の書道対談"
LOG_NAME = "youtube_upload_log.json"
# 投稿文.txt でショートの説明に本編の URL を入れる所。本編を先に上げ、その ID で埋める
MAIN_URL_PLACEHOLDERS = ("【本編の公開後に URL を入れる】", "{本編URL}")

# API で入らない設定（program-package 手順6・Shorts 予約表 PR #121）
MANUAL_MAIN = (
    "チャプター自動・場所・コンセプト自動をオフ",
    "終了画面（右上: 特定の動画、右下: 視聴者に適したコンテンツ、左下: 登録）。HD の処理の後・パソコンの Studio",
)
MANUAL_SHORT = (
    "関連動画に本編を選ぶ",
    "リミックスは「音声のみ」",
    "チャプター自動・場所・コンセプト自動をオフ",
)


class PublishError(ValueError):
    """上げる前に止める理由。"""


@dataclass
class Item:
    kind: str  # "main" | "short"
    file: str
    title: str
    description: str
    tags: list[str] = field(default_factory=list)
    publish_at: str = ""  # JST の ISO 8601
    thumbnail: str | None = None
    playlist: str | None = None

    def publish_at_utc(self) -> str:
        dt = datetime.fromisoformat(self.publish_at).astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- 文面を読む

# 決まった3つだけを見出しとみなす。説明の中の「■ お知らせ」などで説明を途中で切らない
_SECTION = re.compile(r"^■\s*(タイトル|説明|タグ)\s*$", re.M)


def parse_main_paste(text: str) -> tuple[str, str, list[str]]:
    """本編_貼り付け用_*.txt（■ タイトル / ■ 説明 / ■ タグ）を読む。"""
    parts: dict[str, str] = {}
    heads = list(_SECTION.finditer(text))
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        parts[m.group(1)] = text[m.end():end].strip("\n")
    try:
        title = parts["タイトル"].strip()
        description = parts["説明"].strip("\n").rstrip() + "\n"
    except KeyError as e:
        raise PublishError(f"本編の貼り付け用ファイルに ■ {e.args[0]} がありません") from e
    tags = [t.strip() for t in parts.get("タグ", "").replace("、", ",").split(",") if t.strip()]
    return title, description, tags


_ORDER_NO = re.compile(r"^\d{2}_(?=[^_]+_.*\.mp4$)")  # ショートの頭の番号（shorts_kit の NN_<key>_<名前>.mp4）
_SHORT_HEAD = re.compile(r"^■\s*\d+\s+(\S+\.mp4)\s*$", re.M)


def parse_shorts_text(text: str) -> list[tuple[str, str, str]]:
    """投稿文.txt を読む。返り値は (ファイル名, タイトル, 説明) を投稿順に。"""
    heads = list(_SHORT_HEAD.finditer(text))
    if not heads:
        raise PublishError("投稿文.txt に「■ NN ファイル名.mp4」の見出しがありません")
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[m.end():end]
        t = re.search(r"【タイトル】\s*\n(.+)", body)
        d = re.search(r"【説明】\s*\n(.*)", body, re.S)
        if not t or not d:
            raise PublishError(f"{m.group(1)}: 【タイトル】か【説明】がありません")
        out.append((m.group(1), t.group(1).strip(), d.group(1).strip("\n").rstrip() + "\n"))
    return out


def hashtags(description: str) -> list[str]:
    """説明の # から API のタグを作る（#Shorts はタグにしない）。"""
    tags = [h for h in re.findall(r"#([^\s#]+)", description) if h.lower() != "shorts"]
    return list(dict.fromkeys(tags))


# ---------------------------------------------------------------- 日程

def short_schedule(main_at: datetime, count: int, deadline: date, *, every_days: int = 2,
                   hour: int = 20) -> list[datetime]:
    """ショートの公開日時。本編の翌日から every_days 日おき、夜 hour 時（JST）。

    締切を越える分は、締切の日まで後ろから1日ずつ詰める（第1回: 最後の1本を締切の日に）。
    それでも収まらなければ止める（2日おきの前提が崩れるので人が決める）。
    """
    if count <= 0:
        return []
    first = main_at.astimezone(JST).date() + timedelta(days=1)
    days = [first + timedelta(days=every_days * i) for i in range(count)]
    limit = deadline
    for i in range(count - 1, -1, -1):
        if days[i] > limit:
            days[i] = limit
        limit = days[i] - timedelta(days=1)
    if days[0] < first:
        raise PublishError(
            f"ショート {count} 本が {first}〜{deadline} に1日1本でも収まりません。日程を決め直してください"
        )
    return [datetime.combine(d, time(hour, 0), JST) for d in days]


# ---------------------------------------------------------------- 下書き

def _find_main(folder: Path, main: str | None) -> Path:
    if main:
        return folder / main
    hits = sorted(folder.glob("*_投稿用.mp4"))
    if len(hits) != 1:
        raise PublishError(f"本編の mp4 を1つに決められません（{len(hits)} 件）。--main で指定してください")
    return hits[0]


def build_plan(folder: Path, *, main_at: datetime, deadline: date, main: str | None = None,
               thumb: str | None = None, playlist: str = DEFAULT_PLAYLIST_TITLE,
               short_hour: int = 20) -> list[Item]:
    pastes = sorted(folder.glob("本編_貼り付け用_*.txt"))
    if len(pastes) != 1:
        raise PublishError(f"本編_貼り付け用_*.txt が {len(pastes)} 件あります（1つにしてください）")
    title, description, tags = parse_main_paste(pastes[0].read_text(encoding="utf-8"))
    main_path = _find_main(folder, main)
    items = [Item("main", main_path.name, title, description, tags,
                  main_at.astimezone(JST).isoformat(), thumb, playlist)]
    # ショートがまだできていない回は、本編だけ先に予約する（2026-12-13 第2回）。ショートは後で同じフォルダに足して run し直す
    st = folder / "投稿文.txt"
    shorts = parse_shorts_text(st.read_text(encoding="utf-8")) if st.exists() else []
    times = short_schedule(main_at, len(shorts), deadline, hour=short_hour)
    for (name, t, d), at in zip(shorts, times):
        items.append(Item("short", name, t, d, hashtags(d), at.isoformat(), None, None))
    return items


def validate(items: Sequence[Item], folder: Path, *, now: datetime | None = None,
             log: Mapping[str, Any] | None = None) -> list[str]:
    """上げる前に止める理由の一覧（空なら OK）。

    log で上げ済みと分かる物は、もう上げないので公開日時の過去では止めない
    （本編の公開の後にショートを足して run し直す）。
    """
    now = now or datetime.now(timezone.utc)
    log = log or {}
    errors = []
    for it in items:
        name = f"{it.file}"
        if not (folder / it.file).exists():
            errors.append(f"{name}: ファイルがありません")
        if len(it.title) > TITLE_MAX:
            errors.append(f"{name}: タイトルが {len(it.title)} 字（{TITLE_MAX} 字まで）")
        if len(it.description.encode("utf-8")) > DESCRIPTION_MAX_BYTES:
            errors.append(f"{name}: 説明が {DESCRIPTION_MAX_BYTES} バイトを越えています")
        for label, s in (("タイトル", it.title), ("説明", it.description)):
            if "<" in s or ">" in s:
                errors.append(f"{name}: {label}に < か > があります（YouTube が受け付けない）")
        if len(",".join(it.tags)) > TAGS_MAX_CHARS:
            errors.append(f"{name}: タグが {TAGS_MAX_CHARS} 字を越えています")
        done = uploaded(log, it.file).get("video_id")
        if not done and datetime.fromisoformat(it.publish_at) <= now:
            errors.append(f"{name}: 公開日時 {it.publish_at} が過去です")
        if not done and it.kind == "short":
            errors += [f"{name}: {e}" for e in _clashes(it, log)]
        if it.thumbnail and not (folder / it.thumbnail).exists():
            errors.append(f"{name}: サムネ {it.thumbnail} がありません")
    return errors


def _clashes(it: Item, log: Mapping[str, Any]) -> list[str]:
    """まだ上げていないショートが、上げ済みのショートとぶつかる所（同じショートの作り直し・同じ公開日時）。"""
    out = []
    key = _ORDER_NO.sub("", it.file).split("_")[0]
    for f, e in log.items():
        if not e.get("video_id") or f == _ORDER_NO.sub("", f):
            continue
        if _ORDER_NO.sub("", f).split("_")[0] == key:
            out.append(f"{key} は {f} として上げ済みです（{e['video_id']}）。二重に出さないよう止めます。"
                       f"入れ替えるなら、前の動画を Studio で消し、{LOG_NAME} からその行を外してください")
        elif e.get("publish_at") and datetime.fromisoformat(e["publish_at"]) == datetime.fromisoformat(it.publish_at):
            out.append(f"上げ済みの {f} と公開日時が同じです。順番を戻すか、上げ済みの方の日時を Studio と {LOG_NAME} で変えてください")
    return out


def render_plan(items: Sequence[Item], log: Mapping[str, Any] | None = None) -> str:
    """北原さんに見せる下書きの表（Markdown）。"""
    log = log or {}
    rows = ["| # | 種類 | 公開（JST） | タイトル | タグ数 | 再生リスト | サムネ | 状態 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for i, it in enumerate(items):
        entry = uploaded(log, it.file)
        done = entry.get("video_id")
        # 上げ済みの物は、順番を変えても予約した日時のまま
        at = datetime.fromisoformat((done and entry.get("publish_at")) or it.publish_at).strftime("%m/%d(%a) %H:%M")
        rows.append(
            f"| {i} | {'本編' if it.kind == 'main' else 'ショート'} | {at} | {it.title} | {len(it.tags)} "
            f"| {it.playlist or '—'} | {it.thumbnail or '—'} | {'上げ済み ' + done if done else '未'} |"
        )
    return "\n".join(rows)


def insert_body(it: Item, *, category: str = DEFAULT_CATEGORY) -> dict[str, Any]:
    """videos.insert の body。予約は privacyStatus=private ＋ publishAt。"""
    return {
        "snippet": {
            "title": it.title,
            "description": it.description,
            "tags": it.tags,
            "categoryId": category,
            "defaultLanguage": "ja",
            "defaultAudioLanguage": "ja",
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": it.publish_at_utc(),
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": False,
        },
    }


# ---------------------------------------------------------------- 記録

def load_log(folder: Path) -> dict[str, Any]:
    p = folder / LOG_NAME
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_log(folder: Path, log: Mapping[str, Any]) -> None:
    (folder / LOG_NAME).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def uploaded(log: Mapping[str, Any], file: str) -> dict[str, Any]:
    """この動画の上げた記録（無ければ空）。

    ショートのファイル名の頭の番号は投稿の順番なので、番号だけが違う物は同じ動画とみなす
    （順番を変えて作り直すと番号が変わり、同じショートを二重に予約していた）。
    """
    if file in log:
        return log[file]
    bare = _ORDER_NO.sub("", file)
    return next((e for f, e in log.items() if bare != file and f != _ORDER_NO.sub("", f)
                 and _ORDER_NO.sub("", f) == bare), {})


# ---------------------------------------------------------------- 実行

def _token_file(channel: str) -> Path:
    """手元の鍵ファイル。チャンネルごとに分け、ほかの口の鍵へは落ちない。"""
    base = youtube_token_path()
    return base if channel == "birei" else base.with_name(f"token_youtube_{channel}.json")


def build_youtube(channel: str = "birei") -> Any:
    from googleapiclient.discovery import build
    creds = load_credentials(YOUTUBE_SCOPES, json_env=YOUTUBE_CHANNEL_TOKEN_ENVS[channel],
                             token_file=_token_file(channel))
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _media(path: Path, mimetype: str) -> Any:
    from googleapiclient.http import MediaFileUpload
    return MediaFileUpload(str(path), mimetype=mimetype, resumable=True, chunksize=16 * 1024 * 1024)


def _resumable(request: Any) -> dict[str, Any]:
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response


def find_playlist(yt: Any, title: str) -> str:
    req = yt.playlists().list(part="snippet", mine=True, maxResults=50)
    while req is not None:
        res = req.execute()
        for p in res.get("items", []):
            if p["snippet"]["title"] == title:
                return p["id"]
        req = yt.playlists().list_next(req, res)
    raise PublishError(f"再生リスト「{title}」が見つかりません（作るのは人。Studio で作ってください）")


def execute(items: Sequence[Item], folder: Path, yt: Any, *,
            media: Callable[[Path, str], Any] = _media,
            say: Callable[[str], None] = print) -> dict[str, Any]:
    """上げる。上げ済み（記録にある）ファイルは飛ばす。1本ごとに記録を書く。

    再生リストとサムネの前で落ちた物は、次の run で残りだけ入れる（動画は上げ直さない）。
    """
    log = load_log(folder)
    playlist_ids: dict[str, str] = {}
    main_url = None
    for it in items:
        if it.kind == "short" and main_url:
            for ph in MAIN_URL_PLACEHOLDERS:
                it.description = it.description.replace(ph, main_url)
        entry = uploaded(log, it.file)
        if entry.get("video_id"):
            say(f"飛ばす（上げ済み）: {it.file} → {entry['video_id']}")
            if it.kind == "main":
                main_url = f"https://youtu.be/{entry['video_id']}"
            if entry.get("todo"):
                _finish_item(it, entry, folder, yt, playlist_ids, media=media, say=say,
                             save=lambda: save_log(folder, log))
            continue
        if it.kind == "short" and any(ph in it.description for ph in MAIN_URL_PLACEHOLDERS):
            raise PublishError(f"{it.file}: 本編の URL が埋まりません（本編を先に上げてください）")
        say(f"アップ: {it.file}（{it.publish_at}）")
        req = yt.videos().insert(part="snippet,status", body=insert_body(it),
                                 media_body=media(folder / it.file, "video/*"))
        video_id = _resumable(req)["id"]
        entry = {"video_id": video_id, "title": it.title, "publish_at": it.publish_at,
                 "uploaded_at": datetime.now(JST).isoformat(), "kind": it.kind,
                 "todo": [k for k, v in (("playlist", it.playlist), ("thumbnail", it.thumbnail)) if v]}
        log[it.file] = entry
        save_log(folder, log)
        if it.kind == "main":
            main_url = f"https://youtu.be/{video_id}"
        _finish_item(it, entry, folder, yt, playlist_ids, media=media, say=say,
                     save=lambda: save_log(folder, log))
    return log


def _finish_item(it: Item, entry: dict[str, Any], folder: Path, yt: Any, playlist_ids: dict[str, str], *,
                 media: Callable[[Path, str], Any], say: Callable[[str], None],
                 save: Callable[[], None]) -> None:
    """上げた動画に再生リストとサムネを入れる。entry["todo"] に残っている分だけ行い、1つ済むたびに記録する。"""
    video_id = entry["video_id"]
    if "playlist" in entry["todo"] and it.playlist:
        pid = playlist_ids.get(it.playlist) or find_playlist(yt, it.playlist)
        playlist_ids[it.playlist] = pid
        yt.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
        entry["playlist_id"] = pid
        entry["todo"].remove("playlist")
        save()
    if "thumbnail" in entry["todo"] and it.thumbnail:
        # 電話確認前のチャンネルは 403（2026-12-10 にゃーさんで実測）。本編は上がっているので
        # 止めずにショートまで上げ切り、サムネは手作業の一覧に回す
        try:
            mimetype = mimetypes.guess_type(it.thumbnail)[0] or "image/png"
            yt.thumbnails().set(videoId=video_id,
                                media_body=media(folder / it.thumbnail, mimetype)).execute()
            entry["thumbnail"] = it.thumbnail
        except Exception as e:  # noqa: BLE001 — HttpError を含む。理由は記録に残す
            entry["thumbnail_error"] = str(e)[:300]
            say(f"サムネが入りませんでした（手作業に回します）: {it.thumbnail}")
        entry["todo"].remove("thumbnail")
        save()
    if not entry["todo"]:
        del entry["todo"]
        save()


def manual_steps(items: Sequence[Item], log: Mapping[str, Any]) -> str:
    """Studio での手作業の一覧（動画ごとのリンク付き）。"""
    lines = ["Studio での手作業（API で入らない設定）:"]
    for it in items:
        entry = uploaded(log, it.file)
        vid = entry.get("video_id")
        if not vid:
            continue
        steps = MANUAL_MAIN if it.kind == "main" else MANUAL_SHORT
        if entry.get("thumbnail_error"):
            steps = (f"サムネを Studio で入れる（{it.thumbnail}。API では断られた）",) + tuple(steps)
        lines.append(f"- {it.title}  https://studio.youtube.com/video/{vid}/edit")
        lines += [f"    - {s}" for s in steps]
    return "\n".join(lines)


def check_scope(info: Mapping[str, Any]) -> None:
    missing = set(YOUTUBE_SCOPES) - token_scopes(info)
    if missing:
        raise GoogleAuthError(f"鍵に足りない権限があります: {sorted(missing)}")


# ---------------------------------------------------------------- CLI

def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="美麗チャンネルへ本編とショートを予約投稿する")
    p.add_argument("--channel", choices=sorted(YOUTUBE_CHANNEL_TOKEN_ENVS), default="birei",
                   help="birei＝美麗チャンネル、nyasan＝DX事務所のにゃーさん（鍵はチャンネルごと）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="鍵の権限だけ見る（外に出ない）")
    for name in ("plan", "run"):
        s = sub.add_parser(name)
        s.add_argument("folder", type=Path)
        s.add_argument("--main-at", required=True, help="本編の公開日時（JST）例 2026-12-20T20:00")
        s.add_argument("--deadline", required=True, help="ショートを出し切る日（JST）例 2027-01-03")
        s.add_argument("--main", default=None, help="本編の mp4（既定は *_投稿用.mp4）")
        s.add_argument("--thumb", default=None, help="本編のサムネ（フォルダ内のファイル名）")
        s.add_argument("--playlist", default=DEFAULT_PLAYLIST_TITLE)
        s.add_argument("--short-hour", type=int, default=20)
        if name == "run":
            s.add_argument("--yes", action="store_true", help="下書きを北原さんが OK した後に付ける")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    if args.cmd == "check":
        env = YOUTUBE_CHANNEL_TOKEN_ENVS[args.channel]
        info, source, _ = read_token_info(env, _token_file(args.channel))
        check_scope(info)
        print(f"OK: 鍵 {source} に {', '.join(YOUTUBE_SCOPES)}")
        return 0
    main_at = datetime.fromisoformat(args.main_at)
    if main_at.tzinfo is None:
        main_at = main_at.replace(tzinfo=JST)
    items = build_plan(args.folder, main_at=main_at, deadline=date.fromisoformat(args.deadline),
                       main=args.main, thumb=args.thumb, playlist=args.playlist,
                       short_hour=args.short_hour)
    log = load_log(args.folder)
    print(render_plan(items, log))
    unused = [] if args.thumb else sorted(p.name for p in args.folder.glob("サムネ*")
                                          if p.suffix.lower() in (".png", ".jpg", ".jpeg"))
    if unused:
        print(f"\n注意: 本編のサムネを入れません。フォルダに {'、'.join(unused)} があります"
              f"（入れるなら --thumb {unused[0]}）")
    errors = validate(items, args.folder, log=log)
    if errors:
        print("\n上げる前に止めます:\n" + "\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 2
    if args.cmd == "plan" or not getattr(args, "yes", False):
        print("\n下書きです。北原さんの OK の後に run ... --yes で上げます。")
        return 0
    log = execute(items, args.folder, build_youtube(args.channel))
    print("\n" + manual_steps(items, log))
    return 0


def _cli(argv: list[str] | None = None) -> int:
    try:
        return main(argv)
    except (PublishError, GoogleAuthError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
