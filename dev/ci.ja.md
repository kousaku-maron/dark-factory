# CI と Auto-merge

> [English (`ci.md`)](./ci.md) | **日本語 (`ci.ja.md`)**

CI がどのテストを動かすか、どの PR が自動でマージされるか、重いテストを GitHub でどう流すかを調べるときに読みます。PR を出すだけなら、[CONTRIBUTING.ja.md](../CONTRIBUTING.ja.md) で足ります。

## main で動くテスト

`.github/workflows/check.yml` は、テストをシャードに分けて実行します。シャードごとのジョブが `./dev/run-all.sh --shard <k>/<n>` を実行します。`main` では、すべてのテストを Ubuntu で実行します。起動するのは `.github/workflows/main-hourly.yml` で、1 時間に 1 回、`main` の先頭のコミットにまだ実行がないときだけ起動します。そのため、1 時間の間に重なったマージは 1 回の実行にまとまります。取り消された実行は数えません。macOS では、`.github/workflows/main-macos.yml` が毎日 03:30（日本時間）に実行します。`orca/` の下のテストは Ubuntu でだけ実行します。Bot は Linux でしか動かないためです。

Ubuntu では、`check.yml` が先にコンパイラの Blood を入れるので、Blood の要るテストも全部流れます。macOS では、その部分を飛ばします。

GitHub は、定期実行を遅らせたり飛ばしたりすることがあります。飛ばされた分は、次の回が補います。手で起動するときは、次のコマンドを使います。

```bash
gh workflow run check.yml --ref main   # Ubuntu
gh workflow run main-macos.yml         # macOS
```

## PR で動くテスト

PR では macOS を実行しません。Ubuntu で `dev/check-repo.sh` と `dev/test-selection-size.sh`、そして変えたファイルに要るテストだけを実行します。変更によっては、同じテストを `bash:3.2` のコンテナでも実行します（`.github/scripts/run-bash32.sh`）。macOS に入っている Bash が 3.2 だからです。このコンテナでは、`orca/` と `apps/bot-network/` の下のテストを飛ばします。中継のテストが起動する workerd が、そこでは動きません。

PR の `check.yml` には Blood がないので、Blood の要るテストはその部分を飛ばして通ります。PR が `apps/dark-factory/` の `.md` 以外のファイルを変えるときは、`.github/workflows/release-dark-factory.yml` がそのテストを Blood ありで流します。

何を実行するかは、CI でも `./dev/run-all.sh --changed` でも `dev/select-tests.sh` が決めます。

| PR が変えるもの | 実行するもの（ほかに、そのファイルを使うもののテスト） | Bash 3.2 |
|---|---|---|
| `orca/automations/<Bot>/` | その Bot のテスト | 飛ばす |
| `orca/automations/<Bot>/settings.py` | その Bot のテストは実行しない（読み込むテストがないため） | 飛ばす |
| `orca/lib/` のモジュールかパッケージ、`orca/lib/tests/` | `orca/lib/tests/` | 飛ばす |
| `orca/plugins/<プラグイン>/` | そのプラグインのテスト | 飛ばす |
| `orca/automations/tests/` か `dev/` のテスト | そのテスト | 飛ばす。`dev/` なら実行する |
| `dev/` か `.github/` のスクリプトとワークフロー | ほかにはなし | 実行する |
| `README.md`、`README.ja.md`、`assets/` の画像。`plugins/` の下のプラグインの README は除く | ほかにはなし（それを読むテストだけ） | 飛ばす |

次の行では、そのファイルを何が使っているかを調べません。

| PR が変えるもの | 実行するもの | Bash 3.2 |
|---|---|---|
| `.agents/skills/` または `.claude/skills/` のプロジェクトのスキル | 名前の先頭が Bot の名前なら（`harvest-status-writes` など）その Bot のテストと、`plugins/mstack/tests/test-add-formal-verification-oracle.sh` | 飛ばす |
| `apps/pstack-out-of-tree/` | そのテスト。`scripts/lib/cleanliness.sh` なら `dev/test-check-repo.sh` も | Markdown 以外なら実行する |
| `plugins/mstack/` と、`plugins/` のほかのプラグインの Markdown | そのプラグインのテストと `dev/test-marketplace.sh` | Markdown 以外なら実行する |
| `.claude-plugin/marketplace.json` | `dev/test-marketplace.sh` | 飛ばす |
| `apps/bot-network/` | そのテスト。`scripts/deploy.ts` なら、その一覧を Auto-merge のゲートと比べる `dev/test-auto-merge.sh` も | 飛ばす |
| `apps/dark-factory/`（README を除く） | そのテスト。`VERSION` なら、それを読むスクリプトをテストする `dev/test-release-dark-factory.sh` も | 飛ばす |
| `apps/vscode-extension-review-desk/`、`dev/flow-picture.mjs`、`dev/flow-picture/`、`.github/dependabot.yml`、`.agents/capture/`、それ以外の Markdown | ほかにはなし（読むテストがないため） | 飛ばす |
| `dev/run-all.sh` と、CI がテストを動かすのに使うもの（`.github/workflows/` の `check.yml`、`.github/scripts/` の `run-bash32.sh` と `install-shellcheck.sh`） | すべてのテスト | 実行する |
| それ以外のファイル（リポジトリ直下のファイルなど） | すべてのテスト | 実行する |

どのテストにも届かないファイルを変えると、すべてのテストを実行します。`orca/` の下のファイルなら、`orca/` の下のすべてのテストです。`dev/`、`.github/`、`orca/` のファイルを削除したときと名前を変えたときも同じですが、残っている Bot とプラグインのファイル、README は除きます。すべてを使っているとみなすテスト（後述）はどのファイルにも届くので、それだけに届いたときは「届いた」と数えません。どのファイルでも、削除したときは `dev/test-auto-merge.sh` も実行します。`dev/test-check-repo.sh` にそのファイルの名前があればそのテストも、`orca/` の下なら `plugins/mstack/tests/test-add-formal-verification-oracle.sh` も実行します。どれも、名前を書いたファイルがないと落ちるテストです。

### 使っているものの見つけ方

ファイルを何が使っているかは、`dev/lib/test-users.awk` が調べます。Bot、プラグイン、`orca/lib/` のモジュールは、それぞれ 1 つのまとまりとして数えます。コード、パス、シェルの呼び出しのどこかに、その名前が単語として出てくるファイルを「使っている」とみなします。使っているものを、さらに使っているものも数えます。`dev/` のテストは、`"$ROOT/<パス>"` の形で開くものを使っているとみなします。Markdown、ワークフロー、画像、コメントの行は、何も使っていないとみなします。決まりのすべては、このファイルの先頭にあります。

Bot の名前は、メッセージ、ラベル、docstring にもよく出てきます。名前があるだけでは、その Bot を使っているとはみなしません。そのファイルに、自分の Bot 以外へのパスもあるときに数えます。

- Bot のフォルダに入るパス。`"$ROOT/orca/automations/$bot"` や `join(ORCA, "automations", bot)` などです。自分の Bot へのパスと、設定を置く `config/automations/` は数えません
- 隣の Bot へのパス。`../<Bot>/` や `<Bot>/scripts/` などです

一方がもう一方を使っていれば、名前とパスは別のファイルにあってもかまいません。受け取った名前からパスを組み立てるモジュールが、その例です。`orca/automations/tests/` では、名前だけで数えます。そこのテストは、Bot を動かすか読むためにあるからです。

`importlib` や `f"{name}.py"` のように、実行時にモジュールの名前を組み立てるファイルは、すべてを使っているとみなします。Bot の一覧を取る共通のテストも同じです。実際に読むものを 1 つ上の行のコメントに書くと、それだけを数えます。コメントは続けて何行書いてもかまいません。

```python
# test-reads: orca/automations/<bot>/settings.py
spec = importlib.util.spec_from_file_location("settings", path)
```

`dev/test-selection-size.sh` は、すべての PR で動きます。よくある変更がこのリポジトリで実行するテストの一覧を持ち、ほかのテストまで選ばれるようになると落ちます。落ちたときは、それぞれのテストが選ばれた理由も表示します。

次のものは見つけられません。

- 実行時に組み立てた名前のうち、このファイルの `COMPUTED` にある目印がないもの
- 共通のテスト以外で、フォルダの一覧を取り、見つけたファイルを読むもの
- 名前は書いてあるのに、そのファイルにも、それが使うものにも、Bot へのパスだとわかる書き方がない Bot。`automations` と書かない `dirname(dirname(path))`、`"../" + name`、引用符のない `DIR=orca/automations` などです。そこには `test-reads:` のコメントを書きます
- Bot 自身のテストのように、フォルダの名前を書かずに README を開くもの。Bot の README の例は、代わりに `orca/automations/tests/test_bot_config_forms.py` で確かめます
- 書き足りない `test-reads:` のコメント
- シンボリックリンクを通した使い方と、名前にタブ、引用符、バックスラッシュを含むファイルの中の使い方

こうして漏れたテストも、`main` では動きます。Ubuntu では 1 時間ごと、macOS では毎日の、次の実行です。選ばれたテストごとの理由は、`./dev/select-tests.sh --branch --why` で確認できます。

`orca/` の外のシェルスクリプト（`.sh` のファイルか、bash か sh のシバンを持つファイル）を変えた PR では、場所にかかわらず Bash 3.2 のジョブも実行します。このジョブが確かめるのは Bash 3.2 で、macOS の BSD のツールではありません。そのツールでだけ出る違いは `main` で落ちます。

## main でテストが落ちたとき

`main` のテストのジョブが、Ubuntu か macOS で落ちるか、終わらなかったときは、そのワークフローの `main-alert` のジョブが issue「Tests fail on main」を開きます（`.github/scripts/main-alert.sh`）。issue には、そのジョブの名前と、実行へのリンクと、同じワークフローが最後に成功した実行からあとのコミットへのリンクを書きます。その issue が開いている間にまた落ちると、コメントします。この issue は、`check.yml` と `main-macos.yml` で 1 つです。もう一方も落ちると、その実行へのリンクを issue の本文に足します。`main` の先頭でなくなったコミットの失敗も知らせますが、同じワークフローの新しい実行が成功していれば知らせません。

CI は issue を閉じません。落ちた原因を直す PR が、説明に `Closes #N` と書いて閉じます。worker が直すものを見つけられず、そのままにすると決めたときのように、直す PR がないまま「Tests fail on main」の作業が終わったら、issue を手で閉じてください。開いたままだと、次の失敗はその issue へのコメントになるだけで、aerosmith はコメントでは修正を始めません。閉じてあれば、次の失敗は、下の上限の範囲で新しい issue になります。

runner に一度も割り当たらなかった macOS のシャードは、失敗とはみなしません。GitHub の macOS の runner が空いていないことがよくあるためです。実行の問題がそれだけなら、`main-alert` は issue「Tests fail on main」を開きません。別の issue「No macOS runner for the tests on main」を開くのは、macOS の全シャードが最後まで流れた（成功か失敗かは問わない）最後の実行から 3 日を過ぎたときと、`main` の新しい 100 回の実行にそのような実行がないときだけです。その issue には、最後に流れた日時と実行へのリンクを書きます。直すものはありません。macOS のテストがまた流れたら、手で閉じます。開いている間にテストが落ちると、「Tests fail on main」が別に開きます。`main-alert` はこれを実行のジョブから読みます。割り当たらなかったシャードは `runner_id` が 0 です。読み取れなかったときは、`main-alert` のジョブが失敗します。

## main でほかのワークフローが落ちたとき

`security.yml`、`deploy-bot-network.yml`、`review-desk.yml` が `main` で成功しなかったときは、`.github/workflows/main-alert.yml` が issue を開きます。タイトルは「The security workflow fails on main」のように、ワークフローの名前を含みます。issue に書くのは、成功しなかったジョブの名前と実行へのリンクだけです。その issue が開いている間にまた落ちると、コメントします。直す PR が説明に `Closes #N` と書いて閉じます。デプロイのトークンの更新のように PR が要らないときは、手で閉じます。

テストと違い、新しい実行が成功していても、落ちた実行を知らせます。秘密情報の検査はその push のコミットだけを読むので、あとの実行が成功しても、秘密情報がなくなったとはいえません。

知らせるジョブは、テストのものも含めて 1 つずつ動きます。順番を待てるのは 100 個までで、それを超えた分は GitHub が取り消します。

## 新しい issue の上限

テストの知らせも、ほかのワークフローの知らせも、issue を開くのは、`main` の失敗について CI が開いた issue の数が、次の数より少ない間だけです。タイトルにかかわらず、閉じたものも含めて数えます。`main-alert.sh` は本文の目印 `<!-- main-alert -->` で見分けるので、ほかの CI が開いた issue は数えません。

| リポジトリの変数 | 数える範囲 | 既定値 |
|------|------|------|
| `CI_ISSUES_PER_HOUR` | 直近 1 時間 | 1 |
| `CI_ISSUES_PER_DAY` | 直近 24 時間 | 3 |

どちらかの上限に達していると、issue を開く代わりに、そのうちいちばん新しい issue に、開いていても閉じていてもコメントします。コメントには、どちらの上限か、どの issue を開かなかったか、何が落ちたかを書きます。テストの知らせでは、コメントは上限とタイトルとワークフローの組ごとに 1 回だけで、そのあとの実行はログにだけ書きます。ほかのワークフローでは、落ちた実行ごとに、そのコミットと実行へのリンクをコメントします。そのコミットを、あとの実行が知らせるとは限らないためです。数が上限より少なくなったあと、`main` で次に落ちた実行が issue を開きます。すでに開いている issue へのコメントに、上限はありません。

上限を変えるには、変数を設定します。既定値に戻すには、変数を消します。

```bash
gh variable set CI_ISSUES_PER_HOUR --body 2
gh variable set CI_ISSUES_PER_DAY --body 5
gh variable delete CI_ISSUES_PER_DAY
```

値は 1 から 9999 までの整数です。0 を含むほかの値にすると、`main-alert` のジョブが `main` の実行のたびに失敗し、その変数の名前を出します。

## TLA+ のモデルがコードより古くなったとき

`.agents/skills/` の TLA+ のモデルは、あとから変わったコードについては何も確かめていません。`.github/workflows/model-drift.yml` が、毎週月曜の 05:30 JST に、すべてのモデルを対象のコードと比べます（`.github/scripts/model-drift.sh`）。使うのは git だけで、AI は使いません。手でも始められます。

```bash
gh workflow run model-drift.yml
```

`.tla` のファイルを持つスキルには、同じフォルダに `sync.txt` があります。1 行目は、モデルがコードと合うことを最後に確かめたコミットの完全な SHA です。2 行目からは、モデルの対象のファイルかフォルダを 1 行に 1 つずつ書きます。新しいモデルにも必要です。

- そのコミットと `main` で対象のコードが違うと、issue「`TLA+ model <スキル> is behind its code`」を開きます。issue には、コミットの一覧と、することを書きます。その issue が開いている間は、新しく開きません。
- CI は issue を閉じません。モデルをコードに合わせる PR が閉じます。その PR は、モデルを直さなくてよかったときも、`sync.txt` のコミットを進めます。進めないと、次の実行がまた issue を開きます。
- 比べられないモデルがあると、実行は失敗し、そのモデルの名前を出します。`sync.txt` がない、対象のファイルがなくなった、コミットが `main` の履歴にない、などのときです。ほかのモデルの issue は開きます。失敗した実行についての issue は開きません。

## シャード

`dev/select-tests.sh` は、コストの予算ごとに 1 つのシャードを割り当てます。上限は Ubuntu で 10、macOS で 2、Bash 3.2 で 3 です。Ubuntu の 10 個のジョブはすべて同時に始まり、それぞれが `dev/select-tests.sh --ubuntu-shard <k>` で自分のシャードを求めます。PR に必要なシャードの数を超えたジョブは何も実行しません。Select tests のジョブを待つのは macOS と Bash 3.2 のジョブだけです。

ジョブは、外から取ってくる物を、テストの前に `Fetch ...` という名前の手順で取ります。取るのは、そのシャードに要る物だけです。そのため、失敗した手順の名前で、取得の失敗かテストの失敗かが分かります。Blood だけは 2 つの点で違います。PR 以外では、要るかどうかに関係なく Ubuntu の全シャードに入れます。シャードの分け方が、Blood があるかどうかで変わるためです。また、そのとき `apps/dark-factory/` のテストは、Blood の `yaml` パッケージを自分で取ります。各テストに要る物は `dev/select-tests.sh` の `needs_of` にあります。新しいテストが外からほかの物を取るときは、そこに足し、`check.yml` に手順を足します。macOS でも動くテストなら、`main-macos.yml` にも足します。手元では、足りない物はこれまでどおりテストが自分で取ります。

各テストのコストと分割数は `dev/lib/take-turn.sh` の `cost_of` にあります。`dev/test-check-repo.sh`、`apps/pstack-out-of-tree/tests/test-pre-tool-use.sh`、`apps/pstack-out-of-tree/tests/test-guardrail-runner.sh`、`orca/` の下のテストは `TEST_PART=<k>/<n>` を読み、その部分のケースだけを実行します。`--shard` は、コストの大きい部分から順に、その時点でコストの合計がいちばん小さいシャードへ割り当てます。

`main` の ruleset が求める `check-repo (ubuntu-latest)` は、Ubuntu と Bash 3.2 のシャードがすべて成功したときに成功します。macOS を待つものはありません。ジョブの中では、テストはすべての CPU を使います。`dev/test-check-repo.sh` はケースを同時に実行し、`dev/check-repo.sh` は shellcheck を 4 ファイルずつ並列に実行し、`orca/` の下のテストは `dev/lib/unittest_parallel.py` で CPU ごとに 1 プロセスずつ実行します。

## 重いテストと TLA+ を GitHub で流す

PR を出す前の、ブランチに要るテストの確認は、GitHub のマシンで流します。時間のかかる TLA+ の設定も同じです。コンパイラの Blood を使うテストがあれば、Blood も入れて全部流します。このとき、リポジトリの `toolchain:` の版が食い違っていると、実行は失敗します。コマンドは終わるまで待ち、成否を終了コードで返し、失敗したもののログを出します。ログはすべて `.cache/remote-run/<run id>/` に残ります。

```bash
./dev/remote-run.sh tests --changed                      # ブランチに要るテスト
./dev/remote-run.sh tests dev/test-check-repo.sh         # 名前を挙げたテスト
./dev/remote-run.sh tla crazy-diamond-dispatch/Base      # TLA+ の設定 1 つ
./dev/remote-run.sh tla bot-network-delivery             # スキルの設定すべて
./dev/remote-run.sh watch <run id>                       # 流した実行に戻る
```

- GitHub CLI（`gh`）の 2.97.0 以上が要ります。先にログインしておきます。古い版ではログを取れません。
- 先に commit して push します。流すのは push 済みのブランチの先頭で、コマンドが代わりに push することはありません。このリポジトリは公開されているので、push した内容も、実行の記録とログも公開されます。
- 指定できる名前は `--list` で出ます。それ以外は受け付けません。
- Ctrl-C を押しても、待つ時間（テストは 60 分、TLA+ は 420 分。`--wait <分>` で変えられます）が過ぎても、GitHub での実行は続きます。戻り方と止め方は、コマンドが表示します。終了コードの一覧は `--help` にあります。
- TLA+ は設定ごとに 1 つのジョブになり、同時に 4 つまで動きます。GitHub はジョブを 6 時間で打ち切るので、その前に、345 分で TLC を止めます。そこまでに終わった規則はログに残ります。
- 同じ commit を 2 人が同時に流しても、互いに影響しません。必須チェックにも Auto-merge の判定にも数えられず、PR の CI はこれまでどおり動きます。
- GitHub の規約により、GitHub のマシンはこのリポジトリの開発に関係する計算にだけ使えます。ほかのものは流さないでください。

ワークフローは `.github/workflows/remote-run.yml` です。GitHub はブランチにあるものを使うので、これが入る前のブランチには、先に `main` を取り込んでください。

## Auto-merge

`.github/workflows/auto-merge.yml` は、次の 2 種類の PR で GitHub の Auto-merge をオンにし、`auto-merge` ラベルを付けます。マージは、`main` の ruleset（`.github/rulesets/main.json`）が求めるチェックが通ったあとに GitHub が行います。ほかの PR と、push で次の条件から外れた PR では Auto-merge をオフにします。このリポジトリの中だけで動き、wrapper には関係しません。

- `apps/vscode-extension-review-desk/` の npm パッケージに対する Dependabot の更新（大きさは問いません）と、このリポジトリ自身の actions に対する patch・minor 更新。次のものは人がマージします。
  - action の major 更新、大きさか種類を `dependabot/fetch-metadata` が確かめられなかった更新、下の `deploy` グループのファイルに触れる更新。
  - GitHub の ruleset が `crazy-diamond` のステータスを必須にしていない間の、npm の major 更新。それまでは、CI のほかに誰も見ていないためです。
  - オーナーか、オーナーとして動く `crazy-diamond` の worker が push した更新のうち、どれかのグループの止めるファイルに触れるもの。action の更新は必ず触れます。
  - ほかの誰かが push した更新。commit の作者は push する人が自由に書けるので、ゲートはその branch に誰が push したかを GitHub に聞きます。push にはこのリポジトリへの書き込みの権限が要るので、フォークからはできません。
- オーナーが `main` に出した、ドラフトでない PR のうち、止めるファイル（held file）を追加・変更・名前変更・削除しないもの。大きさは問いません。GitHub の ruleset が `crazy-diamond` のステータスを必須にしていない間は、README だけの PR も含めて、オーナーがマージするまで待ちます。必須の間は、CI が通り、検証と修正が終わったことを `crazy-diamond` のステータスが示せばマージされます。あとから見つかった問題は、issue を立てて直します。止めるファイルは `.github/scripts/auto-merge-gate.sh` の `HELD` に 6 つのグループで並んでおり、ゲートの notice は当たったファイルをグループの名前つきで示します。
  - `hook`: `apps/pstack-out-of-tree/` の下の、Markdown と `tests/` 以外すべて。`install.sh` がフレームワークを `~/.config` にリンクし、その hook を各 wrapper に登録するので、マージした変更はこの PC のすべてのエージェントで動きます。
  - `mark`: bot のコミットステータスの状態を決めて、GitHub に書くコード。`orca/lib/commit_status.py` と、`crazy-diamond` と `moody-blues` の `pr_statuses.py` です。ここを間違えると、そのあとの PR がどれも検証なしでマージされるおそれがあります。`crazy-diamond` の `outlook.py` のように、判断の材料を渡すだけのファイルは止めません。worker が誰の PR を扱うか、つまり誰のコードがオーナーの PC で動くかを決める `orca/lib/pr_authors.py` と、worker が誰の issue を扱うか、つまり誰の文章に従うかを決める `aerosmith` の `issue_trust.py` も、このグループに入れています。`sticky-fingers` のうち、オーナーの答えを読み、マージしてよいかを確かめ、マージする4つのファイル（`actions.py`、`github.py`、`merge_question.py`、`readiness.py`）も同じです。ここを間違えると、オーナーが許していない PR がマージされるおそれがあります。
  - `leak`: PR のレポートを GitHub に出してよいかを決めるコード。`orca/lib/pr_artifact.py`、`orca/lib/repo_visibility.py`、`orca/lib/report_to.py` です。レポートには指摘の再現手順まで載り、公開リポジトリに一度出たものは取り消せません。`orca/lib/report_pages.py` のように、レポートを Notion に書くコードは止めません。
  - `deploy`: `.github/workflows/deploy-bot-network.yml` と、`apps/bot-network/` の下のうち、テスト、Markdown、README の画像（`assets/`）、`tsconfig.node.json`、オーナーが使うコマンド（`scripts/` の `bots.ts`、`printable.ts`、`webhook-input.ts`）を除くすべて。`main` へのマージで中継が Cloudflare にデプロイされるので、マージがオーナーの承認になります。このワークフローが使う action の更新も、このファイルを変えるので止まります。
  - `release`: `apps/dark-factory/VERSION`。ここの番号を上げた PR を `main` にマージすると、`.github/workflows/release-dark-factory.yml` が `dark-factory` をリリースします。ほかの変更ではリリースしないので、このマージがオーナーの承認になります。
  - `github`: `.github/` の下すべて。ゲート自身、CI、ruleset です。

ruleset は `crazy-diamond` のステータスを必須にします。書くのは[同じ名前の Automation](../orca/automations/crazy-diamond/README.ja.md#pr-のコミットステータス) で、オーナーのトークンを使います。GitHub Actions が書くものではないので、`main.json` のその行にはアプリを書きません。`main.json` を自動で反映する仕組みはありません。変えたあとは、オーナーが GitHub の ruleset を変えます。ステータスを必須にするのは、開いている PR に Automation がそれを書くようになってからにしてください。先に必須にすると、どの PR もマージできなくなります。必須にしたあと、それまで止まっていた PR をゲートに判定し直させるには、PR ごとに、`no-auto-merge` 以外のラベルを 1 つ付けるか push します。

`crazy-diamond` を ruleset の必須から外す前に、Auto-merge がオンの開いている PR を、すべて手でオフにしてください。ruleset を変えてもゲートは動かないので、そのままにすると、CI のほかに誰も見ていない PR がマージされることがあります。

`no-auto-merge` ラベルを付けた PR は自動ではマージされません。Auto-merge がすでにオンの PR に付けるとオフになり、外すと改めて判定します。使う前に、リポジトリのラベルのページでこのラベルを一度作ってください。

PR のマージ先が変わると、`.github/workflows/auto-merge-base-change.yml` がゲートをもう一度動かします。積み上げた PR で、下の PR がマージされてマージ先が `main` に変わったときなどです。題名や本文だけの編集では判定しません。このチェックの名前は `Decide again for the new base / Auto-merge gate` で、必須ではありません。必須の `Auto-merge gate` には、`auto-merge.yml` の最後の実行の結果が残ります。そのため、マージ先が変わったときの実行が失敗すると、Auto-merge は前の状態のままです。その実行をもう一度動かしてください。1 つの PR の判定は 1 つずつ順番に動くので、最後に動いた判定は、その時点のマージ先とラベルを読みます。`auto-merge.yml` の新しい実行は、同じワークフローの古い実行を取り消しますが、マージ先が変わったときの判定は何にも取り消されません。取り消されたチェックは head に残り、crazy-diamond と moody-blues が「成功していないチェック」に数えるからです。

Auto-merge は `GITHUB_TOKEN` でマージするので、GitHub は push のワークフローを起動しません。テストは、`main-hourly.yml` が `main` の先頭を見て起動するので、困りません。`main` への push で動くワークフロー（`security.yml`、`review-desk.yml`、`deploy-bot-network.yml`、`release-dark-factory.yml`）は、このマージのあとには動きません。デプロイされるものを変える PR は Auto-merge の対象にならないので、`deploy-bot-network.yml` が動かなくて困ることはほとんどありません。`scripts/deploy.ts` は、`main` に中継の新しい版があるとそのコミットを飛ばしますが、Auto-merge がマージしてよいファイルは新しい版に数えません。手で起動するのは、デプロイの前に失敗した実行があり、中継のテストだけを直すような修正を Auto-merge がマージしたときです。起動のしかたは[あとから中継を変える](../apps/bot-network/README.ja.md#あとから中継を変える)にあります。

ruleset を変えただけでは、GitHub は何もマージしません。新しい条件を満たした PR は、次のチェックかステータスが届いたときにマージされます。
