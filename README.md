<div align="center">

<img src="assets/banner.webp" alt="OmniLLMWorkspace — すべての AI と、すべての作業を、ひとつの画面に。" width="100%">

<br>

<img src="https://img.shields.io/badge/Python_3.12%2B-4f46e5?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
<img src="https://img.shields.io/badge/FastAPI-0f766e?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
<img src="https://img.shields.io/badge/React_19-0369a1?style=flat-square&logo=react&logoColor=white" alt="React 19">
<img src="https://img.shields.io/badge/SQLite-334155?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite">
<img src="https://img.shields.io/badge/license-MIT-7c3aed?style=flat-square" alt="MIT License">

[**クイックスタート**](#クイックスタート) · [**見る**](#見る) · [**セットアップ**](#セットアップ) · [**設定**](#設定) · [**機能の詳細**](#機能の詳細) · [**運用**](#運用) · [**開発**](#開発テスト)

</div>

<br>

自分のサーバーで動かす、利用者 1 人のための AI ワークスペースです。Claude・Codex・Gemini・ローカル LLM と、コード・文書・端末・Git を、ブラウザのようなタブと分割画面で並べて使えます。PC でもスマホでも、続きから。

<img src="assets/screenshots/hero.webp" alt="「大学」スペースに授業ごとのフォルダが並び、線形代数のチャットを開いた画面" width="100%">

| | |
|---|---|
| **どの AI でも** | API・サブスクリプションの CLI・ローカル LLM を、同じ画面で切り替え。内容と費用から自動で選ぶこともできる |
| **並べて使う** | スペースとタブ、最大 4 分割、全画面。閉じたタブも、分割も、元に戻せる |
| **任せて、要所で決める** | 計画 → 実装 → 自動チェック → レビューを図で追い、承認の所だけ判断 |
| **文書まで一か所で** | Markdown・Typst・LaTeX・PDF・手書き・スライド |
| **手元に置く** | データは自分のサーバーに保存。パスキー認証と、`.env` を上限にした権限 |

## クイックスタート

[uv](https://docs.astral.sh/uv/)・Python 3.12 以降・Node.js 22 以降を入れた Linux / macOS で、まず同じ PC のブラウザから使い始める手順です。

**1. 入れる**

```sh
git clone https://github.com/ir0m/omni-llm-workspace.git
cd omni-llm-workspace
cp .env.example .env
uv sync --locked
(cd web && npm ci && npm run build)
```

**2. `.env` に書く** — 開く URL と、使う AI をどれか 1 つ。

```ini
OMNI_PUBLIC_URLS=http://localhost:8300
ANTHROPIC_API_KEY=...
```

| 使う AI | 必要なもの |
|---|---|
| API | `ANTHROPIC_API_KEY`・`OPENAI_API_KEY`・`GEMINI_API_KEY`・`OPENROUTER_API_KEY` のどれか |
| ChatGPT のサブスクリプション | Codex CLI で `codex login`（`.env` への記入は不要） |
| ローカル LLM | `OLLAMA_BASE_URL=http://localhost:11434` など |

**3. 始める** — 登録リンクを発行してから、サーバーを起動。

```sh
uv run python -m omniws passkey-link
uv run python -m omniws
```

表示されたリンク（15 分・1 回限り）をブラウザで開き、パスキーを登録すれば使えます。

> [!NOTE]
> ファイルの編集と端末は、初期設定ではオフです。使うときは `.env` で `OMNI_ALLOW_FILE_EDIT=true`・`OMNI_ALLOW_TERMINAL=true` にします。

スマホや別の PC から → [ほかの端末から開く](#ほかの端末から開く)　/　Claude などのサブスクリプション → [サブスクリプション CLI](#サブスクリプション-cli)　/　常駐させる → [運用](#運用)

## 見る

<sub>大学の授業と個人開発を例にした、デモ用のデータとモデルで撮影しています。</sub>

### 並べて進める

<img src="assets/screenshots/split.webp" alt="時間割アプリのチャット、コード、テストの結果を 3 つに分割して並べた画面" width="100%">

**分割** — AI に相談しながらコードを読み、その場でテストを走らせる。分割した配置はタブ一覧にも出て、そこから組み替えられます。

### 読む・書く

<table>
<tr>
<td width="50%" valign="top">

<img src="assets/screenshots/pdf.webp" alt="蛍光ペンを引いた講義スライドの PDF と、その内容を質問したチャットを並べた画面" width="100%">

<b>PDF を読みながら質問</b><br>講義スライドに線を引き、開いているページをそのまま AI へ。

</td>
<td width="50%" valign="top">

<img src="assets/screenshots/typst.webp" alt="物理学実験レポートの Typst 原稿と、コンパイルした PDF を並べた画面" width="100%">

<b>Typst / LaTeX でレポート</b><br>保存するたびにコンパイルし、PDF と行番号つきの診断を横に表示。

</td>
</tr>
</table>

### まとめる

<img src="assets/screenshots/folders.webp" alt="授業ごとのフォルダ、タブのメニュー、分割の配置を表示した 3 つのタブ一覧" width="100%">

**スペースとフォルダ** — 大学と個人開発はスペースで、授業やアプリはフォルダで分ける。ドラッグで並べ替えられます。

### どこからでも

<img src="assets/screenshots/mobile.webp" alt="スマホでチャット、講義スライド、タブの一覧を表示した 3 つの画面" width="100%">

**スマホ** — 同じスペースとタブを、通学中でも片手で。

## しくみ

```mermaid
flowchart LR
  B["ブラウザ<br/>PC・スマホ"] -- "HTTPS / SSE / WebSocket" --> S["OmniLLMWorkspace<br/>FastAPI"]
  S --> E["グラフエンジン<br/>検証・承認・再開"]
  S --> A["エージェント CLI<br/>Claude Code・Codex<br/>Antigravity・OpenCode"]
  S --> P["API・ローカル LLM<br/>Anthropic・OpenAI・Gemini<br/>OpenRouter・Ollama"]
  E --> A
  E --> P
  S --> D[("SQLite")]
  S --> F["プロジェクト<br/>ファイル・Git・端末"]
  A --> F
```

## セットアップ

### 必要なもの

- Linux または macOS（Typst/LaTeX の隔離コンパイルは Linux Landlock ABI 3 以降＋`libseccomp.so.2`）
- Python 3.12 以降と [uv](https://docs.astral.sh/uv/)
- Node.js 22 以降（画面のビルドに使用）
- 必要に応じて:
  - エージェント CLI: [Codex](https://github.com/openai/codex)、[OpenCode](https://opencode.ai/)、Antigravity CLI（`agy`）、Claude Code（`claude`。無ければ Agent SDK 同梱の CLI で動作）。
  - 補助 CLI: `git`、`pdftotext` / `pdftoppm`（PDF 1ページ抽出用）、`typst` / `tectonic`（文書コンパイル用）
  - 各社の API キー、またはローカル LLM サーバー

### ほかの端末から開く

既定では `127.0.0.1:8300` で待ち受けます。外部へ直接公開せず、[Tailscale Serve](https://tailscale.com/kb/1312/serve) などの HTTPS リバースプロキシ経由で開いてください。

その URL を `.env` の `OMNI_PUBLIC_URLS` に設定し（カンマ区切りで複数可）、サーバーを再起動してから、登録リンクを発行します。

```sh
uv run python -m omniws passkey-link
```

URL ごとに表示されるリンクのうち、その端末で使うものを開いてパスキーを作成します。以後は設定（歯車）メニューの「パスキー」から追加・削除できます。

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
- `OMNI_RUN_MAX_COST_USD`: 1回の返答・コンテキストの要約、またはグラフ全体で使う API の費用の上限（ドル、既定 `0`＝無制限）
- `OMNI_OPENROUTER_MAX_PRICE`: OpenRouter に払う単価の上限（`入力,出力`、100 万トークンあたりのドル）。提供元を選ぶ順番は `OMNI_OPENROUTER_SORT`（`price` / `throughput` / `latency`）
- `OMNI_LOOP_MAX_ATTEMPTS` / `OMNI_WORKFLOW_MAX_PARALLEL`: Verify-Fix ループの最大試行回数上限（既定 `5`）と並列ワークフローの同時 Worktree 上限（既定 `3`）

※ `.env` などの秘密情報・鍵ファイル・`.git` 内・アプリデータは `auto` 以外では常に確認され、Docs からは閲覧・編集・検索・削除できません。

## 機能の詳細

<details>
<summary><b>画面・タブ・分割</b></summary>

- **配置**: 別のプロジェクトのタブも同じスペースに入れられ、配置はサーバーに保存して端末間で同期します。画面の分割は PC の幅で最大 4 つです。分割中はタブ一覧の上にも同じ配置が出て、そこから分割・入れ替え・解除ができます。
- **整理**: タブは名前つきのフォルダにまとめられ、フォルダ・タブ・スペースの順番はドラッグで変えられます。フォルダの開閉は端末ごとに記憶します。
- **元に戻す**: タブを閉じる・分割・移動は、直近 30 回まで取り消せます。タブごとに「戻る」「進む」の履歴を持ちます（どちらも画面を読み込み直すと消えます）。
- **全画面**: 1 つの画面だけをウィンドウと画面全体に広げます。
- **未保存の変更**: タブを閉じる・別のファイルへ移るときは、破棄してよいかを確認します。

</details>

<details>
<summary><b>AI・会話</b></summary>

- **継続**: 応答中も追加指示を送れ、画面を閉じてもサーバー上で処理が続きます。入力途中はブラウザに自動保存されます。
- **スマホの表示**: 入力欄のまわりのボタン・設定・トークン使用量は、まとめて隠せます（端末ごとに記憶）。隠している間も、使用率が 90% 以上になるとボタンの色で知らせます。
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

</details>

<details>
<summary><b>自動ルーティングと費用</b></summary>

実行元で「自動ルーティング」を選ぶと、使えるモデルの中から内容に合うものを選びます。選ぶのはこのサーバーの中のルールで、選ぶために内容を外部へ送ることはありません。選んだモデルと理由は、返答の上に表示します。

- **方針**: 実行元の横で選びます。既定は設定の「ルーティング・費用」で変えられます。
  - **バランス**: 内容の難しさ（軽量・標準・高性能）に合わせます。
  - **コスト最小**: 1 段軽いモデルとローカル LLM を優先します。
  - **品質優先**: 1 段強いモデルを選びます。
  - **サブスク優先**: 残量のあるサブスクから使い、少なくなったら（使用率 85% 以上）API に切り替えます。
- **モデルの指定**: 難しさごとに使うモデルを決められます。単価の分からない API のモデル・無料モデル・`openrouter/auto` は、ここか実行元で指定したときだけ使います。
- **会話の途中**: 同じ会話では、なるべく同じモデルを続けます（履歴の読み直しで費用が増えるため）。明らかに難しくなったときだけ強いモデルに替え、Code では残量があるかぎり替えません。
- **使えないとき**: 混雑や利用上限で応答せず、返答がまだ始まっていなければ、次の候補で続けます（Chat・Code・コンテキストの要約・グラフ）。サブスクの CLI が上限に達したときは、API に切り替わって費用がかかることがあります。CLI から取り込んだセッションの続きは切り替えません。もう一度送ると、混雑・上限・認証などで失敗したモデルを避けて選び直します。
- **MCP ツール**: 会話で MCP を使うときは、ツールに対応したモデルだけから選びます。1つもなければ送信せずに知らせます。
- **グラフ**: 段階ごとに選びます（調査は軽いモデル、計画とまとめは強いモデル）。実装は標準までのモデルで始め、チェックに失敗したら強いモデルに上げます。実地確認とレビューには、実装とは別のモデルを使います（ほかに使えるモデルがなければ始められません）。どのモデルが答えるか決まっていない `openrouter/auto` などは、実装にも確認にも使いません。
- **費用の表示**: サービスが返した額、または公開されている単価からの概算（「約」と表示）です。サブスク・ローカル LLM・単価の分からないモデルは含みません。単価の表は [omniws/pricing.py](omniws/pricing.py) にあり、自動では更新しません。
- **費用の上限**: 1 回の返答、コンテキストの要約、またはグラフ全体の費用が上限を超えると止めます。費用は応答の区切りで分かるため、上限を少し超えることがあります。
- **OpenRouter**: 別のモデルが答えたときは、そのモデルを記録し、続きも同じモデルに送ります。提供元の順番と単価の上限を指定できます。Chat とグラフの読み取りの段階に効き、OpenCode を通す Code には効きません。

</details>

<details>
<summary><b>文書（Docs）</b></summary>

読み込んだ後にファイルが外部で変わっていた場合は、保存前に「読み込み直す／上書き保存」を確認します。

- **多言語コードエディタ**: Python / TypeScript / JavaScript / JSON / Shell / C / C++ / Java / Kotlin / Rust / Go / YAML / TOML / CSS / HTML / XML / SQL / Diff / Dockerfile / TeX / Markdown に対応。見出し・関数一覧の「目次」、選択範囲（またはカーソル前後 ±40 行）だけを横のチャットへ渡す「AIに聞く」ボタンを備えています。
- **PDF ビューア＆非破壊注釈**: ページ番号移動・ズーム（幅を基準に 50%〜400%）・90°回転・目次（Outline）・PDF 内テキスト検索に対応。蛍光ペン／ペン／消しゴムの注釈は元 PDF を書き換えずに隣接する `<ファイル名>.pdf.annot.json` へ保存します。「N頁をAIへ」ボタンで表示中 1 ページのみテキスト抽出（スキャン PDF は 1 ページ PNG 化）して横のチャットへ渡せます。
- **手書きノート（`.ink.svg`）**: Pointer Events による筆圧対応ベクター描画、タッチ無視の「ペン専用」モード（パームリジェクション）、ペン／蛍光ペン／消しゴム、5 色・太さ・方眼／罫線／無地、Undo/Redo、複数ページ、ズームに対応。Git 管理しやすい純粋な SVG として保存され、「手書きをAIへ」から Typst / Markdown への清書を 1 クリックで依頼できます。
- **Markdown・Obsidian ノート**: `[[ノート]]` / `![[埋め込み]]`、補完、callout、KaTeX 数式、Mermaid 図、ノート検索、バックリンクに対応（`.obsidian` プラグインや Dataview は対象外）。
- **画像・SVG**: PNG / JPEG / GIF / WebP / AVIF / BMP / ICO（32 MiB まで）および SVG のライブプレビュー（スクリプト実行はサンドボックスで禁止）。
- **Typst・LaTeX コンパイル**: `.typ` / `.tex` を保存時に自動コンパイルして横に PDF と行番号つき診断を表示します（Linux Landlock + seccomp 隔離、入力 128 MiB / PDF 64 MiB / メモリ 2 GiB / 120 秒上限）。
- **スライドと発表**: `marp: true` の Markdown・PDF・生成 PDF から発表者ビュー（現在/次スライド・ノート・タイマー・投影ウィンドウ双方向同期・暗転 `B`・全画面 `F`）を開けます。投影用の画面側からもキーボード（矢印・Space・PageUp/Down）・ボタン・スワイプでページ遷移できます。発表者ノートは、Marp Markdown では `<!-- ノート -->`、PDF / Typst / LaTeX では隣接する `<ファイル名>.notes.md` に `---` 区切りで記述します。

</details>

<details>
<summary><b>ファイル管理・Git・永続シェル・0トークン自動化</b></summary>

- **ファイル管理**: ファイル／フォルダの作成・改名・移動・複製・削除（中身があるフォルダは件数とサイズを確認後に削除）、複数選択してまとめて移動・削除、ドラッグでフォルダへ移動、移動と改名の取り消し（削除は取り消せません）、ドラッグ＆ドロップ／ボタンでのアップロード（最大 64 MiB）、ダウンロード、ドットファイル表示切替、開いたフォルダの記憶、プロジェクト全体の 0 トークン横断検索（Git リポジトリは `git grep`、非 Git は安全走査）に対応します。
- **Git 管理（デフォルト化）**:
  - 新規フォルダ作成時は `git init` と `.gitignore` が既定でオンです。
  - 「変更」で差分を見ながら、未管理フォルダの「Git 管理を開始（`.gitignore`＋初回コミット）」、ステージ／ステージ解除、コミット、未コミット変更の戻し、直近コミット履歴の確認ができます。
- **作業コピー（git worktree）**: 元のフォルダと分けて作業するためのフォルダとブランチです。グラフの「くわしい設定」で選んだときだけ作り、差分の確認・コミット・元のフォルダへの取り込み・削除まで行えます（`OMNI_OUTSIDE_WRITE=deny` のときは作れません）。Git で無視している `AGENTS.md` / `CLAUDE.md` / `CLAUDE.local.md` は作業コピーへ自動コピーされます。
- **永続端末**: 「端末」で複数のシェルを作成・切替できます。画面を切り替えてもサーバー側 PTY と直近 64 KiB のスクロールバックを維持し、シェル名の横の `×` で終了します（最大 8 本、`OMNI_ALLOW_TERMINAL` 無効化やサーバー停止時はプロセスグループごと確実に回収。リバースプロキシの WebSocket 転送が必要）。
- **0トークン・スクリプトランナー**: 「コマンド」で、`scripts/`・`tools/`・`Makefile`・`package.json` のスクリプト自動検出と、サーバー共通の保存コマンドを **LLM トークンを一切使わず**実行できます（`OMNI_ALLOW_TERMINAL` ＋ `OMNI_SHELL_DENY` 適用）。失敗時はエラー抜粋だけを 1 クリックで横のチャットへ渡せます。
- **グラフ（自動で進める作業）**: 進め方は 4 つです。
  - **実装して自動チェック**: プロジェクトの検証コマンド（0 トークン）を自動実行し、失敗時のみエラー抜粋を再投入して修正を繰り返します（同一状態・同一エラー反復時はサーキットブレーカーで自動停止）。
  - **計画 → 実装 → レビュー**: 計画作成 → あなたの承認（左上の「判断待ち」と連動）→ 実装と自動チェック → 実地確認 → 別モデル・別コンテキストによる差分レビュー（目標と計画・正しさ・安全・テストの基準ごとに合否と根拠を出し、1つでも要修正なら自動差戻し）→ 最終承認 → コミットまでをチェックポイント永続化付きで実行します。最終確認では、差分の行ごとに付けたコメントをまとめて、修正の指示として実装へ戻せます。
    - 実地確認では、別のモデルがコマンドで実際に動かし、異常な入力や操作の繰り返しも試します。問題があれば実装へ戻します。ファイルの編集はできず、コマンドは実行の権限に従います。1つもコマンドを実行していないときや、確認中にファイルが変わったときは合格にしません。変更ファイルに近い `.claude/skills/verify/SKILL.md`（Git 管理下）があれば、確認手順としてモデルに渡します。使わない設定にもできます。
    - レビューには、プロジェクトにある基準のファイル（例: `docs/REVIEW.md`）を足せます。正しさ・安全性・テストを別々のレビューに分けることもできます。
  - **複数の作業を実装**: 作業を1つずつ順番に進め、まとめて承認を求めます。失敗した作業があれば、残りは始めません。作業コピーを使うと、同時上限（`OMNI_WORKFLOW_MAX_PARALLEL`）付きで並列に進め、変更ファイルの競合候補も示します。
  - **分担して調査**: 問いを 3〜5 件に分け、並行で調べた要点と根拠を 1 つの報告にまとめます。常に読み取りだけで、ファイルの変更やコマンドの実行はしません。調べられなかった項目は報告に明記します。
  - **作業する場所**: プロジェクトのフォルダで直接進め、別のフォルダは作りません。同じフォルダで2つのグラフは同時に作業できません（計画の承認待ちと「分担して調査」を除く）。
  - **コミット**: 最終確認の承認後（「実装して自動チェック」ではチェックの合格後）に、グラフが変えたファイルだけを現在のブランチにコミットします。始める前から変更のあったファイルと秘密のファイルは含めず、ほかのステージ済みの変更もそのまま残します。作業中に人やほかのチャットが変えたファイルは区別できず、含まれます。メッセージは実装した AI が書きます。`git push` はしません。使わない設定にもできます。
  - **作業コピーの巻き戻し**: 作業コピーを使うときは、AI が作業コピーで動くたびに、その直前のファイルとコミットの位置を保存し、あとからその状態へ戻せます。戻す直前の状態も保存するので、取り消せます。戻したあとは、それまでの確認結果では自動承認しません。保存先はリポジトリ内の非公開の参照（`refs/omni/checkpoints/`）で、通常の `git push` では送られません。Git で無視しているファイルと未追跡の秘密のファイルは、保存も変更もしません。未追跡のファイルが合計 200 MB を超えるときは保存しません。
  - **権限**: 「すべて確認」「編集は自動」「全自動」から、始めるときにも実行中にも選べます（上限は `OMNI_APPROVAL_MAX`）。操作ごとの扱い（自動・確認・拒否）が一覧で見え、確認なしで許可するコマンドは実行ごとに追加・取り消しできます。確認が必要な操作では止まって「判断待ち」に出ます。計画とレビューは常に読み取りだけです（`.env`・鍵・`.git` は対象外）。Claude Code は必要なファイルを自分で読み、ほかのモデルにはファイル一覧と、依頼や差分に関係するファイルの内容をアプリが渡します。読んだ内容は、その段階で選んだモデルの提供元に送られます。
  - **自動で承認**: 計画の承認と最終確認は、それぞれ自動にできます。最終確認が自動で通るのは、実地確認（使う場合）とレビューが合格で変更があるとき（並列では、すべて成功して変更ファイルが重ならないとき）だけです。作業コピーから元のフォルダへの取り込みは、自動では行いません。
  - **出力**: 各段階の AI への指示・思考・編集の差分・コマンドの出力・自動チェックの結果・権限の判断と、変更されたファイルの差分を、実行中も終了後も確認できます。実行中は、どのモデルが何をしているかと経過時間も表示します。
  - **通知**: 画面を見ていない間に、グラフが判断を待ったとき・完了したとき・失敗したときは、ブラウザの通知で知らせます（通知の許可と、HTTPS または localhost が必要です）。
  - **削除**: 実行の履歴と作業の記録、巻き戻し用に保存した状態を消せます（変更されたファイルと作業コピーは残ります）。作業コピーは、コミットしていない変更が残っていても、確認のうえで捨てて削除できます。
  - チェックポイントは SQLite に保存されるため、サーバー再起動や承認待ちの後も途中から再開でき、完了済みノードの副作用（Worktree 作成など）を二重実行しません。

</details>

<details>
<summary><b>サーバー共有ログと省トークン運用</b></summary>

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

</details>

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

サーバーを停止してから `.env` と `OMNI_DATA_DIR`（既定 `./data`）を丸ごと保存してください。会話・添付ファイル・共有ログ・パスキー・画面設定・グラフの作業記録（`workflow-output/`）・MCP 認証情報・`secret.key` が含まれます（`OMNI_SECRET` / `secret.key` が変わると MCP 認証情報を復号できません）。プロジェクトと CLI 側の履歴は別途バックアップしてください。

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
- `omniws/engine/`: 外部フレームワーク非依存のオーケストレーション基盤（`harness.py`: 検証契約・状態ハッシュ・予算、`loop.py`: Verify-Fix / チェックリストループ、`graph.py` / `presets.py`: 永続チェックポイント付き StateGraph とプリセット、`router.py`: 自動ルーティングの規則）
- `omniws/workflows.py`: SQLite チェックポイントストア・実行ランタイム・SSE 管理
- `omniws/agents/`: CLI エージェント連携（`agy.py`, `claude.py`, `codex.py`, `opencode.py`, `policy.py`）
- `omniws/providers/`: API・ローカル LLM 連携
- `omniws/routing.py` / `omniws/pricing.py`: 自動ルーティングの候補集め（使えるモデル・残量・設定）と、API の単価の表
- `omniws/files.py` / `omniws/scripts_runner.py` / `omniws/shared_log.py`: ファイル/Git 操作・0トークン実行・サーバー共有ログ
- `web/src/spaces.ts`: スペース・タブ・分割配置のデータと操作（画面に依存しない関数）、`web/src/useSpaces.ts`: その保存と端末間の同期（`/api/spaces`）、`web/src/journal.ts`: Management / Portfolio との連携 URL 生成・解析
- `web/src/components/`: 画面コンポーネント（`Workspace.tsx`: 全体とタブ操作、`Sidebar.tsx`, `Pane.tsx`, `Finder.tsx`: 検索とプロジェクト、`ChatView.tsx`, `GraphView.tsx`, `DocsView.tsx`, `GitPanel.tsx`, `ScriptsPanel.tsx`, `TerminalPanel.tsx` 等）

## ライセンス

MIT

### Blueprints・Management・Portfolio との連携

- **Blueprints（`core/dev-blueprints`）連携**:
  - プロジェクトルート配下の `core/dev-blueprints/irom-catalog.json`（旧配置 `irom-dev-template/irom-catalog.json` にもフォールバック）を読み込み、「新しいプロジェクト」から組織・テンプレート・テーマ（既定: 墨・完全白黒）を選んで作成できます。未配置時は従来の空フォルダ作成が使えます。
  - 読み取り専用 API（`GET /api/projects/blueprints`）で `prompts/`・`typst/` を参照し、**チャット入力欄からのプロンプトテンプレート挿入**と、**Docs での Typst テンプレート新規作成**（`report.typ`・`math-note.typ`・`slides.typ`）に対応しています。
- **Management 連携**:
  - Management のタスクやネタ帳（`mode=stock`）から「Workspace で作業」で開くと、グラフやチャットの指示欄へ内容が入ります（実行は手動）。
  - このタブで開始したグラフには「Management に作業リンクを記録」ボタンが表示され、宛先を確認して作業リンクや完了状態を戻せます（タブを閉じると戻り先の記憶は消えます）。
- **Portfolio 連携**:
  - チャットの返答から「Portfolio 下書き」で Portfolio 管理画面（`/admin#draft?...`）へ直接送って記事化できます。
- **デザイン・レイアウト**:
  - `irom-theme.css`（墨・完全白黒、ライト/ダーク対応）と `irom-ui.css` を採用しています。PC は左レール（既定 288px・リサイズ／折りたたみ可）でタブを選び、スマホは下部バーの「タブ」から切り替えます。共通の確認基準は [共通設計・テスト規約](docs/IROM.md) を参照してください。
