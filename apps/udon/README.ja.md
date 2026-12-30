# udon

udon は、AI エージェントの仕事をさばく順番待ちツールです。PC の空きを見て、次に始める仕事と、待たせる理由を返します。poteto さんの [noodle](https://github.com/poteto/noodle) にインスパイアされ、Blood で書いています。

> [English (`README.md`)](./README.md) | **日本語 (`README.ja.md`)**

## しくみ

列に入れる 1 件を **order**（注文票）と呼びます。たとえば「`app` の PR 8 を検証する」です。列は PC ごとに 1 本で、並び順がそのまま優先順位です。

- **仕事を見つけたプログラムが、order を入れます。** 新しい order は最後に付きます。もう列にある order は、何度報告しても場所が変わりません。
- **1 つのプログラムが、列から取り出します。** 空きメモリを渡すと、だれが入れたかに関係なく、空きに収まる order を上から返します。
- **人が、order を前や後ろに動かせます。**

order は `waiting`（待っている）、`taken`（取り出された）、`running`（動いている）の順に進み、終わると列から消えます。取り出しても時間内に始まらなかった order と、始めるのに失敗した order は、元の場所で待ち直します。order を入れた担当（source）は、取り下げられます。

udon は常駐しません。仕事を自分で始めることも、外を呼ぶこともありません。使う側のプログラムのことは何も知りません。noodle からは考え方だけを借り、コードは使っていません。

## 入れる

[Blood](https://github.com/anomalyco/blood) 0.0.26 が `~/.blood/toolchains/v0.0.26/` にあることと、C コンパイラが要ります。版は [`package.blood`](./package.blood) に書いてあります。

```bash
UDON="$(./apps/udon/install.sh)"
```

コマンドをビルドして `~/.local/share/udon/<ハッシュ>/udon` に置き、そのパスを表示します。ハッシュは、ソース、Blood の版、PC の種類から作ります。だから 2 回目は何もビルドせず、ソースが変われば新しいコマンドをビルドし、古いコマンドを新しいものと取り違えません。`install.sh --path` は、ビルドせずにパスだけを表示します。

## コマンド

`--dir` は、列を置くフォルダです。1 台の PC では、いつも同じフォルダを渡してください。

### `put`: 1 つの source の order を報告する

```bash
"$UDON" put --dir ~/.local/state/udon <<'JSON'
{"format":1,"source":"bot-a/check","max_running":2,"orders":[
  {"id":"app#7","run":"w3"},
  {"id":"app#8","kind":"check","title":"ログイン画面の検証","why":"app#9 の土台なので先に",
   "starter":"command","content":{"playbook":"check.md","model":"opus"}},
  {"id":"app#9","waits":[{"reason":"stacked","detail":"waits for app#8"}]}]}
JSON
```

`source` は、order を入れて担当する相手の名前です。どんなプログラムでも、人でもかまいません。1 台の PC で複数の bot が同じ種類のプログラムを動かすなら、`bot-a/check` と `bot-b/check` のように分けてください。udon は名前の意味を読みません。上限の `max_running` は source ごとにあり、報告と `withdraw` は、書いた source の order だけを変えます。同じ `id` でも、source が違えば別の order です。

order に必ず要るのは `id` だけで、source の中で重ならないようにします。`kind`（種類）、`title`（題名）、`why`（この順番にした理由）は、人が列を見たときに中身が分かるように書きます。`starter` は、始め方の名前です（例: `command`）。名前の意味は、取り出すプログラムが知っています。`content` には、そのプログラムに要ることを、好きな形の JSON で入れます。udon はこの 5 つの意味を読まず、そのまま返します。実行する命令を書く欄はなく、udon は命令を実行しません。PR や issue は、どれかだけを書き、中身は写さないでください。待っている間に変わることがあるためです。

毎回、その source の終わっていない order を**全部**報告します。

| 報告の中身 | udon がすること |
|---|---|
| 新しい order | 渡された順に、最後に付ける |
| もう列にある order | 場所は変えず、書いてあることを新しくする |
| `run`（worker の名前）がある | 動いている order にする |
| 動いていた order に `run` がない | worker がいなくなったので、元の場所で待たせる |
| 取り出された order に `run` がない | まだ始まっていないので、そのままにする |
| 列にある order が報告にない | 終わったか、要らなくなったので、列から消す |
| `waits`（`reason` と `detail` の組）がある | 始めずに、最初の理由をそのまま返す |

`max_running` は、この source の order を同時にいくつまで取り出し、動かしてよいかです。worker が始まったときと終わったときは、すぐに報告してください。報告が 1 回届かなくても、次の報告が全部を伝え直すので、列は正しく戻ります。

### `next`: 今始める order を取り出す

```bash
echo '{"format":1,"memory":{"free":8000000000,"pressure":0.0},"start_within":300}' |
  "$UDON" next --dir ~/.local/state/udon
```

```json
{"format":1,"take":[{"ticket":4,"source":"bot-a/check","id":"app#8","kind":"check","title":"ログイン画面の検証","why":"app#9 の土台なので先に","starter":"command","content":{"playbook":"check.md","model":"opus"},"tries":1}],"waits":[{"source":"bot-a/check","id":"app#9","reason":"stacked","detail":"waits for app#8"}],"trouble":[]}
```

- `memory` には、空きのバイト数と、プログラムがメモリを待った時間の割合（%）を渡します。割合が分からない PC では、`pressure` を `null` にします。`"memory":null` なら、メモリでは止めません。
- order 1 つを 3 GiB と数えます。取り出された order と、始まって 60 秒たっていない order も数えます。使うメモリが、まだ空きの数字に出ていないためです。`pressure` が 5% 以上なら、何も始めません。
- `ticket` は、この取り出しの番号です。`back` に渡します。
- `start_within` 秒（1〜86400）のうちに `run` 付きで報告されなかった order は、待ち直します。
- `tries` は、最後に始まってから取り出された回数です。大きければ、始めるのに失敗し続けています。udon はそういう order を止めません。`waits` を付けるか、場所を動かしてください。

udon が自分で付ける理由は 2 つです。

| `reason` | 意味 |
|---|---|
| `no_slot` | その source の order が、もう `max_running` 個、取り出されたか動いている |
| `no_memory` | 空きがない。または、上にある order が空きを使う |

### `back`、`withdraw`、`move`、`list`

```bash
"$UDON" back --dir ~/.local/state/udon 4                     # 番号 4 の order は、始めるのに失敗した
"$UDON" withdraw --dir ~/.local/state/udon bot-a/check 'app#8'     # source が取り下げる
"$UDON" move --dir ~/.local/state/udon bot-a/check 'app#8' first   # last や、3 のような場所の番号も使える
"$UDON" list --dir ~/.local/state/udon                       # 全部の order の場所、状態、待つ理由
```

`back` が order を戻すのは、その番号で取り出されている間だけです。遅れて届いても、もう一度取り出された order を戻してしまうことはありません。

`withdraw` は、order を消したときに `"withdrawn":true` と答えます。動いている order は消しません。終わったときに `put` で消えます。取り下げた order は、次の報告からも外してください。残っていると、最後に付け直します。

## 答えがないとき

終了コード 0 は、標準出力の 1 行が答えだという意味です。始めてよい order がないときも 0 です。それ以外の終了コードは、どれも**答えがない**という意味です。「することがない」と読まないでください。

| 終了コード | 意味 |
|---|---|
| 0 | 答えがある |
| 20 | 入力が正しくない（`source` が空など）。または、動かす order がない。何も変えていない。知らないキーは無視する |
| 21 | 新しい版の udon が書いた列だった。触らずに残した |
| 22 | ほかの呼び出しが、ロックを 10 秒間離さなかった |
| 23 | ファイルを読み書きできなかった |
| それ以外 | udon そのものが壊れた |

読めなくなった列のファイルは `queue.json.broken` に名前を変え、`trouble` で知らせます。列は空から始まり、次の報告でまた埋まります。ただし、人が並べ替えた順番は失われます。

## 開発する

```bash
./apps/udon/tests/test-udon.sh
./apps/udon/tests/test-install.sh
```

Blood がない PC では、1 つ目のテストは、Blood が要る分を `SKIPPED` と表示します。Blood には、エラーの扱いに未解決の不具合が 3 つあり（[#5452](https://github.com/anomalyco/blood/issues/5452)、[#5652](https://github.com/anomalyco/blood/issues/5652)、[#9078](https://github.com/anomalyco/blood/issues/9078)）、コードはそれに当たる書き方を避けています。決まりは [`src/store.blood`](./src/store.blood) の先頭にあり、`test-udon.sh` が確かめます。
