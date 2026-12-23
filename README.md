# OmniLLMWorkspace

自分のサーバーで動かす、**AI 中心の個人ワークスペース OS** です。Tailnet（Tailscale Serve など）越しに、Mac・スマホ・ブラウザのどこからでも同じ環境へアクセスでき、API・サブスクリプション CLI・ローカル LLM を 1 つの画面で使い分けられます。

- **スペースとタブ**: プロジェクト・チャット・グラフ・ファイル（コード・文書・PDF）・変更・端末・コマンドを、ブラウザのようにタブで開き、画面を分割して並べられます。タブはスペースにまとめ、別のプロジェクトのタブも同じスペースに入れられます。
- **AI（Chat / Code）**: 複数のモデル・エージェントを切り替えながら会話・実装を行います。返答内のファイルリンク（`file://`・相対パス・行番号 `#L10-L20`・見出し・PDF ページ `#page=3`）やツール履歴から、該当箇所を横に開けます。
- **グラフ**: 計画 → 実装 → 自動チェック → レビューの流れや、複数の作業の並列実行を任せ、図で進み具合を見ながら要所だけ判断できます。
- **ファイル**: コードエディタ・PDF ビューア（注釈付き）・手書きノート（`.ink.svg`）・Markdown/Obsidian ノート・Typst/LaTeX・スライド発表・ファイル管理をまとめて扱えます。
- **設定（Settings）**: `.env` を上限とする権限管理・アカウント/CLI 使用率・MCP ツール・入力設定を管理します。
- **検索（`⌘K` / `Ctrl+K`）**: 開いているタブ・プロジェクト・チャット・ファイルへ、どこからでも移動できます。

利用者が 1 人のセルフホスト（ログインはパスキー）を前提にしています。

![チャットの返答にあるリンクから、ファイルを横に開いた画面](assets/screenshots/chat.png)

## 目次

- [主な機能](#主な機能)
- [画面イメージ](#画面イメージ)
- [セットアップ（必要なもの・インストール・起動）](#セットアップ)
- [設定（.env・サブスクリプション・権限）](#設定)
- [使い方](#使い方)
- [機能ガイド](#機能ガイド)
  - [AI・会話（実行元・音声入力・添付・要約・MCP）](#ai会話)
  - [文書（コード・PDF・手書きノート・Markdown・スライド・Typst/LaTeX）](#文書docs)
  - [ファイル管理・Git・永続シェル・0トークン自動化](#ファイル管理git永続シェル0トークン自動化)
  - [サーバー共有ログと省トークン運用](#サーバー共有ログと省トークン運用)
- [運用（常駐・更新・バックアップ・困ったとき）](#運用)
- [開発・テスト](#開発テスト)

---

## 主な機能

| 領域 | できること |
|---|---|
| **スペース・タブ・画面分割** | プロジェクトを選ぶところから始まり、使う画面をタブで開きます。タブは並べ替え・改名・別スペースへの移動ができ、ドラッグで最大 4 つまで並べられます。配置はサーバーに保存され、別の端末でも続きから使えます。 |
| **ファイルリンク連携** | AI の返答やツール履歴のファイルリンク（`file://`・相対パス・`#L10-L20`・`:42`・`#見出し`・`#page=2`）をクリックすると、チャットの横に対象ファイルの該当行・ページを開きます。 |
| **実行元の切り替え** | Anthropic / OpenAI / Gemini / OpenRouter の API、Ollama などのローカル LLM、Codex（ChatGPT）、Claude Code（サブスク／API）、Antigravity CLI（`agy`）、OpenCode に対応。実行元ごとにモデルと思考の深さ（effort）を選べます。 |
| **使用率・トークン可視化** | Codex・Claude Code・Antigravity（`agy`）のサブスクリプション使用率メーターと、返答ごとのトークン使用量（入力・出力・キャッシュ・推論・文脈使用率）を表示します。 |
| **「AIに聞く」と検索** | 選択行・PDF の表示中 1 ページ・手書き画像・コマンドの失敗末尾など**最小文脈だけ**を、横に開いたチャットへ渡せます。`⌘K`（`Ctrl+K`）でタブ・プロジェクト・チャット・ファイルを横断検索できます。 |
| **コード・PDF・手書きノート** | 20 言語以上のシンタックスハイライト・目次ジャンプ・タブごとの編集、PDF のズーム／検索／非破壊注釈（`.pdf.annot.json`）、筆圧・パームリジェクション対応の手書きノート（`.ink.svg`）、Markdown/Obsidian ノート、Typst/LaTeX コンパイル、Marp スライド発表に対応します。 |
| **ファイル管理・Git デフォルト** | ドラッグ＆ドロップでのアップロード・ダウンロード・複製・移動、0 トークン横断検索、新規プロジェクトの Git 既定化、既存フォルダのワンクリック Git 初期化・ステージ・コミット・履歴・差分確認ができます。 |
| **永続シェル・0トークン自動化** | 画面を閉じても維持される永続端末と、`scripts/`・`tools/`・`Makefile`・`package.json` や保存コマンドを LLM トークン消費なしで実行できるスクリプトランナーを備えています。 |
| **サーバー共有ログ** | 全セッション・エージェント・スクリプト・Git 操作の結果と手動の「学び／判断／メモ」をサーバー全体で共有し、別セッションでの重複調査を防ぎます。 |
| **安全設計・承認** | パスキー認証、`.env` を上限とする権限管理、コマンド実行・編集・プロジェクト外アクセス・計画モードの承認フロー、秘密情報（`.env`・鍵ファイル・`.git`）の保護を備えています。 |

---

## 画面イメージ

デモ用のデータとモデルで撮影した画面例です。

**検索（新しいタブ）**: プロジェクトを選ぶと、そのプロジェクトのチャット・グラフ・ファイル・変更・端末・コマンドへ進めます。

![検索: プロジェクトの一覧と最近のチャット](assets/screenshots/home.png)

**Code**: エージェントの作業計画・編集・コマンド実行を会話内に表示し、承認レベルを切り替えられます。

![Code: エージェントが関数を追加し、テストを実行した会話](assets/screenshots/code.png)

**グラフ**: いまどこまで進んだかを図で示し、あなたの判断が必要な所で止まります。

![グラフ: 実装計画の承認を待っている画面](assets/screenshots/graph.png)

<details>
<summary>その他の画面スクリーンショット（ファイル・手書きノート・設定・スマホ）</summary>

**ファイル（Typst / LaTeX）**: 編集と同時にサーバーでコンパイルし、横に PDF をプレビューします。

![ファイル: Typstの文書を編集し、横にコンパイルしたPDFを表示した画面](assets/screenshots/docs-typst.png)

**ファイル（Markdown / Obsidian ノート）**: パンくずナビ・wikilink・callout・数式（KaTeX）・Mermaid 図を含めてプレビューし、「AIに聞く」でチャットへ渡せます。

![ファイル: Obsidian形式のノートを編集し、calloutや数式、図をプレビューした画面](assets/screenshots/docs-notes.png)

**ファイル（手書きノート `.ink.svg`）**: ペン・蛍光ペン・消しゴム・太さ・用紙を切り替えてベクター手書きでき、「手書きをAIへ」で清書を依頼できます。

![ファイル: 方眼紙に手書き図形を描く画面](assets/screenshots/docs-ink.png)

**設定**: `.env` の値を上限として、アカウント・CLI 使用率や権限・入力設定を管理します。

![設定: アカウント・CLI使用率と権限・設定を管理する画面](assets/screenshots/settings.png)

**スマホ**: 下端バー（`タブ / 検索 / 新しいタブ / 設定`）と左右スワイプで、同じタブを 1 つずつ表示します。

<img src="assets/screenshots/mobile.png" alt="スマホ画面" width="320">

</details>

---

## セットアップ

### 必要なもの

- Linux または macOS（Typst/LaTeX の隔離コンパイルは Linux Landlock ABI 3 以降＋`libseccomp.so.2`）
- Python 3.12 以降と [uv](https://docs.astral.sh/uv/)
- Node.js 22 以降（画面のビルドに使用）
- 必要に応じて:
  - エージェント CLI: [Codex](https://github.com/openai/codex)、[OpenCode](https://opencode.ai/)、Antigravity CLI（`agy`）、Claude Code（`claude`。無ければ Agent SDK 同梱の CLI で動作）。
  - 補助 CLI: `git`、`pdftotext` / `pdftoppm`（PDF 1ページ抽出用）、`typst` / `tectonic`（文書コンパイル用）
  - 各社の API キー、またはローカル LLM サーバー

### インストールとビルド

```sh
git clone https://github.com/ir0m/omni-llm-workspace.git
cd omni-llm-workspace
cp .env.example .env
uv sync --locked
(cd web && npm ci && npm run build)
```

### 起動と初回パスキー登録

```sh
uv run python -m omniws
```

既定では `127.0.0.1:8300` で待ち受けます。外部へ直接公開せず、[Tailscale Serve](https://tailscale.com/kb/1312/serve) などの HTTPS リバースプロキシ経由で開いてください（その URL を `.env` の `OMNI_PUBLIC_URLS` に設定します）。

初回ログイン用のパスキー登録リンク（15分間・1回有効）を発行します。

```sh
uv run python -m omniws passkey-link
```

表示された URL を登録したい端末で開いてパスキーを作成します。以後はサイドバー下の鍵アイコンから追加・削除できます。

---

## 設定

環境設定は `.env` に記述します（全項目は [.env.example](.env.example) を参照）。環境変数は `.env` より優先され、`.env` の変更はサーバー再起動で反映されます。設定画面で変更した権限や既定モデルは DB に保存され、`.env` の上限を超えて緩めることはできません。

### 最初に確認する 3 項目

| 項目 | 内容 |
|---|---|
| `OMNI_SECRET` | ログイン署名と MCP 認証情報の暗号化に使うランダム文字列（未設定なら `data/secret.key` を自動生成） |
| `OMNI_PUBLIC_URLS` | ブラウザで開く URL（パスキーは HTTPS または `http://localhost` で動作）。ここ以外のホスト名を使う場合は `OMNI_ALLOWED_HOSTS` に追加 |
| `OMNI_PROJECTS_DIR` | プロジェクトのルートフォルダ。直下のフォルダがプロジェクトになり、`/` 区切りで 5 階層までグループ化可能 |

### サブスクリプション CLI

資格情報は `.env` に書かず、サーバー側で各 CLI にログインして使います。

- **ChatGPT（Codex）**: `codex login`（設定画面からデバイスコードでのログイン／ログアウトも可）
- **Claude（Claude Code）**: `claude auth login` を実行し、`.env` で `OMNI_ALLOW_CLAUDE_SUBSCRIPTION=true` を設定。使用率はターン後に `claude -p /usage` から自動更新されます（個人利用・自己責任）。使う CLI は `OMNI_CLAUDE_CLI` で選べます（既定 `auto`: インストール済みの `claude`、無ければ Agent SDK 同梱版。`bundled` で同梱版に固定、またはパスを指定）。
- **Google（Antigravity CLI）**: 端末で `agy` にログインし、`.env` で `OMNI_ALLOW_AGY=true` を設定。`agy models` からモデル一覧と思考の深さ（effort）を取得し、`agy acp` で Chat/Code を実行、`agy -p /usage` でクォータ使用率と返答ごとのトークン使用量を確認できます（個人利用・自己責任）。

### 権限の上限

Code・端末・Docs の操作上限は `.env` で決まります。画面側ではこれをより厳しくする変更のみ可能です。

- `OMNI_APPROVAL_DEFAULT` / `OMNI_APPROVAL_MAX`: 承認モード（`ask`＝すべて確認 / `auto_edit`＝編集のみ自動 / `auto`＝拒否コマンド以外自動）
- `OMNI_OUTSIDE_READ` / `OMNI_OUTSIDE_WRITE`: プロジェクト外の読み取り・編集/実行（`mode` / `ask` / `deny`）
- `OMNI_ALLOW_SHELL` / `OMNI_SHELL_DENY`: コマンド実行許可と常時拒否パターン
- `OMNI_ALLOW_NETWORK`: エージェントおよびコンパイラのネットワーク接続許可
- `OMNI_ALLOW_TERMINAL`: 永続マルチタブ端末および 0 トークン・スクリプトランナーの許可（既定 `false`）
- `OMNI_ALLOW_FILE_EDIT`: Docs でのファイル編集・アップロード・削除・Git 操作・注釈/手書き保存の許可（既定 `false`）
- `OMNI_ALLOW_COMPILE`: Typst・LaTeX コンパイルの許可（既定 `true`）
- `OMNI_ALLOW_NATIVE_SESSION_CHANGES`: Codex / Claude Code のセッション改名・分岐・削除・圧縮の許可（既定 `true`）
- `OMNI_RUN_MAX_SECONDS` / `OMNI_RUN_MAX_TOKENS`: 1回の返答（Run）の最大実行秒数・最大トークン数上限（既定 `0`＝無制限）
- `OMNI_LOOP_MAX_ATTEMPTS` / `OMNI_WORKFLOW_MAX_PARALLEL`: Verify-Fix ループの最大試行回数上限（既定 `5`）と並列ワークフローの同時 Worktree 上限（既定 `3`）

※ `.env` などの秘密情報・鍵ファイル・`.git` 内・アプリデータは `auto` 以外では常に確認され、Docs からは閲覧・編集・検索・削除できません。

---

## 使い方

1. **プロジェクトを選ぶ**: 「新しいタブ」（`Alt+N`）を開くと、ブラウザの検索のようにプロジェクトとチャットの一覧が出ます。プロジェクトを選ぶと、その中の画面を選べます。
2. **目的に合う画面を開く**

   | 画面 | 使うとき |
   |---|---|
   | チャット | 相談する・作業を 1 つずつ頼む |
   | グラフ | 計画・実装・チェックを自動で進める、複数の作業を並列で任せる |
   | ファイル | 文書・コード・PDF を開いて編集する |
   | 変更 | 差分を確かめてコミットする |
   | 端末 / コマンド | シェルを使う / テストなど決まったコマンドを実行する |

   画面の右上のボタンで、同じプロジェクトの別の画面へ移れます。`Ctrl`/`⌘` を押しながら（または中央ボタンで）選ぶと、新しいタブに開きます。
3. **並べる**: タブを画面の端へドラッグするか、右上の分割ボタン（右 `Alt+S`・下 `Alt+Shift+S`）で並べます（最大 4 つ）。境界はドラッグまたは矢印キーで動かせます。
4. **整理する**: 左下の `+` でスペースを追加し、名前と色を付けられます。タブは `…`（または右クリック）から改名・別スペースへの移動ができ（名前はダブルクリックでも変更でき、空にすると自動の名前に戻ります）、ドラッグで並べ替えられます。別のプロジェクトのタブも同じスペースに入れられます。

- **移動のキー**: `⌘K` / `Ctrl+K`（検索）、`Alt+1`〜`9`（タブ）、`Alt+N`（新しいタブ）、`Alt+W`（閉じる）。ブラウザの「戻る」「進む」も使えます。
- **判断待ち**: エージェントの承認やグラフの判断が必要になると、左上の「判断待ち」と該当タブに印が出ます。
- **保存していない変更**: タブを閉じるときや別のファイルへ移るときは、破棄してよいかを確認します。
- **スマホ**: 「タブ」でスペースとタブの一覧、左右スワイプで隣のタブへ移ります。画面の分割は PC の幅だけです。
- **会話のスクロール**: 末尾付近では生成中の返答に合わせて自動でスクロールします。過去の部分を読んでいるときは、その位置を保ちます。

---

## 機能ガイド

### AI・会話

- **操作と継続**: PC は Enter で送信（変換中は送信しない）・Shift+Enter で改行、タッチ端末は送信ボタンで送信します。応答中も追加指示を送れ、画面を閉じてもサーバー上で処理が続きます。入力途中はブラウザに自動保存されます。
- **一時チャット**: CLI 側に履歴やメモリを残さないモードです（アプリ内の一覧には保存されます）。
- **音声入力**: メッセージ欄で**スペース長押し**（初期値 400ms、設定の「入力」で端末ごとに調整・試し打ち可）またはマイクボタンで音声入力できます（ブラウザの Web Speech API を使用。HTTPS/localhost 必須、日本語/English/中文/한국어対応）。
- **Web 検索**: Chat の Claude API・Claude Code・Codex で既定有効（`OMNI_CHAT_WEB_SEARCH=false` で無効化）。
- **画像生成（Codex）**: Chat/Code で Codex に画像生成を依頼すると、返答内に表示・保存できます。
- **計画モード＆バックグラウンドエージェント（Claude Code）**: Code で計画モードをオンにすると、変更前に計画を提示して毎回承認を求めます。バックグラウンドエージェントは完了まで最大 30 分待機します。
- **ファイル添付**: 1 回 10 個・合計 50 MiB まで（ドラッグ＆ドロップ・画像貼り付け対応）。Code では `.omni-attachments/` にコピーし `.git/info/exclude` へ自動除外します。
  - Claude API / OpenAI / OpenRouter / Chat の Claude Code: 画像・PDF・テキスト
  - Gemini / ローカル LLM / Chat の Codex・OpenCode・Antigravity: 画像・テキスト
  - Code のエージェント: すべての形式
- **引き継ぎ要約とコンテキスト圧縮**: 入力欄上の「コンテキスト」から、実行元をまたいで使える**共通要約**の作成・更新（直近 3 往復は原文保持）や、各実行元固有の圧縮を実行できます。
- **MCP ツール**: `OMNI_ALLOW_MCP=true`（ローカル stdio はさらに `OMNI_ALLOW_MCP_STDIO=true`）で設定画面から追加できます。環境変数・ヘッダーは暗号化保存され、ツール実行ごとに承認を確認します。

### 文書（Docs）

プロジェクトの「ファイル」で以下の作業を行えます（`Ctrl+S` / `⌘S` で保存、外部変更との衝突時は「読み込み直す／上書き保存」を確認）。

- **多言語コードエディタ**: Python / TypeScript / JavaScript / JSON / Shell / C / C++ / Java / Kotlin / Rust / Go / YAML / TOML / CSS / HTML / XML / SQL / Diff / Dockerfile / TeX / Markdown に対応。見出し・関数一覧の「目次」、選択範囲（またはカーソル前後 ±40 行）だけを横のチャットへ渡す「AIに聞く」ボタンを備えています。
- **PDF ビューア＆非破壊注釈**: ページ番号移動・ズーム（50%〜250%）・90°回転・目次（Outline）・PDF 内テキスト検索に対応。蛍光ペン／ペン／消しゴムの注釈は元 PDF を書き換えずに隣接する `<ファイル名>.pdf.annot.json` へ保存します。「N頁をAIへ」ボタンで表示中 1 ページのみテキスト抽出（スキャン PDF は 1 ページ PNG 化）して横のチャットへ渡せます。
- **手書きノート（`.ink.svg`）**: ファイル一覧のペンアイコンから作成できます。Pointer Events による筆圧対応ベクター描画、タッチ無視の「ペン専用」モード（パームリジェクション）、ペン／蛍光ペン／消しゴム、5 色・太さ・方眼／罫線／無地、Undo/Redo、複数ページ、ズームに対応。Git 管理しやすい純粋な SVG として保存され、「手書きをAIへ」から Typst / Markdown への清書を 1 クリックで依頼できます。
- **Markdown・Obsidian ノート**: `[[ノート]]` / `![[埋め込み]]`、補完、callout、KaTeX 数式、Mermaid 図、ノート検索、バックリンクに対応（`.obsidian` プラグインや Dataview は対象外）。
- **画像・SVG**: PNG / JPEG / GIF / WebP / AVIF / BMP / ICO（32 MiB まで）および SVG のライブプレビュー（スクリプト実行はサンドボックスで禁止）。
- **Typst・LaTeX コンパイル**: `.typ` / `.tex` を保存時に自動コンパイルして横に PDF と行番号つき診断を表示します（Linux Landlock + seccomp 隔離、入力 128 MiB / PDF 64 MiB / メモリ 2 GiB / 120 秒上限）。
- **スライドと発表**: `marp: true` の Markdown・PDF・生成 PDF から発表者ビュー（現在/次スライド・ノート・タイマー・投影ウィンドウ双方向同期・暗転 `B`・全画面 `F`）を開けます。投影用の画面側からもキーボード（矢印・Space・PageUp/Down）・ボタン・スワイプでページ遷移できます。発表者ノートは、Marp Markdown では `<!-- ノート -->`、PDF / Typst / LaTeX では隣接する `<ファイル名>.notes.md` に `---` 区切りで記述します。

### ファイル管理・Git・永続シェル・0トークン自動化

- **ファイル管理**: ファイル／フォルダの作成・改名・移動・複製・削除（中身があるフォルダは件数とサイズを確認後に削除）、ドラッグ＆ドロップ／ボタンでのアップロード（最大 64 MiB）、ダウンロード、ドットファイル表示切替、プロジェクト全体の 0 トークン横断検索（Git リポジトリは `git grep`、非 Git は安全走査）に対応します。
- **Git 管理（デフォルト化）**:
  - 新規フォルダ作成時は `git init` と `.gitignore` が既定でオンです。
  - 「変更」で差分を見ながら、未管理フォルダの「Git 管理を開始（`.gitignore`＋初回コミット）」、ステージ／ステージ解除、コミット、未コミット変更の戻し、直近コミット履歴の確認ができます。
- **作業コピー（git worktree）**: 元のフォルダと分けて作業するためのフォルダとブランチです。グラフが必要に応じて作るほか、「グラフ」の「作業コピーを作る」でも作れます。差分の確認・コミット・元のフォルダへの取り込み・削除も「グラフ」から行えます（`OMNI_OUTSIDE_WRITE=deny` のときは作れません）。Git で無視している `AGENTS.md` / `CLAUDE.md` / `CLAUDE.local.md` は作業コピーへ自動コピーされます。
- **永続端末**: 「端末」で複数のシェルを作成・切替できます。画面を切り替えてもサーバー側 PTY と直近 64 KiB のスクロールバックを維持し、シェル名の横の `×` で終了します（最大 8 本、`OMNI_ALLOW_TERMINAL` 無効化やサーバー停止時はプロセスグループごと確実に回収。リバースプロキシの WebSocket 転送が必要）。
- **0トークン・スクリプトランナー**: 「コマンド」で、`scripts/`・`tools/`・`Makefile`・`package.json` のスクリプト自動検出と、サーバー共通の保存コマンドを **LLM トークンを一切使わず**実行できます（`OMNI_ALLOW_TERMINAL` ＋ `OMNI_SHELL_DENY` 適用）。失敗時はエラー抜粋だけを 1 クリックで横のチャットへ渡せます。
- **グラフ（自動で進める作業）**: 「グラフ」で進め方・頼むこと・モデル・チェックに使うコマンドを選んで始めます。図のステップを押すと内容を見られ、「あなた」のステップでは止まって判断を待ちます。進め方は 3 つです。
  - **実装して自動チェック**: プロジェクトの検証コマンド（0 トークン）を自動実行し、失敗時のみエラー抜粋を再投入して修正を繰り返します（同一状態・同一エラー反復時はサーキットブレーカーで自動停止）。
  - **計画 → 実装 → レビュー**: 計画作成 → あなたの承認（左上の「判断待ち」と連動）→ 作業コピー → 実装と自動チェック → 別モデル・別コンテキストによる差分レビュー（要修正なら自動差戻し）→ 最終承認までをチェックポイント永続化付きで実行します。
  - **並列で分担**: 互いに関係のない作業を、同時上限（`OMNI_WORKFLOW_MAX_PARALLEL`）付きでそれぞれの作業コピーで並列に進め、変更ファイルの競合候補を集約して承認を求めます。
  - チェックポイントは SQLite に保存されるため、サーバー再起動や承認待ちの後も途中から再開でき、完了済みノードの副作用（Worktree 作成など）を二重実行しません。

### サーバー共有ログと省トークン運用

- **サーバー共有ログ（`data/shared-log.jsonl`）**: 通常会話の AI 実行・スクリプト実行・Git 操作が自動で記録され、[scripts/omni-helper.py](scripts/omni-helper.py) や `/api/shared-log` から「学び／判断／メモ」の追記・検索・省トークン要約の取得ができます。
- **エージェント向け 0 トークン CLI ヘルパー（[scripts/omni-helper.py](scripts/omni-helper.py)）**:
  ```sh
  python3 scripts/omni-helper.py pdf-page path/to/doc.pdf 3 3          # 対象ページだけテキスト抽出
  python3 scripts/omni-helper.py pdf-page path/to/doc.pdf 3 3 --png out # 対象ページだけPNG化
  python3 scripts/omni-helper.py contact-sheet sheet.svg a.png b.png    # 複数画像を1枚のSVGシートに結合
  python3 scripts/omni-helper.py tail-errors build.log                  # エラー周辺と末尾だけ抽出
  python3 scripts/omni-helper.py log-read --project app --max-chars 1500
  python3 scripts/omni-helper.py log-add --kind lesson --title "..." --summary "..."
  ```

---

## 運用

### 常駐（systemd ユーザーサービス）

[deploy/systemd/omni-llm-workspace.service](deploy/systemd/omni-llm-workspace.service) の `WorkingDirectory` と `ExecStart` を環境に合わせて設定し、有効化します。

```sh
mkdir -p ~/.config/systemd/user
cp deploy/systemd/omni-llm-workspace.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omni-llm-workspace
```

### 更新と再起動

実行中の返答や端末セッションを終えてから更新してください。

```sh
git pull --ff-only
uv sync --locked
(cd web && npm ci && npm run build)
systemctl --user restart omni-llm-workspace
```

※ Node.js を `~/.local/opt/node-v*/bin` に置いている場合は、ビルド前に `export PATH="$HOME/.local/opt/node-v*/bin:$PATH"` を付けてください。

### CLI の自動更新（新しいモデルを選べるようにする）

モデル一覧は各 CLI（`claude`・`codex`・`agy`）から取得するため、CLI を更新すると新しいモデルが選べるようになります。[deploy/systemd/omni-cli-update.timer](deploy/systemd/omni-cli-update.timer) を有効にすると、毎日 `claude update`・`codex update`・`agy update` を実行します（入っていない CLI は飛ばします）。

```sh
cp deploy/systemd/omni-cli-update.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omni-cli-update.timer
```

Claude Code と agy の更新は次の返答から使われ、モデル一覧には 10 分以内に（画面で一覧を更新すればすぐに）反映されます。Codex は常駐プロセスを使い続けるため、サーバーを再起動してから反映されます。ログは `journalctl --user -u omni-cli-update` で確認できます。

### バックアップ

サーバーを停止してから `.env` と `OMNI_DATA_DIR`（既定 `./data`）を丸ごと保存してください。会話・添付ファイル・共有ログ・パスキー・画面設定・MCP 認証情報・`secret.key` が含まれます（`OMNI_SECRET` / `secret.key` が変わると MCP 認証情報を復号できません）。プロジェクトと CLI 側の履歴は別途バックアップしてください。

### 困ったとき

| 症状 | 確認すること |
|---|---|
| サーバーに接続できない | 稼働状態と URL を確認し、画面の「再接続」を押す。`curl http://127.0.0.1:8300/api/health` で疎通確認 |
| 更新後に「反映待ち」が出る／新操作が失敗する | `web` の再ビルドと `systemctl --user restart omni-llm-workspace` を行い、ブラウザを再読み込み |
| 実行元・モデル・使用率が出ない | 設定の「アカウント・CLI」と `.env` を確認し、一覧の更新ボタンを押す。CLI ログインはサーバー実行ユーザーで行う |
| パスキーを登録できない | アドレスバーの URL と `OMNI_PUBLIC_URLS` の一致を確認。リンク期限切れなら再発行 |
| 端末・スクリプト実行が開かない | `.env` の `OMNI_ALLOW_TERMINAL=true`、設定画面の権限、リバースプロキシの WebSocket 転送を確認 |
| MCP が使えない | 設定画面で接続確認を実行し、許可設定・コマンド/URL・認証情報を確認 |

ログ確認: `journalctl --user -u omni-llm-workspace -n 100 --no-pager`

---

## 開発・テスト

### 開発サーバー

```sh
uv sync --locked
(cd web && npm ci)
uv run python -m omniws   # バックエンド（既定: 8300）
(cd web && npm run dev)   # 別ターミナル（/api と端末WSを8300へ転送）
```

### 検証コマンド（本番サーバーに影響しない隔離実行）

```sh
scripts/check        # pytest + TypeScript型検査 + Vite本番ビルド
scripts/check --ui   # 上記に加えて Playwright による PC/スマホ E2E・スクリーンショット検証
```

- テストデータ・仮想環境・ビルド出力はすべて一時フォルダと `~/.cache/omni-check/` に隔離され、稼働中サーバーの `.venv`・`web/dist`・`data/` には触れません。
- テストはすべて模擬の実行元・MCP サーバー・一時プロジェクトで行い、外部サービスへ課金接続しません。
- Docs の詳細ブラウザ回帰確認: `uvx --with playwright==1.56.0 python tests/browser_docs.py /tmp/omni-docs-ui`
- `scripts/check --hook` を Claude Code の Stop hook に設定すると、未検証の変更があるときだけ自動検査できます。

### コードの入口

設計の全体像・レイヤー境界・不変条件は [ARCHITECTURE.md](ARCHITECTURE.md) を参照してください。

- `omniws/api/`: HTTP / SSE / WebSocket API（`conversations.py`, `executors.py`, `projects.py`, `scripts.py`, `shared_log.py`, `terminals.py`, `workflows.py`, `spaces.py`, `settings.py` 等）
- `omniws/engine/`: 外部フレームワーク非依存のオーケストレーション基盤（`harness.py`: 検証契約・状態ハッシュ・予算、`loop.py`: Verify-Fix / チェックリストループ、`graph.py` / `presets.py`: 永続チェックポイント付き StateGraph と 3 種のプリセット）
- `omniws/workflows.py`: SQLite チェックポイントストア・実行ランタイム・SSE 管理
- `omniws/agents/`: CLI エージェント連携（`agy.py`, `claude.py`, `codex.py`, `opencode.py`, `policy.py`）
- `omniws/providers/`: API・ローカル LLM 連携
- `omniws/files.py` / `omniws/scripts_runner.py` / `omniws/shared_log.py`: ファイル/Git 操作・0トークン実行・サーバー共有ログ
- `web/src/spaces.ts`: スペース・タブ・分割配置のデータと操作（画面に依存しない関数）、`web/src/useSpaces.ts`: その保存と端末間の同期（`/api/spaces`）
- `web/src/components/`: 画面コンポーネント（`Workspace.tsx`: 全体とタブ操作、`Sidebar.tsx`, `Pane.tsx`, `Finder.tsx`: 検索とプロジェクト、`ChatView.tsx`, `GraphView.tsx`, `DocsView.tsx`, `GitPanel.tsx`, `ScriptsPanel.tsx`, `TerminalPanel.tsx` 等）

## ライセンス

MIT
