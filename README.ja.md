# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

[![check](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml/badge.svg)](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)

**AI がチケットから PR を作り、検証して直す。人は届いた PR を見て、マージするかを決める。**

工場の中では、Orca のボットが、時刻が来るたびに自分のチケットと PR を見て、することがあれば AI の worker を起こします。人はラインの中で作業しません。のぞき窓から PR を調べ、ボットが聞いてきたことに答え、出荷するものを選びます。

部品は1つずつ入れて使えます。入れた直後の Automation は、すべて止まっています。

## 流れ

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  ticket[("チケット<br/>Notion")]:::data
  aero[["1. aerosmith<br/>PR を作る"]]:::part
  pr[("自分の open な PR<br/>GitHub")]:::data
  moody[["2. moody-blues<br/>PR を検証する"]]:::part
  crazy[["3. crazy-diamond<br/>PR を直す"]]:::part
  harvest[["5. harvest<br/>チケットと比べる"]]:::part
  you(["人<br/>PR を調べる<br/>Needs you に答える<br/>マージを決める"]):::you
  main[("main")]:::data
  ticket <-->|"30分ごと"| aero
  aero -->|"draft PR"| pr
  pr -->|"CI が通った<br/>commit"| moody
  moody -.->|"検証結果"| crazy
  pr -->|"コンフリクト、<br/>CI の失敗、<br/>コメント"| crazy
  crazy -->|"push"| pr
  ticket <-->|"15分ごと"| harvest
  pr --> harvest
  aero -->|"Needs you"| you
  moody -->|"pass か fail"| you
  crazy -->|"Needs you"| you
  harvest -->|"Needs you"| you
  you ==>|"マージ"| main
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

全体の図です。4つの Automation は、チケットと PR を通してつながり、それぞれ決めた時刻に動きます。「Needs you」は、ボットが判断を求めて、Orca の item を人に回すところです。

点線は、設定したときだけ通る道です。moody-blues の指摘を crazy-diamond に渡すには、crazy-diamond の [`verifier_artifacts_dir`](./orca/automations/crazy-diamond/README.ja.md#設定) に、moody-blues が検証結果を置くフォルダを書きます。

ここから下は、番号ごとの詳しい図です。色と形の意味は、どの図でも同じです。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart LR
  p["プログラム"]:::prog
  a{{"AI"}}:::ai
  y(["人"]):::you
  d[("読む所、書く所")]:::data
  b[["Automation<br/>（中は下の図）"]]:::part
  p -->|"既定の動き"| a
  a -.->|"設定したときだけ"| d
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
```

### 1回の実行

どの Automation も、決めた時刻に precheck から始まります。precheck は、既定では AI を使わないプログラムで、することがなければそこで終わります。worker の報告と人の答えが届くと、エージェントがまた起きます。harvest には worker がなく、エージェントが自分で仕事をします。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pre["precheck（決めた時刻）<br/>Notion や GitHub を<br/>読んで判断する"]:::prog
  agent{{"エージェント<br/>仕事を分ける"}}:::ai
  next["state.py next<br/>順番と空きを見て選ぶ"]:::prog
  worker{{"worker<br/>選ばれた仕事をする"}}:::ai
  you(["人<br/>Orca の item で答える"]):::you
  none["ここで終わる<br/>AI は起きない"]:::prog
  pre -->|"することがある、<br/>または誤りで止まった"| agent
  pre -->|"することがない"| none
  next -->|"始めてよい"| worker
  worker -->|"報告"| agent
  agent --> next
  agent -->|"Needs you"| you
  you -->|"答え"| agent
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 1. aerosmith がチケットから PR を作る

原因の PR が自分の draft なら、聞かずにそこへ直しを足します。レビュー中か承認済みの PR と、ほかの人の PR に足すかどうかは、先に人に聞きます。[`jev.enabled`](./orca/automations/aerosmith/README.ja.md#設定) を設定すると、precheck が新しいチケットのタイトルと本文を外の AI サービスに送り、ラベルを付けさせます。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  ticket[("自分のチケット<br/>Notion")]:::data
  pr[("PR<br/>GitHub")]:::data
  worker{{"worker（束ごとに1つ）<br/>画面で再現し、直し、<br/>同じ手順で確かめる"}}:::ai
  pre["precheck（30分ごと）<br/>新しい本文と issue を<br/>タスクにする"]:::prog
  queue["待ちの列<br/>同じ原因は1つに束ねる<br/>古い順、同時に2つまで"]:::prog
  you(["人<br/>原因の PR はどれか<br/>その PR に足すか"]):::you
  agent{{"エージェント<br/>ラベルを付ける<br/>原因の PR を探す"}}:::ai
  lines[("PR へのコメント<br/>直した行と理由")]:::data
  body[("チケットの本文の最後<br/>画像と PR のリンク")]:::data
  report{{"エージェント<br/>したことをまとめる"}}:::ai
  skip["記録だけする"]:::prog
  agent -->|"決められない"| you
  agent -->|"不具合、改善"| queue
  worker -->|"報告"| report
  agent -->|"新機能、検証"| skip
  ticket --> pre
  worker -->|"draft PR を開くか、<br/>開いている PR に push"| pr
  report -.->|"post_fix_comments"| lines
  pre -->|"することがある"| agent
  report -->|"追記"| body
  queue --> worker
  you -->|"答え"| agent
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 2. moody-blues が PR を検証する

積み上げた PR は、下から検証します。下の PR が人の手なしに変わりそうな間は、上の PR を最長6時間待たせます。[`crazy_diamond_outlook`](./orca/automations/moody-blues/README.ja.md#設定) を設定すると、下の PR を crazy-diamond がこれから直す間も待たせます。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pr[("自分の open な PR<br/>draft も含む")]:::data
  file[("検証結果のファイル<br/>1つの commit に1つ")]:::data
  report[("PR のレポート<br/>GitHub")]:::data
  wait["始めない"]:::prog
  agent{{"エージェント<br/>結果を読む"}}:::ai
  ok[("item にコメント<br/>質問はしない")]:::data
  pre["precheck（1分ごと）<br/>検証する commit を選ぶ"]:::prog
  carry["前の結果を引き継ぐ"]:::prog
  you(["人<br/>結果を読む"]):::you
  crazy[["3. crazy-diamond"]]:::part
  worker{{"検証の worker<br/>同時に4つまで<br/>別の AI、編集は禁止"}}:::ai
  save["state.py write-artifact<br/>証明のない指摘を<br/>提案に下げて判定する"]:::prog
  pre -->|"それ以外"| worker
  worker --> save
  file -.->|"verifier_artifacts_dir"| crazy
  carry --> file
  agent -->|"pass か fail"| ok
  ok --> you
  pre -->|"base の取り込みだけ、<br/>未決の指摘なし"| carry
  save -->|"worker の報告"| agent
  pre -->|"CI が通っていない、<br/>下の PR がまだ変わる、<br/>検証済み"| wait
  save --> file
  pr --> pre
  save -.->|"publish_pr_artifact"| report
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
```

### 3. crazy-diamond が PR を直す

返信は、既定では下書きです。直さない理由の返信は、出してよいかを人に聞きます。直したという返信は、下書きのまま残るので、人が送ります。[`replies`](./orca/automations/crazy-diamond/README.ja.md#設定) で `post` にした種類の返信は、聞かずに投稿します。`publish_pr_artifact` を設定すると、PR にレポートも書きます。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pr[("自分の open な PR<br/>GitHub")]:::data
  file[("検証結果のファイル<br/>moody-blues が書く")]:::data
  out[("返信の投稿")]:::data
  pre["precheck（1分ごと）<br/>新しい変化を探す"]:::prog
  worker{{"修正の worker<br/>PR ごとに1つ<br/>直す、見送る、人に聞く"}}:::ai
  reply[("返信の下書き<br/>同意にはリアクション")]:::data
  you(["人<br/>方針、返信の文、<br/>上限の後も続けるか"]):::you
  push[("PR のブランチに push<br/>上に積んだ PR にも")]:::data
  queue["待ちの列<br/>積んだ PR は下から<br/>同時に4つまで"]:::prog
  wait["まだ始めない"]:::prog
  worker -->|"コメントに答える"| reply
  reply -.->|"replies: post"| out
  pre -->|"hold 中、<br/>CI の失敗で<br/>CI がまだ動く"| wait
  worker -->|"直した"| push
  pre -->|"回数の上限"| you
  worker -->|"決められない"| you
  you -->|"出すと答えた"| out
  pre -->|"変化がある"| queue
  file -.->|"指摘<br/>verifier_artifacts_dir"| pre
  pr -->|"コンフリクト、<br/>CI の失敗、コメント"| pre
  you -->|"直すと答えた"| worker
  queue --> worker
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 4. 検証と修正を繰り返す

crazy-diamond が push すると、新しい commit がまた CI と検証に戻ります。1つの PR に push する回数の上限は、既定では、moody-blues の指摘で2回、ボットのコメントで5回、コンフリクト、CI の失敗、人のコメントでそれぞれ10回、全部で20回です。ほかの誰かが push すると、0から数え直します。moody-blues は、`pass` も `fail` も Orca の item で人に知らせるだけで、質問はしません。点線をつなぐと、crazy-diamond が指摘を直し、決められないものだけを人に聞きます。つながないときは、指摘をどうするかを人が決めます。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  commit[("PR の新しい commit")]:::data
  moody{{"2. moody-blues<br/>検証する"}}:::ai
  file[("検証結果のファイル")]:::data
  count["3. crazy-diamond<br/>push した回数を見る"]:::prog
  ship(["人<br/>結果を読む<br/>ready にして、マージする"]):::you
  ci["CI"]:::prog
  limit(["人<br/>回数を戻して続けるか、<br/>自分で見るか"]):::you
  fix{{"3. crazy-diamond<br/>worker が直す"}}:::ai
  file -->|"pass か fail"| ship
  commit --> ci
  count -->|"上限に達した"| limit
  ci -->|"失敗した"| count
  ci -->|"通った"| moody
  fix -->|"push"| commit
  moody --> file
  count -->|"上限の前"| fix
  limit -->|"回数を戻す"| count
  file -.->|"指摘がある"| count
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 5. harvest がチケットと PR を比べる

ステータスを書くのは、答えを記録した後の precheck です。書く前に、チケットが聞いたときのままかを確かめます。[`fix_status`](./orca/automations/harvest/README.ja.md#設定) を `auto` にした原因の新しい食い違いは、聞かずに直します。`hooks` には、人が選ぶと動くもののほかに、聞かずに動くものも作れます。

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  src[("Notion のチケット<br/>GitHub の issue と PR")]:::data
  agent{{"エージェント<br/>チケットのない<br/>issue と PR に合う<br/>チケットを探す"}}:::ai
  you(["人<br/>直す、結びつける、<br/>そのままにする"]):::you
  links[("チケットの本文にリンク<br/>Notion")]:::data
  ledger["ledger.py<br/>答えを記録する"]:::prog
  none["何もしない"]:::prog
  status[("チケットのステータス<br/>Notion")]:::data
  hook{{"フックのスキル<br/>チケットを作る、など"}}:::ai
  pre["precheck（15分ごと）<br/>結びつけて比べる"]:::prog
  again["次の precheck<br/>答えのとおりに書く"]:::prog
  you -->|"答え"| ledger
  you -.->|"hooks"| hook
  again -->|"聞いたときのままなら"| status
  src --> pre
  pre -.->|"fix_status: auto"| status
  pre -->|"新しい食い違い"| agent
  agent -->|"Needs you"| you
  pre -->|"食い違いがない、<br/>もう知らせた"| none
  ledger --> again
  again -.->|"append_links"| links
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
```

## 部品

**作業ライン**: Orca のボットに入れる Automation です。

| 部品 | すること | 外に書くもの |
|---|---|---|
| [`aerosmith`](./orca/automations/aerosmith/README.ja.md) | 自分に割り当てられた Notion のチケットから draft PR を作る | GitHub のブランチと PR、チケット本文への追記 |
| [`moody-blues`](./orca/automations/moody-blues/README.ja.md) | 自分の open な PR を別の AI に検証させ、結果を残す | 既定では何も書かない。設定すると PR にレポート |
| [`crazy-diamond`](./orca/automations/crazy-diamond/README.ja.md) | コンフリクト、CI の失敗、コメントを直して push する | PR と、その上に積んだ自分の PR のブランチ、返信の下書き、リアクション。設定するとコメントとレポート |
| [`harvest`](./orca/automations/harvest/README.ja.md) | チケットと issue・PR の食い違いを見つける | 許したときだけ、チケットのステータスとリンク |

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
| [`hierophant-green`](./orca/automations/hierophant-green/README.ja.md) | 登録した Slack のスレッドに、期限まで自分の名前で答える。投稿の前に確認はない |
| [`bot-network`](./apps/bot-network/README.ja.md) | ベンダーの違う Bot が頼み事と返事をやり取りする、小さな Cloudflare Worker |
| [`mstack`](./plugins/README.ja.md) の `openai-image`、`nano-banana`、`x-read`、`add-formal-verification-oracle` | 画像を作る、X の投稿を読む、TLA+ のモデルをテストの判定役にする |

## 人が決めること

- **マージ。** どの Automation にも、PR をマージするコードはありません。aerosmith、moody-blues、crazy-diamond の worker には、指示でも禁じています。ただし、指示は機械の鍵ではありません。確実に止めるには、GitHub の ruleset を使います。
- **draft を ready にすること。** aerosmith は PR を draft で開きます。crazy-diamond には、ready にすることと、レビューのスレッドを解決済みにすることを禁じています。
- **Needs you で届く質問。**
  - `aerosmith`: 原因の PR が分からないチケットと、開いている PR に足すかどうか。
  - `moody-blues`: スキルがない、設定が誤っているなど、検証できない原因だけ。指摘については聞きません。
  - `crazy-diamond`: 方針を決めるコメントや指摘、原因が PR にない CI の失敗、下書きの返信を出すかどうか、直す回数の上限、止まった worker。`blocking` の指摘を見送れるのは人だけです。
  - `harvest`: 食い違いのうち、自動で直すと決めていないもの。

次のことは、有効にすると聞かずに進みます。draft PR を作る、自分の PR のブランチに push する、返信の下書きを書く、チケットに追記する、人の同意のコメントにリアクションを付ける。

## 動かし始める

必要なものは、Linux か WSL2、Orca とそこで作ったボット、`gh auth login` した `gh`、Python 3 です。Notion を読む aerosmith と harvest には、Notion をつないだ Codex も要ります。moody-blues の検証には [pstack](https://github.com/michael-denyer/pstack-claude) が、aerosmith の worker が画面を記録するには [`mstack`](./plugins/README.ja.md#入れ方) の `capture` が要ります。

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
