# ARCHITECTURE.md

OmniLLMWorkspace の構造・レイヤー境界・オーケストレーション設計（外部フレームワーク非依存）の正本です。

## 1. レイヤー構成と依存の方向

依存は常に上から下への一方向のみとします。下位層は上位層を import しません。

```mermaid
flowchart TD
    Web["web/src/ (React + TypeScript UI)"] --> API["omniws/api/ (FastAPI HTTP / SSE / WS)"]
    API --> Engine["omniws/engine/ (Harness / Loop / Graph)"]
    API --> Runtime["omniws/runs.py, context.py, scripts_runner.py, shared_log.py"]
    Engine --> Runtime
    Runtime --> Adapters["omniws/agents/ (CLI) & omniws/providers/ (API/Local)"]
    API --> Storage["omniws/models.py, db.py, files.py, projects.py"]
    Runtime --> Storage
```

### 各領域の責務

| 領域 | パス | 責務 |
|---|---|---|
| **UI** | `web/src/` | スペース・タブ・分割配置（`spaces.ts` は React 非依存の純粋関数）、会話・グラフ・ファイルの画面表示、SSE 受信、承認操作 |
| **API 境界** | `omniws/api/` | HTTP/SSE/WS の入出力検証、認可チェック、例外の HTTP 変換 |
| **オーケストレーション** | `omniws/engine/` | **外部フレームワーク非依存**の3層（ハーネス・ループ・グラフ）。HTTP/FastAPI を一切知らない純粋 Python 層 |
| **実行基盤** | `omniws/runs.py`, `omniws/scripts_runner.py`, `omniws/context.py`, `omniws/shared_log.py`, `omniws/routing.py`, `omniws/pricing.py` | 非同期 Run 管理、予算監視、自動ルーティングの候補集め、単価の表と費用の概算、0トークン検証実行、ポータブル引き継ぎ要約、共有知識ログ |
| **実行元アダプタ** | `omniws/agents/`, `omniws/providers/` | Claude Code / Codex / agy / OpenCode / API・ローカルLLM の差異吸収とポリシー判定（`policy.py`） |
| **永続化・ファイル** | `omniws/models.py`, `omniws/db.py`, `omniws/files.py`, `omniws/projects.py` | SQLite(WAL) + Alembic マイグレーション、安全なプロジェクトファイル操作 |

## 2. ハーネス・ループ・グラフの3層設計

本リポジトリは LangGraph 等の外部オーケストレーションフレームワークに依存せず、以下の3層を自前の小さなプリミティブで構成します。

1. **Harness（`omniws/engine/harness.py` + 既存基盤）**
   - モデル非依存の実行環境・安全境界。
   - `.env` を上限とする権限ゲート（`omniws/agents/policy.py`）、0トークン検証コマンド（`VerifyContract`）、Git 状態ハッシュ（`git_state_hash`）、Run 予算（`RunBudget`: 時間・トークン・費用）を提供する。
   - 費用（`costUsd`）はプロバイダが `usage_update` に載せ、`add_usage` で足し合わせる。上限は、会話では返答ごと、グラフでは全体（並列のターンを含む）に掛ける。
2. **Loop（`omniws/engine/loop.py`）**
   - 単一タスクをやり切るための自律制御。
   - **Verify-Fix ループ**: エージェント実行 → 0トークン検証 → 失敗時のみエラー抜粋を再投入。同一状態・同一エラーが続く場合はサーキットブレーカーで即停止する。
   - **Fresh-Context チェックリストループ**: 複数タスクを1件ずつフレッシュなコンテキスト（目標＋要約＋差分＋次の1項目）で消化し、完了ごとに外部チェックポイントへ保存して Context Rot を防ぐ。
3. **Graph（`omniws/engine/graph.py`, `omniws/engine/presets.py`）**
   - 複数エージェント・Worktree・人間承認（Inbox 統合）を SQLite チェックポイント（`0010_workflows.py`）と冪等キー付き有向グラフで繋ぐ。
   - 組み込みプリセット: `verify-fix`（自動検証ループ）、`plan-code-review`（計画承認 → 実装＋検証 → 別モデル差分レビュー → 最終承認 → コミット）、`parallel-fanout`（複数の作業を1つのフォルダで順番に、Worktree を使うときは同時上限付きで並列に実行）。
   - アプリ統合は `omniws/workflows.py` と `omniws/api/workflows.py` が担当し、グラフ層自体の Web 非依存を維持する。
   - 実行中の操作は `policy.py` で判定し、確認が必要なものは `WorkflowManager` が利用者の回答を待つ（Inbox と連動）。計画・レビューのノードは読み取り以外を拒否する。
   - 権限と自動承認は実行の `config`（`approval_mode`, `auto_approve`）に持ち、ノードごとに読み直すため実行中も変えられる。ゲートの自動承認の条件は `presets.py` が決める。
   - 各ターンの全記録は `omniws/workflow_output.py` が `OMNI_DATA_DIR/workflow-output/<id>.jsonl` に追記する。チェックポイントには要約だけを入れる。

### 自動ルーティング

- 実行元 `router`（モデル欄は方針の名前）は、送信の直前に実際の実行元とモデルへ置き換える。会話やグラフの設定には `router` のまま残し、使ったモデルと理由は `usage` の `resolvedProvider`・`resolvedModel`・`routeReason` に残す。
- `omniws/engine/router.py` は入出力を持たない規則だけの層で、同じ入力なら同じ結果を返す。「候補・必要なこと・設定」から、1つのモデルと、使えないときの順番を決める。
- `omniws/routing.py` が、モデル一覧・単価・サブスクの残量・設定（`AppSetting` の `routing_config`）を集めて渡す。判断のための外部通信はしない。
- 別のモデルへ移るのは、サービス側の失敗（`rate_limit`・`overloaded`）で、出力も承認の確認もまだ無いときだけ。ツールの実行や編集を二重に行わないため。会話では API と CLI の間でも移り、移る前の CLI のセッションは、このターンを見ていないものとして扱う。
- 確認の段階には実装したモデルを渡さない（`exclude_models`）。提供元が違っても、同じモデルなら同じとみなす。答えるモデルが事前に決まらない候補（`openrouter/auto` など、`Candidate.open`）は実装にも確認にも使わず、答えたモデルが実装と同じだった確認は採用しない。
- OpenRouter が別のモデルで答えたときは、そのモデルを `Message.model` と共有ログに残し、ツールの結果と次のターンもそのモデルに送る。

## 3. 機械的に強制される不変条件

以下は `tests/test_architecture.py` により `scripts/check` ごとに自動検査されます。

1. **Web 層からの隔離**: `omniws/engine/` 配下のモジュールは `fastapi`・`starlette`・`omniws.api` を import しない。
2. **認証の網羅**: 明示的に公開を許可されたエンドポイント（`/api/health`・`/api/auth/*`）以外の全 `/api/*` HTTP ルートは `require_user` 依存を持つ。
3. **外部オーケストレーション非依存**: `pyproject.toml` に外部エージェントフレームワークを追加しない。
4. **本番データの隔離**: `tests/` は本番の `ROOT / "data"` を直接参照しない（`tests/conftest.py` の一時フォルダを使う）。

## 4. 検証と安全な開発手順

- 通常検証: `scripts/check`（pytest + TypeScript 型検査 + 隔離 Vite ビルド）
- UI 変更時: `scripts/check --ui`（上記 + Playwright スモークテスト・スクリーンショット確認）
- テスト実行・ビルドはすべて一時ディレクトリと `~/.cache/omni-check/` に隔離され、稼働中サーバーの `.venv`・`web/dist`・`data/` には触れない。
