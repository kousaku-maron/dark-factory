# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

`dark-factory` は、aerosmith、moody-blues、crazy-diamond、harvest の仕事を、リポジトリごとの「箱」でまとめて回すためのコマンドです。コマンドの中では、箱を factory と呼びます。

**今は見るだけで、まだ何の仕事も始めません。** 箱を登録でき、サーバーが1分ごとに箱を確かめ、その様子と、[4つの持ち場が今持っている仕事](#箱の仕事)を `status` で見られます。4つの [Automation](../../orca/README.ja.md) はまだ箱を読まず、これまでどおり動きます。

## インストール

次の物が要ります。

- x86-64 の Linux か WSL2 で、glibc 2.34 以上の物。Ubuntu 22.04 や Debian 12 以降が当てはまります。macOS ではまだ動きません。
- `gh auth login` でログインした [`gh`](https://cli.github.com/)。

1. コマンドを入れます。

   ```bash
   curl -fsSL https://github.com/kousaku-maron/dark-factory/releases/latest/download/install.sh | sh
   ```

   `~/.dark-factory/` にコマンドを置くだけです。サーバーは動かさず、自動起動も登録しません。何度実行してもかまいません。

2. リポジトリを、担当の Bot と一緒に登録します。ID は、`bot:` の後ろに `~/.orca/bots/<名前>/bot.json` の `id` を続けた物です。

   ```bash
   ~/.dark-factory/bin/dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. サーバーを動かします。Ctrl+C を押すまで、この端末で動き続けます。

   ```bash
   ~/.dark-factory/bin/dark-factory serve
   ```

4. 別の端末で様子を見ます。

   ```bash
   ~/.dark-factory/bin/dark-factory status
   ```

PC と一緒に起動したいときは、[systemd に登録します](#pc-と一緒にサーバーを起動する)。

持ち場を足すときに名前を書き間違えると、次のように出ます。ここではパスを短くしています。

```text
Server: version 12, last ran at 2026-12-31 19:37:32, 3 s ago

my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  jobs, read 3 s ago: none

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:7:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

## 更新

```bash
~/.dark-factory/bin/dark-factory update
```

[GitHub Releases](https://github.com/kousaku-maron/dark-factory/releases) の最新版に入れ替えます。箱と設定は残ります。`serve --supervise` のサーバーは、自分で新しい版に替わります。手で動かしているサーバーは古い版のまま動き続けるので、起動し直すように `update` が案内します。

**うまくいかないときは、今の版のまま動き続け**、`update` が理由を出します。取得の失敗、チェックサムの違い、新しい版がこの PC で動かない、新しい版で箱の設定を読めない、の4つです。

## PC と一緒にサーバーを起動する

`serve --supervise` は、systemd などから動かすときに使います。サーバーが落ちたら起動し直し、続けて落ちるときは、待つ時間を延ばします。15分の間に6回落ちたら、あきらめて終わります。理由は `status` に出ます。

systemd では、次のようにします。

1. WSL2 では、`/etc/wsl.conf` の `[boot]` に `systemd=true` を書き、Windows で `wsl --shutdown` を実行します。

2. `~/.config/systemd/user/dark-factory.service` を書きます。`PATH` には `gh` のあるフォルダを入れます。場所は `command -v gh` で分かります。

   ```ini
   [Unit]
   Description=dark-factory

   [Service]
   ExecStart=%h/.dark-factory/bin/dark-factory serve --supervise
   Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
   Restart=on-failure

   [Install]
   WantedBy=default.target
   ```

3. 起動して、次からも自動で起動するようにします。最後の行は、ログインする前に起動するための物です。

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now dark-factory
   loginctl enable-linger
   ```

- シェルの `GH_TOKEN` だけの `gh` のログインは、このサーバーに届きません。
- 記録は `journalctl --user -u dark-factory` で見られます。
- サーバーがあきらめた後は、`systemctl --user restart dark-factory` で起動します。
- WSL2 では Linux と一緒に起動します。ただし Windows は、何かが使うまで Linux を起動しません。

## コマンド

| コマンド | すること |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | リポジトリの名前で箱を作り、4つの持ち場を全部入れる。今ある箱は上書きしない |
| `factory remove <名前>` | 箱のフォルダを、設定ごと消す |
| `status [名前]` | サーバーの版と最後に動いた時刻、箱ごとの担当の Bot、リポジトリを読めたか、箱の仕事、問題と直し方を出す |
| `serve` | サーバーをこの端末で動かす。Ctrl+C で止まる。もう動いているときは、2つ目を始めない |
| `serve --supervise` | systemd などから動かすときに使う。落ちたら起動し直し、更新の後は新しい版に替わる |
| `update` | コマンドを最新版に入れ替える |
| `check` | 読めない箱の設定を出す。`update` は、入れ替える前に新しい版でこれを確かめる |

終了コードは、できたら 0、できなかったら 1、使い方が違えば 2 です。`serve` は、もうサーバーが動いているときは 3 で終わります。

## 箱の設定

`factory add` が `~/.dark-factory/factories/<名前>/config.yaml` を作るので、それを編集します。

```yaml
repository: OWNER/my-app
bot: "bot:abc"
stations:
  aerosmith:
  moody-blues: {bot: "bot:other"}
  crazy-diamond:
```

| 項目 | 意味 |
|---|---|
| `repository` | GitHub のリポジトリ |
| `bot` | 担当の Bot。持ち場に別の Bot を書かなければ、全部の持ち場を担当する |
| `stations` | 箱の持ち場。`aerosmith`、`moody-blues`、`crazy-diamond`、`harvest` から選ぶ。書かなかった持ち場は動かない。持ち場の下に `bot` を書くと、そこだけ別の Bot が担当する |

項目はまだこれだけです。サーバーが知らない項目は、書き間違いとして扱います。

サーバーは1分ごとにこのファイルを読み直します。**書き間違いがあれば、直前の正しい設定で動き続けます。** 起動し直しても同じです。`status` には、ファイル、行、正しい書き方が出ます。正しい設定が一度もない箱は動きません。

## 箱の仕事

`status` は、箱のリポジトリについて4つの持ち場が今持っている仕事を、1つの一覧にして出します。

```text
my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  harvest        bot:abc
  jobs, read 4 s ago:
    aerosmith      repair  issue #5  running  25 min
    aerosmith      repair  issue #6  waiting  25 min  queued for a worker
    moody-blues    verify  PR #41    running  2 h
    moody-blues    verify  PR #42    waiting  2 h     its checks still run
    crazy-diamond  fix     PR #44    asking   2 h     1 question to you
    crazy-diamond  fix     PR #42    waiting  2 h     queued for a worker
    harvest        settle  issue #9  waiting  -       issue left open
```

| 状態 | 意味 |
|---|---|
| `running` | 作業中。worker か Bot が取りかかっている。時間は、始めてからの長さ |
| `asking` | 質問中。あなたの答えを待っている。答えは、Bot が聞いてきた所に書く |
| `waiting` | 待ち。誰も取りかかっていない。何を待っているかを、持ち場が保存している範囲で出す |

いつからかを持ち場が保存していないときは、時間の所に `-` が出ます。終わった仕事は出しません。aerosmith の修理は、PR を開いた所で終わりです。その PR の続きは crazy-diamond と moody-blues の仕事だからです。次にどの仕事が始まるかは、この一覧では分かりません。

サーバーは、担当の Bot のホーム `~/.orca/bots/<名前>/` で、Automation が今の状態を保存しているファイルを読みます。ホームは `bot.json` の `id` で探します。GitHub にも Notion にも聞きに行かず、Bot のホームには何も書かず、ロックも取りません。

- **ファイルがないときや、サーバーの知らない形のときは、その持ち場の仕事を読めないことを、ファイルのパスと一緒に出します。** ほかの持ち場は出し続けます。読めない持ち場を「仕事なし」とは扱いません。
- crazy-diamond は、作業の間だけ `outlook.json` を消します。そのため、1、2分だけ「読めない」と出て、自然に消えることがあります。
- crazy-diamond は、順番待ちの PR がまだ始まらない理由を保存しません。たとえば、積み重なった PR で下の PR を待っていても、`queued for a worker` とだけ出ます。
- harvest には、チケットしか分からない仕事があります。担当の Bot が複数のリポジトリを見ていると、どのリポジトリの仕事か分からないので、`status` は件数だけを出します。

## PC に置く物

| パス | 書く人 |
|---|---|
| `~/.dark-factory/versions/<版>/` | `install.sh` と `update`。1つの版の物が全部入る。古い版は残り、消してもかまわない |
| `~/.dark-factory/current` | `install.sh` と `update`。使っている版へのリンク |
| `~/.dark-factory/bin/dark-factory` | `install.sh` と `update`。`current` の中のコマンドへのリンク |
| `~/.dark-factory/factories/<名前>/config.yaml` | あなた |
| `~/.dark-factory/state.json` | サーバー。版、動いた時刻、箱ごとの直前の正しい設定、リポジトリを読めたかを1分ごとに書く |
| `~/.dark-factory/factories/<名前>/jobs.json` | サーバー。箱の仕事と、読めなかった物を1分ごとに書く |
| `~/.dark-factory/server.json`、`gave-up.json`、ロックのファイル | サーバー。どのサーバーが動いているかと、`serve --supervise` があきらめた理由 |
| `~/.config/systemd/user/dark-factory.service` | あなた。自動で起動したいときだけ |

- サーバーは、次の1分に持ち越す物をメモリに置きません。いつ止めてもかまいません。
- 通信のポートは開きません。GitHub は `gh` で読むだけで、Bot のホームも読むだけです。

全部を消すときは、サーバーを止めます。systemd に登録していたら、`systemctl --user disable --now dark-factory` を実行して `~/.config/systemd/user/dark-factory.service` を消します。最後に `~/.dark-factory` を消します。全部の箱の設定も消えます。

## 開発

コードは [Blood](https://github.com/anomalyco/blood) で書いています。`src/core/` は判断だけで、ファイル、コマンド、時計に触りません。`src/outside/` はファイル、Bot のホーム、`gh` とやりとりし、`src/commands/` にコマンドがあります。

開発には、[`package.blood`](./package.blood) に書いた版の Blood が `~/.blood/toolchains/v<版>/` にあることと、Clang 16 以上が要ります。

```bash
./apps/dark-factory/tests/test-install.sh        # install.sh を、プログラムの代役で確かめる
./apps/dark-factory/tests/test-dark-factory.sh   # プログラムを確かめる
./apps/dark-factory/setup.sh                     # このクローンを組み立て、"dev" の版として入れる
```

テストは一時的なホームと `gh` の代役を使います。どの PR でも流れるテストのように Blood がない所では、できる分だけ確かめ、`SKIPPED` と出して通ります。PR がこのフォルダを変えるときは、[`release-dark-factory.yml`](../../.github/workflows/release-dark-factory.yml) が Blood を入れて同じテストを流します。変更が `main` に入ると、[`build.sh`](./build.sh) で書庫を組み立て、GitHub Releases に置きます。実行の番号が版になります。

`DARK_FACTORY_HOME` で、`~/.dark-factory` の代わりのフォルダを指定できます。本物のサーバーが動いている PC で変更を試すときに使います。`DARK_FACTORY_RELEASE` で、`install.sh` と `update` が GitHub Releases の代わりに見る場所を指定できます。`file:///tmp/release` のように書きます。
