# orca

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

Orca のボットに入れる部品。ボットの持ち主が、Automation を選び、入れて、有効にするときに読む。

| Automation | すること | 動く間隔の既定 |
|---|---|---|
| [`aerosmith`](./automations/aerosmith/README.ja.md) | 自分に割り当てられた Notion のチケットか、[GitHub の issue](./automations/aerosmith/README.ja.md#github-の-issue-を拾う) から、PR を draft か Ready で作る | 30分 |
| [`moody-blues`](./automations/moody-blues/README.ja.md) | 自分の open な PR を、コードを変えないよう指示した別コンテキストの worker に検証させ、見つけた問題を証跡として残す | 1分 |
| [`crazy-diamond`](./automations/crazy-diamond/README.ja.md) | 自分の open な PR を見張り、新しいコンフリクト、CI の失敗、コメントを worker に片付けさせる | 1分 |
| [`harvest`](./automations/harvest/README.ja.md) | チケット・PR・issue を紐付けて、チケットの状態を管理する。状態の食い違いは、設定した原因のものだけ自動で直し、ほかは人に聞く | 15分 |
| [`sticky-fingers`](./automations/sticky-fingers/README.ja.md) | 人の承認だけを待っている PR を1件につき1回だけ聞き、「マージする」と答えたコミットをマージする | 自分では動かない。[`dark-factory`](../apps/dark-factory/README.ja.md) からだけ動く |
| [`hierophant-green`](./automations/hierophant-green/README.ja.md) | 登録した Slack のスレッドの、答えるべき書き込みに、期限まで代わりに答える | 1分 |

sticky-fingers のほかは、まず LLM を使わない precheck が動く。エージェントが起きるのは、することがあるときだけ。

ほかのフォルダ:

- [`plugins/bot-config/`](./plugins/bot-config/README.ja.md): worker のモデルと Automation の設定を、Orca の画面で直すプラグイン。
- [`lib/`](./lib/): Automation が共有するコードと、インストーラーの `install.py`。使い方は各ファイルの先頭にある。

## Automation を入れる

1. Orca でボットを作る。
2. その Automation の README の「必要なもの」をそろえる。
3. この checkout の直下で `install.sh` を動かす。ボットのホームと、`orca bot list` に出るボットの名前を渡す。

   ```bash
   orca/automations/<名前>/install.sh ~/.orca/bots/<bot> --bot "<ボットの名前>" --set timezone=Asia/Tokyo
   ```

4. `~/.orca/bots/<bot>/config/automations/<名前>.yaml` を自分の値に直す。
5. precheck を手で動かし、止まらないことを確かめる。Automation ごとのコマンドと、最初の記録の作り方は、その README にある。
6. 有効にする。`<id>` は `orca automations list` に出る。

   ```bash
   orca automations edit <id> --enabled
   ```

`install.sh` は次のことをする。何度動かしても結果は同じになる。

- ボットに `skills/<スキル>/SKILL.md` を書く。Orca がボットに出すのは本物のファイルだけなので、リンクにはしない。中身は、この checkout のスキルを読むようエージェントに伝える。
- `scripts/<名前>` を、この checkout の `scripts/` へのリンクにする。
- 設定ファイルがなければ、`config.example.yaml` をコピーする。
- Automation を無効の状態で作る。同じ名前のものがあれば、それを使い、`automation.json` と違う設定を表示する。

自分で書いたファイルは置き換えない。入力が足りない、ボットがない、同じ名前の Automation が2つある、のどれかなら、何も変えずに止まる。

| オプション | すること |
|---|---|
| `--set <入力>=<値>` | `timezone` や `schedule` などの入力を渡す。ターミナルでは、既定値のない入力を聞く。それ以外では止まり、足すべき `--set` を示す |
| `--name "<名前>"` | この名前の Automation（手で作ったものなど）を使う。以後のインストールでも毎回渡す |
| `--update` | 使う Automation の設定のうち、`automation.json` と違うものを書き換える。渡さなかった入力は保存されている値のまま。有効・無効は変えない |
| `--dry-run` | 何をするかを表示するだけで、何も変えない |

## 結果の受け取り方

Automation の実行は、伝えることを Orca の item にだけ書く。チャットには何も届かない。判断が要るときは、item が Needs you になる。答えは item に書く。

`aerosmith`、`moody-blues`、`crazy-diamond`、`harvest` は、precheck が設定や接続の誤りで止まったときも、item で知らせる。直るまで、[1日に1回](#まだ待っていることは1日に1回もう一度知らせる)もう一度知らせる。precheck の終了コードは、`0` ならエージェントを起こす、`1` ならすることがない、`10` 以上なら問題がある、という意味。

precheck の Python が落ちたときも、どの Automation も item で1回知らせる。スクリプトを読み込めない、例外が受け止められなかった、何かに kill された、のどれか。item は `state/<name>/crashes/` を指し、そこに1件ごとのファイルがある。誤りの種類と通った行が同じなら、同じ落ち方とみなす。もう一度知らせるのは、その落ち方が1週間なかったあとか、直したと答えたあとにまた起きたときだけ。時間切れになった precheck は、この方法では届かない。`orca automations runs --id <id>` に、飛ばした実行として出る。

### まだ待っていることは1日に1回もう一度知らせる

オーナーを待っていることがある間、Automation は、前に知らせてから24時間たつと、同じ item にもう一度書いて Needs you にする。新しい item は作らない。item の質問は、選択肢と一緒に残る。

| 待っていること | Automation | いつまで |
|---|---|---|
| 設定や接続の誤りで precheck が止まった | 5つすべて | 直るまで |
| Notion の列の間違い | moody-blues、crazy-diamond | 直るまで |
| 足りないスキル | moody-blues | 入れるまで |
| crazy-diamond の状態が読めない | moody-blues | 読めるようになるか、`crazy_diamond_outlook` の設定を消すまで |
| 回数の上限に達した PR と、worker が続けて失われた PR の質問 | crazy-diamond | 答えるか、回数を戻すか別の worker が始めるか、PR が閉じるまで |
| 上限で止まったタスクと、worker が失われたタスクの質問 | aerosmith | 答えるか、タスクを開き直すまで |

item の選択肢で答えると、その質問は終わる。自分の言葉のコメントで答えたときは、Orca では質問が開いたままなので、コメントを読んだエージェントが知らせを止める。時刻は分単位で正確ではない。24時間たったあとの、次の実行で届く。

## Automation の動き方

図の読み方は、どの Automation の README でも同じ。`Program`（プログラム）か `AI` の札があるカードは、仕事をするもの。札のないカードは、読む所、書く所、流れが止まる所。人がすることは `You` の枠にあり、人の答えにはオレンジの点が付く。点線は、設定したときだけ通る道で、ラベルは設定の名前。図の中の番号は、下の番号を指す。

1. [aerosmith がチケットから PR を作る](./automations/aerosmith/README.ja.md#詳しい流れ)
2. [moody-blues が PR を検証する](./automations/moody-blues/README.ja.md#詳しい流れ)
3. [crazy-diamond が PR を直す](./automations/crazy-diamond/README.ja.md#詳しい流れ)
4. [検証と修正を繰り返す](#検証と修正の繰り返し)
5. [harvest がチケット・PR・issue を紐付けて、状態を管理する](./automations/harvest/README.ja.md#詳しい流れ)

### 1回の実行

sticky-fingers のほかの Automation は、決めた時刻に precheck から始まる。precheck は、既定では AI を使わないプログラムで、することがなければそこで終わる。worker の報告と人の答えが届くと、エージェントがまた起きる。harvest、hierophant-green、sticky-fingers には worker がなく、エージェントが自分で仕事をする。hierophant-green の precheck が読むのは、Notion や GitHub ではなく Slack。

![1回の実行。プログラムの precheck が、決めた時刻に Notion や GitHub を読む。することがなければ、そこで終わり、AI は起きない。することがあるか、誤りで止まったときは、AI のエージェント（The agent）が起きて仕事を分ける。プログラムの待ちの列（Queue）が、始めてよいものを1つ選ぶ。AI の worker がその仕事をして、エージェントに報告する。人の判断が要るときは、エージェントが Orca の item で聞き（Needs you）、人の答えがエージェントに戻る。](./assets/one-run.svg)

### worker をもう1人始める空きがあるか

aerosmith、moody-blues、crazy-diamond は、マシンのメモリと CPU に空きがあるときだけ worker を始める。ほかの Automation、ほかのボット、人が手で始めた worker が何人いても、見るのは空きだけ。`max_parallel_workers` は、1つの Automation が同時に動かす数の上限のまま。

- **空きがある**とは、3 GB 以上空いていること。worker 1人と、テスト1回分にあたる。Linux では、プログラムがメモリを待っている時間が 5% 未満であることも要る。CPU にも空きが要る。直近 5 分のロードアベレージが、CPU 1つあたり 4 未満であること。短い山や、テスト1回分の負荷では待たせない。
- **一度に1人ずつ。** 1人始めたら、そのマシンの次の worker は 60 秒待つ。始めたばかりの worker のメモリは、少したたないと数字に出ないため。worker を始めるためにエージェントを起こした precheck は、そのエージェントのために順番を取っておく。長くて 2 分。その間にメモリが足りなくなっても、その worker は始まる。3つの Automation のエージェントは、どれも自分の順番を 90 秒まで待つ。だから1回の実行で、1分おきに何人か始められる。
- **優先順位が高く（数字が小さく）、同じ優先順位なら先に待ち始めたほうから始める。** Automation でも、チャットでも同じ。`--priority` は整数で、小さいほど先に動く（例：`10` は開いている PR や `main` の CI 失敗、`20` は重大 issue や差し込みの直接依頼、`30` はふだんの計画作業で省略時の既定、`40` は空き時間向け）。優先順位がない古い記録は `30` として扱う。待つように言われた側は、初めて聞いたときの順番を、始めてよいと言われるまで持つ。ほかがその側を待つのは、最後に聞いてから 5 分だけ。30 分ごとに聞く側のために、空いているマシンが止まることはない。その側がまた聞いたときに空きがあれば、同じ優先順位で後から待ち始めた側より先に始まる。2 時間聞きに来なければ、順番を失う。
- **空きがなければ、仕事は待ち行列に残り**、エージェントは起きない。空きを見つけた最初の precheck が始める。動いている worker は止めない。
- **自分の worker が1人も動いていない Automation** が空きを待つのは、長くて 30 分。いつも空きがないマシンで、永久に始まらなくなるのを防ぐため。30 分たつと、空きがなくても、ほかに誰が待っていても、1人始める。30 分は Automation ごとに、自分の worker が1人も動いていない間だけ数え、2 時間聞きに来なければ最初から数え直す。
- **メモリを読めないときや、この確認そのものが壊れたとき**は、空きがあるときと同じように、`max_parallel_workers` まで始める。precheck がそのことを出力する。CPU の混み具合だけが読めないときは、メモリだけで決める。

手やチャットから worker を始める前にも、同じように聞く。コマンドは理由を1行で出し、始めてよければ 0、待つなら 1 で終わる。0 のあと、次の worker は 60 秒待つ。`--who` には好きな名前を付け、毎回同じ名前で聞く。Automation と同じ列に並べる。`--priority` には整数の優先順位を渡せる（小さいほど先、既定 `30`）。1 のあとは、5 分以内にまた聞く。それを過ぎると、ほかが先に始めることがある。名前があれば、空きを待つのは長くて 30 分になる。自分の worker がもう動いているときは `--running` を付けると、この 30 分の扱いを受けない。名前なしで聞く人は、全員で1つの順番を共有する。`--look` を付けると、答えるだけで何も残さない。

```bash
python3 orca/lib/machine_gate.py worker --who my-chat --priority 30  # このリポジトリで動かす
python3 orca/lib/machine_gate.py worker --who my-chat --look
python3 orca/lib/machine_gate.py report                                # 始めた数、待った回数とその理由
```

環境変数 `DARK_FACTORY_GATE=off` で、この確認を切れる。数値は [`machine_gate.py`](./lib/machine_gate.py) の先頭の `Limits` にある。

### 検証と修正の繰り返し

crazy-diamond が push すると、新しい commit がまた CI と検証に戻る。1つの PR に push する回数の上限は、既定では、moody-blues の指摘で2回、ボットのコメントで5回、コンフリクト、CI の失敗、人のコメントでそれぞれ10回、全部で20回。ほかの誰かが push すると、0から数え直す。moody-blues は、`pass` も `fail` も Orca の item で人に知らせるだけで、質問はしない。点線をつなぐと、crazy-diamond が指摘を直し、決められないものだけを人に聞く。つながないときは、指摘をどうするかを人が決める。

![検証と修正の繰り返し。PR の新しい commit は CI に進む。CI が通ると、moody-blues の worker（AI）が検証し、pass か fail を検証結果のファイル（Result file）に残す。人は結果を読み、PR を ready にしてマージする。CI が落ちると、crazy-diamond のプログラムが push の回数を確かめる。上限より少なければ、worker（AI）が直して push し、新しい commit がまた同じ道を回る。上限に達すると、人が回数を戻すか、引き取る。verifier_artifacts_dir を設定すると、検証結果のファイルの指摘も crazy-diamond に届く。](./assets/verify-and-fix.svg)

## Notion のレポート

moody-blues と crazy-diamond は、扱った PR ごとにレポートを書く。検証で見つかったことと、指摘ごとに決めたことが載る。出し先は、それぞれの設定ファイルの `report_to` で決める。

| `report_to` | レポートの出し先 |
|---|---|
| `none`（既定） | どこにも出さない。ボットのホームに残る |
| `github` | PR。private か internal のリポジトリだけ。`repositories` に public のリポジトリがあると、precheck が設定エラーで止まる。GitHub から公開範囲を聞けないときは、レポートの中身を何も出さない |
| `notion` | PR とコミットごとに Notion のページ1つ。GitHub には、レポートの中身を何も出さない。コミットステータスを有効にしていれば、状態と件数だけを出し、リンクがそのページを開く |

`notion` を使う準備:

1. Codex に Notion をつなぐ。ボットはそのコネクタで書き、モデルは動かさない。
2. レポートを読んでよい人だけが見られるページを、Notion で決める。そのページを見られる人は、全員レポートを読める。
3. そのページにデータベースを作り、設定ファイルに書くところまで、プログラムに任せる。[`/dark-factory:setup`](../plugins/README.ja.md#dark-factory-を使い始める) は、ページを聞いてから、このプログラムを動かす。自分で動かすときは、レポートを書くボットの設定ファイルをすべて並べ、Codex の Notion コネクタの名前を渡す。

   ```bash
   python3 orca/lib/setup_report_database.py make --home ~/.orca/bots/<bot> --link "Example" --page <ページの URL> \
     ~/.orca/bots/<bot>/config/automations/moody-blues.yaml ~/.orca/bots/<bot>/config/automations/crazy-diamond.yaml
   ```

   並べた設定ファイルすべてに、データベースを1つだけ作る。どれかにデータベースがもう書いてあれば、作らずにそれを使う。Notion が作ったかどうか分からないときは、2つ目を作らず、エラー `unknown` で止まり、Notion で何を確かめるかを知らせる。`unknown` のときは、同じコマンドをもう一度動かさず、先に Notion でデータベースを探す。あれば、次の段落のとおり、`use` にその URL を渡す。ないと確かめたときだけ、`make` に `--not-in-notion` を付けて動かす。ほかの理由で設定を書く前に止まったときは、エラーが伝える原因を直して、同じコマンドをもう一度動かす。`--not-in-notion` を付けていたなら、付けたままにする。外すのは、エラーが外すよう伝えたとき、エラーが `busy` か `conflict` のとき、コマンドが答えを出さずに終わったときだけ。このときはデータベースがもうできているかもしれず、外して動かすと、それを使って続ける。作った物を Notion で消したときは、`--not-in-notion` を付けて動かすと、作り直す。

今あるデータベースを使うときは、先に Notion の共有の画面で、見られる人を確かめる。そのデータベースを見られる人は、全員レポートを読める。そのうえで、`make` と `--page` の代わりに、`use` と `--database <データベースの URL>` を渡す。データベースは何も変えない。列が合っていれば設定を書き、違っていれば違いを並べる。

データベースの列は次のとおり。名前と、2つのセレクトの選択肢は、[`report_page_text.py`](./lib/report_page_text.py) で決めている。

| 列 | 種類 | 入るもの |
|---|---|---|
| `タイトル` | タイトル | PR の番号とタイトル |
| `リポジトリ` | テキスト | `OWNER/REPO` |
| `PR の URL` | URL | PR の URL |
| `コミット` | テキスト | レポートの対象のコミット |
| `種類` | セレクト | `検証`（moody-blues）か `判断`（crazy-diamond） |
| `結果` | セレクト | `合格`、`不合格`（moody-blues）、`判断待ち`、`未対応あり`、`対応ずみ`（crazy-diamond） |
| `マージを止める指摘` | 数値 | マージを止める指摘の件数 |

設定ファイルには次が入る。`data_source` は、そのデータベースの data source の URL（Notion が示すもの）か、その UUID。

```yaml
report_to: notion
notion:
  link_name: "Example"   # Codex の Notion コネクタの名前
  data_source: "collection://00000000-0000-0000-0000-000000000000"
```

- **レポートが変わると、ページは上書きされる。** ページには書き込まない。レポートは、ボットのホームにある JSON からプログラムが作る。元になるのはその JSON である。
- **ページを書くあいだ、何も待たない。** precheck は、書くためのプロセスを別に起動して、先に進む。そのプロセスは 120 秒で終わり、残りは次の実行で書く。ページができるまで、コミットステータスのリンクは PR を開く。
- **ページより先にマージされたり閉じられたりした PR** も、リンクはページを開くようになる。後の precheck が、コミットステータスのリンクだけを 1 回書き直す。状態と文は変えない。GitHub が 403、404、422 で断ったときは、リンクは PR のまま残る。
- **Notion に書けないとき**も、コミットステータスは書く。代わりにレポートを GitHub に出すことはない。precheck がそのレポートの名前とエラーを stderr に出し、10 分たってからの実行でもう一度書く。ページがもうあるレポートも同じ。失敗した実行が頼んだこと（新しいページを作る、今のページに古い本文を書く）を、Notion が後から済ませることがあるため。それより遅れて済んだものは、2 枚目のページとして残るか、レポートが次に変わるまで古い本文のまま残る。
- **列が上の表と違うとき**は、moody-blues と crazy-diamond がそれぞれ、直すところを Orca の item（Needs you）で知らせ、直るまで[1日に1回](#まだ待っていることは1日に1回もう一度知らせる)もう一度知らせる。列がない、列の種類が違う、そのボットが書く選択肢がセレクトにない、の 3 つを見る。列が直るまでページは書かないが、ほかの仕事は止まらない。10 分ごとに見直し、直っていれば、待っているページをすべて書く。ボットが列を変えることはない。ほかの列や選択肢はあってよい。同じデータベースを使っていても、2 つのボットが別々に知らせる。
- **防げないこと:** public のリポジトリでは、直した diff から、何が問題だったかを推測できる。また、コミットメッセージ、PR の説明、返信に指摘の中身を書かないことは、AI への指示にすぎず、仕組みで止めてはいない。

## worker のモデル設定

worker のモデルは、次の順で見て、最初に見つかった設定を使う。

1. Automation の設定ファイルの `worker_models`（`aerosmith`、`moody-blues`、`crazy-diamond` だけ）
2. `~/.orca/bots/<bot>/config/worker-models.yaml`
3. `~/.orca/bots/_orca/worker-models.yaml`（すべてのボット）
4. どれにもなければ、ボットの agent の既定のモデル

2 と 3 のファイルには、coding agent の ID を並べる。

```yaml
antigravity:
  model: gemini-helium-xhigh
  fallbacks:
    - claude-opus-5-5-high
    - claude-sonnet-5-5-high
  min_remaining_percent: 5

claude:
  model: claude-opus-5-6
  effort: high
```

- 見つかった設定をひとまとめで使う。下の順の設定から項目を足すことはない。
- `model` は必須。`effort` は、渡さないなら行ごと省く。
- `fallbacks` と `min_remaining_percent`（既定 `5`）は `antigravity` だけで使える。週と5時間の利用枠のうち、少ないほうの残りがこの % を下回ると、次の候補に切り替わる。どの候補も下回るときは、残りがいちばん多いものを使う。残りを読めないときは `model` のまま動く。
- どれか1つのファイルが壊れていると、使わない順のものでもエラーになる。

ボットで実際に使われるモデルを確かめる。1 の設定は入らない。

```bash
python3 orca/lib/worker_model.py --home ~/.orca/bots/<bot>
```

## 更新と外し方

この checkout を pull すると、スキルの本文とスクリプトはそのまま新しくなる。スキルの `description` が変わったときは、`install.sh` をもう一度動かす。`prompt.md` か `automation.json` が変わったときは、`--update` を付けて動かす。

止めるときは `orca automations edit <id> --disabled`、外すときは `orca automations remove <id>` を動かす。ボットのホームの設定と状態のファイルは残る。

## Automation を作る

`./dev/new-automation.sh <名前>` を動かす。動くが何も見つけない Automation を `orca/automations/<名前>/` に作り、次にすることを表示する。`prompt.md` が Automation のプロンプトになる。`settings.py` には、[Bot Config パネル](./plugins/bot-config/README.ja.md)に出る設定を書く。

| `automation.json` のキー | 必須 | 意味 |
|---|---|---|
| `name` | はい | フォルダの名前 |
| `displayName` | はい | ボットでの Automation の名前。インストーラーはこの名前で既存の Automation を探す |
| `trigger` | はい | `schedule`（5項目の cron 式か、`FREQ=DAILY;BYHOUR=9;BYMINUTE=0` のような RRULE）か `on`（`"github.pr_opened in={repository} from=me"` のようなイベントのルールの一覧）のどちらか1つ。`hourly` などのプリセットは受け付けない |
| `timezone` | いいえ | スケジュールの IANA タイムゾーン。なければ Orca はホストの時計を使う |
| `precheck` | いいえ | `command` と `timeoutSeconds`（Orca の既定は60、最大600） |
| `runsIn` | いいえ | `new`（既定）、`chat`、`chat:<id>` |
| `resultsTo` | いいえ | `chat`（既定）、`thread`、`none`、`channel:<チャンネル>` |
| `inputs` | いいえ | インストーラーが聞くもの。`description` と、あれば `default` |

`displayName`、`trigger`、`timezone`、`precheck.command` には、`{home}`（ボットのホーム）、`{bot}`（ボットの名前）、`{<入力>}` を書ける。入力はすべてどこかで使い、プレースホルダーはすべて入力か `{home}` か `{bot}` にする。例は [`harvest/automation.json`](./automations/harvest/automation.json)。

テストは `./orca/lib/tests/test-orca-lib.sh` で動かす。すべての `automation.json` を検査し、本物の Orca は呼ばない。
