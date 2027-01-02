# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

`dark-factory` は、aerosmith、moody-blues、crazy-diamond、harvest、sticky-fingers の仕事を、リポジトリごとの「箱」でまとめて回すコマンドです。コマンドの中では、箱を factory と呼びます。この5つが箱の持ち場です。持ち場は今ある仕事を答え、`dark-factory` が[次に始める仕事](#次に始める仕事)を決めて、担当の Bot に渡します。

**新しい箱は、止まった状態で始まります。** その間は、今ある仕事と、自分ならどの順に始めるかを見せるだけです。[切り替える](#箱を切り替える)までは、[Automation](../../orca/README.ja.md) がこれまでどおり動きます。[sticky-fingers](../../orca/automations/sticky-fingers/README.ja.md) は自分では動かないので、止まっていない箱の中でだけ働きます。

## インストール

次の物が要ります。

- 次のどちらか。
  - x86-64 の Linux か WSL2 で、glibc 2.34 以上の物。Ubuntu 22.04 や Debian 12 以降が当てはまります。
  - Apple silicon の Mac で、macOS 15 以上の物。
- `gh auth login` でログインした [`gh`](https://cli.github.com/)。
- `python3`、`git`、`orca`。[Automation](../../orca/README.ja.md) にも要る物です。

Bot のチャットで [`/dark-factory:setup`](../../plugins/README.ja.md#dark-factory-を使い始める) と打つと、ここからの手順と[切り替え](#箱を切り替える)を、聞かれたことに答えながら進められます。自分で行うときは、次のとおりです。

1. コマンドを入れます。

   ```bash
   curl -fsSL https://github.com/kousaku-maron/dark-factory/releases/latest/download/install.sh | sh
   ```

   コマンドを置くだけです。サーバーは動かさず、自動起動も登録しません。何度実行してもかまいません。`~/.local/bin` が `PATH` に入っていなければ、足す1行を表示します。版を選ぶときは、行の最後を `| sh -s 0.0.1` にします。

2. リポジトリを、担当の Bot と一緒に登録します。ID は、`bot:` の後ろに `~/.orca/bots/<名前>/bot.json` の `id` を続けた物です。

   ```bash
   dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. サーバーを動かします。Ctrl+C を押すまで、この端末で動き続けます。

   ```bash
   dark-factory serve
   ```

4. 別の端末で様子を見ます。

   ```bash
   dark-factory status
   ```

PC と一緒に起動したいときは、[systemd か launchd に登録します](#pc-と一緒にサーバーを起動する)。

持ち場を足すときに名前を書き間違えると、次のように出ます。ここではパスを短くしています。

```text
Server: version 0.0.1, last ran at 2026-12-31 19:37:32, 3 s ago

my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  jobs, read 3 s ago: none

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:8:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

## 更新

```bash
dark-factory update
```

[GitHub Releases](https://github.com/kousaku-maron/dark-factory/releases) の最新版に入れ替えます。新しい版で困ったら、`dark-factory update 0.0.1` のように前の版の番号を付けて戻します。古い版は PC に残さないので、そのつど取得します。**0.0.x の間は、どの版でも、箱の設定を含めて、前の版と互換のない変更が入ることがあります。**

先に箱を止める必要はありません。箱は動いていたか止まっていたかのまま残り、Bot がもう受け取った仕事も続きます。`serve --supervise` のサーバーは、自分で新しい版に替わり、`status` にその版が出ます。手で動かしているサーバーは古い版のまま動き続けるので、起動し直すように `update` が案内します。

**うまくいかないときは、今の版のまま動き続け**、`update` が理由を出します。取得の失敗、チェックサムの違い、新しい版がこの PC で動かない、新しい版で箱の設定を読めない、の4つです。最後の1つは、`config.yaml` に間違いがある間も起きます。先にそれを直してください。

## PC と一緒にサーバーを起動する

`serve --supervise` は、systemd や launchd などから動かすときに使います。サーバーが落ちたら起動し直し、続けて落ちるときは、待つ時間を延ばします。15分の間に6回落ちたら、あきらめて終わります。理由は `status` に出ます。

### Linux では systemd に登録する

1. WSL2 では、`/etc/wsl.conf` の `[boot]` に `systemd=true` を書き、Windows で `wsl --shutdown` を実行します。

2. サービスの設定を書きます。`gh`、`git`、`python3`、`orca` が動く端末で実行してください。`kind` が `notion` の接続を使うなら、`codex` も要ります。サーバーは、その端末の `PATH` からこれらを探します。

   ```bash
   mkdir -p ~/.config/systemd/user
   cat > ~/.config/systemd/user/dark-factory.service <<UNIT
   [Unit]
   Description=dark-factory

   [Service]
   ExecStart=%h/.dark-factory/bin/dark-factory serve --supervise
   Environment="PATH=$PATH"
   Restart=on-failure

   [Install]
   WantedBy=default.target
   UNIT
   ```

3. 起動して、次からも自動で起動するようにします。最後の行は、ログインする前に起動するための物です。

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now dark-factory
   loginctl enable-linger
   ```

- 後でこの4つのどれかを別の場所に入れ直したら、2 と 3 をもう一度行い、`systemctl --user restart dark-factory` を実行します。
- `loginctl` が断られたら、`sudo loginctl enable-linger "$USER"` を実行します。
- シェルの `GH_TOKEN` だけの `gh` のログインは、このサーバーに届きません。
- 記録は `journalctl --user -u dark-factory` で見られます。
- サーバーがあきらめた後は、`systemctl --user restart dark-factory` で起動します。
- WSL2 では Linux と一緒に起動します。ただし Windows は、何かが使うまで Linux を起動しません。

### macOS では launchd に登録する

1. サービスの設定を書きます。`gh`、`git`、`python3`、`orca` が動く端末で実行してください。サーバーは、その端末の `PATH` からこの4つを探します。最後の行が `OK` と出せば、正しく書けています。

   ```bash
   mkdir -p ~/Library/LaunchAgents
   cat > ~/Library/LaunchAgents/dark-factory.plist <<PLIST
   <?xml version="1.0" encoding="UTF-8"?>
   <plist version="1.0">
   <dict>
     <key>Label</key>
     <string>dark-factory</string>
     <key>ProgramArguments</key>
     <array>
       <string>$HOME/.dark-factory/bin/dark-factory</string>
       <string>serve</string>
       <string>--supervise</string>
     </array>
     <key>EnvironmentVariables</key>
     <dict>
       <key>PATH</key>
       <string>$PATH</string>
     </dict>
     <key>RunAtLoad</key>
     <true/>
     <key>KeepAlive</key>
     <dict>
       <key>SuccessfulExit</key>
       <false/>
     </dict>
     <key>StandardOutPath</key>
     <string>$HOME/Library/Logs/dark-factory.log</string>
     <key>StandardErrorPath</key>
     <string>$HOME/Library/Logs/dark-factory.log</string>
   </dict>
   </plist>
   PLIST
   plutil -lint ~/Library/LaunchAgents/dark-factory.plist
   ```

2. 起動して、次からもログインしたときに起動するようにします。

   ```bash
   launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/dark-factory.plist
   ```

- ログインする前には起動しません。Mac がスリープしている間は止まります。
- 後でこの4つのどれかを別の場所に入れ直したら、`launchctl bootout "gui/$(id -u)/dark-factory"` を実行し、1 と 2 をもう一度行います。
- シェルの `GH_TOKEN` だけの `gh` のログインは、このサーバーに届きません。
- 記録は `~/Library/Logs/dark-factory.log` にあります。
- サーバーがあきらめた後は、`launchctl kickstart "gui/$(id -u)/dark-factory"` で起動します。

## コマンド

| コマンド | すること |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | リポジトリの名前で箱を作り、5つの持ち場を全部入れる。[外部の接続](#外部の接続)の設定がなければ、それも作る。今ある箱は上書きしない |
| `factory remove <名前>` | 箱のフォルダを、設定ごと消す |
| `status [名前] [--json]` | サーバーの版と最後に動いた時刻、入っている版と `current/` の持ち場、箱ごとの担当の Bot、各 Bot の持ち場の `scripts/` と `skills/` の向き先と古くなっているもの・`current/` 外のもの、リポジトリを読めたか、箱の仕事、問題と直し方を出す。何も変えない。`--json` を付けると、プログラム向けに1つのオブジェクト（`server`、`installed`、`boxes`、`bots`、`outdated`、`problems`）で出す |
| `resume <名前>` | 箱が仕事を渡すようにする |
| `pause <名前>` | 仕事を渡すのをやめる。Bot がもう受け取った仕事は続く |
| `hold <OWNER/REPO> <PR> --for <時間>` | [あなたが作業している間](#作業している-pr-を止めておく)、その PR を変える仕事を渡さない |
| `release <OWNER/REPO> <PR>` | 時間が来る前に、それを終える |
| `job next --bot <ID>` | 人ではなく Bot が使う。その Bot の箱で今始めてよい仕事を1回ずつ渡し、実行するスキルを出す。持ち場が[時間内に答えなかった](#聞く間隔と待つ長さ)ことも、Bot に1回だけ伝える。[止まっている物](#どの持ち場も進めていない物)と[落ちたままの CI](#デフォルトブランチで落ちたままの-ci)のことをあなたに聞き、答えのとおりに動かす。`--peek` を付けると、見るだけで何も変えない |
| `job report <仕事> <状態> --run <回>` | 人ではなく Bot が使う。仕事がどうなったかを記録する。状態は `started`、`working`、`asking`、`done`、`failed` のどれか。`<回>` は、その仕事を渡した1回ごとの印で、前の回について遅れて届いた報告は断る。`asking` には `--item` と `--inputs`、`done` には `--inputs`、`failed` には `--why` も要る。`job next` はまだ Bot に回を渡さないので、今はどの報告も断る |
| `job show <仕事>` | 人が使う。全部の箱から、その仕事の記録を JSON で出す。どうなったかと、Bot があなたに聞いたことが分かる。何も変えない。`job next` はまだこの記録を残さないので、今はどの仕事も見つからない。進行中の仕事は `status` で見る |
| `serve` | サーバーをこの端末で動かす。Ctrl+C で止まる。もう動いているときは、2つ目を始めない |
| `serve --supervise` | systemd や launchd などから動かすときに使う。落ちたら起動し直し、更新の後は新しい版に替わる |
| `update [版]` | 最新版か、番号を付けた版に入れ替える |
| `version` | 入っている版を出す |
| `context <名前> <持ち場>` | 人ではなく持ち場が使う。箱の設定のうちその持ち場に渡す物と、担当の Bot のどのフォルダに持ち場の記憶があるかを、JSON で出す |
| `doctor [--json]` | [正しくつながっているか](#正しくつながっているかを調べる)を調べ、問題ごとに直し方を出す。何も変えず、何も聞かない。`--json` を付けると、同じ結果をプログラム向けに出す |
| `wrapper check [DIR] [--json]` | `pstack-out-of-tree` の wrapper（省くと `.`）を何も変えずに調べる。中継スクリプト、`AGENTS.md` の管理ブロック、`CLAUDE.md` の読み込み、hook ファイルと gate matcher、git の `core.hooksPath`、playbook のリンクを見る。overlay は `PSTACK_OUT_OF_TREE_DIR` か `${XDG_CONFIG_HOME:-~/.config}/pstack-out-of-tree` を使う。問題を見つけたら 1 で終わる |
| `wrapper init DIR REPO [--clone URL] [--no-git-init] [--json]` | overlay の `scripts/init-wrapper.sh` で `REPO` 用の `pstack-out-of-tree` wrapper を作り、続けて同じ読み取り専用の検査結果を出す。対話では止まらない |
| `wrapper sync [DIR] [--force] [--json]` | overlay の `scripts/install.sh --wrapper` で中継スクリプト、`AGENTS.md` の管理ブロック、`CLAUDE.md` の読み込み、hook ファイル、git の `core.hooksPath`、playbook のリンクを同期し、続けて検査結果を出す。`--json` では `action`、`ok`、`exit_code`、`skipped`、`output`、`parts`、`problems` を返す。対話では止まらない |
| `check` | 箱と外部の接続の設定のうち、読めない物を出す。`update` は、入れ替える前に新しい版でこれを確かめる |

終了コードは、できたら 0、できなかったら 1、使い方が違えば 2 です。`job next` は、今 Bot がすることがないときも 1 で終わります。そのため、`job next --peek` を Automation の事前チェックに使えます。`job report` は、もう今の回ではない仕事の報告を断るときに 3 で終わります。このとき Bot は、書き込みも push も返事もせずに止まります。1 と 2 は、Bot が仕事を止める理由にはなりません。`doctor` は、問題を見つけたら 1 で終わります。`serve` は、もうサーバーが動いているときは 3 で終わります。`hold` は、その PR を変える仕事を[もう渡している](#作業している-pr-を止めておく)ときは 3 で終わります。

### 正しくつながっているかを調べる

`status` は今どうなっているかを、`doctor` は正しくつながっているかを出します。箱を用意した後や、何かを動かした後に実行してください。止まっている箱も調べます。

`doctor` は、実行した端末から調べます。サーバーが動いていれば、サーバーが最後に読んだ結果も見ます。サーバーの `PATH` や `gh` のログインは、端末と違うことがあります。そのため、端末では `gh` が動いても、サーバーでは動かないことがあります。そのときは、サーバーが読めなかったことと、サーバーの環境の直し方を出します。サーバーは、GitHub は約1分ごとに、持ち場の仕事は[その持ち場の `every`](#聞く間隔と待つ長さ) ごとに読み直します。そのため、直した後も、次に読み直すまでは前の問題が出ることがあります。サーバーを起動し直すと、全部の持ち場にすぐ聞きます。端末とサーバーに同じ問題があれば、1つだけ出します。

| 調べる物 | 問題の名前 |
|---|---|
| コマンドと、`gh` のログイン | `gh_missing`、`git_missing`、`python_missing`、`orca_missing`、`gh_not_logged_in`、`github_timed_out`、`github_failed` |
| サーバー | `server_never_ran`、`server_gave_up`、`server_not_running`、`server_old_version` |
| [外部の接続](#外部の接続)と箱ごとの設定と、`gh` がそのリポジトリを読めるか | `config_wrong`、`repository_not_found` |
| 動いているサーバーが最後に読めなかった物。GitHub と、持ち場ごとの仕事 | `gh_missing`、`python_missing`、`gh_not_logged_in`、`github_timed_out`、`github_failed`、`repository_not_found`、`jobs_not_read` |
| 箱の Bot と、そのホームにある持ち場ごとのスクリプトとスキル | `bot_missing`、`script_missing`、`script_link_broken`、`skill_missing`、`skill_link_broken` |
| Bot ごとの[仕事を取りに行く Automation](#箱を切り替える) と、動いている箱では持ち場の前の Automation | `automation_missing`、`automation_off`、`old_automation_on`、`orca_failed` |

`--json` はオブジェクトを1つ出します。`boxes` は調べた箱で、`problems` は問題がなければ空です。問題の名前は変わりません。問題の中の `boxes`、`stations`、`bot` は、どの箱、持ち場、Bot の話かを示します。PC 全体の話なら、空か `null` です。

```json
{"boxes":["my-app"],"problems":[{"name":"automation_off","boxes":["my-app"],"stations":["aerosmith","harvest"],"bot":"bot:abc","what":"The Automation \"Get jobs\", which gets the jobs of bot:abc, is turned off.","fix":"orca automations edit 1a2b --enabled"}]}
```

## 箱の設定

`factory add` が `~/.dark-factory/factories/<名前>/config.yaml` を作るので、それを編集します。

```yaml
repository: OWNER/my-app
source: github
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
| `source` | リポジトリを読む[接続](#外部の接続)の名前。`kind` が `github` の物を書く |
| `bot` | 担当の Bot。持ち場に別の Bot を書かなければ、全部の持ち場を担当する |
| `stations` | 箱の持ち場。`aerosmith`、`moody-blues`、`crazy-diamond`、`harvest`、`sticky-fingers` から選ぶ。書かなかった持ち場は動かない |
| 持ち場の下の `bot` | その持ち場だけを担当する別の Bot |
| 持ち場の下の `every` | サーバーが仕事を聞く間隔。書かなければ `1m` |
| 持ち場の下の `timeout` | サーバーが答えを待つ長さ。書かなければ、harvest は `5m`、aerosmith は `2m`、ほかは `1m` |

`every` と `timeout` には、整数に `s`、`m`、`h` のどれかを付けて、`1s` から `24h` までを書きます。サーバーは、[`tickets`](#notion-のチケット) に書いた Notion のチケットを読みます。`authors`、`max_workers`、`reports` と、持ち場の下のそのほかの項目は、[書いてもまだ動きは変わりません](#外部の接続)。いちばん外側にほかの項目を書くと、書き間違いとして扱います。

サーバーは1分ごとにこのファイルを読み直します。**書き間違いがあれば、直前の正しい設定で動き続けます。** 起動し直しても同じです。`status` には、ファイル、行、正しい書き方が出ます。正しい設定が一度もない箱は動きません。

### 外部の接続

`~/.dark-factory/config.yaml` で、外部の接続に名前を付けます。この PC の全部の箱で使います。なければ、`factory add` が `github` だけの物を作ります。鍵とトークンは書かないでください。

```yaml
sources:
  github:
    kind: github
    connection: my-login
  team-notion:
    kind: notion
    connection: "Team Notion"
    every: 30m
    timeout: 5m
```

| 項目 | 意味 |
|---|---|
| `kind` | `github` か `notion` |
| `connection` | `gh` にログインしているアカウントの1つ（`gh auth status` で一覧が出る）か、Codex の Notion の接続の名前。`github` で省くと、`gh` が今使っているアカウントになる |
| `every`、`timeout` | リポジトリかデータベースごとの読む間隔と、1回の読み取りを待つ長さ。書かなければ、`github` は `1m` と `3m`、`notion` は `30m` と `5m` |

このファイルに書き間違いがあっても、箱は止まりません。直前の正しい接続で動き続けます。

サーバーは、`kind` が `github` の接続で、リポジトリを読めるか確かめ、読んだ内容を各箱の [`outside/github.json`](#pc-に置く物) に書きます。

- 接続もリポジトリも同じ箱は、まとめて1回だけ読みます。
- 読み取りに失敗したら、読めるまで約1分おきに読み直します。`every` が1分より短ければ、`every` おきです。
- 読み取りは全部合わせて1時間に2,500点までです。GitHub がログインごとにくれる点数の半分です。`every` のとおりに読むか、失敗した後に読み直すと超えるときは、間隔を延ばします。
- `timeout` までに読み終わらなければ、前に読んだ内容を残し、`status` に長くするよう出します。大きなリポジトリは `3m` で足りないことがあります。
- アカウントのトークンは、読むたびに `gh` から受け取り、どこにも書きません。

[どの持ち場も進めていない物](#どの持ち場も進めていない物)を探すときと、あなたが選んだことをするときは、今も `gh` が使っているアカウントで GitHub を使います。持ち場も、担当の Bot のホームにある設定を読みます。下の項目は、先に書いておけます。サーバーは `authors`、`max_workers`、`tickets`、`reports` を確かめ、持ち場の下のそのほかの項目は、確かめずにそのまま渡します。どう読んだかは `dark-factory context my-app harvest` で見られます。

```yaml
authors: ["@me", "dependabot[bot]"]     # 自分の authors がない持ち場の全部に効く
max_workers: 4                          # 同じ
tickets:                                # {source: github} なら、リポジトリの issue がチケットになる
  source: team-notion
  database: "00000000-0000-0000-0000-000000000000"
  mapping: {title: Name, status: Status, assignee: Assignee, urls: [PR URL]}
reports:                                # {source: github} なら、PR に添える
  source: team-notion
  database: "11111111-1111-1111-1111-111111111111"
stations:
  aerosmith: {max_workers: 1, authors: ["@me", "github-actions[bot]"]}
  sticky-fingers: {wait_minutes: 10}
```

### Notion のチケット

箱の `tickets` に `kind` が `notion` の接続を書くと、サーバーがそのデータベースを読み、箱の [`outside/tickets.json`](#pc-に置く物) に書きます。Notion につないでログインした Codex が要ります。AI は動かず、Notion には何も書きません。このファイルは、まだどの持ち場も使っていません。

| `tickets` の下の項目 | 意味 |
|---|---|
| `database` | データソースの ID。Notion のデータベースの設定の、データソースの所で取れる。ページの URL に入っている ID とは別の物 |
| `view` | 保存したビューの URL。書くと、そのビューの行だけを読む。省くと全部の行を読む |
| `mapping` | どの列が `title`、`status`（ステータス型）、`assignee`（ユーザー型）、`urls` か。`assignee` と `urls` は省ける |

- データベースには「最終更新日時」型の列が要ります。隠したままで構いません。サーバーは、この時刻が変わったとき、読めなかったとき、前の読み取りの開始の60秒前以降だったときに、本文を読み直します。
- 接続、データベース、ビューが同じ箱は、まとめて1回だけ読みます。`mapping` は違っていても構いません。
- GitHub とは別に読むので、Notion が遅くても GitHub の読み取りは待ちません。データベースがいくつかあるときは、1つずつ順番に読みます。
- **ファイルには、いつも全部の行が入っています。** 読み切れなかったときは前のファイルを残し、`status` に接続の名前と直し方を出します。大きなデータベースの最初の1回は、`timeout` を超えることがあります。次の回が続きから読みます。`timeout` を長くしても構いません。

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

`dark-factory` は、必要なことを全部渡して、持ち場を箱ごとに別々に呼ぶこともできます。今の5つの持ち場は、まだどれもこの呼び方ではありません。**この呼び方の持ち場が動けないと、`job next` が自分で、理由と直し方を Orca のアイテムに書き、Needs you にします。** 設定の間違い、持ち場が自分で止まったとき、落ちたとき、時間切れ、読めない答えが対象です。知らせるのは、失敗が[答えを使う長さ](#聞く間隔と待つ長さ)だけ続いてからで、何も設定していなければ、harvest は13分、aerosmith は7分、ほかは5分です。同じ理由は、サーバーが起動し直しても1回だけ知らせます。理由が変わって、それも同じ長さだけ続けば、同じアイテムでもう一度知らせます。持ち場がまた動くと、アイテムは自動で閉じます。その後にまた動けなくなったら、新しいアイテムで知らせます。止まっている箱は知らせません。

この呼び方の持ち場の仕事は、`dark-factory` が箱のフォルダの `work.json` に自分で記録します。**このファイルが読めない間は、その箱のリポジトリの PR を変える仕事を、どの持ち場のものも、どの箱のものも始めません。** どの PR が作業中か分からないためです。`status` にその理由が出て、読めるようになれば自動でまた始まります。

### 聞く間隔と待つ長さ

サーバーは持ち場に並行して聞き、答えをすぐに保存します。遅い持ち場があっても、ほかの持ち場は待たされません。同じ Bot の同じ持ち場には、前に聞いた分が終わるまで、次を聞きません。ただし、その間にサーバー自身が起動し直したときは別です。前に聞いた分がまだ動いている間は、次の答えが遅れることがあります。同じ Bot の同じ持ち場を使う箱が複数あるときは、その中で一番短い `every` と一番長い `timeout` を使います。起動した直後は、全部の持ち場に聞きます。`timeout` を延ばした持ち場にも、`every` を待たずに数秒以内に聞きます。前に聞いた分が残っていれば、それが終わってから聞きます。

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

PC の空きを待つ列は1つです。全部の箱と、[`machine_gate.py`](../../orca/README.ja.md) で手で始める worker が、同じ列に並びます。空きの基準も、Linux と macOS で何を空きメモリに数えるかも同じです。始めたばかりの worker のメモリはすぐには表れないので、渡したばかりの仕事を1件3GB と見込みます。渡した仕事を Bot がまだ始めていない間は、残りの仕事のために `dark-factory` が列に並ぶことはありません。並ぶと、渡した仕事の worker がその後ろで待たされるためです。worker が始まったことが持ち場に出ると、また並びます。持ち場は、仕事を agent に渡しただけの間は理由を付けて `running` と答え、worker が始まると理由を付けずに `running` と答えます。

**同じ仕事は1回だけ渡します。** `job next` は、渡す前に仕事を記録し、終わったことが持ち場の答えで分かるまで、もう一度は渡しません。Bot に渡る前にコマンドが落ちたら、次の呼び出しがその仕事を渡します。Bot が15分たっても始めない仕事は、列に戻ります。始めていないことは、その後に聞いた答えでしか分かりません。そのため、戻るのは15分に[答えを使う長さ](#聞く間隔と待つ長さ)を足した後で、どちらも `1m` なら20分後です。ある持ち場の仕事を渡したら、Bot がそれを始めるまで、同じ持ち場の次の仕事は渡しません。

`~/.dark-factory/factories/<名前>/log.jsonl` に、渡した仕事と理由が1行ずつ残ります。持ち場が断った仕事と、列に戻った仕事も残ります。

## 作業している PR を止めておく

あなたやあなたの worker が PR に push する前に、その PR を止めておきます。止めている間は、その PR を変える仕事をどの Bot にも渡しません。

```bash
dark-factory hold OWNER/my-app 41 --for 2h
```

時間は、整数に `s`、`m`、`h` のどれかを付けて、`1s` から `24h` までで書きます。作業が終わったら、元に戻します。

```bash
dark-factory release OWNER/my-app 41
```

- **待つのは、その PR を変える仕事だけです。** 検証のようにその PR を読むだけの仕事と、ほかの PR の仕事は止まりません。その PR の上に積み重なった PR の仕事も止まりません。同じリポジトリの箱が2つあれば、両方に効きます。
- **もう渡した仕事は続きます。** そのとき `hold` は、その仕事の名前を出して 3 で終わります。PR は止まっているので、新しい仕事は渡りません。その仕事が終わるのを待ち、もう一度 `hold` を実行してから作業を始めてください。
- 時間が来ると、自動で元に戻ります。延ばすには、もう一度 `hold` を実行します。新しい時間は、そのときから数えます。
- `status` に、止めている PR と、いつまで止めるかが出ます。止めている PR のことは、[どの持ち場も進めていない物](#どの持ち場も進めていない物)として聞きません。その1時間は、元に戻ってから数え直します。

止まるのは、`dark-factory` が渡す仕事だけです。箱を止めたまま [crazy-diamond](../../orca/automations/crazy-diamond/README.ja.md) の Automation を単独で動かしている間は、crazy-diamond の `hold` を使ってください。

## どの持ち場も進めていない物

CI がキャンセルされたときなど、どの持ち場の仕事にもならないまま、PR や issue が開いたまま残ることがあります。**それが1時間続くと、`dark-factory` が Orca のアイテムで1回だけ聞きます。** アイテムには、止まっている物、分かっている理由、選べることが出ます。聞くのは、箱の最初の持ち場の Bot を通してです。答えを agent が読むことはなく、`job next` そのものが、選んだとおりに動かします。

| 止まっている物 | 選べること |
|---|---|
| 開いていて、ドラフトでも fork からでもなく、CI が動いていないのに、どの持ち場の仕事にもない PR。CI がキャンセルされた PR は、仕事があっても、それが CI を待つだけなら含む | 「CI をもう一度流す」（失敗したか、キャンセルされた実行があるとき）、「PR を閉じる」、「このまま置く」 |
| 持ち場が「止めた」と答えた、開いている issue。[aerosmith](../../orca/automations/aerosmith/README.ja.md) が止めた物や、マージされた PR が一部だけ直した物など | 「もう一度直させる」、「issue を閉じる」、「このまま置く」 |

順番待ちや作業中の PR、[止めている PR](#作業している-pr-を止めておく)、持ち場があなたの返事を待っている PR、持ち場の質問にもう答えた PR は聞きません。新機能や調査など、持ち場が「止めた」と答えていない issue も聞きません。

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

**落ちていると見なすのは、デフォルトブランチでジョブが失敗し、その後のどの実行でもそのジョブが成功していないワークフローです。** PR や別のブランチの実行、スキップやキャンセルされた実行は数えません。全体が成功した実行があれば、それより前の失敗は終わりです。runner をもらえなかったジョブは、落ちたと見なしません。前の失敗が直ったことも示さないので、そのときは1つ前の実行を見ます。キャンセルされたジョブも、同じ実行でほかのジョブが失敗していれば、落ちたと見なしません。fail-fast が残りのジョブを止めるからです。見るのは失敗した実行の新しい方から30件までで、runner がなかっただけの実行が30件続くと、その前の失敗は聞きません。失敗より後の実行が終わっていない間は、聞かず、答えも待たせます。1時間は、その間も数えます。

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
4. `dark-factory resume <名前>` を実行します。
5. `dark-factory doctor` を実行します。足りない Automation と、有効のままの前の Automation が分かります。

元に戻すときは、`pause <名前>` を実行し、持ち場の一番長い `timeout` だけ待ってから（設定していなければ5分）、Automation を有効に戻します。止める前に始まった持ち場の読み取りが、終わるまで記録を書くことがあるからです。

## PC に置く物

| パス | 書く人 |
|---|---|
| `~/.dark-factory/versions/<版>/` | `install.sh` と `update`。入れた版の物が全部入る。前の版は消す |
| `~/.dark-factory/current` | `install.sh` と `update`。入れた版のフォルダへのリンク |
| `~/.dark-factory/bin/dark-factory` | `install.sh` と `update`。その版のコマンドへのリンク |
| `~/.local/bin/dark-factory` | `install.sh` と `update`。1つ上のリンクへのリンク |
| `~/.dark-factory/config.yaml`、`~/.dark-factory/factories/<名前>/config.yaml` | あなた。最初の物は `factory add` が作る |
| `~/.dark-factory/state.json` | サーバー。版、最後に動いた時刻、箱ごとの直前の正しい設定と接続、リポジトリを読めたかを、1つ答えが来るたびに書く |
| `~/.dark-factory/factories/<名前>/jobs.json` | サーバー。持ち場が答えるか、答えずに終わるたびに、その内容を書く。`job next` は、遅い持ち場を Bot に伝えたことを書く |
| `~/.dark-factory/factories/<名前>/stuck.json` | サーバー。[どの持ち場も進めていない物](#どの持ち場も進めていない物)と、その長さ、あなたが答えたアイテム |
| `~/.dark-factory/factories/<名前>/main_ci.json` | サーバー。[落ちたままの CI](#デフォルトブランチで落ちたままの-ci) について、同じ内容 |
| `~/.dark-factory/factories/<名前>/outside/github.json` | サーバーが、[接続](#外部の接続)に書いた間隔で。リポジトリの開いている PR と issue の全部と、14日以内に閉じた物。まだどの持ち場も使っていません |
| `~/.dark-factory/factories/<名前>/outside/github_failed.json` | サーバーが、それを読めなかったとき。その理由。`github.json` は前のまま残り、`status` に理由が出ます。次に読めたら消えます |
| `~/.dark-factory/factories/<名前>/outside/tickets.json` | サーバーが、[チケットが Notion にある](#notion-のチケット)箱に。データベースかビューの行の全部と、そのページの本文。設定から `tickets` を消すと、サーバーがこのファイルも消します |
| `~/.dark-factory/factories/<名前>/outside/tickets_failed.json` | サーバーが、それを読めなかったとき。その理由。扱いは `github_failed.json` と同じです |
| `~/.dark-factory/factories/<名前>/questions.json` | `job next`。この2つのことで何をどのアイテムで聞いたか |
| `~/.dark-factory/factories/<名前>/outages.json` | `job next`。[持ち場が動けない](#箱の仕事)理由のうち、あなたに伝えた物 |
| `~/.dark-factory/factories/<名前>/resumed` | `resume`。`pause` が消す。これがない箱は止まっている |
| `~/.dark-factory/factories/<名前>/log.jsonl` | `job next` とサーバー。渡した仕事と理由 |
| `~/.dark-factory/handed.json` | `job next` とサーバー。渡した仕事のうち、持ち場の答えにまだ表れていない物 |
| `~/.dark-factory/holds.json` | `hold` と `release`。止めている PR と、いつまで止めるか |
| `/tmp/dark-factory-gate-<ユーザー ID>/worker-turn` | worker の列。`machine_gate.py` も使う |
| `~/.dark-factory/server.json`、`gave-up.json`、ロックのファイル | サーバー。どのサーバーが動いているかと、`serve --supervise` があきらめた理由 |
| `~/.config/systemd/user/dark-factory.service`。macOS では `~/Library/LaunchAgents/dark-factory.plist` | あなた。自動で起動したいときだけ |

- サーバーがメモリに置くのは、どの持ち場にいつ聞いたかだけで、起動したら全部に聞き直します。いつ止めてもかまいません。
- 通信のポートは開きません。サーバーは、GitHub を `gh` で、Notion を `codex` で、アイテムを `orca` で読むだけです。PR や issue を閉じる、issue を立てる、CI を流し直すのは `job next` で、あなたが[止まっている物](#どの持ち場も進めていない物)か[落ちたままの CI](#デフォルトブランチで落ちたままの-ci) の質問でそう選んだときだけです。Bot のホームに書くのは、持ち場の `jobs.py` だけです。

全部を消すときは、サーバーを止めます。systemd に登録していたら、`systemctl --user disable --now dark-factory` を実行して `~/.config/systemd/user/dark-factory.service` を消します。launchd に登録していたら、`launchctl bootout "gui/$(id -u)/dark-factory"` を実行して `~/Library/LaunchAgents/dark-factory.plist` と `~/Library/Logs/dark-factory.log` を消します。最後に `~/.local/bin/dark-factory` と `~/.dark-factory` を消します。全部の箱の設定も消えます。

## 開発

コードは [Blood](https://github.com/anomalyco/blood) で書いています。次のフォルダごとに、1つのパッケージです。

| パッケージ | すること | 使ってよいもの |
|---|---|---|
| `src/core/` | 判断だけをする。ファイル、コマンド、時計に触らず、持ち場の名前も書かない | Blood の `yaml` だけ |
| `src/outside/` | ファイル、Bot のホーム、`gh`、`orca`、Notion を読む Python の部品とやりとりする。持ち場の名前は書かない | `core` |
| `src/stations/<名前>/` | 答えを待つ長さのような、その持ち場だけの違いを書く | `core` |
| `src/commands/` | コマンド。持ち場の一覧は、ここの `stations.blood` だけにある | 全部 |

`package.blood` に書いていないパッケージを使うと、`blood check` が落ちます。`package.blood` にこの表より多く書いたとき、`core` や持ち場が呼び出し側からファイル、コマンド、時計を受け取ったとき、`core` や `outside` に持ち場の名前を書いたときは、`src/commands/tests/packages_tests.blood` が落ちます。

テストは、`src/core/tests/` のように、そのパッケージの `tests/` に置きます。パッケージの外に置いた `.blood` ファイルを、Blood は何も言わずに読み飛ばします。そのため、そういうファイルがあると `test-dark-factory.sh` が落ちます。この検査に Blood は要りません。

[`workspace.blood`](./workspace.blood) に書いた版の Blood が `~/.blood/toolchains/v<版>/` にあることと、Clang 16 以上が要ります（Linux arm64 では Clang 18 以上、macOS arm64 では Apple Clang 17 以上。macOS では Xcode 16.3 以上の Command Line Tools に入っています）。最初の組み立てでは、Blood の `yaml` の部品を GitHub から取ります。版は `package.lock` で固定しています。

```bash
./apps/dark-factory/setup.sh                     # このクローンを組み立て、1つの版として入れる
./apps/dark-factory/tests/test-install.sh        # install.sh を、プログラムの代役で確かめる
./apps/dark-factory/tests/test-server.sh         # serve、serve --supervise、update
./apps/dark-factory/tests/test-dark-factory.sh   # 箱、持ち場、仕事
./apps/dark-factory/tests/test-stuck.sh          # 止まった物と落ちたままの CI を見つけ、聞き、答えのとおりに動かす
./apps/dark-factory/tests/test-status.sh         # status と status --json。配布物の持ち場と Bot の向き先を確かめる
./apps/dark-factory/tests/test-doctor.sh         # doctor。1つずつ悪くして確かめる
./apps/dark-factory/tests/test-wrapper.sh        # wrapper check・init・sync を隔離したホームで確かめる
./apps/dark-factory/tests/test-github-read.sh    # サーバーが持ち場のために GitHub から読む物。3分かかる
./apps/dark-factory/tests/test-notion-read.sh    # サーバーが持ち場のために Notion から読む物。5分かかる
```

`setup.sh` は、開発中に手元で試すためだけの物です。`install.sh` と同じ場所にコマンドを置き、版は `0.0.1-dev+1a2b3c4` のようにコミットを示します。`dark-factory update` で、公開されている最新版に戻ります。

テストは一時的なホームと、`gh`、`orca`、`codex`、持ち場の代役を使います。`test-stuck.sh`、`test-github-read.sh`、`test-notion-read.sh` には `jq` も要ります。どの PR でも流れるテストのように Blood がない所では、できる分だけ確かめ、`SKIPPED` と出して通ります。PR がこのフォルダを変えるときは、[`release-dark-factory.yml`](../../.github/workflows/release-dark-factory.yml) が Blood を入れて同じテストを流します。

`DARK_FACTORY_HOME` で、`~/.dark-factory` の代わりのフォルダを指定できます。本物のサーバーが動いている PC で変更を試すときに使います。このとき `install.sh` は `~/.local/bin` にリンクを作りません。`DARK_FACTORY_RELEASES` で、`install.sh` と `update` が GitHub Releases の代わりに見る場所を指定できます。`file:///tmp/releases` のように書き、中は同じ `latest/download/` と `download/v<版>/` にします。

### リリース

版を書く場所は、ファイル [`VERSION`](./VERSION) だけです。当面は、リリースのたびに最後の数字だけを1つ上げます。

`main` にある物をリリースするときは、`VERSION` の番号を上げる PR をマージします。workflow が [`build.sh`](./build.sh) で Linux 用と macOS 用を組み立て、`v0.0.2` のようなタグと Release を作り、前の版から入った PR の一覧を載せます。ほかの変更ではリリースしません。番号を下げる PR は CI で落ちます。もうリリースした番号は上書きせず、workflow が失敗します。

`Publish dark-factory` は両方の組み立てが終わってから動くので、どちらかが失敗したりキャンセルされたりすると、もう片方も公開されません。runner の開始待ちと公開を含めると、30分以上かかることがあります（実測では、Ubuntu が21分07秒、macOS が開始待ち5分02秒・実行27分41秒で、公開前までに32分43秒かかりました）。

### macOS の runner が空いておらずキャンセルされたときのリリース

GitHub に `macos-15` の空きがないと、`Build dark-factory (macos-15)` が始まらないままキャンセルされることがあります（たとえば15分ほど待った後）。そのとき `Publish dark-factory` は飛ばされ、Linux 用も公開されません。

`VERSION` は上げません。実行の番号 `<番号>` をアドレス `.../actions/runs/<番号>` から取り、キャンセルされた job に runner が付いていなかったこと（`runner_id` が `0` か `null`）を確かめます。

```bash
gh api repos/kousaku-maron/dark-factory/actions/runs/<番号>/jobs --jq '.jobs[] | {name, conclusion, runner_id}'
```

空きができたら、同じ実行の失敗した job をやり直します（GitHub の実行画面で **Re-run failed jobs** を押しても構いません）。

```bash
gh run rerun <番号> --repo kousaku-maron/dark-factory --failed
```

やり直しで両方の組み立てが通り、その後の `Publish dark-factory` が 403 か 404 で失敗したら、その実行を使って[403 か 404 の手順](#workflow-が-403-か-404-で失敗したときのリリース)に従います。

### workflow が 403 か 404 で失敗したときのリリース

マージしてから workflow が終わるまで、runner の開始待ちと公開を含めて30分以上かかることがあります。その間に別の PR が `main` の `.github/workflows/` を変えると、`Publish dark-factory` の job が 403 か 404 で失敗することがあります。workflow のファイルが `main` と違うコミットをリリースするには、workflow を変える権限を持つトークンが要り、workflow のトークンにはこの権限を付けられません。GitHub の REST API の文書の「Create a release」に書いてあります。違いが残る間は、job をやり直しても失敗します。

`VERSION` は上げません。失敗した実行が組み立ててテストしたファイルを、自分の `gh` のログインでリリースします。GitHub がこのファイルを残すのは 90 日間です。

1. 失敗した実行で、`Build dark-factory (...)` の2つの job が両方とも通っていることを確かめます。実行の番号は、アドレス `.../actions/runs/<番号>` から取ります。
2. 自分の `gh` に、workflow を変える権限を付けます。

   ```bash
   gh auth refresh -h github.com -s workflow
   ```

3. このリポジトリのクローンで、1行目に番号を入れて実行します。失敗した実行が組み立てたコミットからリリースします。

   ```bash
   run=<番号>
   repo=kousaku-maron/dark-factory
   work="$(mktemp -d)"
   git fetch --tags origin main
   git worktree add --detach "$work/source" "$(gh run view "$run" --repo "$repo" --json headSha --jq .headSha)"
   gh run download "$run" --repo "$repo" --name dark-factory-ubuntu-24.04 --dir "$work/release"
   gh run download "$run" --repo "$repo" --name dark-factory-macos-15 --dir "$work/release"
   GH_REPO="$repo" RUNNER_TEMP="$work" "$work/source/.github/scripts/release-dark-factory.sh" publish "$work/release"
   git worktree remove "$work/source"
   ```
