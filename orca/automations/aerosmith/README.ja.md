# aerosmith

![レーダーで狙いを定めたプロペラ機が、光る 1 台のノートパソコンにチケットのカードをパラシュートで落としている](./assets/hero.webp)

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

Notion のカンバンのチケットの作業を、Orca Bot が受け取って進める Automation。自分に割り当てられたチケットだけを対象にすることも、[全員のチケット](#全員のチケットを拾う)を対象にすることもできる。別の bot に、GitHub のリポジトリの開いている issue を拾わせることもできる（[GitHub の issue を拾う](#github-の-issue-を拾う)）。それ以外の節は、チケットの話である。

スタンドのエアロスミスが二酸化炭素レーダーで相手を見つけるように、自分のチケットを見つける。

- precheck（LLM を使わない）が定期的に、自分のチケットの一覧を最終更新日時つきで全部読む。本文を読むのは、新しいチケットと、前回から編集されたチケットだけ。本文か URL プロパティに書かれた、設定のリポジトリの GitHub issue を1つずつタスクにする。新しいチケットには、本文のタスクも1つ作る。既存のチケットにあとから足された作業（PR のマージ時に紐づけた issue など）も、同じように見つける。
- やることがあるときだけ Automation のエージェントが起き、`skills/aerosmith/SKILL.md` に従う。タスクごとにラベルを1つと、目的（その原因になった PR。[目的](#目的)）を付け、同じ目的の開いたタスクを作業束にまとめ、作業束ごとに worker が1つの PR で片付ける。再現、修正、前後の記録は、タスクのラベルどおりに進める。
- 作業束の worker は同時に `max_parallel_workers` 個（既定 2）まで動かす。worker ごとに `/capture` がブラウザを立ち上げるので、マシンが重くならないように抑える。あふれた作業束は待ちになり、worker が空いたら古い順に始める。[worker をもう1人始める空きがない](../../README.ja.md#worker-をもう1人始める空きがあるか)ときも待つ。
- worker は作業束ごとに draft PR を1つ開く。[`repair`](#ラベル) のタスクの PR は、draft ではなくレビューできる状態で開く。開いている PR に足すときは、そのブランチに commit を積み、PR の説明に足す。マージも force-push もせず、チケットのステータスも変えない。
- PR の説明には、その PR で全部直した issue ごとに `Closes #N` を書く。PR が既定の枝に入ると、その issue が閉じる。worker が報告すると `state.py done` が GitHub で紐づきを確かめ、足りない行はエージェントが足す。
- Orca の item は、作業束を始めるチケット、オーナーに聞くことがあるチケット、precheck の停止にだけ作る。たとえば、タスクの目的を決められないとき、目的の PR がマージされずに閉じたとき、ほかの人の PR か、設定が聞くように言う PR に足す前に聞く。オーナーにはタスクの分類を聞かない。
- worker が片付けた作業束ごとに（[`repair`](#ラベル) のタスクの作業束を除く）、その作業束のタスクを持つチケットそれぞれの本文の最後に見出しを1つ足し、その作業束のタスク、前後の画像や動画、PR のリンクを書く。元の本文は変えない。

Notion には Codex の Notion 連携で、モデルを動かさずに接続する（`../../lib/codex_connector`）。呼べるのは `notion.fetch`、`notion.query-data-sources`、`notion.notion-get-version-changes`、`notion.notion-update-page`、`notion.notion-create-file-upload` だけ。書き込みは、worker が動いている作業束にタスクを持つチケットの本文の最後への追記（`insert_content`）だけで、その作業束の1回の実行につき、チケットごとに1回まで。画像と動画（1つ 20 MiB まで、それ以外のファイルは断る）は `notion-create-file-upload` で Notion に上げて、追記の中に置く。ページやデータベースを動かすタグ（`<page>` など）を含む追記も断る。

## 詳しい流れ

原因の PR が自分の draft なら、聞かずにそこへ直しを足す。レビュー中か承認済みの PR と、ほかの人の PR に足すかどうかは、先に人に聞く。[`jev.enabled`](#設定) を設定すると、precheck が新しいチケットのタイトルと本文を外の AI サービスに送り、ラベルを付けさせる。

札と線の意味は、[図の見方](../../README.ja.md#automation-の動き方)にある。

![aerosmith の流れ。プログラムの precheck が、30分ごとに Notion の自分のチケットを読み、新しい本文と issue をタスクにする。AI のエージェント（The agent）が、タスクにラベルを付け、原因の PR を探す。決められないときは、原因の PR はどれか、その PR に直しを足してよいかを Orca で人に聞き、答えがエージェントに戻る。新機能と検証のタスクは、記録だけする。不具合と改善のタスクは、プログラムの待ちの列（Queue）に入る。同じ原因のものは1つの束になり、古い順に、同時に2つまで始まる。束ごとに1つの worker（AI）が、画面で再現し、直し、もう一度確かめる。worker は draft の PR を開くか、開いている PR に push する。報告のあと、エージェントがしたことをまとめ、チケットの本文の最後に画像と PR のリンクを足す。post_fix_comments を設定すると、直した行と理由を PR のコメントにも書く。](./assets/flow.svg)

## チケット、タスク、作業束

| 単位 | 中身 | ID |
|---|---|---|
| チケット | 人が追う Notion のページ。aerosmith はタスクの入れ物として持つ | ページの32桁の16進数 |
| タスク | 作業1つ。チケットの本文、または本文か `notion.url_properties` のプロパティに書かれた `repository` の issue 1つ | `<ticket>#body`、または `OWNER/REPO#N`（小文字） |
| 目的 | タスクの原因になった PR（目的の PR）。それがなければ、タスクのチケット。本文のタスクの目的はそのチケット。[`repair`](#ラベル) のタスクは自分自身が目的 | `pr#N`、チケットの ID、またはタスクの ID |
| 作業束 | 同じ目的のタスクのうち、worker 1つが1つの PR で片付けるものの集まり。複数のチケットのタスクを持てる | `<goal>-b<n>` |

- 同じ issue を複数のチケットが書いていても、タスクは1つ。最初に書いたチケットが持つ。ほかのリポジトリの issue と PR の URL はタスクにしない。
- 作業束に入る前に閉じたか削除された issue は `closed` になり、作業しない。作業束に入ったあとに閉じた issue は、待っている間に閉じても worker に渡る。
- `state.py route` は、目的に開いた作業束がなければ、その目的の開いたタスクを新しい作業束に入れる。待ちの作業束があれば、そこに入れる。目的の作業束が動いている間や PR が開いている間は、設定の `merge` が PR の状態ごとに、新しいタスクをそこへ入れるか、先にオーナーに聞くかを決める（[開いている PR への合流](#開いている-pr-への合流)）。その PR がマージされるか閉じられたあとは、新しいタスクは新しい作業束と新しい PR になる。
- 2つの作業束が同じ PR を持つとき（`repair` のタスクの開いた PR が別の issue の原因になったときなど）は、片方の worker が終わるまで、もう片方は待つ。
- 目的がまだ決まらないタスクは、エージェントがオーナーに聞く間、待つ（`awaiting_target`）。待つのはそのタスクだけ。
- precheck は作業束の PR を追う。マージされたら、そのタスクはマージ済みになる。マージされずに閉じられたら、そのタスクは止まり、エージェントがチケットの item で知らせる。`state.py reopen-task <task>` でもう一度開ける。
- worker は、PR に入れたタスクを報告する。PR があるときは、報告に出なかったタスクを開き直し、あとの作業束に回す。2人の worker が終えられなかったタスクは止める。PR がないときは、作業束とそのタスクを止める。報告で `left` に挙げたタスクだけは開き直す。タスクに手をつけなかった worker（`left` か、後に書く `retarget`）は、この2人に数えない。ただし、3人が `left` に挙げたタスクは止め、`state.py reopen-task` で開けるまで動かさない。worker が目的が違うと報告したタスク（報告の `retarget`）は、目的を空にして開き直し、エージェントがオーナーに聞く。
- `notion.assignee_user_id` の人の担当から外れたチケットや、`notion.exclude_statuses` のステータスのチケットには手を出さない。そのタスクにラベルも付けず、作業束にも入れない。

precheck はこれを `state/aerosmith/state.json` に持つ。基準線がこのファイルを作る。

### 目的

issue は目的の PR ごとに直す。同じ変更の後追いの issue は1本の PR にまとまり、同じチケットのほかの作業とは分かれる。

| 目的 | タスクの入れ先 |
|---|---|
| 開いている目的の PR | その PR 自身（`join_target`）。[開いている PR への合流](#開いている-pr-への合流)と同じく、その状態の `merge` に従う。`gh` のユーザー以外が書いた PR なら、エージェントは必ず先に聞く |
| マージ済みの目的の PR | 目的の PR が入った枝を base にした新しい PR。その枝がまだあればその枝、消えていれば、その枝を head にしていた PR の base を積み上げの下へたどった枝、たどれなければ既定の枝。目的の PR の上に積んだ PR には入れない |
| マージされずに閉じられた目的の PR | どこにも入れない。エージェントがオーナーに別の目的を聞く |
| チケット | 既定の枝を base にした新しい PR。チケットごとに1つの作業束 |
| タスク自身（[`repair`](#ラベル) のタスク） | 既定の枝を base にした新しい PR。そのタスクだけを入れる |

目的は次の順で決める。

1. precheck（LLM を使わない）が issue ごとに候補を集める。issue の本文とコメントに書かれた PR（`#N`、`OWNER/REPO#N`、URL）と、issue に言及した PR（タイムラインの cross-reference）。issue を閉じる PR（closing の書き方と Development の紐づけ）と aerosmith 自身の PR は外す。
2. エージェントが候補を読み、原因になった1本を選ぶ（`--source candidates`）。
3. 原因になった候補がなければ、エージェントが issue に書かれたファイルの git の履歴から、それを変えた PR をたどる（`--source inferred`）。目的の PR がないと決めることもある（チケットが目的になる）。
4. 決められなければ、チケットの item でオーナーに聞く（`--source owner`）。

`repair` のタスクを除き、worker は直す前に `git blame` で目的を確かめ、PR 本文に目的の PR とエージェントの根拠を書く。

「有効化の前に直す」のような期限は、マージの順番で守る。issue にそう書かれていれば、エージェントは先にマージすべき相手の PR（`before`）を記録する。worker は PR 本文の冒頭にそれを書き、相手の PR が先にマージされたら、エージェントがチケットの item で1回だけ知らせる（`order_broken`）。

migration のように危険の種類が違う直しも同じ PR に入れ、別のコミットにする。

### 開いている PR への合流

| 目的の開いた作業束の PR、または開いている目的の PR の状態 | 既定 | `auto` | `ask` |
|---|---|---|---|
| `draft`（PR がまだない動いている作業束も含む） | `auto` | worker が動いていれば、エージェントがタスクを渡す。worker が終わっていれば、作業束を待ちに戻し、新しい worker が同じ PR にタスクを足す | エージェントがチケットの item で、その PR に入れるか新しい PR にするかを聞く |
| `review`（開いていて draft でなく、承認前） | `ask` | 同上 | 同上 |
| `approved` | `ask` | 同上 | 同上 |

作業束の worker を起こしている途中なら、`auto` か答えに従ってその作業束に入るタスクは、worker が記録されるまで待つ。

`auto` は `gh` のユーザーが書いた PR にだけ効く。ほかの人の PR なら、エージェントは聞く。エージェントは PR ごとに1回だけ聞き、答えを `state.py answer <goal> merge|new` で記録する。次の回の route がそれに従う。開いている目的の PR への `new` は、その PR の head の枝を base にした新しい PR になる。答えを待つ間、その目的のためには起きない。先に PR がマージされるか閉じられたら、タスクは新しい作業束になる。

### 変化の見つけ方

1. 毎回、自分のチケットを全部（100件ごとに1回）、`last_edited_time` 型の列の値（ミリ秒）つきで読む。
2. 最終更新日時が記録と同じチケットは、それ以上読まない。aerosmith が最後に追記した直後に記録した時刻と同じチケットも読まない。
3. それ以外のチケットは本文を読む。issue は本文全体と URL プロパティから拾い、まだタスクでないものをタスクにする。
4. チケットの fingerprint（aerosmith 自身の節を除いた本文と、URL プロパティ）は、あとの回のために記録する。ステータスや担当の編集だけではタスクは増えない。

## ラベル

タスクには、設定の `labels` のどれか1つを付け、そのラベルの `action` で動きを決める。既定のラベルは4つ。

| ラベル | 意味 | action | 動き |
|---|---|---|---|
| `bug` | 不具合 | `fix` | タスクを作業束に入れられる状態にする。worker が `/capture` で2回再現し、直し、直ったことを確かめて、作業束の PR に入れる |
| `improvement` | 改善 | `improve` | タスクを作業束に入れられる状態にする。worker が今の動きを撮り、直し、直した後を撮って、作業束の PR に入れる |
| `feature` | 新機能 | `skip` | 記録だけ残す。item も Notion への書き込みも作らない |
| `verification` | 検証（コードを変えることが目的でないもの） | `skip` | 同上 |

ラベルの名前、説明、`action` は設定で変えられる。書き方は `config.example.yaml` のコメントにある。

`action` が `repair` のラベルは、`source: github` のとき以外、既定にはない。テストの失敗のように画面に出ない作業には、自分のラベルを作って付ける。`repair` のタスクは、ほかのタスクと次の点が違う。

- タスク自身が目的になり、作業束を1つと、既定の枝を base にした新しい PR を1つ持つ。エージェントは原因の PR を探さず、オーナーにも聞かない。そのタスク自身の開いた PR に足すときも聞かない。先にマージすべき相手の PR は記録せず、issue にある期限は worker が PR に書く。
- worker は、issue に書かれたコマンドの失敗を記録し、原因を直し、同じコマンドが通るまで流す。両方の出力を PR に書く。画面は撮らず、エージェントもチケットに追記しない。
- worker が issue のコマンドを流すのは、リポジトリにあるテストかスクリプトを名指すときだけ。公開、デプロイ、削除、インストールをするものは流さない。それ以外のコマンドは、流さずに報告する。
- ほかの OS や CI でしか出ない失敗は、CI のログを証拠にする。PR には、マージ後の CI で直ったことを確かめる必要があると書く。
- 直す物がなければ、worker は PR を開かない。タスクは止まり、エージェントがチケットの item で、もう一度試すかをオーナーに聞く。

`jev.enabled` を `true` にすると、precheck が Jev（typesafe の判定モデル）に、新しいチケットの本文のタスクのラベルを選ばせる。`skip` のラベルのタスクは記録して終わるので、そのためにエージェントは起きない。Jev がエラーか時間切れのとき、または設定にないラベルを答えたときは、そのタスクとその回の残りの本文のタスクを未分類のまま残し、エージェントが同じラベルの中から1つ選ぶ。issue のタスクと、`jev.enabled` が `false`（既定）のときのすべてのタスクは、エージェントがラベルを選ぶ。

Jev を有効にすると、新しいチケットのタイトルと本文が typesafe に送られる。

API キーは `jev.api_key_file`（既定 `~/.config/typesafe/api-key`）に置く。有効なのにキーがなければ、precheck は終了コード 15 で止まる。

## 必要なもの

- Python 3（標準ライブラリだけを使う）
- Codex CLI。ボットが使う `CODEX_HOME` でログインし、Notion を連携しておく。
- Orca の CLI（`orca`）と、オーナーでログインした GitHub の CLI（`gh`）。precheck が `gh` で issue とそのコメント・タイムライン、PR、枝を読む。作者が `gh` のユーザーの PR をオーナーの PR とみなす。worker はオーナーの名前で push し、PR を開き、その説明を書き換える。`post_fix_comments` を有効にすると、`state.py done` がオーナーの名前で PR にコメントする。
- チケットのデータベースに「最終更新日時」（`last_edited_time` 型）の列。どのビューでも非表示でよい。ないと precheck は終了コード 16 で止まり、エージェントが、列を足すようオーナーに頼む。

## インストール

先に Orca でボットを作る。そのあと、ボットのホームと、`orca bot list` に出るボットの名前を渡して実行する。

```bash
orca/automations/aerosmith/install.sh ~/.orca/bots/<bot> --bot "<ボットの名前>" --set timezone=Asia/Tokyo
```

- このフォルダの `skills/aerosmith/SKILL.md` と、その隣のファイルを読ませる `<bot home>/skills/aerosmith/SKILL.md` を書き、`<bot home>/scripts/aerosmith` にこのフォルダの `scripts/` へのリンクを作る。
- `<bot home>/config/automations/aerosmith.yaml` がなければ、`config.example.yaml` をコピーする。
- `automation.json` と `prompt.md` から、Automation「Work Notion tickets」を無効の状態でボットに登録する。渡したタイムゾーンで 30 分ごとに動き、precheck の制限時間は 120 秒（precheck は Codex を数回起動する）、`--results-to none`。`--set schedule=<cron>` で時刻を変えられる。
- 何度実行しても同じ結果になる。リンク以外のファイルがすでにある場所には書かない。ボットに同じ名前の Automation があれば、新しく足さずにそれを使う。オプションは[インストーラー](../../README.ja.md#automation-を入れる)にある。

## 設定

`<bot home>/config/automations/aerosmith.yaml` を書き換える。項目の意味は `config.example.yaml` のコメントにある。

Codex の連携の名前とワークスペースは、次のコマンドで確かめる。

```bash
cd ~/.orca/bots/<bot>
python3 scripts/aerosmith/notion_codex_adapter.py --home . raw links notion
```

確かめたら、基準線を記録する。

```bash
python3 scripts/aerosmith/precheck.py --home . --baseline
```

基準線は、今の設定に合うチケットを全部、その本文と書かれた issue ごと「処理しない」として記録する。ボットが作業するのは、このあとに現れたチケットと、このあとにどれかのチケットへ足された issue だけになる。

- 基準線のチケットの本文と、基準線のときに書かれていた issue には作業しない。あとから足された issue には作業する。
- `include` と `exclude` で外れていたチケットは基準線に入らない。あとで絞り込みに当たるようになったら、新しいチケットとして拾う。
- 何度実行してもよい。実行するたびに、まだ記録していない対象チケットと、記録済みのチケットに足されていてボットがまだ取り込んでいない issue を足す。ボットがもう持っているタスクは変えない。まとめて割り当てられたチケットを処理しないと決めたときにも使える。
- 対象チケットの本文を全部読むので、手で実行する。Automation の 120 秒より長くかかることがある。

`state.json` がないうちは、precheck は何も拾わずに終了コード 14 で止まる。

基準線を記録したら、precheck を手で実行する。

```bash
python3 scripts/aerosmith/precheck.py --home .
```

| 終了コード | 意味 |
|---|---|
| 0 | `state/aerosmith/pending.json` を書いた |
| 1 | やることがない、実行中、precheck が読んでいる間に状態が変わった、またはほかのコマンドが 10 秒を超えて `state.lock` を持っている |
| 10 | 設定の誤り |
| 11 | Codex の Notion 連携がない、名前かワークスペースが違う |
| 12 | データソースにプロパティがない、または型が違う |
| 13 | adapter か Codex か `gh` の失敗。または Notion が返した分より多くのチケットがあると言ったのに、続きを読むカーソルを返さなかった |
| 14 | 基準線がまだない（先に `--baseline` を実行する） |
| 15 | `jev.enabled` が `true` なのに、`jev.api_key_file` に API キーが登録されていない |
| 16 | データソースに `last_edited_time` 型の列がない。列を足せば、precheck はひとりでに動き出す |

10 以上で止まったときは、理由が `state/aerosmith/stop.json` に残る。止まっている間、precheck は `state.json` に何も書かず、新しい作業も始めない。ただし `state.py next` は停止を見ない。動いていた worker が終わると、エージェントは待っている次の作業束を始める。

`state/aerosmith/` のファイルは、どれも `scripts/state_writer.py` が、`state.lock` を取って書く。10 秒待っても取れないコマンドは、`another process holds <ロック>` と出して終了コード 1 で終わり、何も変えない。そのときは、もう一度実行する。`append` がこう終わったときは、文章はもうチケットに載っているので、もう一度は追記しない。

precheck は、Notion と GitHub を読んでいる間はロックを持たない。その間にエージェントが `state.json` を変えるか `pending.json` を受け取ると、precheck は見つけたものを何も書かず、次の実行がもう一度見つける。

エージェントは、受け取ってから、または最後に `state.py ack-event` を実行してから 1 時間たつと、落ちたものとみなす。まだ伝えていない質問、引き継ぎ、変更、出来事は消えない。エージェントが伝えたあとで「伝えた」と記録するまで、伝えていないものとして扱うからである。

- 次の precheck は、そのエージェントの `processing.json` にある変更と出来事のうち `ack-event` のないものを、新しいものの前に置いて次のエージェントに渡す。
- オーナーへの質問は、`state.py ask-target`（issue の原因の PR はどれか）、`ack-ask`（開いている PR にタスクを入れてよいか）、`ack-idle`（3 人の worker が手を付けなかったタスク）を実行するまで、あとの回でもう一度出る。
- 動いている worker に渡すタスクは、`state.py ack-handoff` まで開いたままになる。受け取る前に worker が終わったら、次の worker に渡る。受け取っていて報告に載せたタスクは、チケットに追記する前に `state.py take-handed` が作業束に入れる。

伝えたあと、記録する前に落ちたエージェントの分は次のエージェントに渡るので、同じものを 2 回知らせることがある。

### 設定

| 設定 | 既定 | 意味 |
|---|---|---|
| `merge.draft`、`merge.review`、`merge.approved` | `auto`、`ask`、`ask` | 新しいタスクを、目的の開いた作業束か開いている目的の PR にそのまま入れる（`auto`）か、オーナーの答えのあとに入れる（`ask`）か。PR の状態ごとに決める（[開いている PR への合流](#開いている-pr-への合流)） |
| `post_fix_comments` | `false` | すでに開いていた PR に作業束が足したとき、直した issue ごとに1回、直した行へのリンクと理由を PR にコメントする。PR を新しく開いた回には付けない |
| `max_parallel_workers` | 2 | 同時に動かす作業束の worker の数。上限に達している間は、作業束は待ちになり、worker が終わったら次の回に古い順に始める。ただし、[基盤が選んだ](#仕事を始める時を基盤に任せる)作業束は、古いものより先に始める。`pending.json` の `workers` に、動いている数、待っている数、今枠がある数が出る。マシンの空きを待つ間は、枠がある数は 0 になる。始めるのは1人ずつ |
| `notion.assignee_user_id` | なし | この人（Notion のユーザー ID）に割り当てられたチケットだけを拾う。担当者のプロパティの名前を書く `notion.assignee_property` も要る。書かなければ、だれが担当でも、担当がいなくても拾い、`notion.assignee_property` は読まない（[全員のチケットを拾う](#全員のチケットを拾う)） |
| `notion.url_properties` | なし | 本文のほかに、issue の URL を読むプロパティ |
| `notion.include` | なし | プロパティ名ごとの値の一覧。書いたプロパティすべてで、一覧のどれかの値を持つチケットだけを拾う |
| `notion.exclude` | なし | プロパティ名ごとの値の一覧。どれかのプロパティで、一覧のどれかの値を持つチケットは拾わない |
| `worker_models` | なし | 作業束 worker 用の任意設定。`default` の下でエージェント ID ごとに `model` と任意の `effort` を指定する（[worker のモデル設定](#worker-のモデル設定)） |

`include` と `exclude` の値の `""` は空を表す。たとえば `exclude` に `Priority: [""]` を書くと、優先度が空のチケットを拾わない。プロパティ名がデータソースにないときは、precheck は終了コード 12 で止まる。

### 全員のチケットを拾う

`notion.assignee_user_id` がなければ、`exclude_statuses`、`include`、`exclude` に合うチケットを全部拾う。動いている bot からこの設定を外すときは、先に、今あるチケットを基準線に記録する。記録しないと、古いチケットを一度に拾い始める。

1. Automation を無効にする。基準線を記録する前に、新しい設定で precheck が動かないようにするため。

   ```bash
   orca automations edit <id> --disabled
   ```

2. 設定から `assignee_user_id` を消すか、Bot Config で空にする。`assignee_property` は残してよい。
3. 新しい設定で増えるチケットと、bot がもう持っているチケットに今ある issue を記録する。`busy` と出たら、エージェントが作業中なので、後でもう一度実行する。

   ```bash
   cd ~/.orca/bots/<bot>
   python3 scripts/aerosmith/precheck.py --home . --baseline
   ```

4. `baseline: recorded <N> tickets` と出たら、Automation を有効にする。

   ```bash
   orca automations edit <id> --enabled
   ```

基準線は、bot がもう持っているタスクを変えない。前に拾い、作業が残ったまま担当から外れたチケットは、その続きを始める。始めさせたくなければ、手順 4 の前に `state.py stop-task <task> '<理由>'` を実行する。タスクは `state.py show` で見る。

`state.py next` が作業束の1回の作業を始め、`state.py started` がその回の worker を記録する。worker も、何かをする前に自分で `started` を呼ぶ。15 分たっても worker が記録されない回は取りやめになり、次の precheck が作業束を待ちに戻す。`started` は 1 回につき worker を 1 人だけ受け付け、取りやめた回の worker は断る。断られた worker は何も変えない。`state.py done <bundle> --run <run> --report <file>` は、名指した回を終わらせる。作業束がもうその回でなければ断るので、流し直しても、後の worker の回を終わらせない。

### 報告しないまま終わった worker

precheck は、動いている作業束の worker のことを Orca に聞く。worker が終わっていて、10 分たってもだれも `state.py done` を実行していなければ、precheck はその回を取りやめ、作業束を元の順番のまま待ちに戻す。作業束に PR があるときは、代わりにタスクを開き直し、`state.py route` が新しいタスクと同じように扱う。その PR の作業として待ちに戻すか、PR がマージされたか閉じたときは新しい作業束に入れるか、先にあなたに聞く（[開いている PR への合流](#開いている-pr-への合流)）。もう対象でないチケットのタスクは、そのまま待つ。いなくなった worker は、受け持っていたタスクそれぞれの 1 回に数える。2 人の worker が終えられなかったタスクは止まり、エージェントがチケットの Orca の item を Needs you にして知らせる（`worker_lost`）。`state.py reopen-task <task>` で、もう一度開ける。

再起動の直後の Orca は、まだ動いている worker を「終わった」と答えることがある。だから、10 分たった後の答えだけで決める。Orca が生きていると答える worker は、何時間かかっても作業束を持ち続ける。Orca の答えがはっきりしない worker も同じに扱う。2 人目が同じ作業をしてしまうからである。

報告しないまま止まった worker は、端末が開いたまま残ることがあり、その間 Orca は「生きている」と答える。あなたかエージェントがこれに気づいたら、その worker の dispatch を付けて `state.py done <bundle> --run <run> --dispatch <dispatch>` を実行する。次の precheck がその回を取りやめる。作業束とそのタスクをもう動かさないときは、`state.py stop <bundle> '<理由>'` で止める。

取りやめた後に届いた報告は、何も変えない。エージェントが item に載せる。

## GitHub の issue を拾う

設定に `source: github` と書いた bot は、`repository` の開いている issue を直接拾い、1件ごとに PR を開く。Notion と Codex は使わない。新しい bot を使う。後から `source` を変えることはできず、1つのリポジトリの issue を拾えるのは、1台の PC で1つの bot だけである。

1. Orca で bot を作り、次の内容を `<bot home>/config/automations/aerosmith.yaml` に書く。

   ```yaml
   source: github
   repository: "example-org/example-app"
   issues:
     authors:
       - "@me"
   max_parallel_workers: 1
   ```

2. Automation を入れる。どの issue を拾い、どれをなぜ拾わないかを一覧で見て、precheck を1回手で動かす。そのあと、install が表示した ID で Automation を有効にする。

   ```bash
   orca/automations/aerosmith/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --name "Work GitHub issues" --set timezone=Asia/Tokyo
   cd ~/.orca/bots/<bot>
   python3 scripts/aerosmith/issues.py list --home .
   python3 scripts/aerosmith/precheck.py --home .
   orca automations edit <id> --enabled
   ```

baseline は取らない。一覧で `拾う` と出た開いている issue は、全部 bot が取り込み、`max_parallel_workers: 1` なら1件ずつ進める。どの issue にも、エージェントがまずラベルを付ける。既定では、`feature` か `verification` を付けた issue は直さない。記録だけにして、あなたにも知らせない。直させたいときは、bot が取り込む前に、設定の `labels` でそのラベルの `action` を変える。後から変えても、もう記録だけにした issue は戻らない。

bot が記録だけにした issue と止めた issue は、一覧に `拾わない` と出て、付けたラベルか止まった理由も出る。

| 設定 | 既定 | 意味 |
|---|---|---|
| `source` | `notion` | `github` にすると、`repository` の issue を拾う。このとき `codex`、`notion`、`jev`、`adapter` を書くと設定エラーになる |
| `issues.authors` | `"@me"` だけ | だれの issue を拾うか。`"@me"`（`gh` の利用者）、GitHub の login、`[bot]` を付けた bot の login を書く |
| `issues.assignee` | なし | このアカウントが担当の issue だけを拾う。書き方は `issues.authors` と同じで、1つだけ書く。書かなければ、だれが担当かは見ない |
| `merge.*` | `auto` | 一部だけ直した PR の続きを、聞かずに同じ PR で進める |
| `labels` | [ラベル](#ラベル) の4つと `maintenance` | `maintenance` の `action` は `repair`。画面に出ない不具合に使う。`feature` と `verification` は `skip` で、issue を記録だけにする。`labels` を書くと、書いたラベルだけを使う |

Bot Config は、Notion の設定の代わりに、これらの設定を表示する。まだ動かしていない bot（設定例のままの bot など）で `github` を選ぶと、`codex`、`notion`、`jev`、`adapter` はコメントになる。`notion` を選ぶときは、先に `codex` と `notion` をファイルに書いておく。

ほかの設定は上と同じ。拾うのは、開いていて、作者が一覧にあり、`issues.assignee` を書いたならそのアカウントが担当者に入っていて（ほかの担当者がいてもよい）、ほかの人の開いた PR が閉じようとしていない（`Part of #N` とも書いていない）issue。どれかが当てはまらない間は、worker を待っている issue にも触らない。worker が作業中なら、その worker に伝える。

公開リポジトリでは、`issues.authors` を `"@me"` だけにしておく。だれでも issue を立てられ、一覧に入れた bot がその文章を写すこともあるため。

- **従う文章**: エージェントと worker が読むのは、一覧にある作者の issue とコメントだけ。後から変えられたかどうかは確かめない。ほかの人の文章を変えられるのは、リポジトリに書き込める人だけだから。一覧に入れた bot には、ほかの人の文章を issue に写させない。
- **一覧に入れた bot が立てた issue**（テストが落ちたときに CI が立てるものなど）も、人の issue と同じ手順で進む。ラベルを付け、`issues.assignee` を書いたなら担当者が要り、PR が閉じる（`Closes #N`）。
- **PR は draft ではなく、レビューできる状態で開く**。リポジトリに自動マージがあれば、だれも読まないままマージされることがある。
- **直っていなかったとき**は、マージの後にだれかが issue を開き直すと、もう1本 PR を作る。
- **止まってオーナーに聞くとき**: 同じ issue が2回戻ってきた。worker が2人終えられなかった。worker が3人手を付けなかった。始めても worker が3回付かなかった。聞く場所は Orca の item で、`state.py reopen-task` でもう一度試せる。issue には何も書かない。
- **自分で直したい issue** は、`issues.assignee` のアカウントを担当から外す。この設定を書いていないときは、precheck が issue を取り込んだ後、worker が始める前に、bot のホームで次の命令を使って止める。`state.py reopen-task` で bot に戻る。

  ```bash
  python3 scripts/aerosmith/state.py stop-task example-org/example-app#12 "自分で直す"
  # もう作業束に入っているとき。束の ID は state.py show で見る。
  python3 scripts/aerosmith/state.py stop example-org/example-app#12-b1 "自分で直す"
  ```

## worker のモデル設定

`worker_models` は、`pending.json` と `state.py next` の `worker_model` と `worker_start_args` を通じて `orca orchestration worker-start` に渡すモデルと任意の推論 effort を決める。`worker_models` の直下で使えるキーは `default` だけ。

```yaml
worker_models:
  default:
    claude:
      model: claude-opus-5-6
      effort: high
    antigravity:
      model: gemini-helium-xhigh
```

選んだエージェントの設定は、組単位の置き換え（`effort` を層をまたいで合成しない）で次の順に決める。

1. `<bot home>/config/automations/aerosmith.yaml` の `worker_models.default.<agent>`
2. `<bot home>/config/worker-models.yaml`
3. `<bots_root>/_orca/worker-models.yaml`（`ORCA_BOTS_ROOT` があればその値、なければ `<bot home>` の親ディレクトリ）
4. エージェントの既定値（`--model` も `--effort` も付けない）

`worker_models` やエージェントの項目を省略すると、下の層を引き継ぐ。上の `antigravity` のように `effort` を使わないモデルでは `effort` を省略する。`precheck.py` と `state.py next` は `--agent <agent>` でエージェントを指定または上書きできる。指定しないときは `<bot home>/bot.json` を読む。`<bot home>/bot.json` がなく `--agent` も渡していないときは、`worker_model` と `worker_start_args` を JSON 出力に含めない。

## Automation を有効にする

[設定](#設定)のとおり precheck を手で動かせたら、インストールが登録した Automation を有効にする。id はインストールが表示したもので、`orca automations list` でも見られる。

```bash
orca automations edit <id> --enabled
```

`automation-precheck.sh` は、やることがあるときと、新しく止まったときと、[もう一度知らせるとき](../../README.ja.md#まだ待っていることは1日に1回もう一度知らせる)だけエージェントを起こす。止まった理由はエージェントが、`state/aerosmith/stop.json` にリンクした item に書く。終了コード 14（基準線がまだない）のときは、基準線を記録するかを聞く。終了コード 16 のときは、最終更新日時の列を足すよう頼む。同じ理由で止まっている間は、1日に1回だけ起こす。上限で止まったタスクをどうするかの質問も、答えるかタスクを開き直すまで、同じように起こす。その質問は `owner-questions.json` にある。

`--results-to none` で実行結果を bot の home にもチャットにも残さないので、エージェントの最後のメッセージは誰にも届かない。エージェントはどの実行も `NO_REPLY` で終える。オーナーに伝えることは Orca の item にだけ書き、item はチケットごとに1つにする。item を足す前に `orca bot item list --link <チケットの URL>` で同じものの item を探すので、同じチケットについての次の実行も同じ item に書く。worker の結果は、PR のリンクとともにチケットの item へのコメントにする。オーナーの確認や判断が要るとき（worker が決められなかった問い、precheck の停止）は、item を質問と選択肢つきの Needs you にする。オーナーにすることがない実行は何も書かない。

## 仕事を始める時を基盤に任せる

`scripts/aerosmith/jobs.py` は、いつ何を始めるかを決める基盤のために、precheck の代わりをする。Automation と同時には動かさず、どちらか一方を使う。

```bash
python3 scripts/aerosmith/jobs.py --home . scan          # precheck と同じ読み取りと記録をし、仕事を全部 JSON で出す
python3 scripts/aerosmith/jobs.py --home . scan --look   # 同じ JSON を出し、state/ には何も書かない
python3 scripts/aerosmith/jobs.py --home . take <id>...  # この仕事だけの pending.json を書く。その後のエージェントの動きは同じ
python3 scripts/aerosmith/jobs.py --home . retry <id>    # `stuck` の issue をもう一度試す
```

- `scan` は `pending.json` を書かず、PC の混み具合も見ない。1 回しか見つからない変更と出来事は、`take` がエージェントに渡すまで `state.json`（`untold`）に残る。Automation を有効に戻したときは、precheck が渡す。
- `source: github` のとき、`scan` は、前に読んだときから変わった issue だけを詳しく読む。だから、何も変わっていない回は、開いている issue が何件あっても、GitHub に数回しか聞かない。変わったと見るのは、issue の更新日時が変わったとき、issue につながる PR の更新日時が変わったとき、リポジトリの別の開いた PR がその issue の作業をすると書いたとき。どれにも表れない変化、たとえばほかのリポジトリの PR が issue の番号を書いたことは、`scan` を 1 分ごとに動かしていれば 10 分以内に見つかる。precheck は、毎回すべての issue を詳しく読む。
- `take` は、もう始められない仕事が 1 つでもあれば、理由を出して終了コード 3 で終わり、何も変えない。エージェントが作業中、worker の枠が空いていない、仕事がもうない、のどれかである。`source: github` のときは、先にその仕事の issue を GitHub から読む。GitHub が全部は答えなかったときも何も変えずに終了コード 3 で終わる。もう拾う issue でないと分かったときは、終了コード 3 で終わり、`pending.json` もチケット・タスク・作業束の状態も変えずに、その issue の `issue_reads` の記録だけを外して次の `scan` で読み直す。
- precheck の停止も 1 つの仕事になる。それを `take` すると `pending.json` がない状態になるので、エージェントは `stop.json` の内容を Orca の項目に書く。質問を1日に1回もう一度知らせるのも、1つの仕事になる。ほかの仕事と一緒に `take` すると、同じ実行の最初に知らせる。
- `take` は、選ばれた修理の作業束の id を `pending.json` の `first` に書く。エージェントがこれから作る作業束の id も書く。`state.py next` はこれを先に始める。その後も枠が空いていて PC に余裕がある限り、エージェントは待っているほかの作業束も古い順に始める。precheck は `first` を空にする。
- `source: github` のとき、`scan` は `stuck` も出す。まだ拾う issue なのに、bot がオーナーに聞かずに止めたものと、一部だけ直した PR がマージされて開いたままのもの。それぞれに `id`、理由の `reason`、`version` がある。`version` は、`retry` の後にまた止まったときと、issue が閉じられて開き直されたときに変わる。bot が自分でオーナーに聞く issue と、記録だけにした issue は出ない。precheck が止まっている間は、`stuck` を出さない。
- `retry` は `state.py reopen-task` と同じことをする。PR がマージされた issue にも、エージェントが作業中のときにも使える。次の `scan` で、その issue は仕事として出る。もう `stuck` にない issue なら、終了コード 3 で終わり、何も変えない。

## adapter を差し替える

`adapter` に実行ファイルのパス（ボットのホームからの相対パスでもよい）を書くと、同梱の Codex 版の代わりに使う。`<adapter> --home DIR <op>` の形で呼び、入力は標準入力の JSON、結果は標準出力の JSON。

| op | 入力 | 結果 |
|---|---|---|
| `accounts` | なし | `{"accounts": [{"name", "workspace"}]}` |
| `schema` | なし | `{"properties": {名前: 型}}` |
| `query` | `{"edited_property"}` | `{"tickets": [チケット]}`（`notion.assignee_user_id` があればその人が担当で、除外しない状態のもの全部。`include` と `exclude` は precheck が見る） |
| `get` | `{"ids": [...]}` | `{"tickets": [チケット + "in_data_source"]}`、ないページは `{"id", "missing": true}` |
| `fetch` | `{"id"}` | `{"text"}`（ページ全体） |
| `bodies` | `{"ids": [...]}` | `{"bodies": {id: 本文}}` |
| `history` | `{"id", "since"?}` | `{"text"}`（変更履歴） |
| `append` | `{"id", "heading", "text", "files"?, "bundle"?, "run"?}`（`bundle` と、その worker の `run` は、両方を書く） | `{"ok": true, "files": 上げた数}`（本文の最後に見出しと文と画像・動画を足し、そのあとのチケットの最終更新日時をチケットの `own_writes` に記録する） |

チケットは `{"id", "url", "title", "status", "assignees", "properties", "edited_at", "urls"}`。`id` は32桁の16進数、`assignees` はユーザーの UUID の配列。`properties` は `include` と `exclude` に書いたプロパティの値で、`{名前: [値]}`（空なら `[]`）。`edited_at` は最終更新日時（ISO 8601、ミリ秒）、`urls` は `notion.url_properties` の値。失敗は終了コード 1 と `{"error": {"kind", "message"}}`、断ったときは終了コード 3 と `kind: "refused"`。`kind: "account"` は precheck の 11、それ以外は 13 になる。

## テスト

```bash
./orca/automations/aerosmith/tests/test-aerosmith.sh
```

本物の Codex、Notion、GitHub、Jev は使わない。`tests/fake_codex.py` が Codex の app-server の代わりを、`tests/fake_gh.py` が `gh` の代わりをし、テストの中の小さな HTTP サーバーが Jev と Notion のアップロード先の代わりをする。
