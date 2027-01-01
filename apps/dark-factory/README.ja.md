# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

`dark-factory` は、aerosmith、moody-blues、crazy-diamond、harvest、sticky-fingers の仕事を、リポジトリごとの「箱」でまとめて回すコマンドです。コマンドの中では、箱を factory と呼びます。この5つが箱の持ち場です。持ち場は今ある仕事を答え、`dark-factory` が[次に始める仕事](#次に始める仕事)を決めて、担当の Bot に渡します。

**新しい箱は、止まった状態で始まります。** その間は、今ある仕事と、自分ならどの順に始めるかを見せるだけです。[切り替える](#箱を切り替える)までは、[Automation](../../orca/README.ja.md) がこれまでどおり動きます。[sticky-fingers](../../orca/automations/sticky-fingers/README.ja.md) は自分では動かないので、止まっていない箱の中でだけ働きます。

## 入れ方

次の物が要ります。

- systemd が動く Linux か WSL2。WSL2 では、`/etc/wsl.conf` の `[boot]` に `systemd=true` を書きます。macOS ではまだ動きません。
- `gh auth login` でログインした [`gh`](https://cli.github.com/)。シェルの `GH_TOKEN` だけのログインは、サーバーに届きません。
- [`package.blood`](./package.blood) に書いた版の [Blood](https://github.com/anomalyco/blood) が `~/.blood/toolchains/v<版>/` にあることと、Clang 16 以上。

1. このリポジトリのクローンで、コマンドを組み立ててサーバーを起動します。

   ```bash
   ./apps/dark-factory/setup.sh
   ```

   最初の組み立てでは、Blood の `yaml` の部品を GitHub から取ります。版は `package.lock` で固定しています。

2. リポジトリを、担当の Bot と一緒に登録します。ID は、`bot:` の後ろに `~/.orca/bots/<名前>/bot.json` の `id` を続けた物です。

   ```bash
   ~/.dark-factory/bin/dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. 1分たったら様子を見ます。

   ```bash
   ~/.dark-factory/bin/dark-factory status
   ```

持ち場を足すときに名前を書き間違えると、次のように出ます。ここではパスを短くしています。

```text
Server: last ran at 2026-12-31 19:37:32, 3 s ago

my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  jobs, read 3 s ago: none

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:7:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

更新を取り込んだ後や、何かが欠けたときは、`setup.sh` をもう一度実行します。全部を元の形にそろえて、サーバーを起動し直します。先に箱を止める必要はありません。箱は動いていたか止まっていたかのまま残り、Bot がもう受け取った仕事も続きます。その後、新しいサーバーが動いていることを確かめます。`setup.sh` がエラーなしで終わったら、その時刻を `date` などで秒まで控えます。2分待ってから `status` を見て、サーバーが最後に動いた時刻が、控えた時刻より後になっていることを確かめます。後になっていなければ、新しいサーバーは動いていません。理由は `journalctl --user -u dark-factory` で分かります。

## コマンド

| コマンド | すること |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | リポジトリの名前で箱を作り、5つの持ち場を全部入れる。今ある箱は上書きしない |
| `factory remove <名前>` | 箱のフォルダを、設定ごと消す |
| `status [名前]` | サーバーが最後に動いた時刻、箱ごとの担当の Bot、リポジトリを読めたか、箱の仕事、問題と直し方を出す |
| `resume <名前>` | 箱が仕事を渡すようにする |
| `pause <名前>` | 仕事を渡すのをやめる。Bot がもう受け取った仕事は続く |
| `job next --bot <ID>` | 人ではなく Bot が使う。その Bot の箱で今始めてよい仕事を1回ずつ渡し、実行するスキルを出す。持ち場が[時間内に答えなかった](#聞く間隔と待つ長さ)ことも、Bot に1回だけ伝える。[止まっている物](#どの持ち場も進めていない物)と[落ちたままの CI](#デフォルトブランチで落ちたままの-ci)のことをあなたに聞き、答えのとおりに動かす。`--peek` を付けると、見るだけで何も変えない |
| `setup` | 動いているプログラム自身を入れ、サービスを登録して起動する。`setup.sh` は、組み立ててからこれを呼ぶ |
| `serve` | サーバー。systemd が動かすので、人は打たない |

終了コードは、できたら 0、できなかったら 1、使い方が違えば 2 です。`job next` は、今 Bot がすることがないときも 1 で終わります。そのため、`job next --peek` を Automation の事前チェックに使えます。

## 箱の設定

`factory add` が `~/.dark-factory/factories/<名前>/config.yaml` を作るので、それを編集します。

```yaml
repository: OWNER/my-app
bot: "bot:abc"
stations:
  aerosmith:
  moody-blues: {bot: "bot:other"}
  crazy-diamond:
  harvest: {every: 15m, timeout: 10m}
```

| 項目 | 意味 |
|---|---|
| `repository` | GitHub のリポジトリ |
| `bot` | 担当の Bot。持ち場に別の Bot を書かなければ、全部の持ち場を担当する |
| `stations` | 箱の持ち場。`aerosmith`、`moody-blues`、`crazy-diamond`、`harvest`、`sticky-fingers` から選ぶ。書かなかった持ち場は動かない |
| 持ち場の下の `bot` | その持ち場だけを担当する別の Bot |
| 持ち場の下の `every` | サーバーが仕事を聞く間隔。書かなければ `1m` |
| 持ち場の下の `timeout` | サーバーが答えを待つ長さ。書かなければ、harvest は `5m`、aerosmith は `2m`、ほかは `1m` |

`every` と `timeout` には、整数に `s`、`m`、`h` のどれかを付けて、`1s` から `24h` までを書きます。項目はまだこれだけです。サーバーが知らない項目は、書き間違いとして扱います。

サーバーは1分ごとにこのファイルを読み直します。**書き間違いがあれば、直前の正しい設定で動き続けます。** 起動し直しても同じです。`status` には、ファイル、行、正しい書き方が出ます。正しい設定が一度もない箱は動きません。

## 箱の仕事

サーバーは、箱の持ち場に今ある仕事を聞きます。間隔は、[設定](#箱の設定)で変えなければ1分です。`status` はそれを次のように出します。

```text
my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  harvest        bot:abc
  paused: no job is handed out. This is the order it would choose. Start it with: ~/.dark-factory/bin/dark-factory resume my-app
  jobs, read 5 s ago:
    1   crazy-diamond  fix     PR #40      next     11 min
    2   moody-blues    verify  PR #50      next     5 min
    3   aerosmith      repair  issue #105  next     50 min
        crazy-diamond  fix     PR #45      running  15 min
        crazy-diamond  fix     PR #44      asking   2 h     1 question to you
        crazy-diamond  fix     PR #41      waiting  12 min  crazy-diamond fix of PR #40 goes first
        moody-blues    verify  PR #40      waiting  5 min   crazy-diamond fix of PR #40 goes first
        moody-blues    verify  PR #51      waiting  5 min   its checks still run
        harvest        cannot be read, asked 5 s ago, last read 88 s ago

Problems:
- my-app: the jobs of harvest cannot be read: scripts/harvest/jobs.py ended with exit code 1: the settings cannot be read.
  Fix: see what this says: cd ~/.orca/bots/a && python3 scripts/harvest/jobs.py --home ~/.orca/bots/a scan --look
```

| 状態 | 意味 |
|---|---|
| `next` | 今始めてよい。番号の順に始まる |
| `running` | 作業中。worker か Bot が取りかかっている |
| `asking` | 質問中。あなたの答えを待っている。答えは、Bot が聞いてきた所に書く |
| `waiting` | まだ始められない。理由も出る。理由は、[順番の決まり](#次に始める仕事)による物と、持ち場が答えた物がある |

時間は、その状態になってからの長さです。終わった仕事は出しません。

サーバーは、担当の Bot のホーム `~/.orca/bots/<名前>/` で `python3 scripts/<持ち場>/jobs.py --home <Bot のホーム> scan` を実行します。ホームは `bot.json` の `id` で探します。同じ Bot の同じ持ち場が複数の箱にあるときは、まとめて1回だけ聞き、答えを全部の箱に使います。箱に出るのは、その箱のリポジトリの仕事です。ただし、持ち場が止まったときのように、PR のことでも issue のことでもなくあなたに伝える仕事は、どのリポジトリの名前が付いていても全部の箱に出ます。渡すのは、`resume` した箱のどれかから1回だけです。その箱が全部止まっている間は `--look` を付けるので、持ち場は何も書きません。

**持ち場が失敗したときは、`status` に理由が出て、次に答えるまでその持ち場の仕事は始まりません。** ほかの持ち場は進みます。

### 聞く間隔と待つ長さ

サーバーは持ち場に並行して聞き、答えをすぐに保存します。遅い持ち場があっても、ほかの持ち場は待たされません。同じ Bot の同じ持ち場には、前に聞いた分が終わるまで、次を聞きません。同じ Bot の同じ持ち場を使う箱が複数あるときは、その中で一番短い `every` と一番長い `timeout` を使います。起動した直後は、全部の持ち場に聞きます。`timeout` を延ばした持ち場にも、`every` を待たずに数秒以内に聞きます。前に聞いた分が残っていれば、それが終わってから聞きます。

**持ち場が `timeout` までに答えないと、Orca のアイテムが Needs you になり、すすめる長めの `timeout` が出ます。** アイテムを書くのは担当の Bot です。`job next` が、始めてよい仕事がないときも、Bot にこの知らせを渡します。同じ `timeout` での時間切れは、1回だけ知らせます。もう一度知らせるのは、変えた後の `timeout` でも足りないときと、時間切れのない日が1日続いた後にまた起きたときです。止まっている箱は知らせません。`status` には、どの場合も問題として出ます。Bot が知らせを受け取る前に `timeout` を延ばせば、延ばす前の時間切れは知らせません。

`every` を延ばすと、仕事が始まったことや終わったことにサーバーが気づくのも遅くなります。その分、同じ持ち場の次の仕事も遅く始まります。

持ち場の答えは、次の答えが届いているはずの時刻まで使います。聞いた時刻から、`every` と、`timeout` の2倍と、2分を足した長さです。どちらも `1m` なら5分です。それより古い答えの仕事は始めませんが、PC の空きを待つ[列](#次に始める仕事)の順番は残ります。

## 次に始める仕事

次の決まりで選びます。見るのは持ち場が仕事について答えた内容だけで、どの持ち場かでは分けません。

1. 同じ PR を変える仕事は、同時に1つだけです。
2. 積み重なった PR を変える仕事は、下から順に始めます。
3. PR を読む仕事は、その PR か下の PR を変える仕事が終わるまで待ちます。待つのは最長6時間です。積み重なった PR の順番待ちも同じです。
4. あなたの返事を待っている PR は、ほかの仕事を待たせません。
5. 残った仕事は、優先順位の数字が小さい順、同じなら長く待っている順です。優先順位は持ち場が付けます。壊れた PR を直すか、人が許した PR をマージする、検証するか、マージしてよいかを人に聞く、マージ後に残った物を仕分ける、新しい issue を直す、の順です。
6. worker が要る仕事は、持ち場の空きと PC の空きも待ちます。

PC の空きを待つ列は1つです。全部の箱と、[`machine_gate.py`](../../orca/README.ja.md) で手で始める worker が、同じ列に並びます。空きの基準も同じです。始めたばかりの worker のメモリはすぐには表れないので、渡したばかりの仕事を1件3GB と見込みます。渡した仕事を Bot がまだ始めていない間は、残りの仕事のために `dark-factory` が列に並ぶことはありません。並ぶと、渡した仕事の worker がその後ろで待たされるためです。worker が始まったことが持ち場に出ると、また並びます。持ち場は、仕事を agent に渡しただけの間は理由を付けて `running` と答え、worker が始まると理由を付けずに `running` と答えます。

**同じ仕事は1回だけ渡します。** `job next` は、渡す前に仕事を記録し、終わったことが持ち場の答えで分かるまで、もう一度は渡しません。Bot に渡る前にコマンドが落ちたら、次の呼び出しがその仕事を渡します。Bot が15分たっても始めない仕事は、列に戻ります。始めていないことは、その後に聞いた答えでしか分かりません。そのため、戻るのは15分に[答えを使う長さ](#聞く間隔と待つ長さ)を足した後で、どちらも `1m` なら20分後です。ある持ち場の仕事を渡したら、Bot がそれを始めるまで、同じ持ち場の次の仕事は渡しません。

`~/.dark-factory/factories/<名前>/log.jsonl` に、渡した仕事と理由が1行ずつ残ります。持ち場が断った仕事と、列に戻った仕事も残ります。

## どの持ち場も進めていない物

CI がキャンセルされたときなど、どの持ち場の仕事にもならないまま、PR や issue が開いたまま残ることがあります。**それが1時間続くと、`dark-factory` が Orca のアイテムで1回だけ聞きます。** アイテムには、止まっている物、分かっている理由、選べることが出ます。聞くのは、箱の最初の持ち場の Bot を通してです。答えを agent が読むことはなく、`job next` そのものが、選んだとおりに動かします。

| 止まっている物 | 選べること |
|---|---|
| 開いていて、ドラフトでも fork からでもなく、CI が動いていないのに、どの持ち場の仕事にもない PR。CI がキャンセルされた PR は、仕事があっても、それが CI を待つだけなら含む | 「CI をもう一度流す」（失敗したか、キャンセルされた実行があるとき）、「PR を閉じる」、「このまま置く」 |
| 持ち場が「止めた」と答えた、開いている issue。[aerosmith](../../orca/automations/aerosmith/README.ja.md) が止めた物や、マージされた PR が一部だけ直した物など | 「もう一度直させる」、「issue を閉じる」、「このまま置く」 |

順番待ちや作業中の PR、持ち場があなたの返事を待っている PR、持ち場の質問にもう答えた PR は聞きません。新機能や調査など、持ち場が「止めた」と答えていない issue も聞きません。

**答えとして数えるのは、選択肢とまったく同じ言葉だけで、最後に書いた言葉が効きます。** ボタンを押すと、その言葉になります。`job next` は数分のうちに動き、操作する直前に、答え、GitHub、持ち場の最後の答えを読み直します。新しいコミット、CI の別の結果、開き直し、持ち場の仕事になったことなどで状態が変わっていれば、何もせずにアイテムを閉じます。GitHub に断られたら、同じアイテムに理由を書いて、もう一度聞きます。

**箱の持ち場のどれかが止まっているか読めない間は、答えが待たされます。** どの持ち場を待っているかがアイテムに1回だけ出て、持ち場が全部答えるようになると、答えのとおりに動きます。「このまま置く」という答えと、アイテムを閉じることは、どの持ち場も待たずにいつでも効きます。

同じ状態のことは2回聞きません。「このまま置く」を選んだ後も、アイテムを閉じた後も同じです。次に聞くのは、新しいコミットが来たとき、新しい CI の実行が失敗するかキャンセルされたとき、開き直されたとき、持ち場が issue をまた止めたときです。何もせずにアイテムを閉じた後で同じ状態に戻ったときは、もう1時間たってから聞きます。

サーバーが見るのは5分ごとです。1時間に数えるのは、箱の持ち場が全部時間内に答えていて、止まったことを Bot に伝える仕事がどの持ち場にもない間だけです。その仕事にほかのリポジトリの名前が付いていても、数えません。そうでない間は、担当がいないとは言えないからです。止まっている箱は、聞くことも動かすこともしません。

持ち場は、止めた物を `scan` の `stuck` で答えます。同じ物をまた止めると、その `version` が変わります。やり直しは `jobs.py retry <id>` で受けます。この2つがない持ち場は、止めた物がない持ち場として扱います。

## デフォルトブランチで落ちたままの CI

デフォルトブランチの CI が落ちているのに、それを知らせる issue が開いていないことがあります。issue を立てるジョブが失敗したときや、直さないまま issue だけが閉じられたときなどです。**それが1時間続くと、`dark-factory` がワークフローごとに、Orca のアイテムで1回だけ聞きます。** 聞き方と動かし方は[上と同じ](#どの持ち場も進めていない物)です。同じ Bot を通して聞き、選択肢とまったく同じ言葉だけを答えと数え、操作する直前に GitHub を読み直します。持ち場は関係しないので、止まった持ち場があっても、質問も答えも待たされません。

| 選べること | 出るとき | `job next` がすること |
|---|---|---|
| 「CI をもう一度流す」 | 実行が30日以内の物で、ワークフローが始められたとき | 失敗した一番新しい実行を流し直す |
| 「issue を立てる」 | リポジトリで issue が使えるとき | `gh` のユーザーの名前で、そのユーザーを担当にして立てる。失敗したジョブと実行へのリンクを書く。`@me` の [issue を拾う](../../orca/automations/aerosmith/README.ja.md#github-の-issue-を拾う) aerosmith がいれば、直し始める |
| 「このまま置く」 | いつでも | 何もしない |

**落ちていると見なすのは、デフォルトブランチでジョブが失敗し、その後のどの実行でもそのジョブが成功していないワークフローです。** PR や別のブランチの実行、スキップやキャンセルされた実行は数えません。全体が成功した実行があれば、それより前の失敗は終わりです。runner をもらえなかったジョブは、落ちたと見なしません。前の失敗が直ったことも示さないので、そのときは1つ前の実行を見ます。見るのは失敗した実行の新しい方から30件までで、runner がなかっただけの実行が30件続くと、その前の失敗は聞きません。失敗より後の実行が終わっていない間は、聞かず、答えも待たせます。1時間は、その間も数えます。

落ち始めた後に変わった次の issue が開いていれば、知らせがあると見なして聞きません。

- Bot のアカウントが立てた issue で、デフォルトブランチの同じワークフローの失敗した実行にリンクしている物。最後に成功するより前の実行でもかまいません。
- Bot のアカウントが立てた issue で、どの実行にもリンクしていない物。別の件だと分かる手がかりがないためです。そのため、Bot がいつも書き換える一覧のような issue があると、この質問は出ません。
- リポジトリに書ける人か `dark-factory` が立てた issue で、最後に成功した後の失敗した実行にリンクしている物。

次に成功するまでは、ほかのコミットでまた失敗しても、同じ失敗と数えます。「このまま置く」を選ぶと、一度成功してまた失敗するまで聞きません。「CI をもう一度流す」か「issue を立てる」を選んで、1時間たっても issue がないまま落ちていれば、もう一度聞きます。CI が成功するか issue ができると、アイテムは自動で閉じます。

`dark-factory` は、ワークフローの名前も issue の題名も見ません。ワークフローの側も、`dark-factory` のことを知る必要はありません。

## 箱を切り替える

1. しばらく `status` を見ます。箱は止まっているので、出てくる順番は「自分ならこうする」という予定だけです。
2. 同じ仕事が二重に始まらないように、持ち場の Automation を無効にします。
3. 箱の Bot ごとに、仕事を取りに行く Automation を1つ作ります。事前チェックは `~/.dark-factory/bin/dark-factory job next --bot <ID> --peek` です。起きた agent は、`--peek` なしの同じコマンドを実行し、出てきた内容に従います。
4. `~/.dark-factory/bin/dark-factory resume <名前>` を実行します。

元に戻すときは、`pause <名前>` を実行し、持ち場の一番長い `timeout` だけ待ってから（設定していなければ5分）、Automation を有効に戻します。止める前に始まった持ち場の読み取りが、終わるまで記録を書くことがあるからです。

## PC に置く物

| パス | 書く人 |
|---|---|
| `~/.dark-factory/bin/dark-factory` | `setup` |
| `~/.dark-factory/factories/<名前>/config.yaml` | あなた |
| `~/.dark-factory/state.json` | サーバー。最後に動いた時刻、箱ごとの直前の正しい設定、リポジトリを読めたかを、1つ答えが来るたびに書く |
| `~/.dark-factory/factories/<名前>/jobs.json` | サーバー。持ち場が答えるか、答えずに終わるたびに、その内容を書く。`job next` は、遅い持ち場を Bot に伝えたことを書く |
| `~/.dark-factory/factories/<名前>/stuck.json` | サーバー。[どの持ち場も進めていない物](#どの持ち場も進めていない物)と、その長さ、あなたが答えたアイテム |
| `~/.dark-factory/factories/<名前>/main_ci.json` | サーバー。[落ちたままの CI](#デフォルトブランチで落ちたままの-ci) について、同じ内容 |
| `~/.dark-factory/factories/<名前>/questions.json` | `job next`。この2つのことで何をどのアイテムで聞いたか |
| `~/.dark-factory/factories/<名前>/resumed` | `resume`。`pause` が消す。これがない箱は止まっている |
| `~/.dark-factory/factories/<名前>/log.jsonl` | `job next` とサーバー。渡した仕事と理由 |
| `~/.dark-factory/handed.json` | `job next` とサーバー。渡した仕事のうち、持ち場の答えにまだ表れていない物 |
| `/tmp/dark-factory-gate-<ユーザー ID>/worker-turn` | worker の列。`machine_gate.py` も使う |
| `~/.config/systemd/user/dark-factory.service` | `setup` |

- サーバーがメモリに置くのは、どの持ち場にいつ聞いたかだけで、起動したら全部に聞き直します。いつ止めてもかまいません。落ちたら systemd が起動し直します。
- 通信のポートは開きません。サーバーは、GitHub を `gh` で、アイテムを `orca` で読むだけです。PR や issue を閉じる、issue を立てる、CI を流し直すのは `job next` で、あなたが[止まっている物](#どの持ち場も進めていない物)か[落ちたままの CI](#デフォルトブランチで落ちたままの-ci) の質問でそう選んだときだけです。Bot のホームに書くのは、持ち場の `jobs.py` だけです。
- `python3`、`gh`、`git`、`orca` は、`setup` を実行したときの `PATH` から探します。
- `setup` は、あなたのユーザーの [linger](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html) を有効にします。サーバーは、ログインを待たずに PC と一緒に起動します。WSL2 では Linux と一緒に起動しますが、Windows は、何かが使うまで Linux を起動しません。
- 記録は `journalctl --user -u dark-factory` で見られます。

全部を消すときは、`systemctl --user disable --now dark-factory` を実行してから、`~/.config/systemd/user/dark-factory.service` と `~/.dark-factory` を消します。全部の箱の設定も消えます。

## 開発

コードは [Blood](https://github.com/anomalyco/blood) で書いています。`src/core/` は判断だけで、ファイル、コマンド、時計に触りません。`src/outside/` はファイル、Bot のホーム、`gh`、`orca`、systemd とやりとりし、`src/commands/` にコマンドがあります。

```bash
./apps/dark-factory/tests/test-dark-factory.sh
./apps/dark-factory/tests/test-stuck.sh   # 止まった物と落ちたままの CI を見つけ、聞き、答えのとおりに動かす
```

テストは一時的なホームと、`gh`、`orca`、systemd、持ち場の代役を使います。`test-stuck.sh` には `jq` も要ります。CI のように Blood がない所では、できる分だけ確かめ、`SKIPPED` と出して通ります。

`DARK_FACTORY_HOME` で `~/.dark-factory` の代わりのフォルダを、`DARK_FACTORY_SERVICE` で `dark-factory` の代わりのサービス名を指定できます。本物のサーバーが動いている PC で変更を試すときは、両方を指定します。`setup` は2つ目のサービスを登録するので、終わったら消してください。
