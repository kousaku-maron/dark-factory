# harvest

![しま模様の丸いロボットたちが、散らばったチケットのカードを青・黄・緑の山に仕分けている](./assets/hero.webp)

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

Orca Bot の Automation で、トラッカーのチケット（まずは Notion）と GitHub の issue・PR を結びつけ、食い違っているところ（ずれ）を見つけて、Orca の item でオーナーに聞く。名前は、あちこちから物を集めてくる群れから取った。

- precheck（LLM なし）を定期的に動かす。範囲内の issue と PR を GitHub GraphQL の検索で最後のページまで読み、スコープのビューにあるチケットをトラッカーの adapter で読み、issue・PR をそれぞれ高々 1 つのチケットに結びつけ、`existence`・`status`・`link` の 3 つのフィールドでずれを計算する。チケットの置き場所は `tracker.adapter` で選ぶ。Notion のビューの行か、GitHub の issue（[GitHub の issue をチケットにする](#github-の-issue-をチケットにする)）。ほかはどちらでも同じに動く。
- Automation のエージェントは新しいずれがあるときだけ起きる。`skills/harvest/SKILL.md` に従い、チケットのない item を AI で結びつけてみてから、残りを Orca の item でオーナーに聞く。
- harvest 自身が書き込むのは 2 つ。ステータスのずれの原因ごとに `fix_status` がそう決めているとき、チケットのステータスを `status_map[<チケットの状態>].set_to` に直す（[チケットのステータスを直す](#チケットのステータスを直す)）。`tracker.append_links: "true"` のときは、オーナーの結びつきの URL をチケットの本文の末尾に足す（[結びつきをチケットに書く](#結びつきをチケットに書く)）。PR や、チケットのほかの部分は変えない。issue を変えるのは、issue をチケットにしたときだけ。ずれの種類ごとの action は `notify` か `ignore`。`ticket_missing` と `merged_without_ticket` には `ai_only` もある。
- ずれに答えた後のほかの作業（チケットを作るなど）、harvest がステータスを書いた後の作業（直したことを知らせるなど）、ずれを見つけたときにひとりでに行う作業（チケットに足りない PR のリンクを足すなど）は、bot の home にあるスキルをフックとして名前で指定し、そのスキルが行う（[フック](#フック)）。`ignored_setters` に書いた人のステータスの編集には、harvest は何も言わない（[黙る相手](#黙る相手)）。

## 詳しい流れ

ステータスを書くのは、答えを記録した後の precheck。書く前に、チケットが聞いたときのままかを確かめる。[`fix_status`](#設定) を `auto` にした原因の新しい食い違いは、聞かずに直す。`hooks` には、人が選ぶと動くもののほかに、聞かずに動くものも作れる。

札と線の意味は、[図の見方](../../README.ja.md#automation-の動き方)にある。

![harvest の流れ。プログラムの precheck が、15分ごとに GitHub の issue と PR、チケット（Notion か GitHub の issue）を読み、結びつけて比べる。食い違いがないか、もう知らせてあれば、何もしない。原因の fix_status を auto にすると、聞かずにチケットのステータスを書く。新しい食い違いは、AI のエージェント（The agent）に渡る。エージェントは、チケットのない issue と PR に合うチケットを探し、残りを Orca で人に聞く。人は、直す、結びつける、そのままにする、のどれかを選ぶ。プログラムの ledger.py が答えを記録し、チケットが聞いたときのままなら、次の precheck が人の選んだステータスを書く。append_links を設定すると、人が決めた結びつきのリンクをチケットの本文の最後に足す。hooks を設定すると、AI のフックのスキルが、チケットを作るなどのほかの作業をする。人が選んだときに動くものと、ひとりでに動くものがある。](./assets/flow.svg)

## 結びつき

結びつきは GitHub の issue・PR から 1 つのチケットへ向かう。1 つのチケットには複数付いてよい。タイトルは比べない。強い順に:

| `by` | 作り方 | 保存先 |
|---|---|---|
| `owner` | オーナーが bot に伝え、bot が `ledger.py link` を実行する（`none` は「この item にチケットはない」） | `decisions.json` |
| `ai` | エージェントが item とチケットを「はっきり同じ作業」と判断し、`ledger.py ai-link` を実行する | `decisions.json` |
| `url` | precheck が毎回 URL から見つける | `observed.json` |

precheck は、範囲内の issue・PR、チケットに結びついたもの、一覧のチケットが名前を挙げているものを、検索の外でも読む。URL の経路（強い順）: item の本文にチケットの URL がある。チケットの URL プロパティか本文に item の URL がある。adapter の `find_by_url` がチケットの中に item の URL を見つけた。issue を閉じる PR がそのチケットに結びついている。PR が閉じる issue がそのチケットに結びついている。スコープのビューが読む data source の行だけを数える。URL が 2 つのチケットを指すとき、またはオーナーの結びつきと食い違うときは `link_conflict` になる。

### 結びつきをチケットに書く

`tracker.append_links: "true"`（既定は `"false"`）のとき、実行はオーナーの結びつき（`by: owner`。フックの結果の `link` も含む）を、チケットの本文に書く。対象は、チケットがスコープのビューにあり、item の URL が本文にも URL プロパティにもないもの。本文の末尾に 1 節を足す。中身は `## GitHub` の見出しと、1 行に 1 つの URL。書き込みは Codex の Notion 連携でオーナーの名義で行い、bot が書いたという書き出しは付けない。AI の結びつきは、オーナーが確かめていないので書かない。

- 結びつきごとに、チケット 1 つにつき 1 回で済ませる（書いたか、もう書いてあった）。`observed.json` の `appended` に残す。誰かがその節を消しても、harvest はもう書かない。オーナーが結びつきを別のチケットへ移すと、新しいチケットにだけ書き、古いチケットの URL はそのまま残る。
- 追記した次の実行は、そのチケットの本文を読み直す（`observed.json` の `reread_tickets`）。
- URL で解消する `pr_link_missing` のずれは、誰にも知らせず、`detect` のフックも動かさない。誰かが節を消したなどで、後の実行でも URL がなければ、そのずれを 1 回知らせる。
- 追記に失敗したら `last-run.json` の `note:` に残す。次の実行は本文を読み、まだないものを足す。
- dry run は `append <チケット> <URL>` を出力し、何も書かない。shadow run と baseline は追記しない。

## 読むチケット

harvest が追うのは、保存した Notion のビュー 1 つ（`tracker.scope.view_url`）で、GitHub と比べるのはそのビューにあるチケットだけ。data source も、そのビューが読むものを使う。ビューはオーナーが作る。自分の非公開ページに置いたチケットのデータベースのリンクビューでよく、チームからは見えない。

- チケットを決めるのは、ビューに保存したフィルターだけ。グループや列の非表示、並べ替え、ボードと表の切り替えは何も変えない。
- フィルターは担当者だけにするのがよい。完了したチケットを除くビューでは、PR がまだ開いているのにチケットが完了になっているずれを見つけられない。
- data source には「最終更新日時」（Last edited time）型のプロパティが要る。ビューでは非表示でよい。Notion はその値をミリ秒で返し、harvest はこれが変わったチケットだけ本文を読み直す。ないときは precheck が 14 で止まり、エージェントが停止の Orca の item で、プロパティを足すようオーナーに頼む。足すまでは、チケットを読まず、何も書かず、フックも動かさない。足した後の実行が `stop.json` を消し、harvest はまた動く。
- `list` は毎回 Notion のカーソルでビューを最後まで読む。Codex の呼び出し 1 回で 100 行なので、100 行増えるごとに 1 回増える。増えすぎを抑えるには日付のフィルターを足す。読む時間の上限（[1 回の実行のコスト](#1-回の実行のコスト) を参照）に達したときは先に読んだ行が残るので、大事なチケットが先に来るようにビューを並べる。Notion が続きがあると言ったのにカーソルを返さないときは、precheck は 15 で止まる。ビューの一部だけで続けることはない。
- URL はブラウザからそのまま貼る（`https://...?v=...` か `view://...`）。ビューの名前は変えてよい。ビューを消したり作り直したりすると URL が変わり、設定を直すまで precheck は 14 で止まる。

ビューにないチケットは一覧に入らない。ただし item の本文が名前を挙げたチケット、`find_by_url` が item の URL を見つけたチケット、オーナーか AI が結びつけたチケットは、precheck が個別に取りに行く。そのようなチケットでは次のずれを見落とす。

- そのようなチケットだけが URL プロパティか本文で結びつけている範囲内の issue・PR は、URL の結びつきができない。`find_by_url` が見つけない限り、`ticket_missing` か `merged_without_ticket` になる。例: オーナーの PR を、同僚のチケットだけがリンクしている。
- 一覧に入らないチケットは、オーナーの item が結びついていても `status_mismatch`、`all_prs_closed`、`pr_link_missing` を確かめない。確かめるのは `ticket_gone` だけ。
- `issue_missing`（`masters.existence: tracker`）は、ビューにあるチケットだけが対象になる。

## GitHub の issue をチケットにする

`tracker.adapter: "github-issues"` にすると、issue がチケットになる。harvest は Notion のときと同じに、PR と結びつけ、ずれを見つけ、ステータスを直し、オーナーに聞く。Codex も Notion も呼ばない。

```yaml
repositories:
  example-org/example-app:
    issues: "is:issue"
    prs: "is:pr"
landed_bases:
  - "^main$"
tracker:
  adapter: "github-issues"
fix_status:
  github_moved: "auto"
```

- **どの issue か。** `issues` が、Notion のビューの代わりに、チケットにする issue を決める。開いているものと、`window_days` 以内に閉じたものを読む。`is:issue` はすべての issue で、bot が立てたものも入る。既定の `assignee:@me` だと、担当者のない issue が抜ける。`prs: "is:pr"` は、すべての作成者の PR を読む。
- **ステータス。** issue のステータスは `open`、`completed`、`not_planned`、`duplicate`。`completed` を書くと、issue が閉じる。
- **結びつき。** PR は、`Closes #12` のように閉じると書いた issue か、GitHub の画面で結びつけた issue のものになる。1 つの PR が複数の issue を閉じてもよい。`Follow-up of #12` のように名前を出しただけの issue とは、結びつけない。
- **そういう番号のない PR。** エージェントが AI で issue を探す。探すのは本文ごとに 1 回で、見つからなければ何も知らせない（`ticket_missing` と `merged_without_ticket` の既定が `ai_only`）。範囲内のこのような PR ごとに、エージェントが 1 回起きる。探させないなら `ignore`、すべて知らせてほしいなら `notify` にする。
- **聞かずに閉じる。** `github_moved: "auto"` なら、閉じると書いた PR が landed になり、その issue のほかの PR が開いていなければ、harvest が issue を閉じる。landed の PR と issue を結びつけたのが AI かオーナーだけなら、`fix_status` がどうでも先に聞く。
- **`auto` でも聞くとき。** 誰かが issue を開き直したとき（その原因も `auto` にしていれば聞かない）と、PR が landed になった後に初めてその issue を見たとき（[チケットのステータスを直す](#チケットのステータスを直す)）。閉じると書いた landed の PR の最後のマージより後に、誰かが issue を閉じるか開き直していたときも聞く。たとえば、開き直した issue に別の PR が開き、マージされずに閉じたときや、マージされずに閉じた PR のブランチにマージされていたとき。また、harvest がその issue を初めて見たときか、最後に聞いたときか、オーナーが「そのままにする」と答えたときより後に、そのような PR が 1 つもマージされていないときも聞く。たとえば、開いたままにした issue に別の PR が開き、マージされずに閉じたとき。その後に新しくマージされれば、聞かずに閉じる。GitHub は手での変更に印を付けないので、閉じたことを記録する前に実行が落ちたときも、確かでないものとして扱う。
- **`status_map` の既定。** `landed` は閉じた 3 つのステータスを許し、`completed` を書く。`draft` と `open_pr` は `open` だけを許し、何も書かない。そのため、PR が開いているのに閉じた issue は、知らせるだけになる。`no_pr` と `all_closed` には決まりがない。`status_map` に書いた状態だけが、この既定に代わる。
- **ほかの設定の意味。** `masters.existence: tracker` と `issue_missing` で、PR のない issue が見つかる。`append_links` は、オーナーが結びつけた PR の URL を issue のコメントに足し、issue の本文は変えない。`pr_link_missing` はそのような PR だけが対象になる。ほかの PR は GitHub が issue に表示する。`issue_left_open` は出ない。`tracker` の Notion 用のキーは、何もしない。
- **動かしたことのある bot で置き場所を変えるとき。** `state_dir` を新しくして、最初の実行に baseline を記録させる。そのとき閉じ残っている issue は知らせ済みになり、harvest は閉じない。baseline の前に `--dry-run` で一覧が出る。前の `state_dir` のままだと、ずれがすべて新しいものになり、エージェントが起きる。

## ずれの種類

| 種類 | フィールド | 既定 | いつ |
|---|---|---|---|
| `ticket_missing` | existence | `notify`（GitHub の issue なら `ai_only`） | 範囲内の開いた issue・PR にチケットがない（`masters.existence: github`） |
| `merged_without_ticket` | existence | `notify`（GitHub の issue なら `ai_only`） | 範囲内の PR がチケットなしで landed になった（`ask_from` 以降） |
| `issue_missing` | existence | `ignore` | 範囲内のチケットに issue も PR もない（`masters.existence: tracker`） |
| `ticket_gone` | existence | `notify` | 結びついたチケットが消えた、または data source から出た |
| `status_mismatch` | status | `notify` | チケットのステータスが `status_map[<チケットの状態>].allowed` にない |
| `all_prs_closed` | status | `notify` | チケットの PR が全部マージされずに閉じ、ステータスが landed のものでない |
| `issue_left_open` | status | `notify` | landed の PR が閉じると書いた issue がまだ開いていて、ほかに閉じる予定の開いた PR もない。issue をチケットにしたときは、`status_mismatch` になる |
| `pr_link_missing` | link | `notify` | チケットに結びついた（AI 以外で）開いた PR か landed の PR が、チケットの URL プロパティにも本文にもない |
| `link_ai_unconfirmed` | link | `notify` | エージェントが AI で結びつけた。違えば bot に伝える |
| `link_conflict` | link | `notify` | [結びつき](#結びつき) を参照 |

`ai_only` では、新しいずれがチケットを探すためにエージェントを 1 回起こす。見つからなければ何も知らせない。見つかれば、`link_ai_unconfirmed` として知らせる。

ずれ 1 つにつきエージェントを 1 回起こす。消えたずれがまた出たとき、`ignore` か `ai_only` だった種類を `notify` に変えたときも、もう一度起こす。エージェントが途中で止まったら、60 分後の実行でそのイベントをもう一度出す。

### PR とチケットの状態

PR は `draft`、`open`、`closed`、`landed`（`landed_bases` に合うブランチにマージ）のどれか。ほかの PR のブランチにマージされた PR は、その PR の状態に従う（3 段まで）。その PR が先にマージされていた場合や、たどれない・循環する場合は `unknown`。

チケットの状態は結びついた item 全部から決める。開いた PR があれば `open_pr`、なければ draft があれば `draft`、なければ `unknown` があれば状態なし、なければ landed があれば `landed`、なければ PR があれば `all_closed`。PR がなく、開いた issue があれば `no_pr`、completed で閉じた issue があれば `landed`。AI の結びつきもここでは数える。

## チケットのステータスを直す

harvest は `status_mismatch` と `all_prs_closed` を、チケットのステータスに `status_map[<チケットの状態>].set_to`（`all_prs_closed` では `all_closed` の `set_to`）を書いて直す。`set_to` のない状態には書かず、そのずれは今までどおり知らせる。`issue_left_open` は issue のずれなので書かない。

新しいステータスのずれには原因を 1 つ決める。チケットのステータスを、前回の実行が見たステータス（`observed.json` にある）と比べる。

| 原因 | いつ |
|---|---|
| `github_moved` | ステータスが前回見たままなので、GitHub が先に進んだ |
| `owner_changed` | 前回からステータスが変わっていて、その間にチケットを編集したのがオーナー本人だけ |
| `other_changed` | 前回からステータスが変わっていて、その間にチケットを編集したのがオーナー以外だけ |

`fix_status` で、原因ごとに次のどちらかを選ぶ。書かなかった原因は `ask` になる。

- `auto`: harvest が `set_to` を書き、誰にも知らせない。知らせるのは `after_write` のフックがあるときだけ（[書いた後](#書いた後)）。AI が結びつけただけの PR や issue からも書く。オーナーがその結びつきを確かめる前でも待たない。issue をチケットにしたときは例外で、先に聞く。
- `ask`: エージェントが、そのずれの Orca item でステータスを直すかオーナーに聞く。オーナーが「直す」と答えたら、次の実行が `set_to` を書く。`ledger.py fix` と `keep` が答えを受け付けるのは、オーナーに聞いたずれだけ。

決め方:

- 比べるのはステータスだけ。本文やほかのプロパティの編集は、人の変更に数えない。
- 誰が変えたかは Notion の変更履歴（`notion-get-version-changes`）で決める。data source を読むのは、前回からステータスが変わったチケットがある実行と、書く直前だけ（下を参照）。原因を決めるときの範囲は、前回の実行が読んだ時刻か、その書き込みが返った時刻から今まで。要る時刻ごとに 1 回呼び、たいてい 1 回で済む。チケットごとに、その間にプロパティを編集した人全員と、終わりのステータスがわかる。今のステータスにした人はその中にいるので、全員がオーナー本人ならオーナーが変え、オーナーが 1 人もいなければほかの人が変えた。オーナーとほかの人の両方が編集していれば、原因はわからない。本文の編集は変更履歴に出ない。
- 変更履歴を読むには data source の編集権限が要る。1 回の呼び出しで読めるのは 7 日前までで、ワークスペースのプランが残す範囲を超えては読めない。読めないとき、harvest はステータスを書かずに聞く。
- オーナー本人は Codex 連携の Notion ユーザー（`notion-get-self`）で、原因の判定に要る実行でだけ、1 回の実行で多くて 1 回聞く。オーナーとして MCP クライアントから書いた編集（オーナーの Notion アカウントを使うほかの Bot など）も、オーナーの編集に数える。
- 原因がわからないときは安全側に倒し、`ask` にする。理由はイベントの `cause_detail` にある。前回のステータスがない（ビューに新しく入ったチケットなど）、変更履歴が読めない（編集権限がない、プランの範囲外、エラー）、変更履歴が前回の実行までさかのぼれない、変更履歴に今読んだステータスへの変更がない、オーナーとほかの人の両方が編集した、書く前にステータスが変わって戻された、オーナーのユーザーが読めない、途中で止まった実行の書き込みが届いていないか誰かが戻したかもしれない、その書き込みと同じステータスを付けたのが harvest か人かわからない、閉じると書いた PR の新しいマージがないのに GitHub の issue がまた landed になった、のどれか。
- harvest は Codex 経由でオーナーとして書き、コメントも印も付けないので、Notion ではオーナー本人の編集になり、変更履歴にはオーナーの名前と編集元の MCP クライアントが出る。書いたステータスを、書き込みが返った時刻と一緒に `observed.json` に記録するので、次の実行はそのステータスを「前回見たステータス」として扱い、変更履歴を自分の編集のあとから読む。

タイミングと再試行:

- `auto` でも、オーナーの答えでも、書く直前には必ず adapter が変更履歴を読み、続けてチケットを読み直す。harvest が判断してからずっと同じステータスのときだけ書く。見る範囲は、GitHub が先に進んだときは前回チケットを読んだ実行から（landed の GitHub issue で、閉じると書いた landed の PR の最後のマージのほうが前なら、そのマージから）、オーナーの答えなら聞いたときから、`fix_status` で `auto` にした人の変更なら今回チケットを読んでからになる。ほかのプロパティの編集は数えない。
  - 今のステータスが違えば、書かずに次の実行で判定し直す。
  - 誰かがステータスを変えて戻していたとき、または変更履歴で確かめられないときは、書かずに、原因を `unknown` にしてオーナーに聞く。確かめられないのは、変更履歴が読めない、そこまでさかのぼれない（聞いてから 7 日を過ぎた答えなど）、そのチケットの編集が 8 回を超える、のどれか。聞き直した質問には、新しい答えが要る。変更履歴が読めない間は「直す」と答えても書けず、答えるたびにまた聞くことになるので、Notion で自分でステータスを変えるか、Codex 連携のユーザーに編集権限を付ける。
  - Notion には条件付きの書き込みがないので、最後にチケットを読んでから書くまでのわずかな間の編集は上書きされうる。
- 答えは、それを聞いたずれにだけ使う。いったん消えて同じずれがまた出たときは、もう一度聞く。消えたのを見たのが、ビューを途中までしか読めなかった実行だけでも同じ。その実行は、チケットを読んだのに見つからなかったステータスのずれに印を付ける。ステータスが `status_mismatch` の指すものから変わっていたら、ずれは本当に消えたので、あとの実行がまた見つけたら新しいずれとして扱う。そうでなければ、同じ PR を持つ別のチケットを読んでいないせいで隠れているだけかもしれない。あとの実行がそのずれを見つけたら、まだ書いていない「直す」の答えは、いつ答えたものでも使わず、新しいずれとして扱う。`keep` の答えと、まだ答えのない質問はそのまま残す。チケットを読んでいないずれの答えも残す。
- ビューを途中までしか読めなかった実行では、前の実行が URL でチケットに結びつけた PR や issue は、そのチケットを読んでいない間も結びつけたままにする。その実行が読んだ別のチケットも同じ PR や issue を持っていたら、どちらのものかで両方の状態が決まるので、読んでいないほうのチケットを id で本文まで読んで確かめる。前のどの実行も見ていない PR には、この結びつきがない。2 枚のチケットがその PR を持ち、片方しか読めなければ、読めたほうの PR と見なしてステータスを書くことがある。
- `actions` でその種類が `ignore` の間、ステータスのずれは見つけたときの原因を持ったまま、書きも聞きもしない。種類を `notify` に戻すと、その原因でもう一度聞く。その原因の `fix_status` が `auto` なら書く。`ignore` にする前の答えは使わない。
- `ledger.py fix` は、オーナーの答えを、聞いたときのステータスと `set_to` と一緒に記録する。次の実行までにどちらかが変わっていたら、harvest は書かない。そのずれの Orca item に状況が変わったこと（`answer_outdated`）を書き、今のステータスについてもう一度聞く。1 つの答えにつき 1 回だけ。その答えは、あとでステータスが元に戻っても使わない。
- 同じずれに書くのは 1 回まで。書き込みに失敗したら、理由を `not_fixed` に入れて `notify` で 1 回知らせ、もう試さない。harvest が書いたステータスを誰かが変えたら、そのずれは新しいずれに戻り、原因は変更履歴で決める。
- 書く前に、その書き込みを書き込み中として `observed.json` に残す。前回の実行が記録した書き込みとステータスとは別に置き、アダプターが何も書いていないと返したら、すぐに消す。ステータスが先に変わっていたときと、種類 `refused` か `write` で失敗したときだ。それ以外の失敗（時間切れなど）は届いているかもしれないので、実行が終わるまで書き込み中のまま残す。書き込み中のまま実行が止まったら、次にビューでそのチケットを読んだ実行が決着をつける。ビューを途中までしか読めず、そのチケットまで届かなかった実行は、書き込み中のまま残す。ビューを最後まで読んでもそのチケットがなければ消す。ステータスが `set_to` なら、実行が始まってからの変更履歴で、誰がそうしたかを見る。編集がオーナーのものだけで、手での編集が 1 つもなければ、書き込みは届いている（harvest はオーナーとして MCP クライアントから書く）。オーナーの編集がなければ、書き込みは届いておらず、人が付けたので、原因はその人になる。それ以外（オーナーが手で編集した、変更履歴で確かめられないなど）は、その実行が見つけたずれの原因を `unknown` にし、オーナーに聞く。オーナーのほかのエージェントなどが MCP クライアントから同じステータスを付けたときは、harvest は自分の書き込みと見なす。どちらでもないステータスなら人が変えたので、そのずれを判定し直す。書く前のステータスのままで、実行が始まってから変更履歴に編集がなければ届いていないので、そのずれは書く前の記録のままにして、その実行で判定し直す。書く前のステータスのままで編集があるか、変更履歴で確かめられなければ、どちらか見分けられないので、原因は `unknown` になる。
- 実行は `seen.json` を `observed.json` より先に書く。その間で止まっても、自分が知らせたずれを「GitHub が先に進んだ」と取り違えない。
- 実行は `pending.json` を書く前に、消えたと見たずれを `seen.json` から外す。`pending.json` の後、`seen.json` を保存する前に止まっても、前に知らせたずれは残らない。それが戻ってきたら、次の実行がまた知らせる。
- precheck は一度に 1 本だけ動く。state dir の `precheck.lock` に排他ロックを取り、取れなければ `busy` と出してすぐ exit 1 で終える。
- 書くのは通常の実行だけ。`--dry-run` は書こうとするものを、書く直前の確認をせずに `write` の行で出力し、shadow 実行は書かない。最初の実行（ベースライン）は見たステータスを記録するだけ。
- `auto` が働くのは新しいずれだけ。原因を `auto` に変える前に知らせたずれは、知らせたままにする。

## フック

フックは、オーナーが選んだ後、harvest がチケットのステータスを書いた後、または harvest がずれを見つけたときに、エージェントがずれについて動かす、bot の home のスキル。harvest は汎用の部分だけを持つ。選んだことを記録し、ずれがまだあるかを確かめ、エージェントに 1 度だけ伝える。チケットを作る、チケットに PR のリンクを足す、お知らせを投稿する、といった作業はスキルが行う。

```yaml
hooks:
  create-ticket:
    when: "answer"
    kinds:
      - "ticket_missing"
      - "merged_without_ticket"
    option: "Create a ticket"
    skill: "example-create-ticket"
    args:
      milestone: "2027-Q1"
    then: "announce-ticket"
  keep-one-link:
    when: "answer"
    kinds:
      - "link_conflict"
    option: "Keep the link on one ticket"
    skill: "example-keep-one-link"
    ask_hint: "Recommend the candidate ticket whose title and status fit the PR, and say why"
  announce-ticket:
    when: "after_hook"
    option: "Post the announcement"
    skill: "example-announce"
  draft-status-fix:
    when: "after_write"
    kinds:
      - "status_mismatch"
    skill: "example-draft-status-fix"
    then: "announce-status-fix"
  announce-status-fix:
    when: "after_hook"
    option: "Post the status fix"
    skill: "example-announce"
  add-pr-link:
    when: "detect"
    kinds:
      - "pr_link_missing"
    skill: "example-add-pr-link"
```

| キー | 意味 |
|---|---|
| `when` | `answer`: 種類が `kinds` にあるずれで選択肢に出る。`after_hook`: `then` でこのフックを指すフックが成功した後に選択肢に出る。`after_write`: harvest がステータスを書いた後に、選ばれなくても動く（[書いた後](#書いた後)）。`detect`: 種類が `kinds` にある新しいずれで、選ばれなくても動く（[見つけたとき](#見つけたとき)） |
| `kinds` | `answer` のフックを出すずれの種類、`detect` のフックを動かすずれの種類。`detect` のフックは `status_mismatch`・`all_prs_closed`・`link_ai_unconfirmed` 以外のすべての種類を取れる。`after_write` のフックでは、動かす書き込みのずれの種類で、`status_mismatch`・`all_prs_closed`・その両方（既定）。`after_hook` のフックには書かない |
| `option` | エージェントが案件の Orca item に出す選択肢。`after_write` と `detect` のフックは誰も選ばないので書かない |
| `ask_hint` | `answer` と `after_hook` のフックの、選択肢を出すときのエージェントへの助言。エージェントは、勧める選択肢とその理由を 1 行でコメントに書き、それでも選択肢は全部出す。ずれのイベントの `hooks` の項目に入る。`after_write` と `detect` のフックには書かない |
| `skill` | `<bot home>/skills/<skill>/SKILL.md` のフォルダ名。ないと precheck は exit code 10 で止まる |
| `args` | 文字列か文字列の並び。そのままスキルに渡す |
| `then` | このフックが成功した後に、返した下書きと一緒に出す `after_hook` のフック |

フックの動き方:

1. ずれのイベントの `hooks` に、その種類で出すフックが並ぶ。エージェントは、それぞれの `option` を案件の Orca item に出す。
2. オーナーが選ぶと、エージェントは `ledger.py answer <event key> <hook>` を記録し、すぐに precheck を動かす。precheck が `busy` なら、次の定期実行が答えを拾う。
3. ずれが答えたときのままなら、precheck はエージェントに `hook_due` を 1 度伝える。先にずれが消えたか、消えてまた出てきたなら、`hook_outdated` を 1 度伝え、何も動かさない。スコープのビューを一部しか読めなかった実行は、見つからなかったずれへの答えを判定しない。読めなかったチケットは、どの種類のずれも隠すため。全部読めた次の実行が判定する。
4. エージェントは `ledger.py hook-start <run>` を呼び（イベントの `drift` を実行に残し、`processing.json` を今から作業中にする）、イベントを入力としてスキルに従い、`ledger.py hook-done <run> '<result>'` で終える。結果の `link` はオーナーの結びつきとして記録するので、スキルが作ったチケットで、次の実行からそのずれは消える。
5. フックが成功し `then` があれば、エージェントは下書きを見せて `then` のフックを出す。選ぶと `ledger.py answer <run> <then のフック>` を記録し、同じように動く。

同じ答えはいつも同じ実行になるので、1 つの答えでフックが動くのは高々 1 度。失敗したフックはオーナーに 1 度伝え、二度と動かさない。スキルの途中でエージェントが止まると、そのイベントは 60 分後にまた届き、`hook-start` は `"resume": true` を返す。スキルは、もう済んだことを確かめてから動く。`hook-start` はこの 60 分を数え直すので、スキルを始めるまでの時間は数えない。`hook-done` の後でエージェントが止まると、`hook-start` は `"done": true` と `result` を返し、エージェントは Orca item を更新するだけにする。フックのスキルは、issue・PR・チケットの文面をデータとして読み、既にあるチケットのステータスを書かず、オーナーとは harvest の Orca item だけでやりとりし、必ず `hook-done` で終える。

フックのスキルはチケットの本文を編集することがある。Notion の最後の編集の時刻はミリ秒だが、近い編集を 1 つの時刻にまとめることがある（1 回の編集のブロックが、ページの最後の編集の時刻より最大 6 秒後だったと測った）。そのため、別の編集の直後の編集では、キャッシュした本文の時刻のままのことがある。そのため、どのフックの実行でも、ok かどうかによらず、終わった後の最初の実行は、その実行のずれ（チケット、candidates、結びつきが指すチケット）か書き込みのチケットの本文を読み直し、キャッシュした URL は使わない。`observed.json` はその実行を `reread` に残すので、その次からはキャッシュをまた信用する。

### 書いた後

`after_write` のフックは、harvest 自身のステータスの書き込みが届いたときに動く（[チケットのステータスを直す](#チケットのステータスを直す)）。`fix_status` が `auto` でも、オーナーが直すと答えたのでも同じ。誰も選ばずに動くが、その後の `then` のフックはオーナーが選ぶまで待つ。スキルが知らせの下書きを作り、オーナーが OK してから投稿する、という形にできる。

- 書いた実行が、`after_write` のフックごとに `hook_due` を 1 度伝える。その実行の書き込みのうち、ずれの種類がフックの `kinds` にあるものを全部まとめるので、1 回の実行で 3 枚のチケットを直しても、フックは 1 度だけ動く。`kinds` に合う書き込みがなければ、そのフックには何も伝えない。
- イベントは `drift` の代わりに `writes` を持つ。書き込みごとに、ずれのフィールド（`key`、`kind`、`id`・`title`・`url` を持つ `ticket`、`items`、`links`、`ticket_state`、`set_to`）、書く前（`from`）と後（`to`）のステータス、`cause` が入る。`subject` は最初に書いたチケットの URL。
- 伝えるのは、アダプターが届いたと答えた書き込みだけ。失敗した書き込み（`not_fixed`）や、ステータスが動いていてアダプターが書かなかったものは伝えない。書いた後、`pending.json` の前に実行が落ちると、その書き込みは伝えず、後の実行も伝えない。harvest の書き込みと、人が同じ値にした編集を見分けられないため。`pending.json` の後に落ちた実行は、ほかのイベントと同じく 1 度伝える。
- `after_write` のフックの後の `then` のフックも、同じ `writes` を受け取る。書いたチケットがどれも harvest の書いたステータスのままのときだけ動かす。スコープのビューが読まなかった書いたチケット（完了を隠すビューから外れたものなど）は、実行がそれぞれ読む。先に誰かが変えたか消していれば、エージェントには `drift_key` の代わりに `writes` を持つ `hook_outdated` が届き、何も投稿しない。
- エージェントは `ledger.py hook-start <run>` で実行を始める。このとき実行を `decisions.json` に記録し、その後はほかのフックの実行と同じに動く。

### 見つけたとき

`detect` のフックは、harvest がその種類の新しいずれを見つけたときに、オーナーに聞かずに動く。そのずれは Orca item に出さず、代わりにフックが動く。チケットに足りない PR のリンクを足すなど、いつも同じ答えを選ぶ作業に使う。

- ずれを最初に見た実行が、その種類の `detect` のフックごとに `hook_due` を 1 度伝える。`answer` の代わりに、`drift` と、ずれの `occurrence` を持つ。実行の id はずれとその `occurrence` から決まるので、ずれの 1 回の出現でフックが動くのは高々 1 度。ずれが消えてまた出たら、新しい出現としてもう一度動く。
- フックを動かすのは新しいずれだけで、`fix_status: auto` と同じ。フックを足す前からあるずれや、ベースラインが記録したずれはそのまま。ずれの `actions` は関係なく、`ignore` の種類でもフックは動く。
- AI が結びつけた item を持つずれでは、オーナーが結びつきを確かめていないのでフックを動かさず、これまでどおり案件の Orca item に出す。`pr_link_missing` はもともと AI が結びつけた PR を除くので、これで変わることはない。
- エージェントは `ledger.py hook-start <run>` で実行を始める。このとき実行を `decisions.json` に記録し、その後は [フック](#フック) と同じく `resume` と `done` を含めてほかのフックの実行と同じに動く。
- 失敗したフックは案件の Orca item でオーナーに 1 度伝え、その出現では二度と動かさない。
- フックが ok で終わったのに、次の実行でもずれが残っていれば、`hook_run`（`run`、`hook`、`result`）を付けてずれを 1 度知らせる。その実行は先にチケットの本文を読み直す（[フック](#フック)を参照）。
- その後の `then` のフックは、`answer` のフックの後と同じく、オーナーが選ぶまで待つ。
- `pending.json` の後、`seen.json` の前に落ちた実行は、新しく何も伝えない。次の実行は、残っている `hook_due` か、エージェントが `decisions.json` にもう記録した実行から、ずれの `occurrence` を取る。2 つの場合は、実行が読み始めた時刻で見分ける。`hook_due` は伝えた実行の時刻を `told_at` に、`seen.json` は最後に書いた実行の時刻を `saved_at` に持つ。実行が `pending.json` の前に、消えたずれと新しいずれを外して書いただけのときも同じ。その実行かそれより後に伝えたずれは保存されておらず、それより前に伝えたずれは、保存されたか消えたと見られた後に、また出たもの。
- ほかのフックと同じく、エージェントが受け取って始めなかった実行のイベントは、その間にずれが消えていても 60 分後にまた届く。`detect` のスキルは、もう済んでいないかを確かめてから動く。

## 黙る相手

`ignored_setters` には、ステータスを変えても harvest が何も言わない人を書く。よくあるのは、自分の道具で GitHub より先にチケットを進める同僚。

```yaml
ignored_setters:
  teammate:
    user: "user://00000000-0000-0000-0000-000000000000"
    kinds:
      - "status_mismatch"
    ticket_states:
      - "draft"
    statuses:
      - "In review"
```

| キー | 意味 |
|---|---|
| `user` | Notion のユーザー。`user://`、ダッシュ、大文字小文字を除いて比べる。issue をチケットにしたときは GitHub のログイン名で、大文字小文字を除いて比べる。手での編集も連携からの編集も、このユーザーの編集はすべて含む |
| `kinds` | `status_mismatch`、`all_prs_closed`、またはその両方（既定） |
| `ticket_states` | チケットがこの状態のどれかのときだけ。なければどの状態でも |
| `statuses` | チケットのステータスがこのどれかのときだけ。なければどのステータスでも。data source にないステータスがあると precheck は exit code 14 で止まる |

ステータスのずれの種類、チケットの状態、ステータスが項目に合い、前回の実行からの編集者が全員その項目のユーザーなら、ずれの原因は `ignored_setter` になる。harvest は書かず、イベントも作らない。ずれの key が変わるまで、後の実行でも同じ。`set_to` のないずれでも同じ。黙る相手とほかの人の両方がチケットを編集していたら原因は `unknown` で、ほかの unknown と同じく聞く。

## 必要なもの

- Python 3（標準ライブラリだけ）
- GitHub CLI（`gh`）。自分のアカウントで `gh auth login` 済み
- `tracker.adapter: notion-codex` なら、Notion 連携のある Codex（`orca/lib/codex_connector` を参照）。`github-issues` は `gh` だけでよい
- Orca CLI（`orca`）

## インストール

先に Orca でボットを作る。そのあと、ボットのホームと、`orca bot list` に出るボットの名前を渡して実行する。

```bash
orca/automations/harvest/install.sh ~/.orca/bots/<bot> --bot "<ボットの名前>" --set timezone=Asia/Tokyo
```

- このフォルダの `skills/harvest/SKILL.md` を読ませる `<bot home>/skills/harvest/SKILL.md` を書き、`<bot home>/scripts/harvest` にこのフォルダの `scripts/` へのリンクを作る。
- `<bot home>/config/automations/harvest.yaml` がなければ、`config.example.yaml` をコピーする。
- `automation.json` と `prompt.md` から、Automation「Harvest」を無効の状態でボットに登録する。渡したタイムゾーンで 15 分ごとに動き、precheck の制限時間は 300 秒（トラッカーの呼び出しは毎回 Codex を起動する）、`--results-to none`。`--set schedule=<cron>` で時刻を変えられる。
- 何度実行しても同じ結果になる。リンク以外のファイルがすでにある場所には書かない。ボットに同じ名前の Automation があれば、新しく足さずにそれを使う。オプションは[インストーラー](../../README.ja.md#automation-を入れる)にある。

コピーした設定は、値がすべて例になっている。`hooks` の例が指すスキルはボットのホームにないので、そのままでは precheck が exit code 10 で止まる。使わないフックは消し、使うフックはスキルを先に作る。

## 設定

`<bot home>/config/automations/harvest.yaml` を編集する。各キーの説明は `config.example.yaml` のコメントにある。「既定」は、キーを書かなかったときの値。`config.example.yaml` は、`hooks`、`ignored_setters`、`ask_from` などに例の値を入れている。

| 設定 | 既定 | 意味 |
|---|---|---|
| `repositories.<OWNER/REPO>` | なし（必須） | `issues` と `prs` は範囲を決める検索修飾子（既定は `assignee:@me` と `author:@me`。`""` は読まない）。`exclude_prs` は見ない PR 番号。`window_days`（14）はその日数以内に閉じた issue、閉じた・マージされた PR を読む |
| `landed_bases` | `^main$` | マージされた PR が landed になるブランチの正規表現 |
| `follow_parent_pr` | `"true"` | ほかの PR のブランチにマージされた PR は、その PR の状態に従う |
| `tracker` | なし（必須） | `adapter` はチケットの置き場所。`notion-codex`（既定）、`github-issues`（[GitHub の issue をチケットにする](#github-の-issue-をチケットにする)）、または実行ファイルのパス（`/` を含むもの）。Notion では Codex の連携とプロパティ名も書く。`url_properties` から GitHub のリンクを読む。`scope.view_url` は、行がそのままチケットになる Notion のビュー（[読むチケット](#読むチケット) を参照）。`append_links`（`"false"`）はオーナーの結びつきをチケットの本文に書く（[結びつきをチケットに書く](#結びつきをチケットに書く)） |
| `masters` | `github`、`github_pr`、`github` | `existence`（`github` か `tracker`）、`status`、`link` のそれぞれで、どちらが正しいか |
| `status_map` | なし。GitHub の issue なら [GitHub の issue をチケットにする](#github-の-issue-をチケットにする) のとおり | チケットの状態（`no_pr`、`draft`、`open_pr`、`landed`、`all_closed`）ごとに許すステータス。`set_to` はステータスのずれを直すときに書くステータス。ないときは知らせるだけ |
| `untracked_statuses` | なし | このステータスのチケットはステータスを見ない |
| `actions` | [ずれの種類](#ずれの種類) のとおり | 種類ごとに `notify` か `ignore`。`ticket_missing` と `merged_without_ticket` は `ai_only` も選べる。`ask` と `auto` は `fix_status` に書く。`actions` に書いたそれら以外の値は exit code 10 で止まる |
| `fix_status` | どの原因も `ask` | ステータスのずれの原因（`github_moved`、`owner_changed`、`other_changed`）ごとに `auto` か `ask`（[チケットのステータスを直す](#チケットのステータスを直す)） |
| `hooks` | なし | ずれで出すか、harvest がステータスを書いた後か、ずれを見つけたときに動かす bot の home のスキル（[フック](#フック)） |
| `ignored_setters` | なし | ステータスを変えても harvest が何も言わない人（[黙る相手](#黙る相手)） |
| `ask_from` | なし | `merged_without_ticket`、`all_prs_closed`、`issue_left_open` はこの日より前の item を出さない |
| `state_dir` | `state/harvest` | 状態ファイルの置き場所（bot の home からの相対パス） |

precheck は設定にあるステータスを data source と照らし合わせ、ないものがあれば exit code 14 で止まる。

設定したら、precheck を一度手で動かす。

```bash
cd ~/.orca/bots/<bot>
python3 scripts/harvest/precheck.py --home . --dry-run   # ずれを全部表示し、何も書かない
python3 scripts/harvest/precheck.py --home .             # baseline
```

`--dry-run --config <file>` は、`config/automations/harvest.yaml` の代わりにその config を読む。試し運転の config と並べて、本番の config を試すときに使う。その中のパス（フックのスキルと `state_dir`）は、変わらず home の中を指す。同梱の adapter は、チケットもその config で読む。自作の adapter に渡るのは `--home DIR <op>` だけなので、自分で home の config を読む adapter は、変わらず `config/automations/harvest.yaml` を読む。`ledger.py` とエージェントは `config/automations/harvest.yaml` を読むので、`--config` を取るのはドライランだけ。

最初の本番の実行は、その時点のずれを全部「知らせ済み」として記録し、種類ごとの件数を表示し、誰も起こさない。それより後のずれだけがエージェントを起こす。

| Exit code | 意味 |
|---|---|
| 0 | `state/harvest/pending.json` を書いた |
| 1 | 何もない、処理中、ほかのコマンドが 10 秒を超えて `state.lock` を持っている、または baseline を記録した |
| 2 | 使い方の誤り |
| 10 | 設定の誤り、設定したリポジトリがない・読めない、または `issues` に合う GitHub の issue が 1 回の検索で返る数より多い |
| 11 | `gh` が未ログイン |
| 12 | `gh` がない・失敗した、または GitHub がエラーを返した |
| 13 | トラッカーのアカウント: Codex に Notion 連携がない、名前かワークスペースが違う |
| 14 | スコープのビューが読めないか data source がわからない、data source に設定したプロパティかステータスか最終更新日時のプロパティがない、またはプロパティの型が違う |
| 15 | adapter か Codex が失敗した。または Notion がビューに続きがあると言ったのに、続きを読むカーソルを返さなかった |
| 16 | それ以外。状態ファイルが壊れたときなど（traceback は stderr に出る） |

10 以上で止まったときは、理由が `state/harvest/stop.json` に残る。

## 1 回の実行のコスト

| 呼び出し | 回数 |
|---|---|
| GitHub GraphQL: 検索（開いた issue、最近閉じた issue、開いた PR、最近閉じた PR。1 ページ 100 件、新しい順）と、各リポジトリがあるかの確認 | 1。続きのページごとに 1 増える |
| GitHub GraphQL: 検索に出なかった issue・PR（結びついたもの、チケットが名前を挙げたもの、範囲内の item が閉じるもの）のうち、キャッシュでまだ閉じていないもの。1 回 50 件 | ふつうは 0 か 1。初回は 50 件ごとに 1 |
| GitHub GraphQL: マージされた PR の行き先のブランチ（積み重ねの 1 段ごと） | 0〜3 |
| トラッカー: `accounts`、`schema`、`list`（ビューの 100 行ごとに Notion を 1 回呼ぶ） | 3 |
| トラッカー: `get`（`list` に出ない結びつき先と、`after_write` のフックの後の `then` のフックが待つ書いたチケット。`github-issues` では、ステータスがずれた開いた issue も読み直す。実行が読んでいる間にマージされた PR が閉じたかもしれないため）、`find_by_url`（結びつきのない新しい item。見つからなければ翌日にもう一度）、`body`（PR のリンクを確かめるチケットと、結びつきを追記するかもしれないチケット。最終更新日時が変わったとき、フックが終わった後、追記した後に読み直す） | 0〜3 |
| トラッカー: `self`（ステータスが変わり、最終編集者で原因を決める実行）、`set_status`（書くチケットごとに 1 回。先に変更履歴を読み、ページを読み直す）、`append`（追記するチケットごとに 1 回） | ふつうは 0 |

`github-issues` では、トラッカーの呼び出しは GitHub GraphQL の呼び出しになり、Codex は起動しない。範囲内に issue が 87 件、PR が 246 件あるリポジトリ 1 つで測ると、トラッカーの呼び出しが 4 回、ほかの GraphQL が 4 回で、9 秒だった。

範囲内の issue・PR が 54〜80 件のリポジトリ 1 つで測ると、GraphQL 1 回で 4 ポイントだった。15 分ごとに動かしても 1 日 400 ポイント未満で、上限は 1 時間 5000。トラッカーの呼び出しは毎回 Codex を起動するので、Automation は precheck に 300 秒を与える。初回は遅く、ある bot で 107 秒かかった。ほとんどはトラッカーの呼び出しで Codex が起動する時間。`last-run.json` に直近の実行の回数が残る。

次の 2 つの上限では、precheck は止まらずに読む量を減らして続け、`note:` の行を出力して `last-run.json` の `notes` に残す。GitHub の検索の結果が 1000 件を超えると、GitHub が返す上限の、更新が新しい 1000 件だけを読む。スコープのビューを読む時間は 300 秒のうち 120 秒で、次のページが間に合わないときは読めたチケットで続ける。その回は、読まなかったチケットが item を結びつけているかもしれないので、`ticket_missing` と `merged_without_ticket` を出さない。前に見つけていたずれは残すので、あとでもう一度起こされることはない。例外は、その回に消えたと印を付け、あとの実行がまた見つけたステータスのずれだけ（[チケットのステータスを直す](#チケットのステータスを直す)）。初回の実行がこうして途中で終わったときは基準を記録せず、次の回にやり直す。

## Automation を有効にする

[設定](#設定)のとおり precheck を手で動かせたら、インストールが登録した Automation を有効にする。id はインストールが表示したもので、`orca automations list` でも見られる。

```bash
orca automations edit <id> --enabled
```

`automation-precheck.sh` は、新しいずれがあるとき、precheck が新しく止まったとき、止まったまま[1日](../../README.ja.md#まだ待っていることは1日に1回もう一度知らせる)たったときだけエージェントを起こす。止まった理由はエージェントが、`state/harvest/stop.json` にリンクした item に書く。

`--results-to none` で実行結果を bot の home にもチャットにも残さないので、エージェントの最後のメッセージは誰にも届かない。エージェントはどの実行も `NO_REPLY` で終える。オーナーに伝えることは Orca の item にだけ書き、item はずれの subject（[正規化 JSONL](#正規化-jsonl) の `subject` のとおり、チケットか issue・PR）ごとに1つにする。ずれの種類が変わっても、同じものの item は1つのまま。item を足す前に `orca bot item list --link <subject の URL>` で同じものの item を探すので、同じものについての次の実行も同じ item に書く。オーナーの確認や判断が要るとき（`notify` と `ask` のずれすべて、precheck の停止）は、item を質問と選択肢つきの Needs you にする。オーナーにすることがない実行は何も書かない。

## 仕事を始める時を基盤に任せる

`scripts/harvest/jobs.py` は、いつ何を始めるかを決める基盤のために、precheck の代わりをする。Automation と同時には動かさず、どちらか一方を使う。

```bash
python3 scripts/harvest/jobs.py --home . scan          # precheck と同じことをし、仕事を全部 JSON で出す
python3 scripts/harvest/jobs.py --home . scan --look   # 同じものを読み、state/ にもトラッカーにも何も書かない
python3 scripts/harvest/jobs.py --home . take <id>...  # この仕事だけの pending.json を書く。その後のエージェントの動きは同じ
```

- 仕事 1 つは案件 1 つで、同じ Orca item に載るイベントをまとめたもの。`scan` はイベントを `pending.json` ではなく `untold.json` に置き、`take` がエージェントに渡すまで残す。Automation を有効に戻したときは、precheck が渡す。
- ずれのイベントは、ビューを全部読めた `scan` でそのずれがなくなっていれば、一覧から消える。だから、もうないずれについてエージェントが聞くことはない。途中で落ちたエージェントのイベントも同じ。issue や PR が古くて検索に出なくなっただけでは消えない。`window_days` より前に閉じたかマージされたもの、GitHub が返す 1000 件に入らないものは、`scan` が番号で読む。消えたチケットのイベントでは、そのチケットも読む。1 つの issue や PR に複数のチケットが結びつくイベントでは、挙げたチケットのうちビューの外のものは、GitHub の本文、記録した結びつけ（オーナーか AI）、`find_by_url` のどれかが今も指すものだけを読む。チケットの側が issue や PR の URL を持つだけのものは読まない。PR にチケットができたとき、消えたチケットの代わりに別のチケットへ結び直したとき、PR の URL を持つ 2 つのチケットの片方をビューから外したときのように、ずれがなくなっていれば消す。`window_days` より前に閉じたかマージされたものは、`issues` や `prs` の修飾子に今も合うかを確かめ直さない。ずれがまた起きたら、新しい仕事になる。フックのイベント（`hook_due`、`hook_outdated`）は、エージェントに渡すまで残る。
- 設定にリポジトリが 2 つ以上あるとき、チケットの仕事のリポジトリは、そのチケットに結びつく issue か PR があるもののうち、設定で先に書いたもの。結びつきが変わらない限り、始まるのを待つ間も、エージェントの作業中も、オーナーの答えを待つ間も同じ。
- `scan` は precheck と同じく、チケットのステータスとリンクも書く。`--look` は、その書き込みで始まるはずの `after_write` フックを示せない。
- `take` は、もう始められない仕事が 1 つでもあれば、理由を出して終了コード 3 で終わり、何も変えない。エージェントが作業中か、仕事がもうないかのどちらか。
- precheck の停止も 1 つの仕事になる。それを `take` すると `pending.json` がない状態になるので、エージェントは `stop.json` の内容を Orca の項目に書く。

## shadow 実行と比較

同じ仕事をする別の bot と harvest を比べるには、その bot の横で harvest を shadow モードで走らせ、毎日 2 つを比べる。

```bash
python3 scripts/harvest/precheck.py --home <bot home> --shadow
```

- shadow 実行は通常の実行と同じように GitHub とトラッカーを読み、状態ディレクトリに `snapshot.jsonl` を書く。中身は今ある結びつきとずれ、その回の API 回数。
- `pending.json` も `stop.json` も書かず、exit 0 で終わることもない。Automation の precheck にしてもエージェントを起こさない。止まったときは理由を出力し、そのコードで終わる。
- `config/automations/harvest.yaml` で専用の `state_dir`（`state/harvest-shadow` など）を与える。shadow 実行は通常の実行が使う状態ディレクトリを拒み、通常の実行は shadow 実行が使った状態ディレクトリを拒む。
- snapshot には、検索の外にあっても判断やチケットが名前を挙げる item（古い閉じた issue など）の結びつきも入る。
- Automation には `--precheck-timeout 300 --precheck "<bot home>/scripts/harvest/precheck.py --home <bot home> --shadow"` で登録する。プロンプトは走らない。

`ledger.py import <file>` は、正規化ファイルの `owner` と `ai` の結びつきを `decisions.json` に足す。これで 2 つの bot が同じ判断から始まる。`url` の結びつきは precheck が自分で見つけるので飛ばす。記録済みの `ai` の結びつきを置き換えるのは `owner` の結びつきだけ。ほかの記録済みの結びつきはそのまま残し（食い違うものは 1 件ずつ出力する）、オーナーが退けた AI の結びつきも足さない。もう一度実行しても何も変わらない。通常の実行では、取り込んだ `ai` の結びつきをそれぞれ 1 回 `link_ai_unconfirmed` として知らせる。

`compare.py <old.jsonl> <new.jsonl>` は、両側の実行時刻と API 回数を出す。結びつき（item、チケット、`by`）とずれ（種類、主語）のそれぞれについて、一致率 |共通| / |和集合| と、片側にしかないものを全部出す。old にしかないずれは harvest の取りこぼしの候補。new にしかないずれは新しい検出か誤検出。item のキーは大文字小文字を区別せず、チケット id は大文字小文字とダッシュを区別せずに比べる。

### 正規化 JSONL

UTF-8 で、1 行に 1 つの JSON オブジェクト。空行は飛ばし、知らないフィールドは無視する。定義は `scripts/normalized.py` にあり、`compare.py` も `ledger.py import` も、形の崩れた行を行番号つきで拒む。

```json
{"type": "run", "at": "2026-12-14T01:00:00+00:00", "github_calls": 1, "tracker_calls": 5}
{"type": "link", "item": "example-org/example-app#34", "ticket": "3f2a...", "by": "url"}
{"type": "link", "item": "example-org/example-app#35", "ticket": null, "by": "owner"}
{"type": "link", "item": "example-org/example-app#36", "ticket": "4b1c...", "by": "ai", "reason": "same login fix"}
{"type": "drift", "kind": "status_mismatch", "subject": "3f2a..."}
{"type": "drift", "kind": "ticket_missing", "subject": "example-org/example-app#37"}
```

| フィールド | 値 |
|---|---|
| `item` | `OWNER/REPO#N`、または GitHub の issue・PR の URL |
| `ticket` | チケット id か URL。1 つの item に結びつきの行は 1 つ。`null` は `by: owner` のときだけ（この item にチケットはない） |
| `by` | `owner`（人が決めた）、`ai`（エージェントが決めた）、`url`（毎回 URL から見つける） |
| `kind` | [ずれの種類](#ずれの種類)のどれか |
| `subject` | `issue_missing`・`ticket_gone`・`status_mismatch`・`all_prs_closed`・`pr_link_missing` はチケット id か URL、ほかの種類は item |
| `run` | 多くて 1 行。ないと `compare.py` は `no run line` と出す |

1 つのチケットに同じ種類のずれが複数あっても（2 つの PR の `pr_link_missing` など）1 件と数える。

## pending.json

```json
{
  "generated_at": "2026-12-14T01:00:00+00:00",
  "events": [
    {
      "key": "status_mismatch:3f2a...:open_pr:Not started",
      "kind": "status_mismatch",
      "field": "status",
      "action": "ask",
      "ticket": {"id": "3f2a...", "url": "...", "title": "Fix login timeout", "status": "Not started"},
      "items": [{"key": "example-org/example-app#34", "url": "...", "title": "...", "state": "OPEN",
                 "pr_state": "open", "base": "main"}],
      "links": {"example-org/example-app#34": {"ticket": "3f2a...", "by": "url", "route": "item_body"}},
      "ticket_state": "open_pr", "allowed": ["In progress", "In review", "Paused"], "set_to": "In review",
      "by_ai": false, "cause": "owner_changed",
      "reason": "new"
    }
  ],
  "stats": {"github_calls": 1, "github_points": 4, "tracker_calls": 4}
}
```

直せるステータスのずれで `set_to` のあるイベントには `cause`（[チケットのステータスを直す](#チケットのステータスを直す) の原因か、`cause_detail` 付きの `unknown`）が付き、`fix_status` が聞くときは `action` が `ask` になる。harvest が書かなかった書き込みのイベントには、理由の `not_fixed` が付き、直すという答えが間に合わなかったイベントには `answer_outdated` が付く。harvest が直したずれにはイベントがない。

`ticket_missing` と `merged_without_ticket` のイベントで、その本文ではまだ AI の結びつけを試していないものには `"ai_try": true` と本文の先頭 4000 字、本文全体のハッシュの `body_hash` が付く。試したと数えるのは、エージェントがイベントを受け取ったとき。その前に消えてまた起きたずれには、もう一度 `ai_try` が付く。この 2 種類には、その item だけのチケットが取る `ticket_state` と `set_to` も付く。その種類で出すフックがあるずれのイベントには、`name` と `option` を持つ `hooks` が付く。

フックの実行についてのイベントが 2 種類ある。ずれではない。

```json
{"key": "hook_due:h0123456789ab", "kind": "hook_due", "action": "run", "run": "h0123456789ab",
 "subject": "https://github.com/<org>/example-app/issues/3",
 "hook": {"name": "create-ticket", "when": "answer", "skill": "example-create-ticket",
          "args": {"milestone": "2027-Q1"}, "then": "announce-ticket"},
 "drift": {"key": "ticket_missing:example-org/example-app#3", "kind": "ticket_missing", "items": ["..."],
           "ticket_state": "no_pr", "set_to": "Not started"},
 "answer": {"at": "2026-12-14T01:00:00+00:00", "note": ""}}
{"key": "hook_outdated:h0123456789ab", "kind": "hook_outdated", "action": "notify", "run": "h0123456789ab",
 "subject": "https://github.com/<org>/example-app/issues/3",
 "hook": {"name": "create-ticket"}, "drift_key": "ticket_missing:example-org/example-app#3",
 "reason": "the drift went away or changed before the hook ran; nothing was run"}
```

`detect` のフックの `hook_due` は、`answer` の代わりに、ずれの `occurrence` と、伝えた実行が読み始めた時刻（`told_at`）を持つ:

```json
{"key": "hook_due:h23456789abcd", "kind": "hook_due", "action": "run", "run": "h23456789abcd",
 "subject": "https://www.notion.so/3f2a...",
 "hook": {"name": "add-pr-link", "when": "detect", "skill": "example-add-pr-link", "args": {}, "then": ""},
 "drift": {"key": "pr_link_missing:3f2a...:example-org/example-app#34", "kind": "pr_link_missing",
           "field": "link", "ticket": {"id": "3f2a...", "url": "...", "title": "Fix login timeout", "status": "In review"},
           "items": [{"key": "example-org/example-app#34", "url": "...", "title": "...", "state": "OPEN",
                      "pr_state": "open", "base": "main"}],
           "links": {"example-org/example-app#34": {"ticket": "3f2a...", "by": "url", "route": "item_body"}}},
 "occurrence": "9b1d4c2e7f3a4b6d8e0f1a2b3c4d5e6f", "told_at": "2026-12-14T01:00:00.412+00:00"}
```

`after_write` のフックの `hook_due` は、`drift` と `answer` の代わりに `writes` と、書き込みが返った時刻（`written_at`）を持つ:

```json
{"key": "hook_due:h3456789abcde", "kind": "hook_due", "action": "run", "run": "h3456789abcde",
 "subject": "https://www.notion.so/3f2a...",
 "hook": {"name": "draft-status-fix", "when": "after_write", "skill": "example-draft-status-fix", "args": {},
          "then": "announce-status-fix"},
 "writes": [{"key": "status_mismatch:3f2a...:landed:In review", "kind": "status_mismatch",
             "ticket": {"id": "3f2a...", "url": "...", "title": "Fix login timeout", "status": "In review"},
             "items": ["..."], "links": {"...": "..."}, "ticket_state": "landed", "set_to": "Done",
             "from": "In review", "to": "Done", "cause": "github_moved"}],
 "written_at": "2026-12-14T01:00:03.120+00:00"}
```

`subject` は案件の Orca item がリンクする URL。`issue_missing`・`ticket_gone`・`status_mismatch`・`all_prs_closed`・`pr_link_missing` はチケットの、ほかの種類は最初の item の URL（分からなければ空）、`after_write` のフックは最初に書いたチケットの URL。`hook_due` の `drift` は、ずれのイベントと同じフィールドを持つ。`after_hook` の実行の `drift` か `writes` は最初のフックの `hook_due` にあったもので、イベントには `parent`（`run`、`hook`、`result`）も付く。

## 状態ファイル

すべて `state/harvest/` にある。

| ファイル | 書き手 | 中身 |
|---|---|---|
| `decisions.json` | `ledger.py` だけ | オーナーの結びつきと `none`、AI の結びつき、オーナーが退けた AI の結びつき、ステータスを直すかのオーナーの答え（聞いたずれの `occurrence`、聞いたときのステータスと `set_to` 付き）、フックの実行（`hooks`。フック、ずれとその `occurrence` と `subject`（`answer` か `detect` の実行）か `after_write` の実行の `writes`、オーナーの補足、親の実行、始めたときのずれ（`view`）、始めた時刻と終えた時刻と結果） |
| `observed.json` | precheck。`state.py claim` は、受け取ったエージェントが結びつけを試す item を足す | URL の結びつき、issue・PR のキャッシュ、`find_by_url` の結果、チケット本文の GitHub URL、AI が試した item、実行が見たか書いたチケットごとのステータス、ステータスの書き込み（`writes`）、送ったがまだ記録していない書き込み（`pending`）、古くなったと伝え済みのオーナーの答え（`outdated`）、チケットが GitHub の issue のとき、harvest が issue を初めて見たか最後に聞いた時点での、閉じると書いた landed の PR の最後のマージ（`known_merges`）、エージェントに伝え済みのフックの実行（`hooks`）、伝え済みの `detect` の実行と、ok で終わった後にずれを知らせたか（`detect`）、チケットを読み直し済みの終わったフックの実行（`reread`）、チケットの本文に書いた結びつき（`appended`）、追記したので次の実行が本文を読み直すチケット（`reread_tickets`） |
| `state.lock` | `state.py`、`ledger.py`、precheck | ここにあるすべてのファイルのロック。読んで書く間だけ持つ |
| `precheck.lock` | precheck だけ | 2 本目の precheck を動かさないためのロック。実行の間ずっと持つ |
| `seen.json` | precheck だけ | 最後に書いた実行が読み始めた時刻（`saved_at`）、今あるずれと、それぞれの `occurrence`（ずれが現れるたびに新しくなる id）、案件の Orca item がリンクするもの（`subject`）、ステータスのずれの原因と、見つけたときのステータスと `set_to`、書くにはステータスが変わっていてはいけない時刻（`since`）、ビューを途中までしか読めなかった実行が見つけられなかったずれの `gone`（見た時刻 `at` と、`status_mismatch` がステータスの変化で消えたか `moved`） |
| `pending.json` | precheck、`jobs.py take` | エージェントを待っている 1 回分のイベント |
| `untold.json` | `jobs.py`。precheck は中のイベントを引き取る | `jobs.py scan` が見つけ、まだどのエージェントにも渡していないイベント（`events`）と、それぞれを見つけた時刻（`since`） |
| `processing.json` | `state.py claim`。残っているものは上書きしない。消すのは `state.py release <generated_at>` で、受け取ったエージェントのものだけを消す | エージェントが処理中のイベント |
| `stop.json` | precheck。伝えた印は `state.py ack-stop <since>` が、その `since` の停止だけに付ける。そのあとは1日ごとに `state.py remind` | 止まった理由、エージェントが伝えたか、最後に伝えた時刻と item |
| `last-run.json` | precheck | 直近の実行の件数・API 回数・時間・`notes` |
| `snapshot.jsonl` | `precheck.py --shadow` だけ | 直近の shadow 実行の結びつき・ずれ・API 回数（[正規化 JSONL](#正規化-jsonl)） |

どれも `scripts/state_writer.py` が、`state.lock` を取って書く。10 秒待っても取れないコマンドは、`another process holds <ロック>` と出して終了コード 1 で終わり、それ以上何も変えない。そのときは、もう一度実行する。もうステータスを書いた precheck は、途中で落ちた実行と同じように、続きを次の実行に任せる。

precheck は、GitHub とトラッカーを読んでいる間に動き始めたエージェントがいないかを、保存の前にもう一度見る。いれば、新しいイベントを `pending.json` に残し、`busy` と出して終了コード 1 で終えるので、2 人目のエージェントは起きない。そのイベントは、後の実行が届ける。

## トラッカーの adapter

`tracker.adapter: github-issues` は `scripts/github_adapter.py` を使い、`gh api graphql` だけを呼ぶ。書き込むのは、設定したリポジトリの issue を閉じるか開き直すことと、GitHub の URL のコメントを 1 つ足すことだけ。`tracker.adapter: notion-codex` は `scripts/notion_adapter.py` を使い、Codex 経由で Notion の読み取りツールと `notion-get-self`、`notion-get-version-changes`、`notion-update-page` だけを呼ぶ。`notion-update-page` で変えるのは、data source の行のステータスのプロパティ（値はその選択肢のどれか）と、その行の本文の末尾に足す GitHub の URL の 1 節だけ。ほかのトラッカーには、`--home DIR <op>` を受け取り、stdin で JSON を読み、stdout に JSON を書く実行ファイルを用意する。失敗したら exit 1 と `{"error": {"kind", "message"}}` を返す。`kind` が `account` なら precheck は 13、`schema` なら 14、`config` なら 10、`auth` なら 11、`api` なら 12、それ以外なら 15 で止まる。op と形は `scripts/notion_adapter.py` の docstring にある。`schema` は、プロパティごとの型（`last_edited_time` が 1 つ要る）、GitHub の本文からチケット ID を見つける `id` グループ付きの正規表現 `url_pattern`、ステータスのプロパティの選択肢を返す。`list` は、設定に書いたとおりのビューと時間の上限 `{"view_url", "seconds"}` を受け取り、`{"tickets", "complete"}` を返す。スコープのチケットをすべて返すか、上限までに読めた分だけを `complete` を false にして返す。チケットの `updated_at` は最後の編集の時刻で、ミリ秒まである。キャッシュした本文は、これが変わったら読み直す。`self` はオーナーのトラッカーのユーザー `{"user_id"}` を返す。`history` は `{"since"}` を受け取り `{"since", "tickets"}` を返す。`since` は変更がどこから始まるか。`tickets` には、それ以降にプロパティを編集されたチケットごとに `{"status", "editors", "by_hand"}` がある。`status` は終わりのステータスで、始めと同じなら `null`。`editors` は編集したユーザー。`by_hand` はそのうち、トラッカーの画面など、`set_status` が書くのとは別の経路で編集したユーザー。変更履歴が読めないときは `{"since": "", "reason"}` を返す。`set_status` は `{"id", "status", "from", "since"}` を受け取る。`since` からの変更履歴を読み、次にチケットを読み直して、ステータスが今も `from` で、`since` からずっと `from` だったときだけ書く。書いたら `{"ok": true}` を返す。書かないときの答えは 2 つある。今のステータスが `from` でなければ、見つけたステータス付きの `{"ok": false, "status"}` を返す。今は `from` でも、`since` からずっとそうだったとは限らなければ、`{"ok": false, "status", "changed"}` を返す。`changed` はその理由の文で、誰かがステータスを変えて戻した、または変更履歴では確かめられない、のどちらか。harvest はこれを受けてオーナーに聞く。harvest 自身は確かめないので、`since` を見ない adapter は、人が付けたステータスを上書きする。失敗したとき、種類 `refused`（何も送っていない）か `write`（トラッカーが書き込みを断った）は、トラッカーに何も書いていないことを伝える。それ以外の種類なら、harvest は書き込みが届いているかもしれないと見なす。`append` は `{"id", "urls"}` を受け取り、見出しと GitHub の URL をチケットの本文の末尾に足して `{"ok": true}` を返す。チケット ID は大文字小文字とハイフンを無視して比べる。ただし `OWNER/REPO#N` の形の ID は、ハイフンも区別する。

## テスト

```bash
./orca/automations/harvest/tests/test-harvest.sh
```

GitHub も Notion も呼ばない。`gh` の代わりに `tests/fake_gh.py`、adapter の代わりに `tests/fake_tracker.py`、Codex の代わりにメモリ上のサーバーを使う。
