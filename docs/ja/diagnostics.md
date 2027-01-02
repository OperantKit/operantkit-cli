# 落ちたとき

:gb: [English](../en/diagnostics.md)

`operantkit-py` が処理しないエラーが起きると、コマンドは終了コード `1` で終わります。stderr には 2 行が出て、Python の traceback を含む詳細は JSON ファイル 1 つ (診断バンドル) に書かれます:

```text
operantkit-py: internal error: RuntimeError: drive: did not finish within 3 steps
operantkit-py: diagnostic bundle: ~/.operantkit/crash/20261125T134706Z-32644.json
```

落ちる前に書いたイベントは、`--output` のログに残ります。終了コード `2`、Ctrl-C、Python がパッケージを import する間のエラー、Python のコードから `operantkit_cli.cli.main([...])` を呼んだときは、バンドルを書きません。

`run-boxes` では、このように落ちた箱ごとに 1 つのバンドルを書きます。stderr の 2 行には箱の名前が付き、バンドルにはその箱の `operantkit-py run` のコマンドが入ります。

## 置き場

`~/.operantkit/crash/<UTC の時刻>-<プロセス ID>.json` です。環境変数 `OPERANTKIT_CRASH_DIR` があれば、そのディレクトリに書きます。そこに書けないときは一時ディレクトリの `operantkit-crash/` に書き、それも失敗したときは traceback を stderr に出します。コマンドがバンドルをどこかへ送ることも、消すこともありません。

## 中身

| キー | 中身 |
|---|---|
| `bundle_format` | この形式の版 (`1`) |
| `created_utc` | バンドルを書いた時刻 (UTC) |
| `exception` | 例外の型、メッセージ、traceback の各行 |
| `python` | インタプリタの版、実装、パス |
| `platform` | OS と機種 |
| `packages` | operantkit-cli とその依存、関連パッケージの版 (入っていなければ `null`) |
| `argv` | 実行したコマンド。スケジュール、出力のパス、`--name`、`--subject`、`--box`、`--port` を含む |
| `cwd` | コマンドを実行したディレクトリ |
| `partial_outputs` | このセッションが書き始めたログの `path` と `size_bytes` (バイト数)。書き始めていなければ空。始める前から中身のあったログは載らない |

ログの中身と環境変数は入りません。

## 個人情報

ホームディレクトリは `~` と書き、ファイルは自分のアカウントだけが読めます (Windows ではディレクトリの権限に従います)。ほかはそのまま残ります。共有する前にファイルを読み、`--name`、`--subject`、スケジュールの注釈、例外のメッセージ、ホームの外のパス (例: 研究室の共有ドライブ) に、人や動物の名前・番号が入っていないかを確かめてください。

## 不具合の報告

issue は公開されます。

1. stderr に出たファイルを開き、公開すべきでない部分を置き換えます (例: `REDACTED`)。
2. [新しい issue](https://github.com/OperantKit/operantkit-cli/issues/new) を開き、実行したことと、期待した結果を書きます。
3. ファイルの中身を、```` ```json ```` で始まるコードブロックに貼ります。
4. `--backend virtual` でも落ちるなら、そのことと、そのコマンドを書きます。機器が無くても実行し直せます。被験体のログは添付しないでください。
