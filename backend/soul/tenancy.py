"""人ごと・お客様ごとの記録の置き場所を1か所で決める（形B 向けの分け方・段取り11の一部）。

北原さんの事業の形は2つ:

- 形A: 美麗書院がお客様の動画を仕上げる
- 形B: お客様の Google Workspace に仕組みを入れる

どちらでも、記録は最初からお客様（customer）と人（person）ごとに分けて持つ。この部品は置き場所を決めるだけで、
中身は今までどおり各部品（``voice_ledger``・``taste_karte``・``council``・``monthly``）が読み書きする。

置き場（``<root>`` は共有フォルダか Drive。リポジトリの外。公開のため）::

    <root>/voice/<お客様>/<人>.jsonl              生の声の記録（voice_ledger の --root は <root>/voice）
    <root>/karte/<お客様>/<人>.json               好みカルテ
    <root>/council/<お客様>/council_log.jsonl     評議会の記録（council の --record は <root>/council/<お客様>）
    <root>/monthly/<お客様>/                       月1の報告（そのお客様の分だけ・名前つき）
    <root>/monthly/_all/                           お客様をまたいだ月1の分析（名前を外した集計だけ）
    <root>/episodes/<お客様>/<回>/state.json       回の状態（どこまで済んだか。あれば）
    <root>/episodes/<お客様>/<回>/review_sheet.json 字幕の確認の控え（要確認の一覧。あれば）

``voice`` の形は前からの ``<root>/<お客様>/<人>.jsonl`` と同じなので、前からの台帳はそのまま読める
（今の台帳 ``…/soul/voice`` は ``<root>`` を ``…/soul`` にすれば同じ所を指す）。

守ること:

- **あるお客様の処理で、別のお客様の記録を読めない。** 名前は安全な形のときだけ受け付け（変な字を勝手に直さない。
  直すと別の名前と同じフォルダになることがある）、組み立てたパスがそのお客様のフォルダの外に出たら止める
  （``..``・リンクで外を指す物も止める）
- フォルダの中にあっても、記録の ``customer`` が違う行は読まない（手で置き間違えた行を混ぜない）
- お客様をまたいで集めるのは月1の分析だけで、名前を外した集計だけを出す（``monthly.across``）

費用は0円（AI を呼ばない・外に出ない）。

使い方（リポジトリ直下で）::

    python -m backend.soul.tenancy paths --root /mnt/project-files/soul --customer 美麗書院 [--person 美麗] [--episode 上野さんの回]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

try:  # python -m backend.soul.tenancy でも、PYTHONPATH=./backend でも読めるように
    from soul import voice_ledger as vl
except ImportError:  # pragma: no cover
    from backend.soul import voice_ledger as vl

REPO = Path(__file__).resolve().parents[2]
ACROSS = "_all"  # お客様をまたいだ分析の置き場（お客様の名前には使えない）
KINDS = ("voice", "karte", "council", "monthly", "episodes")
MAX_NAME = 64
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


class TenancyError(ValueError):
    """名前が安全でない・お客様のフォルダの外に出る・ほかのお客様を読もうとした。"""


def safe_name(name: object, what: str = "名前") -> str:
    """お客様・人・回の名前を、フォルダ名にしてよい形のときだけ返す（直さずに止める）。

    受け付けない物: 空・前後の空白・``/ \\ : * ? " < > |``・制御文字・``.`` か ``_`` で始まる名前（隠しフォルダと
    ``_all`` を守る）・64字を超える名前。字の形はそろえる（NFC。見た目が同じ名前を同じフォルダにする）。
    """
    if not isinstance(name, str):
        raise TenancyError(f"{what}は文字で書いてください: {name!r}")
    n = unicodedata.normalize("NFC", name)
    if not n or n != n.strip():
        raise TenancyError(f"{what}が空か、前後に空白があります: {name!r}")
    if _BAD.search(n):
        raise TenancyError(f"{what}に使えない字があります（/ \\ : * ? \" < > | や制御文字）: {name!r}")
    if n.startswith((".", "_")):
        raise TenancyError(f"{what}を . や _ で始めることはできません: {name!r}")
    if len(n) > MAX_NAME:
        raise TenancyError(f"{what}が長すぎます（{MAX_NAME}字まで）: {name!r}")
    return n


def check_root(root: str | Path) -> Path:
    """置き場の根。リポジトリの中は止める（公開のため。声や好みを入れない）。"""
    p = Path(root)
    r = p.resolve()
    if r == REPO or REPO in r.parents:
        raise TenancyError(f"記録の置き場はリポジトリの中にできません（公開のため）: {root}。共有フォルダか Drive を指定してください")
    return p


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class Tenancy:
    """記録の置き場の根と、（あれば）固定のお客様。

    ``customer`` を決めて作ると（形B のように1つのお客様の中で動かすとき）、ほかのお客様の名前を渡すと止まり、
    お客様をまたいだ分析も出さない。
    """

    root: Path
    customer: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", check_root(self.root))
        if self.customer is not None:
            object.__setattr__(self, "customer", safe_name(self.customer, "お客様"))

    # ---- 名前と確かめ ----

    def resolve_customer(self, customer: str | None) -> str:
        """道具に渡されたお客様の名前を確かめる。固定のお客様があれば、省略はそのお客様・違う名前は止める。"""
        if customer in (None, ""):
            if self.customer is None:
                raise TenancyError("お客様の名前が要ります（customer）")
            return self.customer
        c = safe_name(customer, "お客様")
        if self.customer is not None and c != self.customer:
            raise TenancyError(f"この置き場は {self.customer} の分だけです。ほかのお客様（{c}）は読めません")
        return c

    def base(self, kind: str, customer: str | None) -> Path:
        """``<root>/<kind>/<お客様>``。ここから外に出るパスは作らない。"""
        if kind not in KINDS:
            raise TenancyError(f"記録の種類が分かりません: {kind}（{', '.join(KINDS)}）")
        c = self.resolve_customer(customer)
        b = self.root / kind / c
        if b.is_symlink() or (b.exists() and b.resolve() != (self.root / kind).resolve() / c):
            # お客様のフォルダそのものがリンクだと、ほかのお客様のフォルダを指せてしまう
            raise TenancyError(f"{c} のフォルダがリンクか、別の場所を指しています: {b}")
        return b

    def guard(self, path: str | Path, customer: str | None, kind: str | None = None) -> Path:
        """``path`` がそのお客様のフォルダの中にあるときだけ返す（``..`` やリンクで外を指していたら止める）。"""
        p = Path(path)
        kinds = (kind,) if kind else KINDS
        if any(_inside(p, self.base(k, customer)) for k in kinds):
            return p
        raise TenancyError(f"{self.resolve_customer(customer)} のフォルダの外は読めません: {path}")

    def _place(self, kind: str, customer: str | None, *parts: str) -> Path:
        return self.guard(self.base(kind, customer).joinpath(*parts), customer, kind)

    # ---- 置き場 ----

    def voice_root(self) -> Path:
        """``voice_ledger`` に渡す ``--root``（中は ``<お客様>/<人>.jsonl``）。"""
        return self.root / "voice"

    def voice_path(self, customer: str | None, person: str) -> Path:
        return self._place("voice", customer, f"{safe_name(person, '人')}.jsonl")

    def karte_path(self, customer: str | None, person: str) -> Path:
        return self._place("karte", customer, f"{safe_name(person, '人')}.json")

    def council_dir(self, customer: str | None) -> Path:
        """``council.record`` に渡すフォルダ（中に ``council_log.jsonl``）。"""
        return self._place("council", customer)

    def council_log(self, customer: str | None) -> Path:
        return self._place("council", customer, "council_log.jsonl")

    def monthly_dir(self, customer: str | None) -> Path:
        return self._place("monthly", customer)

    def across_dir(self) -> Path:
        """お客様をまたいだ月1の分析の出し先（名前を外した集計だけを置く）。"""
        if self.customer is not None:
            raise TenancyError(f"この置き場は {self.customer} の分だけなので、お客様をまたいだ分析は出しません")
        return self.root / "monthly" / ACROSS

    def episode_dir(self, customer: str | None, episode: str) -> Path:
        return self._place("episodes", customer, safe_name(episode, "回"))

    def paths(self, customer: str | None, person: str | None = None, episode: str | None = None) -> dict:
        c = self.resolve_customer(customer)
        out = {"customer": c, "voice_root": str(self.voice_root()), "voice_dir": str(self.base("voice", c)),
               "council_dir": str(self.council_dir(c)), "monthly_dir": str(self.monthly_dir(c))}
        if person:
            out["voice"] = str(self.voice_path(c, person))
            out["karte"] = str(self.karte_path(c, person))
        if episode:
            out["episode_dir"] = str(self.episode_dir(c, episode))
        return out

    def customers(self) -> list[str]:
        """記録のあるお客様（固定のお客様があれば、その1つだけ）。名前が安全でないフォルダは数えない。"""
        if self.customer is not None:
            return [self.customer]
        found: set[str] = set()
        for kind in KINDS:
            d = self.root / kind
            if not d.is_dir():
                continue
            for sub in d.iterdir():
                try:
                    found.add(safe_name(sub.name))
                except TenancyError:
                    continue
        return sorted(found)

    # ---- 読む（そのお客様の分だけ） ----

    def read_voice(self, customer: str | None, person: str | None = None) -> list:
        """そのお客様（と人）の声だけ。フォルダの中でも ``customer`` が違う行は読まない。"""
        c = self.resolve_customer(customer)
        base = self.base("voice", c)
        if not base.is_dir():
            return []
        files = [self.voice_path(c, person)] if person else sorted(base.glob("*.jsonl"))
        out = []
        for f in files:
            f = self.guard(f, c, "voice")
            out.extend(e for e in vl.read(f) if (e.customer or vl.DEFAULT_CUSTOMER) == c)
        if person:
            p = safe_name(person, "人")
            out = [e for e in out if e.by == p]
        return out

    def read_council(self, customer: str | None) -> list[dict]:
        path = self.council_log(customer)
        if not path.is_file():
            return []
        out = []
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except ValueError as e:
                raise TenancyError(f"{path} の {n} 行目が読めません: {e}") from e
        return out

    def read_json(self, path: Path, customer: str | None) -> dict | None:
        """そのお客様のフォルダの中の JSON（無ければ None）。"""
        p = self.guard(path, customer)
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def episodes(self, customer: str | None) -> list[str]:
        """記録に出てくる回（声・評議会・回のフォルダ）。"""
        c = self.resolve_customer(customer)
        names = {e.episode for e in self.read_voice(c) if e.episode}
        names |= {str(r.get("episode")) for r in self.read_council(c) if r.get("episode")}
        d = self.base("episodes", c)
        if d.is_dir():
            for sub in d.iterdir():
                if sub.is_dir():
                    try:
                        names.add(safe_name(sub.name))
                    except TenancyError:
                        continue
        return sorted(names)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.tenancy", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("paths", help="お客様（と人・回）の記録の置き場を出す")
    p.add_argument("--root", required=True, help="記録の置き場の根（リポジトリの外）")
    p.add_argument("--customer", required=True)
    p.add_argument("--person")
    p.add_argument("--episode")
    a = ap.parse_args(argv)
    try:
        t = Tenancy(Path(a.root))
        print(json.dumps(t.paths(a.customer, a.person, a.episode), ensure_ascii=False, indent=1))
    except TenancyError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
