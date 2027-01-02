# 複数の箱を同時に動かす (`run-boxes`)

:gb: [English](../en/run-boxes.md)

`operantkit-py run-boxes TABLE` は、どの箱にどの被験体を入れるかの表を読み、オペラント箱ごとに 1 つのセッションを、まとめて走らせます。表は [TOML](https://toml.io) のファイルです。例 (`boxes.toml`):

```toml
[defaults]                        # 箱の側に書かなかったときの値
schedule = "VI 30-s"
exit_time = 1800
reinforcer_duration = 3.0

[[box]]
name = "box1"
subject = "R01"
port = "/dev/cu.usbmodem1"
output = "day01/R01.okl"

[[box]]
name = "box2"
subject = "R02"
port = "/dev/cu.usbmodem2"
output = "day01/R02.okl"
schedule = "FR 10"                 # この箱だけ
```

```bash
operantkit-py run-boxes boxes.toml
# 09:30:02	box1	R01	running	pid 4101, log day01/R01.okl
# 09:30:02	box2	R02	running	pid 4102, log day01/R02.okl
# 10:00:02	box1	R01	finished	log day01/R01.okl
# 10:00:02	box2	R02	finished	log day01/R02.okl
```

機器なしで試すときは、`port` の行をそれぞれ `backend = "virtual"` に替えます。

| キー | 意味 |
|---|---|
| `name`・`subject`・`output` | どの `[[box]]` にも必須。`name` は `# meta:` の下の `box` に、`subject` は `subject_id` に書く。`output` はログのパス |
| `schedule` か `schedule_file` | contingency-dsl の式か、式を書いたテキストファイル |
| `port` か `backend` | `port` だけを書くと `backend = "serial"` になる。どちらも無ければ仮想被験体 |
| `share_port` | `true` なら、同じ `port` を複数の箱が読むことを許す (下を参照) |
| `session_name` | `operantkit-py run` の `--name` |
| `baud`・`reinforcer_port`・`reinforcer_baud`・`decision`・`exit_reinforcers`・`exit_time`・`reinforcer_duration`・`max_duration`・`max_steps`・`poll_interval`・`virtual_rate_hz`・`seed` | `operantkit-py run` の同じ名前のフラグ |

`[defaults]` には `name`・`subject`・`output` 以外のキーを書けます。パスは表のあるディレクトリから見た位置です。

- **始めるときは全部か、なしか。** どのセッションも始めないうちに、全部の箱の指定を調べ、ポートを開きます。1 つでも誤りがあれば、どの箱も始めず、ログも書きません。誤りのある箱は全部 stderr に出ます (`decision = "device"` の機器は、始まった後にスケジュールを断ることがあり、その箱は `error` で終わります)。すでにある `output` は断るので、日ごとに新しいパスを書いてください。
- **始まった後は互いに独立。** 箱ごとに別の `operantkit-py run` のプロセスです。1 つの箱がエラーで止まっても、ほかの箱は止まりません。`run-boxes` 自身が強制終了されても、端末を閉じても、箱は最後まで走ります。セッションは待ち時間なしに順に始まりますが、同じ瞬間ではありません。`session_start` はログごとに入ります。
- **状態。** 変わるたびに、時刻・箱・被験体・状態・詳細をタブ区切りで 1 行出します。状態は `running` (走行中)、`disconnected` (切断中)、`reconnected` (再接続した)、`log-failing` (ログを書けない。[ディスクが遅いとき・いっぱいのとき](serial.md#ディスクが遅いときいっぱいのとき)を参照。Windows では出ない)、`log-recovered` (また書けた)、`finished` (終了)、`error` (誤り)、`interrupted` (中断) です。失敗した箱のメッセージは、箱の名前を付けて stderr に出します。
- **ポートが切れたとき。** その箱も終了条件まで走り続け、`operantkit-py run` と同じようにポートを開き直そうとします ([機器とのポートが切れたとき](serial.md#when-the-port-fails)を参照)。`run-boxes` は、ポートが切れたときに `disconnected`、また開いたときに `reconnected` の行を、ポートの名前と切れていた秒数を付けて出します:

  ```text
  09:41:10	box1	R01	disconnected	/dev/cu.usbmodem1: trying to open it again
  09:41:13	box1	R01	reconnected	/dev/cu.usbmodem1: gone for 2.5 s
  ```

  この行は箱のログから読んだものなので、画面を見ていなくても失われるものはありません。`exit_reinforcers` の箱には `max_duration` も書いてください。書かないと、機器が戻らない間は終わりません。
- **止める。** Ctrl-C で全部の箱が終わり、ログはそこまでになります。1 つの箱だけを終わらせるには、その `pid` に `kill -INT` を使います。
- **複数の箱で給餌器 1 台。** 同じ `reinforcer_port` を、同じ通信速度で書きます ([被験体 2 匹で給餌器 1 台](serial.md#被験体-2-匹で給餌器-1-台)を参照)。
- **終了コード。** `0`: 全部の箱が終わった。途中でポートが切れていた場合も含む。`1`: エラーで止まった箱がある。`2`: どの箱も始めなかった。`130`: Ctrl-C。

表に無い箱を、同時に `operantkit-py run` で 1 つずつ動かすこともできます。

## 制限

- **複数の箱を動かすときの遅れ。** 既定の `--decision host` では、すべての箱が 1 台のパソコンを分け合うので、反応から強化子の指令までの遅れは箱の数とともに延びることがあります。`run-boxes` と疑似端末で測った値です (`CRF`、10 分のセッション、各 3 回、8 コアの Apple M1、macOS、Python 3.11。ほかのプログラムも動いていて、負荷平均は 1.6〜4.4):

  | 箱の数 | 反応の数 | 中央値 | 99 パーセンタイル (各回) | 最大 |
  |---|---|---|---|---|
  | 1 | 5,018 | 2.8 ms | 4.20 ms (4.19、4.14、4.24) | 15.7 ms |
  | 8 | 40,278 | 1.9 ms | 4.18 ms (4.17、2.48、4.33) | 33.7 ms |

  8 箱の 99 パーセンタイルは 1 箱より 0.02 ms 短く、この差は同じ条件の回どうしの差より小さいので、8 箱にした影響は見えませんでした。負荷平均が 4〜7 のときに 1 回ずつ測った以前の値は、もっと長いものでした。99 パーセンタイルは 1 箱で 15 ms、8 箱で 10 ms でした。16 箱では 18 ms で、遅れの 0.21 % が 100 ms を超えました。これらの値に、USB、装置のファームウェア、給餌器の時間は入っていません。実機、ほかのスケジュール、より長いセッションでは測っていません。遅れの値に頼る前に、使うパソコンで測ってください。
- **複数の箱と実機の USB。** 7 箱が走る間に 1 箱のポートが切れ、また戻る動きは、疑似端末で確かめたものです。実機のケーブルを抜いて試してはいません。
