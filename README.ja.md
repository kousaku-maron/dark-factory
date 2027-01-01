# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

[![check](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml/badge.svg)](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)

**AI がチケットから PR を作り、検証して直す。人は届いた PR を見る。マージするのは、人か、リポジトリに設定した auto-merge。**

工場の中では、Orca のボットが、時刻が来るたびに自分のチケットと PR を見て、することがあれば AI の worker を起こします。人はラインの中で作業しません。のぞき窓から PR を調べ、ボットが聞いてきたことに答えます。

部品は1つずつ入れて使えます。入れた直後の Automation は、すべて止まっています。

## 流れ

![Notion、工場（Factory）、GitHub、人（You）の4つの枠。Notion のチケットから、工場の aerosmith が GitHub に PR を作る。moody-blues は PR を検証し、結果を記録（State）に書く。crazy-diamond は PR の CI の結果とコメントを読んで直し、PR に push する。記録があれば、それも読む。harvest はチケット・PR・issue を紐付けて、チケットの状態を管理する。issue は CI や人が立てる。工場は提案を Orca で人に出し、人はそこで回答する。人はチケットを見て、PR を VS Code の Review Desk で見る。PR を main にマージするのは、人か auto-merge。](./orca/assets/flow.svg)

実線は、流れが進むのに必要なものです。点線は、なくても流れが進むものです。人（You）がチケット（Tickets）と PR を見る（View）線と、crazy-diamond が記録（State）を読む線です。工場（Factory）の中の4つの Automation は、それぞれ決めた時刻に動きます。

- **提案（Proposal）と回答（Answer）。** 提案を出して回答を待つのは、aerosmith、crazy-diamond、harvest です。moody-blues は検証の結果を知らせるだけで、指摘については聞きません。人に聞くのは、検証できないときと、有効にしたコミットステータスを書けないときだけです。提案は、Orca の item に「Needs you」として届きます。回答がないと、その件は進みません。
- **マージ（You / auto-merge）。** 人と auto-merge のどちらがマージするかは、リポジトリの設定で決まります。auto-merge を設定していれば、条件を満たした PR を GitHub がマージします。Automation 自身はマージしません。aerosmith は、チケットの不具合と改善の PR を draft で開くので、マージの前に人が ready にします。[`repair`](./orca/automations/aerosmith/README.ja.md#ラベル) のタスクの PR と、GitHub から拾った issue の PR は、レビューできる状態（Ready）で開きます。auto-merge を設定していれば、Ready の PR はだれも読まないままマージされることがあります。
- **harvest の紐付けと状態管理（Links and tracks status）。** harvest は、チケット・PR・issue を紐付けて、チケットの状態を管理します。状態の食い違いは、[`fix_status`](./orca/automations/harvest/README.ja.md#設定) で `auto` にした原因のものだけ聞かずに直し、ほかは人に聞きます。
- **issue からの道。** issue は、CI や人が立てたものです（From CI or people）。harvest は、issue に合うチケットを探して紐付けます。チケットを新しく作るのは、そのための[フック](./orca/automations/harvest/README.ja.md#フック)を設定してあり、人がそう答えたときです。聞かずに作る設定もできます。aerosmith は、チケットに書かれた issue を拾います。`source: github` を設定すると、チケットの代わりに、[リポジトリの開いている issue](./orca/automations/aerosmith/README.ja.md#github-の-issue-を拾う) を直接拾います。
- **PR から読むもの（CI results / Comments）。** crazy-diamond は、CI の失敗、レビューやコメント、ベースブランチとのコンフリクトを読みます。それを直して、PR に push します。moody-blues も CI の結果を読みます。既定では、チェックがすべて通った PR だけを検証します。
- **moody-blues と crazy-diamond。** 2つは互いを呼ばず、片方だけでも動きます。moody-blues は、検証の結果を記録（State）に書きます。crazy-diamond がそれを読むのは、[`verifier_artifacts_dir`](./orca/automations/crazy-diamond/README.ja.md#設定) にそのフォルダを書いたときだけです。

詳しい流れの図は、[aerosmith](./orca/automations/aerosmith/README.ja.md#詳しい流れ)、[moody-blues](./orca/automations/moody-blues/README.ja.md#詳しい流れ)、[crazy-diamond](./orca/automations/crazy-diamond/README.ja.md#詳しい流れ)、[harvest](./orca/automations/harvest/README.ja.md#詳しい流れ) の README にあります。1回の実行と、検証と修正の繰り返しは、[Automation の動き方](./orca/README.ja.md#automation-の動き方)にあります。

## 部品

**作業ライン**: Orca のボットに入れる Automation です。

| 部品 | すること | 外に書くもの |
|---|---|---|
| [`aerosmith`](./orca/automations/aerosmith/README.ja.md) | 自分に割り当てられた Notion のチケットか、[GitHub の issue](./orca/automations/aerosmith/README.ja.md#github-の-issue-を拾う) から、PR を draft か Ready で作る | GitHub のブランチと PR、チケット本文への追記 |
| [`moody-blues`](./orca/automations/moody-blues/README.ja.md) | 自分の open な PR を別の AI に検証させ、結果を残す | 既定では何も書かない。設定すると、レポート（PR か [Notion](./orca/README.ja.md#notion-のレポート)）とコミットステータス |
| [`crazy-diamond`](./orca/automations/crazy-diamond/README.ja.md) | コンフリクト、CI の失敗、コメントを直して push する | PR と、その上に積んだ自分の PR のブランチ、返信の下書き、リアクション。設定するとコメント、レポート、コミットステータス |
| [`harvest`](./orca/automations/harvest/README.ja.md) | チケット・PR・issue を紐付けて、チケットの状態を管理する。状態の食い違いは、設定した原因のものだけ自動で直し、ほかは人に聞く | 許したときだけ、チケットのステータスとリンク |

**作業ラインをまとめて回すとき**: [`dark-factory`](./apps/dark-factory/README.ja.md) は、上の4つの Automation の仕事を、リポジトリごとの箱でまとめて渡すコマンドとサーバーです。次に始める仕事を選んで、担当のボットに渡します。Automation ではないので、ボットには入れません。新しい箱は止まった状態で始まり、その間は4つの Automation がこれまでどおり動きます。箱を動かす前に、同じ仕事が二重に始まらないよう、[4つの Automation を無効にします](./apps/dark-factory/README.ja.md#箱を切り替える)。ボットのチャットで [`/dark-factory:setup`](./plugins/README.ja.md#dark-factory-を使い始める) と打つと、ここまでを聞かれたことに答えながら進められます。

**のぞき窓と操作盤**: 人が PR を調べ、設定を変える道具です。

| 部品 | すること |
|---|---|
| [Review Desk](./apps/vscode-extension-review-desk/README.ja.md) | そのマシンに worktree がある自分の open な PR を並べ、VS Code で開いて調べ、AI に渡す直しのメモを書く。返信とマージは GitHub でする |
| [`mstack`](./plugins/README.ja.md) の `capture`、`pr-summary`、`add-pr-supplements` | 画面の証拠を撮る、自分の PR を状況つきで並べる、レビュアー向けの補足を書く |
| [`bot-config`](./orca/plugins/bot-config/README.ja.md) | worker のモデル（全ボット共通か、ボットごと）と、Automation の設定を、Orca の画面で直す |

**人が AI と作業するとき**: [`pstack-out-of-tree`](#pstack-out-of-tree) は、pstack の設定を置いていないリポジトリでも、pstack を使えるようにします。

**ほかの道具**: ラインとはつながっていません。

| 部品 | すること |
|---|---|
| [`sticky-fingers`](./orca/automations/sticky-fingers/README.ja.md) | 人の承認だけを待っている PR を1件につき1回だけ聞き、「マージする」と答えたコミットをマージする。`dark-factory` からだけ動く |
| [`hierophant-green`](./orca/automations/hierophant-green/README.ja.md) | 登録した Slack のスレッドに、期限まで自分の名前で答える。投稿の前に確認はない |
| [`bot-network`](./apps/bot-network/README.ja.md) | ベンダーの違う Bot が頼み事と返事をやり取りする、小さな Cloudflare Worker |
| [`mstack`](./plugins/README.ja.md) の `openai-image`、`nano-banana`、`x-read`、`add-formal-verification-oracle` | 画像を作る、X の投稿を読む、TLA+ のモデルをテストの判定役にする |

## 人が決めること

- **マージ。** auto-merge を設定していないリポジトリでは、人がマージします。PR をマージするコードがある Automation は sticky-fingers だけで、Orca の item で「マージする」と答えたコミットだけをマージします。aerosmith、moody-blues、crazy-diamond の worker には、マージを指示で禁じています。ただし、指示は機械の鍵ではありません。確実に止めるには、GitHub の ruleset を使います。
- **draft を ready にすること。** aerosmith が draft で開いた PR は、人が ready にします。`repair` のタスクの PR と、GitHub から拾った issue の PR は初めから Ready なので、auto-merge を設定していれば、人が見る前にマージされることがあります。crazy-diamond には、ready にすることと、レビューのスレッドを解決済みにすることを禁じています。
- **Needs you で届く質問。**
  - `aerosmith`: 原因の PR が分からないチケットと、開いている PR に足すかどうか。
  - `moody-blues`: スキルがない、設定が誤っているなど、検証できない原因と、コミットステータスを書けないことだけ。指摘については聞きません。
  - `crazy-diamond`: 方針を決めるコメントや指摘、原因が PR にない CI の失敗、下書きの返信を出すかどうか、直す回数の上限、止まった worker、コミットステータスを書けないこと。`blocking` の指摘を見送れるのは人だけです。
  - `harvest`: 食い違いのうち、自動で直すと決めていないもの。
  - `sticky-fingers`: チェックが通っていて、auto-merge がオフの PR をマージするかどうか。

次のことは、有効にすると聞かずに進みます。PR を draft か Ready で作る、自分の PR と、設定に載せた作者の PR のブランチに push する、返信の下書きを書く、チケットに追記する、人の同意のコメントにリアクションを付ける。

## 動かし始める

必要なものは、Linux か WSL2、Orca とそこで作ったボット、`gh auth login` した `gh`、Python 3 です。aerosmith か harvest で Notion のチケットを使うときだけ、Notion をつないだ Codex も要ります。GitHub の issue だけで使うなら、この2つに Notion と Codex は要りません。moody-blues の検証にスキルを足すなら [pstack](https://github.com/michael-denyer/pstack-claude) が、aerosmith の worker が画面を記録するには [`mstack`](./plugins/README.ja.md#入れ方) の `capture` が要ります。

先にこのリポジトリを clone します。

```bash
git clone https://github.com/kousaku-maron/dark-factory.git
```

外に書くものが少ない順に入れると、動きを確かめながら進められます。

1. `moody-blues`: 既定では GitHub に何も書きません。
2. `crazy-diamond`: PR のブランチに push します。
3. `harvest`: 設定の例は、ステータスを書く前に聞くようになっています。
4. `aerosmith`: PR を作ります。

それぞれ [`install.sh` で入れ](./orca/README.ja.md#automation-を入れる)、precheck を手で動かして確かめてから有効にします。最初の実行は、今あるチケットや PR を記録するだけです。aerosmith だけは、[最初の記録](./orca/automations/aerosmith/README.ja.md#設定)を自分で作るまで進みません。

## pstack-out-of-tree

[`pstack-out-of-tree`](./apps/pstack-out-of-tree/README.ja.md) は、[pstack](https://github.com/michael-denyer/pstack-claude) の設定を置いていないリポジトリでも、pstack を使えるようにします。自分専用の wrapper リポジトリを作り、その中に対象のリポジトリを clone します。`AGENTS.md`、playbook、フック、自分のチェックは wrapper に置くので、対象のリポジトリのコミットには入りません。

2つのものからできています。

- **共通で呼ばれる本体。** ゲート、guardrail runner、playbook です。1つの checkout に置き、すべての wrapper が `~/.config/pstack-out-of-tree` のリンクから同じものを使います。pull すれば、すべての wrapper に届きます。
- **コピーされる雛形。** `wrapper-template/` は、wrapper を作るときに写され、その後は wrapper のファイルになります。雛形の変更は、`install.sh --wrapper` をもう一度動かすと、管理している部分にだけ届きます。

ゲートは、`git push` と `gh pr create` の前にチェックを動かします。`gh pr merge`、MCP のマージツール、force push の前には、人に確認します。コマンドを文字列として読むので、[すり抜ける道があります](./apps/pstack-out-of-tree/README.ja.md#pr-と-issue-の文)。たとえば、`gh api` でのマージは止めません。

効くのは、wrapper の中で起動したエージェントだけです。Automation は、既定では wrapper の外で worker を起こすので、その worker には効きません。

入れるには、git と Node.js と、このリポジトリの clone が要ります。入れ方は[クイックスタート](./apps/pstack-out-of-tree/README.ja.md#クイックスタート)にあります。

## 開発と参考

このリポジトリそのものを開発するときは、[CONTRIBUTING.ja.md](./CONTRIBUTING.ja.md) を読んでください。

[posaune0423/pstack-orca](https://github.com/posaune0423/pstack-orca) は、pstack のスキルと Orca の bot のテンプレートを、Orca 向けにまとめたリポジトリです。`orca/` に bot を書く前に、完成した bot の構成を見る手本になります。
