"""
mcp_server.py — MCP プロトコル対応サーバー（U-12・2026-12-16 段取り11で作り直し）

2つの口がある:

1. **スタジオの道具（標準入出力の MCP）** — 今の仕組みの記録を、Claude Desktop・Claude Code などから読む。
   どの道具もお客様（customer）と人（person）を引数に取り、``backend.soul.tenancy`` を通して
   そのお客様の記録だけを読む（ほかのお客様の記録は読めない）。**読むだけで、書く道具は無い。**

   - ``episode_status``    回の状態（どこまで済んだか）
   - ``voice_summary``     生の声のまとめと、選ぶ画面の答えの集計（voice_ledger summary）
   - ``taste_karte``       好みカルテを見る（置いてあればそれ、無ければ台帳から作って見せるだけ）
   - ``council_ranking``   評議会の順位（council_log.jsonl）
   - ``monthly_report``    月1の報告（そのお客様の分。名前つき）
   - ``review_todo``       字幕の要確認の一覧（回のフォルダに確認の控えがあれば）
   - ``monthly_across``    お客様をまたいだ月1の分析（名前を外した集計だけ。お客様を固定したときは出さない）

   起動（リポジトリ直下で。記録の置き場はリポジトリの外）::

       python -m backend.mcp_server --stdio --root /mnt/project-files/soul [--customer 美麗書院] [--no-sdk]

   ``--root`` を省くと環境変数 ``AVS_SOUL_ROOT``。``--customer`` を付けると、そのお客様の分だけを出す
   （形B: お客様の Workspace の中で動かすとき）。mcp パッケージがあればそれで話し、無ければ
   自前の最小実装（改行区切りの JSON-RPC 2.0: initialize・tools/list・tools/call・ping）で話す。
   設定の例は ``docs/mcp_server.md``。

2. **HTTP の口（前からの3つの道具）** — ``/api/v1/mcp``（``create_mcp_router``）。
   パイプラインの状態・品質スコア・演出哲学の記録だけ。お客様の記録は HTTP には出さない（鍵の無い口のため）。

   - get_pipeline_status: パイプラインの現在の状態
   - get_quality_score:   最新の品質スコア
   - get_evolution_log:   演出哲学と成長記録
   - リソース: evolution_log・constitution

費用は0円（AI を呼ばない・外に出ない）。
"""

try:  # backend/ を直接 sys.path に載せている経路にも対応する
    from backend.path_resolver import writable_path as _writable_path
except ImportError:
    from path_resolver import writable_path as _writable_path

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BRANDING_DIR = Path(__file__).parent / "branding"
# 実行のたびに追記される進化履歴。読み書きの両方をこの経路へ通すこと。
EVOLUTION_LOG_PATH = _writable_path("backend/branding/evolution_log.json")
CONSTITUTION_PATH = BRANDING_DIR / "constitution.json"


# ============================================================
# データアクセス層
# ============================================================

def _load_json_safely(file_path: Path) -> dict[str, Any]:
    """JSONファイルを安全にロード"""
    try:
        if file_path.exists():
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
                logger.warning(f"Loaded JSON from {file_path.name} is not a dictionary")
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Failed to load {file_path.name} due to {type(e).__name__}: {e}", exc_info=True)
    return {}


try:  # backend/ を直接 sys.path に載せている経路にも対応する
    from backend.evolution_log_marks import 実績に印を付ける
except ImportError:
    from evolution_log_marks import 実績に印を付ける


def _印つきで読む(path) -> dict[str, Any]:
    """`evolution_log.json` を**作り物の印つき**で読む（R1.5-C4・7周目 指摘1）。

    ここは `branding_manager` を通らない**第3の読み口**で、
    `GET /api/v1/mcp/resources/evolution_log` として本番にマウントされている
    （`api_versioning.py:67`）。6周目に `branding_manager` へ集約した印を
    **迂回して、印の無い `actual_ctr: 5.2` などを 200 で返していた。**
    """
    return 実績に印を付ける(_load_json_safely(path))


def _format_pipeline_status(state_data: dict[str, Any]) -> dict[str, Any]:
    """パイプライン状態データをフォーマット"""
    if not state_data:
        return {
            "status": "idle",
            "message": "パイプラインは待機中です",
            "last_run": None,
        }

    return {
        "status": state_data.get("status", "unknown"),
        "current_stage": state_data.get("current_stage"),
        "progress": state_data.get("progress", 0),
        "video_file": state_data.get("video_file"),
        "started_at": state_data.get("started_at"),
        "stages_completed": state_data.get("stages_completed", 0),
    }


def get_pipeline_status() -> dict[str, Any]:
    """パイプラインの現在のステータスを取得"""
    pipeline_state_path = Path(__file__).parent / "pipeline_state.json"
    state_data = _load_json_safely(pipeline_state_path)
    return _format_pipeline_status(state_data)


def _calculate_quality_score(review_data: dict[str, Any]) -> dict[str, Any]:
    """レビューログデータから品質スコアを算出"""
    if not isinstance(review_data, dict):
        return {"score": None, "message": "無効なデータ形式"}
    stages = review_data.get("stages") or []
    if not isinstance(stages, list):
        stages = []
    completed_stages_count = sum(1 for s in stages if isinstance(s, dict) and s.get("completed"))
    if not stages:
        # **見るものが無いのに 0 点を返さない**（R1.5-C4）。
        # `max(len(stages), 1)` のせいで、ステージが 1 つも無いと
        # `0/1*100 = 0` になり、**未計測が「0点・不合格」として出ていた。**
        # 2周目 N-2 で直した「未計測 → 0.0点」と同型
        return {
            "score": None,
            "scored": False,
            "stages_total": 0,
            "stages_completed": 0,
            "approved_at": review_data.get("approved_at"),
            "message": "採点していません（レビュー対象のステージがありません）",
        }
    return {
        "scored": True,
        "score": round(completed_stages_count / max(len(stages), 1) * 100),
        "stages_total": len(stages),
        "stages_completed": completed_stages_count,
        "approved_at": review_data.get("approved_at"),
    }


def get_quality_score() -> dict[str, Any]:
    """最新の品質スコアを取得"""
    logs_dir = Path(__file__).parent / "logs"
    review_log_path = logs_dir / "review_approvals.jsonl"

    if not review_log_path.exists():
        return {
            "score": None,
            "message": "品質スコアはまだ記録されていません",
        }

    try:
        with open(review_log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        if lines:
            last_log_entry = json.loads(lines[-1])
            return _calculate_quality_score(last_log_entry)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"品質スコア取得失敗 ({type(e).__name__}): {e}", exc_info=True)

    return {"score": None, "message": "解析エラー"}


def _summarize_evolution_log(evo_data: dict[str, Any]) -> dict[str, Any]:
    """演出哲学と成長記録データのサマリーを作成"""
    if not isinstance(evo_data, dict):
        return {
            "philosophy": "未確立",
            "total_entries": 0,
            "total_philosophies": 0,
            "latest_entries": [],
            "last_updated": None,
        }
    entries = evo_data.get("entries") or []
    philosophies = evo_data.get("philosophies") or []
    if not isinstance(entries, list):
        entries = []
    if not isinstance(philosophies, list):
        philosophies = []

    return {
        "philosophy": philosophies[-1] if philosophies else "未確立",
        "total_entries": len(entries),
        "total_philosophies": len(philosophies),
        "latest_entries": entries[-5:] if entries else [],
        "last_updated": evo_data.get("last_updated"),
    }


def get_evolution_log() -> dict[str, Any]:
    """演出哲学と成長記録を取得（R1.5-C4: 作り物の印つきで読む）"""
    evo_data = _印つきで読む(EVOLUTION_LOG_PATH)
    return _summarize_evolution_log(evo_data)


# ============================================================
# MCP ツール定義
# ============================================================

MCP_TOOLS = {
    "get_pipeline_status": {
        "description": "Antigravityパイプラインの現在の状態を取得します。ステージ進捗、処理中の動画、完了状況を返します。",
        "handler": get_pipeline_status,
        "parameters": {},
    },
    "get_quality_score": {
        "description": "最新の品質スコアを取得します。段階的レビューの完了状況と承認日時を返します。",
        "handler": get_quality_score,
        "parameters": {},
    },
    "get_evolution_log": {
        "description": "演出哲学と成長記録（Soul Passport）を取得します。最新の哲学、エントリー数、直近の学びを返します。",
        "handler": get_evolution_log,
        "parameters": {},
    },
}

MCP_RESOURCES = {
    "evolution_log": {
        "description": "演出哲学・成長記録の全データ",
        "uri": str(EVOLUTION_LOG_PATH),
        "mime_type": "application/json",
        "loader": lambda: _印つきで読む(EVOLUTION_LOG_PATH),
    },
    "constitution": {
        "description": "ブランド憲法（ブランド個性・コンテンツポリシー・デザイントークン）",
        "uri": str(CONSTITUTION_PATH),
        "mime_type": "application/json",
        "loader": lambda: _load_json_safely(CONSTITUTION_PATH),
    },
}


# ============================================================
# MCP Server 実装
# ============================================================

class AntigravityMCPServer:
    """
    Antigravity MCP Server

    MCPプロトコルでツールとリソースを公開する。
    mcp パッケージが利用可能な場合はネイティブモード、
    未インストール時はHTTPスタブモードで動作。
    """

    def __init__(self):
        self.tools = MCP_TOOLS
        self.resources = MCP_RESOURCES
        self._mcp_available = False

        try:
            from mcp.server import Server  # noqa: F401 — 入っているかを見るだけ
            self._mcp_available = True
            logger.info("MCP SDK detected — native mode")
        except ImportError:
            logger.info("MCP SDK not installed — stub mode (HTTP API only)")

    def list_tools(self) -> list:
        """利用可能なツール一覧"""
        return [
            {
                "name": tool_name,
                "description": tool_info["description"],
                "parameters": tool_info.get("parameters", {}),
            }
            for tool_name, tool_info in self.tools.items()
        ]

    def call_tool(self, tool_name: str, arguments: dict | None = None) -> dict[str, Any]:
        """ツールを実行"""
        if tool_name not in self.tools:
            return {"error": f"Unknown tool: {tool_name}"}

        handler = self.tools[tool_name]["handler"]
        try:
            return handler(**(arguments or {}))
        except (TypeError, ValueError, KeyError, AttributeError) as e:
            logger.error(f"Failed to call tool {tool_name} with arguments {arguments}: {e}")
            return {"error": f"Tool execution failed: {type(e).__name__} - {e}"}

    def list_resources(self) -> list:
        """利用可能なリソース一覧"""
        return [
            {
                "name": resource_name,
                "description": resource_info["description"],
                "uri": resource_info["uri"],
                "mime_type": resource_info["mime_type"],
            }
            for resource_name, resource_info in self.resources.items()
        ]

    def read_resource(self, resource_name: str) -> dict[str, Any]:
        """リソースを読み込み"""
        if resource_name not in self.resources:
            return {"error": f"Unknown resource: {resource_name}"}

        loader = self.resources[resource_name]["loader"]
        try:
            return loader()
        except (TypeError, ValueError, KeyError, AttributeError, OSError) as e:
            logger.error(f"Failed to read resource {resource_name}: {e}")
            return {"error": f"Resource read failed: {type(e).__name__} - {e}"}

    def get_server_info(self) -> dict[str, Any]:
        """サーバー情報"""
        return {
            "name": "antigravity-mcp",
            "version": "1.0.0",
            "description": "Antigravity Video Studio MCP Server",
            "tools": len(self.tools),
            "resources": len(self.resources),
            "mcp_native": self._mcp_available,
        }


# シングルトン
mcp_server = AntigravityMCPServer()


# ============================================================
# FastAPI ルーター（HTTP スタブモード）
# ============================================================

def create_mcp_router():
    """MCP機能をHTTP APIとして公開するルーターを生成"""
    from fastapi import APIRouter, HTTPException

    mcp_router = APIRouter(prefix="/mcp", tags=["mcp"])

    @mcp_router.get("/info")
    async def mcp_info():
        return mcp_server.get_server_info()

    @mcp_router.get("/tools")
    async def mcp_list_tools():
        return {"tools": mcp_server.list_tools()}

    @mcp_router.post("/tools/{tool_name}")
    async def mcp_call_tool(tool_name: str, arguments: dict[str, Any] | None = None):
        if tool_name not in mcp_server.tools:
            raise HTTPException(status_code=404, detail=f"Tool not found: {tool_name}")
        res = mcp_server.call_tool(tool_name, arguments or {})
        if isinstance(res, dict) and "error" in res:
            raise HTTPException(status_code=400, detail=res["error"])
        return res

    @mcp_router.get("/resources")
    async def mcp_list_resources():
        return {"resources": mcp_server.list_resources()}

    @mcp_router.get("/resources/{resource_name}")
    async def mcp_read_resource(resource_name: str):
        if resource_name not in mcp_server.resources:
            raise HTTPException(status_code=404, detail=f"Resource not found: {resource_name}")
        res = mcp_server.read_resource(resource_name)
        if isinstance(res, dict) and "error" in res:
            raise HTTPException(status_code=400, detail=res["error"])
        return res

    return mcp_router


# ============================================================
# スタンドアロン起動
# ============================================================

def main():
    print("=" * 50)
    print("Antigravity MCP Server")
    print("=" * 50)

    server = AntigravityMCPServer()
    info = server.get_server_info()
    print(f"Version: {info['version']}")
    print(f"Tools:   {info['tools']}")
    print(f"Resources: {info['resources']}")
    print(f"MCP Native: {info['mcp_native']}")
    print()

    # テスト実行
    print("--- Tool Test ---")
    for tool_item in server.list_tools():
        tool_name = tool_item["name"]
        result = server.call_tool(tool_name)
        print(f"  {tool_name}: {json.dumps(result, ensure_ascii=False, indent=2)[:200]}")
    print()
    print("--- Resource Test ---")
    for resource_item in server.list_resources():
        resource_name = resource_item["name"]
        data = server.read_resource(resource_name)
        print(f"  {resource_name}: {len(json.dumps(data))} bytes")


# ============================================================
# スタジオの道具（標準入出力の MCP・人ごと・お客様ごと・読むだけ）
# ============================================================

SOUL_ROOT_ENV = "AVS_SOUL_ROOT"
SERVER_NAME = "avs-studio"
SERVER_VERSION = "2.0.0"
# 自前の実装が話せる版（新しい順）。相手の版が分からなければ一番新しい物を返す
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "美麗チャンネルの対談動画の自動編集の記録を読む道具です。どの道具もお客様（customer）と人（person）を"
    "引数に取り、そのお客様の記録だけを返します。読むだけで、記録を書き換える道具はありません。"
    "決めるのは人です（評議会や好みカルテは候補の並びと既定の答えに使うだけ）。"
)
_MONTH = {"type": "string", "pattern": r"^\d{4}-\d{2}$", "description": "月（2026-12 の形）"}


def _soul_modules():
    try:  # backend/ を直接 sys.path に載せている経路にも対応する
        from soul import monthly, taste_karte, tenancy, voice_ledger
    except ImportError:
        from backend.soul import monthly, taste_karte, tenancy, voice_ledger
    return tenancy, voice_ledger, taste_karte, monthly


class ToolError(ValueError):
    """道具の呼び方が違う・記録が読めない（相手には isError の答えとして返す）。"""


def _str_arg(args: dict[str, Any], key: str, *, required: bool = False) -> str | None:
    v = args.get(key)
    if v in (None, ""):
        if required:
            raise ToolError(f"{key} が要ります")
        return None
    if not isinstance(v, str):
        raise ToolError(f"{key} は文字で渡してください")
    return v


def _int_arg(args: dict[str, Any], key: str, default: int, lo: int = 1, hi: int = 500) -> int:
    v = args.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int):
        raise ToolError(f"{key} は整数で渡してください")
    return max(lo, min(hi, v))


def _pick_choice(e) -> str:
    """選ぶ画面の答えの中身（選んだ案の言葉。自分で書いた文・スライダーの値も読む）。"""
    for v in (e.fix, e.extra.get("option"), e.extra.get("free"), e.extra.get("value")):
        if v not in (None, ""):
            return str(v)
    return ""


def pick_tally(events) -> list[dict]:
    """選ぶ画面の答えの集計。人 × 回 × 問いごとに最後の答えだけを数え、問いごとに案ごとの数を出す。"""
    last: dict[tuple, Any] = {}
    for e in sorted((e for e in events if e.kind == "pick"), key=lambda e: str(e.at)):
        last[(e.by, e.episode, e.about or e.text)] = e
    out: dict[str, dict] = {}
    for (person, episode, qid), e in last.items():
        q = out.setdefault(qid, {"question": qid, "title": e.text, "answers": {}, "n": 0, "episodes": set()})
        choice = _pick_choice(e)
        q["answers"][choice] = q["answers"].get(choice, 0) + 1
        q["n"] += 1
        if episode:
            q["episodes"].add(episode)
    rows = []
    for q in out.values():
        q["answers"] = dict(sorted(q["answers"].items(), key=lambda kv: (-kv[1], kv[0])))
        q["episodes"] = sorted(q["episodes"])
        rows.append(q)
    return sorted(rows, key=lambda q: q["question"])


class StudioTools:
    """今の仕組みの記録を読む道具の一式。どの道具も ``Tenancy`` を通す（ほかのお客様には出られない）。"""

    def __init__(self, root, customer: str | None = None):
        tenancy, *_ = _soul_modules()
        self.tenancy = tenancy.Tenancy(Path(root), customer)
        self._tools = self._define()

    # ---- 道具の定義 ----

    def _who(self) -> dict[str, Any]:
        pinned = self.tenancy.customer
        props = {
            "customer": {"type": "string", "description": (
                f"お客様の名前。この置き場は {pinned} の分だけなので、省くと {pinned}" if pinned
                else "お客様の名前（例 美麗書院）。そのお客様の記録だけを読む")},
            "person": {"type": "string", "description": "人の名前（例 美麗）。省くとそのお客様の全員分"},
        }
        return props

    def _schema(self, extra: dict[str, Any] | None = None, required: tuple = ()) -> dict[str, Any]:
        props = {**self._who(), **(extra or {})}
        req = ([] if self.tenancy.customer else ["customer"]) + list(required)
        return {"type": "object", "properties": props, "required": req, "additionalProperties": False}

    def _define(self) -> dict[str, dict]:
        ep = {"episode": {"type": "string", "description": "回の名前（例 上野さんの回）"}}
        tools = {
            "episode_status": {
                "description": "回の状態（どこまで済んだか）。episode を省くと、記録のある回を全部並べる。"
                               "字幕の確認の控え・確認の声・選ぶ画面の答え・評議会・回の記録（state.json）から作る。"
                               "分からない所は「分からない」のまま返す。",
                "inputSchema": self._schema(ep),
                "handler": self.episode_status,
            },
            "voice_summary": {
                "description": "生の声のまとめ（人ごと: 声の数・種類・直した割合・最近の直し・ひとこと）と、"
                               "選ぶ画面の答えの集計（問いごとに、どの案が何回選ばれたか）。",
                "inputSchema": self._schema(ep),
                "handler": self.voice_summary,
            },
            "taste_karte": {
                "description": "好みカルテを見る（1人分）。置いてあるカルテがあればそれを、無ければ生の声の台帳から"
                               "その場で作って見せる（置き場には書かない）。並び順と既定の答えに使うだけで、決めるのは人。",
                "inputSchema": self._schema(required=("person",)),
                "handler": self.taste_karte,
            },
            "council_ranking": {
                "description": "評議会の順位（新しい順）。候補ごとの順位・合計点・残したか・理由。"
                               "評議会の記録はお客様ごとで、person は使わない。",
                "inputSchema": self._schema({**ep, "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                                                             "description": "何回分か（既定 5）"}}),
                "handler": self.council_ranking,
            },
            "monthly_report": {
                "description": "月1の報告（そのお客様の分）。人ごとの上手くなったこと・時間がかかっていること、"
                               "回ごとの日数・作業時間、変えたほうがよさそうな所（決めるのは北原さん）。",
                "inputSchema": self._schema({"month": _MONTH}, required=("month",)),
                "handler": self.monthly_report,
            },
            "review_todo": {
                "description": "字幕の要確認の一覧（回のフォルダに確認の控え review_sheet.json があるとき）。"
                               "person を渡すと、その人の好みカルテの既定の答えも付ける。",
                "inputSchema": self._schema({**ep, "limit": {"type": "integer", "minimum": 1, "maximum": 500,
                                                             "description": "何か所まで（既定 50）"}},
                                            required=("episode",)),
                "handler": self.review_todo,
            },
        }
        if self.tenancy.customer is None:
            tools["monthly_across"] = {
                "description": "お客様をまたいだ月1の分析。名前（人・お客様・回）・声の中身・記録の id を外した集計だけ。"
                               "人数が少ない並びは出さない。",
                "inputSchema": {"type": "object", "properties": {"month": _MONTH}, "required": ["month"],
                                "additionalProperties": False},
                "handler": self.monthly_across,
            }
        return tools

    def list_tools(self) -> list:
        return [{"name": name, "title": name, "description": t["description"], "inputSchema": t["inputSchema"],
                 "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                                 "openWorldHint": False}}
                for name, t in self._tools.items()]

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """道具を呼ぶ。名前が無い・引数が違う・お客様の外を読もうとした → ``ToolError``。"""
        if name not in self._tools:
            raise ToolError(f"道具がありません: {name}")
        args = dict(arguments or {})
        allowed = set(self._tools[name]["inputSchema"]["properties"])
        unknown = sorted(set(args) - allowed)
        if unknown:
            raise ToolError(f"{name} が受け取らない引数です: {', '.join(unknown)}")
        try:
            return self._tools[name]["handler"](args)
        except ToolError:
            raise
        except (ValueError, OSError) as e:  # TenancyError（ほかのお客様・名前の形）も、壊れた記録もここ
            raise ToolError(str(e)) from e

    # ---- 共通 ----

    def _customer(self, args: dict[str, Any]) -> str:
        return self.tenancy.resolve_customer(_str_arg(args, "customer"))

    def _person(self, args: dict[str, Any], required: bool = False) -> str | None:
        tenancy, *_ = _soul_modules()
        p = _str_arg(args, "person", required=required)
        return tenancy.safe_name(p, "人") if p else None

    def _episode(self, args: dict[str, Any], required: bool = False) -> str | None:
        tenancy, *_ = _soul_modules()
        e = _str_arg(args, "episode", required=required)
        return tenancy.safe_name(e, "回") if e else None

    def _state(self, customer: str, episode: str) -> dict | None:
        return self.tenancy.read_json(self.tenancy.episode_dir(customer, episode) / "state.json", customer)

    def _sheet(self, customer: str, episode: str) -> dict | None:
        return self.tenancy.read_json(self.tenancy.episode_dir(customer, episode) / "review_sheet.json", customer)

    # ---- 道具 ----

    def episode_status(self, args: dict[str, Any]) -> dict[str, Any]:
        c, person, episode = self._customer(args), self._person(args), self._episode(args)
        names = [episode] if episode else self.tenancy.episodes(c)
        voices = self.tenancy.read_voice(c, person)
        council = self.tenancy.read_council(c)
        return {"customer": c, "person": person,
                "episodes": [self._one_status(c, n, voices, council) for n in names]}

    def _one_status(self, c: str, episode: str, voices: list, council: list) -> dict:
        evs = [e for e in voices if e.episode == episode]
        steps = []
        sheet = self._sheet(c, episode)
        flagged = {f.get("i") for f in (sheet or {}).get("flags") or [] if isinstance(f, dict)}
        last: dict[int, Any] = {}
        for e in sorted(evs, key=lambda e: str(e.at)):
            if e.cap is not None and e.kind in ("fix", "keep", "cut", "keep_cut", "mark", "undo") and e.about != "場面":
                last[e.cap] = e
        answered = {cap for cap, e in last.items() if e.kind in ("fix", "keep", "cut", "keep_cut")}
        if sheet is None:
            steps.append({"id": "review_sheet", "label": "字幕の確認の控え", "state": "分からない",
                          "detail": "回のフォルダに review_sheet.json がありません"})
        else:
            steps.append({"id": "review_sheet", "label": "字幕の確認の控え", "state": "済",
                          "detail": f"要確認 {len(flagged)} か所・カットの候補 {len(sheet.get('cuts') or [])} か所"})
        done = len(flagged & answered)
        if not answered:
            state = "まだ"
        elif sheet is not None and flagged and done >= len(flagged):
            state = "済"
        else:
            state = "途中"
        detail = f"字幕に答えた {len(answered)} 枚"
        if sheet is not None:
            detail += f"（要確認 {len(flagged)} か所のうち {done} か所）"
        steps.append({"id": "caption_review", "label": "字幕の確認", "state": state, "detail": detail})
        picks = [e for e in evs if e.kind == "pick"]
        qs = sorted({e.about or e.text for e in picks})
        steps.append({"id": "picks", "label": "選ぶ画面の答え", "state": "途中" if qs else "まだ",
                      "detail": f"{len(qs)} 問に答え" + (f"（{', '.join(qs)}）" if qs else "")})
        runs = [r for r in council if r.get("episode") == episode]
        kinds = sorted({str((r.get("result") or {}).get("kind") or "") for r in runs} - {""})
        steps.append({"id": "council", "label": "評議会", "state": "済" if runs else "まだ",
                      "detail": f"{len(runs)} 回" + (f"（{', '.join(kinds)}）" if kinds else "")})
        state_file = self._state(c, episode)
        recorded = []
        for s in (state_file or {}).get("steps") or []:
            if isinstance(s, dict) and s.get("id"):
                recorded.append({"id": str(s["id"]), "label": str(s.get("label") or s["id"]),
                                 "state": "済" if s.get("done") is True else "まだ" if s.get("done") is False else "分からない",
                                 "at": s.get("at"), "from": "state.json"})
        return {"episode": episode, "voices": len(evs), "steps": steps, "recorded_steps": recorded,
                "note": "「途中」は記録から分かる所まで。全部済んだかは state.json か人の確認で決める"}

    def voice_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        _, vl, _, _ = _soul_modules()
        c, person, episode = self._customer(args), self._person(args), self._episode(args)
        evs = self.tenancy.read_voice(c, person)
        if episode:
            evs = [e for e in evs if e.episode == episode]
        summary = vl.summarize(evs)
        return {"customer": c, "person": person, "episode": episode, **summary, "pick_tally": pick_tally(evs)}

    def taste_karte(self, args: dict[str, Any]) -> dict[str, Any]:
        _, _, tk, _ = _soul_modules()
        c, person = self._customer(args), self._person(args, required=True)
        saved = self.tenancy.read_json(self.tenancy.karte_path(c, person), c)
        if saved is not None and (saved.get("customer"), saved.get("person")) != (c, person):
            raise ToolError(f"置いてあるカルテの持ち主が違います（{saved.get('customer')} / {saved.get('person')}）")
        karte, origin = (saved, "saved") if saved is not None else \
            (tk.build(self.tenancy.read_voice(c, person), person=person, customer=c), "built_now")
        return {"customer": c, "person": person, "from": origin, "text": tk.format_karte(karte), "karte": karte}

    def council_ranking(self, args: dict[str, Any]) -> dict[str, Any]:
        c, episode = self._customer(args), self._episode(args)
        self._person(args)  # 名前の形だけ確かめる（評議会の記録はお客様ごと）
        limit = _int_arg(args, "limit", 5, 1, 50)
        runs = [r for r in self.tenancy.read_council(c) if not episode or r.get("episode") == episode]
        out = []
        for r in sorted(runs, key=lambda r: str(r.get("at") or ""), reverse=True)[:limit]:
            res = r.get("result") or {}
            out.append({"id": r.get("id"), "at": r.get("at"), "episode": r.get("episode"), "kind": res.get("kind"),
                        "kept": res.get("kept") or [], "dropped": res.get("dropped") or [],
                        "candidates": [{k: x.get(k) for k in ("rank", "key", "label", "text", "total", "kept", "why")}
                                       for x in res.get("candidates") or [] if isinstance(x, dict)],
                        "decided_by": res.get("decided_by")})
        return {"customer": c, "episode": episode, "runs": out, "total_runs": len(runs)}

    def monthly_report(self, args: dict[str, Any]) -> dict[str, Any]:
        _, _, _, monthly = _soul_modules()
        c, person = self._customer(args), self._person(args)
        month = _str_arg(args, "month", required=True)
        rep = monthly.build(self.tenancy.voice_root(), month, self._episode_records(c), customer=c)
        if person:
            rep["people"] = [p for p in rep["people"] if p["person"] == person]
        return {"customer": c, "person": person, "report": rep}

    def _episode_records(self, c: str) -> list[dict]:
        """回のフォルダの state.json から、月1の報告の「回の実績」の形の物だけを集める（無い項目は書かない）。"""
        out = []
        for name in self.tenancy.episodes(c):
            st = self._state(c, name)
            if not st:
                continue
            row = {k: st[k] for k in ("date", "days", "versions", "to_check", "work_minutes") if k in st}
            if row:
                out.append({"episode": name, "customer": c, **row})
        return out

    def review_todo(self, args: dict[str, Any]) -> dict[str, Any]:
        _, _, tk, _ = _soul_modules()
        c, person, episode = self._customer(args), self._person(args), self._episode(args, required=True)
        limit = _int_arg(args, "limit", 50, 1, 500)
        sheet = self._sheet(c, episode)
        if sheet is None:
            return {"customer": c, "episode": episode, "available": False, "items": [], "cuts": [],
                    "note": "回のフォルダに確認の控え（review_sheet.json）がありません"}
        karte = self.tenancy.read_json(self.tenancy.karte_path(c, person), c) if person else None
        if karte is not None:
            sheet = tk.apply_to_sheet(karte, sheet)
        caps = {x.get("i"): x for x in sheet.get("captions") or [] if isinstance(x, dict)}
        items = []
        for f in sheet.get("flags") or []:
            if not isinstance(f, dict):
                continue
            cap = caps.get(f.get("i")) or {}
            items.append({"i": f.get("i"), "s": cap.get("s"), "e": cap.get("e"), "text": cap.get("t", cap.get("text")),
                          "why": f.get("why"), "options": [o.get("t") for o in f.get("options") or [] if isinstance(o, dict)],
                          **({"default": f["default"]} if f.get("default") is not None else {})})
        cuts = [{k: x.get(k) for k in ("id", "s", "e", "rec", "why")} for x in sheet.get("cuts") or []
                if isinstance(x, dict) and x.get("rec") != "cut"]
        return {"customer": c, "person": person, "episode": episode, "available": True, "count": len(items),
                "items": items[:limit], "cuts": cuts, "karte_applied": karte is not None}

    def monthly_across(self, args: dict[str, Any]) -> dict[str, Any]:
        _, _, _, monthly = _soul_modules()
        month = _str_arg(args, "month", required=True)
        self.tenancy.across_dir()  # お客様を固定した置き場では止まる
        records = [r for c in self.tenancy.customers() for r in self._episode_records(c)]
        return monthly.across(self.tenancy.voice_root(), month, records)


# ---- 標準入出力の JSON-RPC（mcp パッケージが無いときの自前の最小実装） ----

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


def _rpc_error(mid, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


class StdioMCPServer:
    """改行区切りの JSON-RPC 2.0 で MCP を話す（initialize・tools/list・tools/call・ping）。"""

    def __init__(self, tools: StudioTools):
        self.tools = tools
        self.initialized = False

    def handle(self, msg: Any) -> Any | None:
        """1通（か配列）を受けて答えを返す。通知（id が無い）には答えない（None）。"""
        if isinstance(msg, list):
            if not msg:
                return _rpc_error(None, INVALID_REQUEST, "空の配列です")
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return out or None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "JSON-RPC 2.0 の要求ではありません")
        mid, method = msg.get("id"), msg["method"]
        params = msg.get("params") or {}
        if "id" not in msg:  # 通知
            if method == "notifications/initialized":
                self.initialized = True
            return None
        if not isinstance(params, dict):
            return _rpc_error(mid, INVALID_PARAMS, "params はオブジェクトで渡してください")
        try:
            result = self._dispatch(method, params)
        except _RpcFault as e:
            return _rpc_error(mid, e.code, str(e))
        except (TypeError, ValueError, KeyError, AttributeError, OSError) as e:  # 1通の失敗でサーバーを止めない
            logger.exception("MCP の要求 %s で失敗", method)
            return _rpc_error(mid, INTERNAL_ERROR, f"{type(e).__name__}: {e}")
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}, "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tools.list_tools()}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(args, dict):
                raise _RpcFault(INVALID_PARAMS, "name（文字）と arguments（オブジェクト）を渡してください")
            if name not in {t["name"] for t in self.tools.list_tools()}:
                raise _RpcFault(INVALID_PARAMS, f"道具がありません: {name}")
            return call_result(self.tools, name, args)
        raise _RpcFault(METHOD_NOT_FOUND, f"この要求には答えられません: {method}")

    def serve(self, stdin=None, stdout=None) -> None:
        """1行1通で読み、1行1通で答える。標準出力には JSON-RPC 以外を書かない（記録は標準エラーへ）。"""
        import sys

        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError as e:
                reply: Any = _rpc_error(None, PARSE_ERROR, f"JSON が読めません: {e}")
            else:
                reply = self.handle(msg)
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                stdout.flush()


class _RpcFault(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def call_result(tools: StudioTools, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """tools/call の答えの形（content の文字と structuredContent）。道具の失敗は isError で返す。"""
    try:
        data = tools.call(name, args)
    except ToolError as e:
        return {"content": [{"type": "text", "text": f"止めました: {e}"}], "isError": True}
    text = json.dumps(data, ensure_ascii=False, indent=1, default=str)
    return {"content": [{"type": "text", "text": text}], "structuredContent": json.loads(text), "isError": False}


def _serve_with_sdk(tools: StudioTools) -> bool:  # pragma: no cover - mcp パッケージがある所だけ
    """mcp パッケージ（2.x の Server(on_list_tools=..., on_call_tool=...)）で話す。形が合わなければ False。"""
    try:
        import inspect

        import anyio
        from mcp import types
        from mcp.server.lowlevel import Server
        from mcp.server.stdio import stdio_server
    except ImportError:
        return False
    if "on_call_tool" not in inspect.signature(Server.__init__).parameters:
        logger.info("mcp パッケージの形が違うので、自前の実装で話します")
        return False

    async def on_list_tools(_ctx, _params):
        return types.ListToolsResult(tools=[types.Tool(
            name=t["name"], title=t["title"], description=t["description"], inputSchema=t["inputSchema"],
            annotations=types.ToolAnnotations(**t["annotations"])) for t in tools.list_tools()])

    async def on_call_tool(_ctx, params):
        res = call_result(tools, params.name, dict(params.arguments or {}))
        return types.CallToolResult(content=[types.TextContent(type="text", text=c["text"]) for c in res["content"]],
                                    structuredContent=res.get("structuredContent"), isError=res["isError"])

    server = Server(SERVER_NAME, version=SERVER_VERSION, instructions=INSTRUCTIONS,
                    on_list_tools=on_list_tools, on_call_tool=on_call_tool)

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
    return True


def serve_stdio(argv: list | None = None) -> int:
    """``python -m backend.mcp_server --stdio --root DIR [--customer 名前] [--no-sdk]``"""
    import argparse
    import os
    import sys

    ap = argparse.ArgumentParser(prog="python -m backend.mcp_server --stdio",
                                 description="スタジオの記録を読む MCP サーバー（標準入出力・読むだけ）")
    ap.add_argument("--stdio", action="store_true", help="標準入出力で話す（必須の目印）")
    ap.add_argument("--root", default=os.environ.get(SOUL_ROOT_ENV),
                    help=f"記録の置き場の根（リポジトリの外。省くと環境変数 {SOUL_ROOT_ENV}）")
    ap.add_argument("--customer", help="このお客様の分だけを出す（形B）")
    ap.add_argument("--no-sdk", action="store_true", help="mcp パッケージがあっても自前の実装で話す")
    a = ap.parse_args(argv)
    if not a.root:
        print(f"止めました: --root か環境変数 {SOUL_ROOT_ENV} で記録の置き場を指定してください", file=sys.stderr)
        return 2
    try:
        tools = StudioTools(a.root, a.customer)
    except ValueError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 2
    if not a.no_sdk and _serve_with_sdk(tools):  # pragma: no cover
        return 0
    StdioMCPServer(tools).serve()
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys as _sys

    if "--stdio" in _sys.argv[1:]:
        _sys.exit(serve_stdio(_sys.argv[1:]))
    main()
