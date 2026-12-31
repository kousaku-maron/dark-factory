# dark-factory

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

`dark-factory` は、aerosmith、moody-blues、crazy-diamond、harvest の仕事を、リポジトリごとの「箱」でまとめて回すためのコマンドです。コマンドの中では、箱を factory と呼びます。

**今あるのは最初の部分だけで、まだ何の仕事も始めません。** 箱を登録でき、PC と一緒に起動するサーバーが1分ごとに箱を確かめ、その様子を `status` で見られます。4つの [Automation](../../orca/README.ja.md) はまだ箱を読まず、これまでどおり動きます。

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

2. リポジトリを、担当の Bot と一緒に登録します。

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

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:7:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

更新を取り込んだ後や、何かが欠けたときは、`setup.sh` をもう一度実行します。全部を元の形にそろえて、サーバーを起動し直します。

## コマンド

| コマンド | すること |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | リポジトリの名前で箱を作り、4つの持ち場を全部入れる。今ある箱は上書きしない |
| `factory remove <名前>` | 箱のフォルダを、設定ごと消す |
| `status [名前]` | サーバーが最後に動いた時刻、箱ごとの担当の Bot、リポジトリを読めたか、問題と直し方を出す |
| `setup` | 動いているプログラム自身を入れ、サービスを登録して起動する。`setup.sh` は、組み立ててからこれを呼ぶ |
| `serve` | サーバー。systemd が動かすので、人は打たない |

終了コードは、できたら 0、できなかったら 1、使い方が違えば 2 です。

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

## PC に置く物

| パス | 書く人 |
|---|---|
| `~/.dark-factory/bin/dark-factory` | `setup` |
| `~/.dark-factory/factories/<名前>/config.yaml` | あなた |
| `~/.dark-factory/state.json` | サーバー。動いた時刻、箱ごとの直前の正しい設定、リポジトリを読めたかを1分ごとに書く |
| `~/.config/systemd/user/dark-factory.service` | `setup` |

- サーバーは、次の1分に持ち越す物をメモリに置きません。いつ止めてもかまいません。落ちたら systemd が起動し直します。
- 通信のポートは開きません。GitHub は `gh` で読むだけです。
- `setup` は、あなたのユーザーの [linger](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html) を有効にします。サーバーは、ログインを待たずに PC と一緒に起動します。WSL2 では Linux と一緒に起動しますが、Windows は、何かが使うまで Linux を起動しません。
- 記録は `journalctl --user -u dark-factory` で見られます。

全部を消すときは、`systemctl --user disable --now dark-factory` を実行してから、`~/.config/systemd/user/dark-factory.service` と `~/.dark-factory` を消します。全部の箱の設定も消えます。

## 開発

コードは [Blood](https://github.com/anomalyco/blood) で書いています。`src/core/` は判断だけで、ファイル、コマンド、時計に触りません。`src/outside/` はファイル、`gh`、systemd とやりとりし、`src/commands/` にコマンドがあります。

```bash
./apps/dark-factory/tests/test-dark-factory.sh
```

テストは一時的なホームと、`gh` と systemd の代役を使います。CI のように Blood がない所では、できる分だけ確かめ、`SKIPPED` と出して通ります。

`DARK_FACTORY_HOME` で `~/.dark-factory` の代わりのフォルダを、`DARK_FACTORY_SERVICE` で `dark-factory` の代わりのサービス名を指定できます。本物のサーバーが動いている PC で変更を試すときは、両方を指定します。`setup` は2つ目のサービスを登録するので、終わったら消してください。
