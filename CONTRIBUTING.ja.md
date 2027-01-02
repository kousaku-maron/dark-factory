# コントリビュート

> [English (`CONTRIBUTING.md`)](./CONTRIBUTING.md) | **日本語 (`CONTRIBUTING.ja.md`)**

## 検査を実行する

ルールは [`AGENTS.md`](./AGENTS.md) にあります。直している間は、関係するテストだけを手元で流します。PR を出す前に commit して push し、ブランチに要る検査とテストの全部を、Blood のものも含めて GitHub で流してください（[流し方](./dev/ci.ja.md#重いテストと-tla-を-github-で流す)）。

```bash
./dev/remote-run.sh tests --changed
```

同じものを手元で流すには `./dev/run-all.sh --changed` を使います。`origin/main` から分かれたあとの変更を、コミットしていないファイルと未追跡のファイルも含めて読み、選んだテストとその理由を表示してから実行します。選び方は、CI が PR で使うものと同じです（[CI](./dev/ci.ja.md#pr-で動くテスト)）。fetch はしません。手元の `origin/main` が古いときは、先に `git fetch origin main` を実行してください。`origin/main` と共通のコミットが見つからないときは、すべてを実行します。

すべての検査とテストを実行するには、次のコマンドを使います。

```bash
./dev/run-all.sh
```

`dev/` にある検査と、`dev/test-*.sh` にあるリポジトリ全体のテストと、`<部品>/tests/test-*.sh` にある各部品のテスト（たとえば `apps/pstack-out-of-tree/tests/` にあるフレームワークのテスト）が動きます。中継のテスト `apps/bot-network/tests/test-bot-network.sh` には Node.js 22.19 以上が要り、最初の実行で npm パッケージを入れます。`apps/vscode-extension-review-desk/` のビルドとテストは含みません。[そちらの npm のコマンド](./apps/vscode-extension-review-desk/README.ja.md#開発)を使ってください。CI では `.github/workflows/review-desk.yml` がすべての PR で動き、`apps/vscode-extension-review-desk/` が変わったときにこれらを実行して、`.vsix` を成果物として残します。

### 順番を待つ

いくつも同時に流すと、互いに遅くなってマシンが詰まります。そのため手元では、重いテストは空きがあるときだけ始まります（`orca/lib/machine_gate.py`）。`cost_of`（`dev/lib/take-turn.sh`）のコストが合わせて 50 CPU 秒以下のテストは、いつでもすぐに始まります。それを超えるテストがどうなるかは、動かし方で変わります。

- **`run-all.sh` は待ちません。** ほかに流れている実行も待っている実行もなく、CPU とメモリに空きがあれば始めます。そうでなければ、テストを1つも流さずに、すぐ終了コード 75 で終わります。75 は、成功でも失敗でもないという意味です。このとき、代わりにすることを表示します。ブランチを push して、[GitHub でテストを流す](./dev/ci.ja.md#重いテストと-tla-を-github-で流す)ことです。push したものは公開されます。
- **直接動かした `test-*.sh` は、順番を待ちます。** ほかに流れているものがなければ、すぐに始めます。あれば、最後に始まったものから 60 秒以上たち、CPU とメモリに空きができたときに、並んだ順に始めます。待っている間は、何を待っているかを 1 分ごとに表示します。45 分待っても順番が来なければ、ほかの開始から 60 秒たっていることだけを確かめて始めます。

90 分を超えた実行は止めて、終了コード 124 で失敗にします。CI と、`--list`、`--plan`、`--cost` は、待つことも 75 で終わることもありません。順番待ちそのものが壊れたときは、警告を出して、そのままテストを流します。

ほかの動かし方は順番を待ちません。`python3 -m unittest`、`dev/lib/unittest_parallel.py`、`apps/vscode-extension-review-desk/` の npm のコマンドがそうです。`apps/bot-network/` の `npm test` は `test-bot-network.sh` を動かすので、順番を待ちます。フォルダのテストを全部流すときは、その `test-*.sh` を使ってください。

ほかに何が流れていても始めるには、次のようにします。90 分の制限もなくなります。

```bash
DARK_FACTORY_GATE=off ./dev/run-all.sh --changed
```

待った時間、`run-all.sh` が始めずに終わった数、同時に動いた数、起きた例外を見るには、次のコマンドを使います。

```bash
python3 orca/lib/machine_gate.py report
```

鍵と記録は `/tmp/dark-factory-gate-<uid>/` にあり、再起動すると消えることがあります。report は、[空きを聞いた AI の worker](./orca/README.ja.md#worker-をもう1人始める空きがあるか) も数えます。上の数値は、`machine_gate.py` の先頭にある `Limits` にまとまっています。同じ利用者のすべての作業フォルダが、1 つの順番待ちを共有します。ただし、この仕組みが入る前の作業フォルダは、待たずに流します。

## `orca/` の中で読んでよいもの

Automation が読むのは、自分のフォルダと `orca/lib/` だけです。`orca/lib/` は `settings.py` のほかに Automation を読まず、Automation はほかの Automation のコードを読みません（[`AGENTS.md`](./AGENTS.md) のルール 15）。こうしておくと、ほかの bot を読まずに1つの bot を変えたり消したりでき、1つの bot のエラーがほかを壊すこともありません。

2つの Automation をつなぐときは、設定がパスを指す状態ファイルを使えます。moody-blues は、`crazy_diamond_outlook` を通して crazy-diamond の `outlook.json` をこの形で読みます。テストは bot に入らないので、どの部品を読んでもかまいません。2つの Automation にまたがるテストは `orca/automations/tests/` に置いてください。

Automation の設定項目（型、既定値、検証、Bot Config に出る日本語の文字）は、その Automation の `settings.py` に書きます（ルール 16）。`orca/lib/automation_settings.py` が `automations/*/settings.py` を一覧して読むので、Automation を足すときに `orca/lib/` と `orca/plugins/` を変えなくても、Bot Config に出ます。検査が許す Automation への道は、この一覧だけです。一覧には Automation の名前が出ないので、共通のコードはどの Automation も同じに扱います。また `settings.py` は、Automation が読まれるために書くファイルです。既定値や選択肢は Automation のスクリプトに置き、`settings.py` はそれを import します。import できないものは、2つがずれると `orca/automations/tests/test_bot_config_forms.py` が落ちます。

検査が見つけるものと見つけられないものは、`dev/lib/check-automation-deps.pl` の冒頭にあります。

## Automation を作る

```bash
./dev/new-automation.sh <名前>
```

`dev/automation-template/` をもとに、`orca/automations/<名前>/` を書きます（ルール 17）。できるのは、すべての検査に通り、何もしない Automation です。precheck は設定を読み、やることを見つけず、誰も起こしません。動くものを変えていく形になり、部品の書き忘れもなくなります。

ひな形にあるのは、どの Automation にもあるものだけです。README の絵は1つずつ描くものなので、入れていません。`scripts/state.py` も、コマンドが Automation の覚えることによって変わるので、入れていません。ひな形のファイルが Automation に欠けていると、`dev/check-repo.sh` が落ちます。設定を読むモジュールの名前は自由です。

書き換える文には `TODO(template)` が付いています。`dev/check-repo.sh` は、手元では知らせるだけで、CI では落ちます。`orca/automations/tests/test-new-automation.sh` は、Automation を1つ作って検査を動かします。ひな形が追いついていない変更は、ここで落ちます。

## スクリプトで描く絵を直す

`README.md`、`orca/README.md`、`apps/bot-network/README.md`、各 Automation の README にある流れの絵と、`apps/bot-network/README.md` の hero 画像は、スクリプトで描いています。言葉と位置は `dev/flow-picture/` にあるその絵のファイルで直し、SVG は直接直さないでください。直したら `dev/flow-picture.mjs` を動かすと、全部の絵を描き直します。使うコマンドは2つで、ファイルの冒頭にあります。流れの絵で、文字がはみ出すとき、カードやラベルが重なるとき、線が交わるときは、何も書かずに場所を知らせます。hero 画像は確かめないので、自分の目で見てください。日英の README は同じ SVG を使うので、絵の説明文は両方で直してください。

## ソースファイルの長さ

ソースファイルは 800 行までです（ルール 18）。agent は、いま開いているファイルに書き足します。役割がいくつも入った長いファイルは、機能を足すたびに長くなり、どの変更も、ほかの機能が使うコードに触ることになります。上限があると、次の機能は別のファイルになり、ほかを読まずに読んだり、テストしたり、消したりできます。このルールを入れた時点で、ソースファイルの 95% はこれより短いものでした。

それより長かったファイルは、いまの行数と一緒に `dev/file-size-exceptions.txt` にあります。`dev/check-repo.sh` は、そのファイルが長くなると落ちます。短くなったのに数字が古いままでも落ちます。余った分だけ、また長くできてしまうからです。短くしたときは新しい数字を書き、上限に収まったら一覧から消してください。変えたいファイルが上限に達しているときは、役割の1つを別のファイルに移し、同じ PR で呼び出し元を直してください。

## Automation の状態を書く場所

Automation が保存するものは、1つのファイルだけが書きます（ルール 19）。aerosmith、crazy-diamond、harvest、hierophant-green、moody-blues、sticky-fingers では `scripts/state_writer.py` です。同じ bot のコマンドは、precheck、agent、複数の worker から同時に動きます。コマンドがそれぞれ自分でファイルを書くと、ほかのコマンドが保存したばかりの内容を上書きすることがあります。実際に `ack-stop` は、オーナーがまだ聞いていない新しい停止を、報告済みにできてしまいました。

書くためのものは `with locked(state) as writer` でしか手に入らないので、ロックの取り忘れは起きません。書く内容のもとになる値は、このブロックの中で読んでください。ネットワークやほかのプロセスを待つ処理は、中に置かないでください。10 秒たってもロックを取れないコマンドは、それ以上何も変えずに終了コード 1 で終わります。crazy-diamond の返信だけは別のロックで、もっと長く待ちます。ロックを持つ側が、その間に GitHub とやり取りするからです。

新しいものを保存するときは、そのファイル用のメソッドを書く側に足します。ほかの Automation もルールの対象にするときは、書き込みを1つのファイルに移し、`dev/lib/check-state-writers.py` の `WRITERS` にそのファイルを足します。ロックと、途中で切れない書き込みは `orca/lib/locked_files.py` にあるので、それを使って作ります。検査が見つけるものと見つけられないものは、同じファイルの冒頭にあります。

## worktree とブランチを片付ける

マージ済みまたはクローズ済みの PR に対応する git worktree とローカルブランチを片付けるときは、次を実行します。

```bash
./dev/clean-worktrees.sh          # dry-run（既定）: 削除対象と残す理由だけを表示
./dev/clean-worktrees.sh --apply  # 条件を満たす worktree とローカルブランチを削除
```

次のものは削除しません: メインの worktree、現在の worktree、保護ブランチ（`main`、`master`、リモートの既定ブランチ、`--base` で指定したブランチ）、ロック済みまたはフォルダが存在しない（prunable）worktree、detached HEAD の worktree、マージやリベースなどの作業途中の worktree、staged・unstaged・untracked の変更がある worktree、PR が `OPEN` または見つからないブランチ（fork からの PR は対象外）、最新のマージ済み・クローズ済み PR の head やリモートブランチに含まれていないコミットを持つブランチ。`git worktree remove` は `--force` なしで実行し、`gh` の取得に失敗した場合は何も削除せずに終了します。

## PR を出したあと

CI は、PR ではその変更に当たるテストだけを、`main` ではすべてのテストを、Ubuntu で 1 時間に 1 回、macOS で 1 日に 1 回動かします。`main` で落ちると、issue「Tests fail on main」が開きます。

オーナーの PR は、止めるファイル（held file）に触れず、draft でもなければ、必須のチェックが通ったあとに GitHub が自動でマージします。GitHub の ruleset が `crazy-diamond` のステータスを必須にしていない間は、どの PR も自動ではマージせず、オーナーがマージします。自分でマージしたい PR には、出す前に `no-auto-merge` ラベルを付けてください。止めるファイルを変える PR は、人がマージします。

選び方の表、シャード、Auto-merge の条件は、[`dev/ci.ja.md`](./dev/ci.ja.md) にあります。
