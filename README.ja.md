# operantkit-cli

:gb: [English README](README.md)

`operant run` は、強化スケジュール 1 つのセッションを仮想被験体に対して実行し、すべてのイベントをテキストのログに書き出すコマンドです。コードを書く必要はありません。[OperantKit](https://github.com/OperantKit) のコマンドラインの入口で、スケジュールを contingency-dsl-py で解析し、contingency-py・experiment-core・session-runner・experiment-io で実行し、session-recorder でログを書きます。

- **式 1 つでログ 1 つ。** `--schedule "Conc(VI30s, VI60s, COD=2s)"` が手続きのすべてです。
- **数時間ではなく数秒。** セッション時間は模擬時計で進み、同じ seed なら同じログがバイト単位で書かれます。
- **誤りはセッションの前に止まります。** 不正なスケジュールはエラーを 1 行出し、ログを書きません。

動物を走らせる前にスケジュールのプログラムが実際に何を提示するかを確かめる、授業用の例データを作る、中身の分かったログを分析の流れに流す、といった用途に使います。

## インストール


Python 3.11 以上が必要です。PyPI から入れます。必要な OperantKit のパッケージも一緒に入ります:

```bash
pip install operantkit-cli
```

Python を入れずに使うなら、[experiment-core-rs](https://github.com/OperantKit/experiment-core-rs/blob/main/README.ja.md#python-を入れずにセッションを走らせる) の `operant-rs` コマンドが、スケジュールの式を同じ仮想被験体で走らせ、同じ記録を書きます。

外部のライブラリは要りません。

## 例

固定時隔 (FI) 30 秒スケジュールを組み込みの仮想被験体に対して実行し、強化子が 5 回提示されたら止めます:

```bash
operant run --schedule "FI30s" --output fi30.okl --exit-reinforcers 5
grep -v '^#' fi30.okl | cut -f2 | sort | uniq -c
#    5 reinforcer_end
#    5 reinforcer_start
#  132 response
#   12 state_change
tail -n 1 fi30.okl
# 154.56400194973696	state_change	RUNNING	FINISHED
```

155 秒のセッションが壁時計で 1 秒もかからずに終わり、もう一度実行しても同じファイルが書かれます。`fi30.okl` は OKL (OperantKit Log) 形式のファイルで、スケジュールの式と各イベント種の列を記録したヘッダの後に、イベントごとにタブ区切りの 1 行が続きます。

```
# OKL v1
# session_name = "session"
# clock_type = "ManualClock"
# session_start = 0.0
# meta:
#   dsl = "FI30s"
# events:
#   response          : id:int operandum:int?
#   reinforcer_start  : id:int potency:float operandum:int?
...
# ---
0.0	state_change	IDLE	RUNNING
1.8606071110652234	response	1	-
```

ログの描画や分析には [session-analyzer](https://github.com/OperantKit/session-analyzer) を使います。

## 使い方

`operant` のサブコマンドは 2 つです。`run` は 1 つのセッションを、`run-boxes` はオペラント箱ごとに 1 つのセッションを走らせます ([複数の箱を同時に動かす](#複数の箱を同時に動かす-run-boxes)を参照)。`run` の `--schedule` には、[contingency-py](https://github.com/OperantKit/contingency-py) が実行できる [contingency-dsl](https://github.com/OperantKit/contingency-dsl) の式を何でも渡せます (例: `"FR3"`、`"VI60s"`、`"Conc(VI30s, VI60s, COD=2s)"`。COD は切り替え遅延)。`--exit-reinforcers`、`--exit-time`、`--exit-trials` のどれか 1 つだけを指定します。`python -m operantkit_cli run ...` も同じコマンドです。

| フラグ | 既定値 | 意味 |
|---|---|---|
| `--schedule DSL` | 必須 | contingency-dsl の式 |
| `--output PATH` | `--dry-run` のとき以外は必須 | 書き出す OKL ログのパス |
| `--dry-run` | 無効 | セッションを走らせず、予想を出す ([セッションの予想](#セッションの予想---dry-run)を参照) |
| `--dry-run-reps N` | `20` | `--dry-run` で走らせる仮想セッションの回数 |
| `--exit-reinforcers N` | この 3 つのどれかが必須 | 強化子 N 回で停止 |
| `--exit-time SECONDS` | | セッション時間 SECONDS 秒で停止 |
| `--exit-trials N` | | N 試行で停止 (見本合わせと Go/NoGo) |
| `--name NAME` | `session` | ヘッダに書くセッション名 |
| `--subject ID` | なし | 被験体。ヘッダの `subject_id` に書く |
| `--box NAME` | なし | オペラント箱の名前。ヘッダの `# meta:` の下の `box` に書く |
| `--backend NAME` | `virtual` | `virtual` (仮想被験体) か `serial` (シリアルポートの機器) |
| `--port DEVICE` | なし | シリアルポート (例: `/dev/cu.usbmodem1`、`COM3`) か pyserial の URL (`--backend serial` のときだけ) |
| `--baud N` | `115200` | シリアルポートのボーレート (`--backend serial` のときだけ) |
| `--share-port` | 無効 | 別のプログラムが `--port` を読んでいても走らせる (`--backend serial` のときだけ。「ポートを読むのは 1 つだけ」を参照) |
| `--reinforcer-port DEVICE` | `--port` と同じ | 強化子の命令を送るポートか pyserial の URL (`--backend serial` のときだけ。「被験体 2 匹で給餌器 1 台」を参照) |
| `--reinforcer-baud N` | `--baud` と同じ | `--reinforcer-port` のボーレート |
| `--virtual-rate-hz HZ` | `1.0` | 仮想被験体の反応率 (毎秒の反応数) |
| `--seed N` | `0` | 仮想被験体の反応の seed |
| `--reinforcer-duration SEC` | `0.5` | 強化子 1 回の提示時間 |
| `--poll-interval SEC` | `0.001` | 待機中の 1 ステップの待ち (時計を進める量。`--backend serial` では sleep) |
| `--max-steps N` | 自動 | ループのステップ数の上限 (「制限」を参照) |
| `--max-duration SEC` | なし | 壁時計時間の上限 (任意) |

**見本合わせ・Go/NoGo・レスポンデントの手続き。** `MTS(...)`、`GoNoGo(...)`、`Pair.ForwardDelay(...)` などの CS–US の手続きも走ります。試行と刺激はすべて記録に残ります。引数と例は[試行型の手続きとレスポンデントの手続き](docs/ja/trials.md)にあります。

**並立スケジュール。** `Conc(...)` の各成分には、それぞれ専用のオペランダム (被験体が反応するレバーやキー) が付きます。仮想被験体では、オペランダムごとに seed が `--seed`、`--seed + 1`、… の独立した反応源が付きます。`--backend serial` では、1 台の機器がすべてのオペランダムを受け持ちます ([下](#concurrent-on-a-serial-port)を参照)。

**再現できる VI・VR・VT の値。** 変動値は Fleshler と Hoffman (1962) の数列に従います。`--seed` が固定するのは被験体の反応だけなので、スケジュールの値を固定するには式の中で seed を指定します:

```bash
operant run --schedule $'@algorithm("fleshler-hoffman", n=12, seed=42)\nConc(VI30s, VI60s)' \
    --output conc.okl --exit-time 1800 --seed 0
```

各成分には書いた順に seed 42、43、… が割り当てられます。

**シリアルポートの機器。** `--backend serial --port DEVICE` を付けると、仮想被験体の代わりに機器 (例: レバーと給餌器をつないだマイコン) から反応を受け取り、パソコンの単調増加の時計で動きます。pyserial が要ります (`pip install pyserial`)。機器は [experiment-io](https://github.com/OperantKit/experiment-io) のシリアルの形式で、1 行に 1 つの JSON をやり取りします:

```text
device -> computer   {"op": 0, "ts": 12.345, "kind": "response"}
computer -> device   {"cmd": "reinforcer", "op": 0, "duration": 0.5}
```

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20
```

<a id="concurrent-on-a-serial-port"></a>
並立スケジュールでは、`op` がどのオペランダムかを表します。`Conc(...)` の 1 つ目の成分が 0、2 つ目が 1、… です。機器は反応の行にこの番号を入れ、その成分の強化子の命令も同じ番号で受け取ります。オペランダムはすべて `--port` につなぎ、命令はすべてそのポートか `--reinforcer-port` に送ります。どの成分にも当たらない `op` の反応は記録せず、その `op` ごとに 1 回だけ標準エラー出力で知らせます。

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "Conc(VI30s, VI60s, COD=2s)" \
    --output conc.okl --exit-time 1800
```

セッションの開始前に届いていた行は捨てます。セッションの時刻はパソコンが受け取った時刻で、機器の `ts` は記録として `response` の `device_time` の列に書きます。ヘッダには `clock_type = "monotonic"` (`time.monotonic` の刻みが 1 ミリ秒より粗い環境では `"perf_counter"`。Windows の Python 3.11 が当たります)、`backend = "serial"`、`session_start` (開始時の時計の値。各イベントの時刻も同じ時計なので、開始からの時間はこれを引いて求めます) が入ります。機器ごとに要るセッション前後の命令 (開始・停止など) は送りません。

これは `--decision host` (既定) の動き方で、随伴性はこのプロセスが判断し、ヘッダには `decision = "host"` が入ります。`--decision device` にすると、`--port` の機器が随伴性を判断します。コマンドは `load` と `start` を送って機器の事象を記録し、`--exit-reinforcers` (必須) の回数の強化子で止めます。ヘッダには `decision = "device"`、`clock_type = "device"`、`device_firmware`、`session_start` (`started` の時点の機器の `ts`) が入り、各行は機器の `ts` を持ちます (機器が再起動した後は[下](#on-a-device-that-decides)を参照)。機器が判断できないスケジュール (複合スケジュールや、`@algorithm("fleshler-hoffman", seed=N)` の無い乱数のスケジュール) は、ログを作る前・`start` を送る前に終了コード 2 で断り、`--decision host` で走らせるよう案内します。`--backend virtual` と `--decision` を組んだときも終了コード 2 です。

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20 --decision device
```

**ポートを読むのは 1 つだけ。** 同じポートから 2 つのプログラムが反応を読むと、どちらにも一部しか届きません。そのため `operant run` は、別の `operant run` が読んでいる `--port` を終了コード 2 で断ります。それでも動かすときは `--share-port` を付けます。ヘッダに `shared_port = true` が入りますが、先に走っていたセッションのログには入りません。別のセッションが読んでいるポートへ強化子の命令を送ることは、これに当たりません。ポートに鍵を掛けないプログラム (シリアルモニタなど) には気づけません。Windows では、フラグに関係なく、シリアルポートを開けるプログラムは一度に 1 つです。

**被験体 2 匹で給餌器 1 台。** `--reinforcer-port DEVICE` を付けると、強化子の命令を、反応を受け取る機器とは別の機器に送ります。複数のセッションが同じ給餌器を指定できるので、2 匹が別々の機器で、それぞれのスケジュールで反応し、同じ 1 台から餌を受け取る実験ができます:

```bash
operant run --backend serial --port /dev/cu.lever1 --reinforcer-port /dev/cu.feeder \
    --schedule "VI30s" --output subject1.okl --exit-time 1800 &
operant run --backend serial --port /dev/cu.lever2 --reinforcer-port /dev/cu.feeder \
    --schedule "FR10" --output subject2.okl --exit-time 1800 &
wait
```

- **ログに入るのは、そのセッションの分だけです。** もう一方のセッションの命令で出た餌は、両方の被験体が食べられる場所に出たとしても、ログに入りません。両方のセッションのログを一緒に保管してください。同じパソコンで走らせたログの時刻は、同じ時計の値です。ヘッダには `reinforcer_port` が入ります。
- **随伴性は互いに独立です。** どちらのセッションも相手の反応を知らないので、「両方が反応したら餌」はこの方法では書けません。相手の強化子が出ている間も、セッションは止まりません。
- **重なった命令の扱いは給餌器が決めます。** 2 つの命令がほぼ同時になっても、すべて送ります。2 回出るか、長く 1 回出るか、1 回だけ出るかは給餌器しだいなので、実験の前に試してください。
- **このポートには書くだけです。** 給餌器が送ってくる行は使いません。シリアルポートを開くと、そこで待っていた行は捨てられます。給餌器が別のセッションの反応の機器を兼ねるときは、被験体が反応を始める前に両方のセッションを開始してください。シリアルポートを共有するときは、すべてのセッションで同じボーレートにしてください (`--reinforcer-baud`。既定は `--baud` と同じ)。
- **ネットワークの給餌器。** 2 つのポートの指定には [pyserial の URL](https://pyserial.readthedocs.io/en/latest/url_handlers.html) も使えます (例: `--reinforcer-port socket://feeder.local:7000`)。Windows では、pyserial が開いたシリアルポートを同時に使えるプログラムは 1 つだけなので、共有にはこの方法が要ります。給餌器か、その手前の中継器が、セッションごとの接続を受け付け、送信と受信の両方向を開いたままにする必要があります。送信側だけを閉じた相手は、切断として扱います。
- **ポートを開くと再起動する基板。** シリアルポートを開くと DTR の線が上がり、Arduino Uno などの基板はこれで再起動します。起動中に送った命令は失われます。Linux では、どれかのプログラムがポートを開いている間は線が上がったままなので、2 つ目のセッションが給餌器を再起動させることはないはずです。これは pyserial と Linux のソースを読んで確かめたことで、実物の基板では試していません。給餌器が再起動するときは、[自動リセット](https://playground.arduino.cc/Main/DisablingAutoResetOnSerialConnection/)を無効にする (Uno では RESET と GND の間に 10 µF のコンデンサを入れる) か、ネットワークでつないでください。

`--reinforcer-port` と `--decision device` を組むと、終了コード 2 で断ります。`--decision device` では、`--port` の機器が自分で強化子を出すためです。

<a id="when-the-port-fails"></a>
**機器とのポートが切れたとき。** セッションは続きます。セッションの時計、時間で決まるスケジュール、終了条件は影響を受けません。コマンドは同じポートを 0.5 秒ごとに、回数の上限なしで開き直します。開けたら、反応の記録と強化子の命令を元どおり再開します。起きたことは、そのつど 1 行ずつ、すぐにログへ書きます:

| 行 | 意味 |
|---|---|
| `apparatus_disconnected` | ポートが切れた。時刻、届いた最後の機器の時刻、エラー |
| `apparatus_reconnected` | ポートを開き直せた。時刻と、切れていた秒数 |
| `apparatus_resumed` | その後の最初の反応 (`--decision device` では、種類によらず最初の行)。機器の時刻と、機器の時計が始めからになっていたか (機器が再起動したか) |
| `reinforcer_undelivered` | 命令を送れなかった強化子。後から送り直すことはなく、`--exit-reinforcers` の数には入る |

ポートが切れていた間の反応はログにありません。反応率の計算では、その時間を除いてください。列の意味と、切断のあるログの読み方は[形式の資料](https://github.com/OperantKit/session-recorder/blob/main/docs/ja/format.md)にあります。セッションの終わりに、ポートごとの切れた回数と合計の秒数を stderr に出します。

- **`--reinforcer-port` を付けたとき**は、切れた側のポートだけを開き直し、もう片方はそのまま続きます。給餌器の切断に気づくのは、次の強化子の命令を送るときです。ネットワークの給餌器が、電源断や断線で接続を閉じずに消えたときは、OS が接続をあきらめるまで気づけません。その間のログには、実際には出ていない強化子が残ります。
- **`--exit-reinforcers` には `--max-duration` を添えてください。** 反応が届かなければ強化子も出ないので、機器が戻らない間、セッションは終わりません。開いたまま何も送ってこないポートは、反応しない被験体と区別できないため、切断とはみなしません。
- **ポートの名前が変わらないことが前提です。** 挿し直したときに OS が別の名前を付けると、コマンドは機器を見つけられません。

<a id="on-a-device-that-decides"></a>
**`--decision device` のとき**も、セッションは同じように続きます。機器そのものが再起動したときや止まったときも同じです:

- **切断の後**、コマンドは読むだけです。`load`、`start`、`stop` を送らないので、動き続けていた機器の邪魔をしません。切れている間に機器が `--exit-reinforcers` の数に達していれば、セッションを終えます。その分の強化子はログに無く、機器がログより多く出した可能性があることを stderr に出します。
- **途中で止まった機器と再起動した機器**は、そのまま待ちます。スケジュールは入れ直しません。機器を開始させると、その後の事象が同じログに続きます。強化子の数は前後を通算します。
- **状態。** `state_change` の行で、セッションの開始 (`IDLE` から `RUNNING`)、目標の前に機器が止まったことと再開 (`RUNNING` から `PAUSED`、その逆)、セッションの終わり (`FINISHED`) が分かります。機器は再起動したことを知らせてこないので、そのときは `PAUSED` の行がありません。
- **時刻。** 機器の時計が始めからになったときは、最初の行まではこのパソコンの時計で進め、その後は機器の時計に一定の値を足します。その値は、`apparatus_resumed` の行の時刻から `device_time` を引いたものです。その後の `response` の行には、機器自身の時刻が `device_time` に入ります。前に切断の行が無い `apparatus_resumed` は、ポートが開いたまま機器が再起動したことを表します。`apparatus_disconnected` の行の時刻は、届いた最後の機器の時刻です。
- **分からないこと。** 失われた行の数が分からないとき、`lost_lines` は `-` です。このときは、失われた強化子の数も分かりません。
- **ここでも `--max-duration` を添えてください。** 再起動したまま開始されない機器を待つ間、セッションは終わりません。切断の間に終わった機器が、FT の強化子のように `report` で数えないものを出していたときも同じです。
- 機器が `started` を返す前にポートが切れたときは、まだセッションが無いので、ログを書かず、終了コードは `2` です。

**ディスクが遅いとき・いっぱいのとき。** `--backend serial` では、ログを別のスレッドが書くので、ディスクが混んでいても反応と強化子は遅れません。ログを書けなくなると、すぐ stderr に知らせてセッションは続け、行をメモリに残して、書けるようになりしだい書きます。終わりにはさらに 5 秒試し、それでも書けない行が残れば、その行数を出して終了コード `1` で終わります。プロセスが強制終了されたときや、パソコンが落ちたときは、まだ書いていない行が失われます。普段は最後の数ミリ秒分で、ディスクが混んでいるときやいっぱいのときはもっと多くなります。

**終了コード。**

| 終了コード | 意味 |
|---|---|
| `0` | 終了条件か `--max-duration` でセッションが終わった。途中でポートが切れていた場合も含む |
| `1` | 処理されなかったエラー。診断バンドルの場所が stderr に出る ([落ちたとき](#落ちたとき)を参照)。セッションは終わったがログの一部を書けなかったときもこれで、バンドルは無い |
| `2` | セッションの前に断った (不正な指定やスケジュール、開けないポート、機器が判断できないスケジュール) |

## 複数の箱を同時に動かす (`run-boxes`)

`operant run-boxes TABLE` は、どの箱にどの被験体を入れるかの表を読み、オペラント箱ごとに 1 つのセッションを、まとめて走らせます。表は [TOML](https://toml.io) のファイルです。例 (`boxes.toml`):

```toml
[defaults]                        # 箱の側に書かなかったときの値
schedule = "VI30s"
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
schedule = "FR10"                 # この箱だけ
```

```bash
operant run-boxes boxes.toml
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
| `session_name` | `operant run` の `--name` |
| `baud`・`reinforcer_port`・`reinforcer_baud`・`decision`・`exit_reinforcers`・`exit_time`・`reinforcer_duration`・`max_duration`・`max_steps`・`poll_interval`・`virtual_rate_hz`・`seed` | `operant run` の同じ名前のフラグ |

`[defaults]` には `name`・`subject`・`output` 以外のキーを書けます。パスは表のあるディレクトリから見た位置です。

- **始めるときは全部か、なしか。** どのセッションも始めないうちに、全部の箱の指定を調べ、ポートを開きます。1 つでも誤りがあれば、どの箱も始めず、ログも書きません。誤りのある箱は全部 stderr に出ます (`decision = "device"` の機器は、始まった後にスケジュールを断ることがあり、その箱は `error` で終わります)。すでにある `output` は断るので、日ごとに新しいパスを書いてください。
- **始まった後は互いに独立。** 箱ごとに別の `operant run` のプロセスです。1 つの箱がエラーで止まっても、ほかの箱は止まりません。`run-boxes` 自身が強制終了されても、端末を閉じても、箱は最後まで走ります。セッションは待ち時間なしに順に始まりますが、同じ瞬間ではありません。`session_start` はログごとに入ります。
- **状態。** 変わるたびに、時刻・箱・被験体・状態・詳細をタブ区切りで 1 行出します。状態は `running` (走行中)、`disconnected` (切断中)、`reconnected` (再接続した)、`log-failing` (ログを書けない。「ディスクが遅いとき・いっぱいのとき」を参照。Windows では出ない)、`log-recovered` (また書けた)、`finished` (終了)、`error` (誤り)、`interrupted` (中断) です。失敗した箱のメッセージは、箱の名前を付けて stderr に出します。
- **ポートが切れたとき。** その箱も終了条件まで走り続け、`operant run` と同じようにポートを開き直そうとします ([機器とのポートが切れたとき](#when-the-port-fails)を参照)。`run-boxes` は、ポートが切れたときに `disconnected`、また開いたときに `reconnected` の行を、ポートの名前と切れていた秒数を付けて出します:

  ```text
  09:41:10	box1	R01	disconnected	/dev/cu.usbmodem1: trying to open it again
  09:41:13	box1	R01	reconnected	/dev/cu.usbmodem1: gone for 2.5 s
  ```

  この行は箱のログから読んだものなので、画面を見ていなくても失われるものはありません。`exit_reinforcers` の箱には `max_duration` も書いてください。書かないと、機器が戻らない間は終わりません。
- **止める。** Ctrl-C で全部の箱が終わり、ログはそこまでになります。1 つの箱だけを終わらせるには、その `pid` に `kill -INT` を使います。
- **複数の箱で給餌器 1 台。** 同じ `reinforcer_port` を、同じ通信速度で書きます (「被験体 2 匹で給餌器 1 台」を参照)。
- **終了コード。** `0`: 全部の箱が終わった。途中でポートが切れていた場合も含む。`1`: エラーで止まった箱がある。`2`: どの箱も始めなかった。`130`: Ctrl-C。

表に無い箱を、同時に `operant run` で 1 つずつ動かすこともできます。

## セッションの予想 (`--dry-run`)

`--dry-run` は、被験体を走らせる前に「このセッションは何秒かかり、強化子を何回出すか」を答えます。同じセッションを仮想被験体で `--dry-run-reps` 回 (既定 20 回) 走らせ、被験体の seed は `--seed`、`--seed + 1`、… を使い、表を出して終わります。ポートは開かず、ファイルも書きません。`--output` は要らず、渡しても使いません。`--backend serial` と `--dry-run` を組むと終了コード 2 で断ります。

```bash
operant run --schedule "FR5" --exit-reinforcers 10 --dry-run
#                                     median       min       max
# session length (s)                   53.89     41.88     72.48
# reinforcers                             10        10        10
# inter-reinforcer interval (s)         4.98      3.76      6.86
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

**表の読み方。**

| 行 | 意味 |
|---|---|
| `session length (s)` | 開始から終了条件までのセッション時間。強化子の提示時間 (1 回 `--reinforcer-duration`) を含む |
| `reinforcers` | 1 セッションで出た強化子の数 |
| `inter-reinforcer interval (s)` | 各セッションの強化間間隔 (続く 2 つの強化子の開始の間) の中央値。強化子が 2 回未満のセッションは除き、その数を 1 行で出す |

列は、各回の値の中央値・最小・最大です。並立スケジュールでは、各行は全オペランダムの合計です。`model:` の行の反応率はオペランダムごとの値です。

- **範囲は保証ではありません。** 20 回のとき、各回と同じやり方で引いた新しい 1 セッションが最小〜最大に入るのは、およそ 21 回に 19 回 (90.5 %) です。10 回に 1 回ほどは外れると見込んでください。範囲を広く取るなら `--dry-run-reps` を増やします。
- **スケジュールの値に seed を付ける。** `@algorithm("fleshler-hoffman", n=12, seed=N)` が無いと、VI・VR・VT の値は走らせるたびに引き直され、表の最後にその旨の `note:` の行が出ます。seed を付けたスケジュールなら、被験体の seed が S の回と、`operant run --backend virtual --seed S` とで、セッション長・強化子数・強化間間隔が一致します。
- **終わらなかった回。** ステップ数の上限に達した回は `did not finish: K of N runs` の行で数え、表からは除きます。`--exit-reinforcers` で `--max-steps` を指定しないときの上限は 1 回 100,000 ステップで、通常の実行の 10 分の 1 です。強化子を一度も出さないスケジュール (例: `EXT`) でも数秒で報告します。終わった回が 1 つも無いと終了コードは 2、それ以外は 0 です。
- **被験体は模型です。** 仮想被験体は一定の率のポアソン過程で反応し (`--virtual-rate-hz`。既定はオペランダムごとに毎秒 1 反応)、学習しません。強化・消去・スケジュールによって反応率は変わりません。動物の反応率はセッション中に変わり、スケジュールによっても違うので、表が示すのは「その反応率でスケジュールのプログラムが何を出すか」で、被験体がどう反応するかではありません。`--virtual-rate-hz` には見込みの反応率を渡します。比率スケジュールと `--exit-reinforcers` では、強化子の提示時間を引いたセッション長は反応率に反比例します。時隔スケジュールと `--exit-time` では、ほとんど変わりません。

## 落ちたとき

`operant` が処理しないエラーが起きると、コマンドは終了コード `1` で終わります。stderr には 2 行が出て、Python の traceback を含む詳細は JSON ファイル 1 つ (診断バンドル) に書かれます:

```text
operant: internal error: RuntimeError: drive: did not finish within 3 steps
operant: diagnostic bundle: ~/.operantkit/crash/20261125T134706Z-32644.json
```

落ちる前に書いたイベントは、`--output` のログに残ります。終了コード `2`、Ctrl-C、Python がパッケージを import する間のエラー、Python のコードから `operantkit_cli.cli.main([...])` を呼んだときは、バンドルを書きません。

`run-boxes` では、このように落ちた箱ごとに 1 つのバンドルを書きます。stderr の 2 行には箱の名前が付き、バンドルにはその箱の `operant run` のコマンドが入ります。

**置き場。** `~/.operantkit/crash/<UTC の時刻>-<プロセス ID>.json` です。環境変数 `OPERANTKIT_CRASH_DIR` があれば、そのディレクトリに書きます。そこに書けないときは一時ディレクトリの `operantkit-crash/` に書き、それも失敗したときは traceback を stderr に出します。コマンドがバンドルをどこかへ送ることも、消すこともありません。

**中身。**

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

ログと環境変数は入りません。

**個人情報。** ホームディレクトリは `~` と書き、ファイルは自分のアカウントだけが読めます (Windows ではディレクトリの権限に従います)。ほかはそのまま残ります。共有する前にファイルを読み、`--name`、`--subject`、スケジュールの注釈、例外のメッセージ、ホームの外のパス (例: 研究室の共有ドライブ) に、人や動物の名前・番号が入っていないかを確かめてください。

**不具合の報告。** issue は公開されます。

1. stderr に出たファイルを開き、公開すべきでない部分を置き換えます (例: `REDACTED`)。
2. [新しい issue](https://github.com/OperantKit/operantkit-cli/issues/new) を開き、実行したことと、期待した結果を書きます。
3. ファイルの中身を、```` ```json ```` で始まるコードブロックに貼ります。
4. `--backend virtual` でも落ちるなら、そのことと、そのコマンドを書きます。機器が無くても実行し直せます。被験体のログは添付しないでください。

## 制限

- **仮想被験体は学習しません。** 一定の Poisson 率で反応し、強化によって変化しません。そのため仮想のログが示すのはスケジュールのプログラムが何を提示するかであって、動物がどう振る舞うかではありません。
- **シリアルのオペランダムは全部で 1 本のポート。** 並立スケジュールでは、すべてのオペランダムの反応を `--port` から読みます。別々のポートにつないだオペランダムを 1 つのセッションにまとめることはできません。`--decision device` は並立スケジュールを受け付けません。確かめたのは模擬の機器で、オペランダムが 2 つある実際のボードでは試していません。experiment-io の HIL (hardware-in-the-loop、実機を回路ごとつないだ検証) のバックエンドは、このコマンドからは選べません。
- **複数の箱を動かすときの遅れ。** 既定の `--decision host` では、すべての箱が 1 台のパソコンを分け合うので、反応から強化子の指令までの遅れは箱の数とともに延びることがあります。`run-boxes` と疑似端末で測った値です (`CRF`、10 分のセッション、各 3 回、8 コアの Apple M1、macOS、Python 3.11。ほかのプログラムも動いていて、負荷平均は 1.6〜4.4):

  | 箱の数 | 反応の数 | 中央値 | 99 パーセンタイル (各回) | 最大 |
  |---|---|---|---|---|
  | 1 | 5,018 | 2.8 ms | 4.20 ms (4.19、4.14、4.24) | 15.7 ms |
  | 8 | 40,278 | 1.9 ms | 4.18 ms (4.17、2.48、4.33) | 33.7 ms |

  8 箱の 99 パーセンタイルは 1 箱より 0.02 ms 短く、この差は同じ条件の回どうしの差より小さいので、8 箱にした影響は見えませんでした。負荷平均が 4〜7 のときに 1 回ずつ測った以前の値は、もっと長いものでした。99 パーセンタイルは 1 箱で 15 ms、8 箱で 10 ms でした。16 箱では 18 ms で、遅れの 0.21 % が 100 ms を超えました。これらの値に、USB、装置のファームウェア、給餌器の時間は入っていません。実機、ほかのスケジュール、より長いセッションでは測っていません。遅れの値に頼る前に、使うパソコンで測ってください。
- **複数の箱と実機の USB。** 7 箱が走る間に 1 箱のポートが切れ、また戻る動きは、疑似端末で確かめたものです。実機のケーブルを抜いて試してはいません。
- **ステップ数の上限。** 反応 1 回と強化子の提示 1 回がそれぞれループの 1 ステップです。`--exit-time` のときの既定の上限はセッション時間と反応率から決まるので、セッションは時間の上限で終わります。`--exit-reinforcers` のときの既定の上限は 1,000,000 ステップで、強化子を提示しないスケジュール (例: `EXT`) が止まらなくなるのを防ぎます。上限に達したセッションは `RuntimeError: drive: did not finish within N steps` で止まり (終了コード `1`、診断バンドルあり)、途中までのログが残ります。必要なら `--max-steps N` で大きな値を指定してください。`--backend serial` では待機中の 1 回ごともステップに数えるので既定の上限は無く、終了条件と `--max-duration` でセッションが終わります (`EXT` のように強化子を提示しないスケジュールに `--exit-reinforcers` を使うときは `--max-duration` を付けてください)。
- **Fleshler–Hoffman のみ。** `@algorithm("arithmetic")` はエラーになります。
- **仮想の時刻は模擬時間です。** `--backend virtual` のとき、ログの時刻は模擬時計上のセッション時間で、壁時計の時刻ではありません。

このコマンドを AI のコーディング支援ツールに使わせる場合は [AGENTS.md](AGENTS.md) を参照してください。

## 開発

このリポジトリを clone した中で:

```bash
pip install -e ".[test]"
pytest
```

`tests/test_readme_examples.py` は両方の README の「例」を実行し、そこに書かれた件数と最終行を照合します。

## 参考文献

Fleshler, M., & Hoffman, H. S. (1962). A progression for generating variable-interval schedules. *Journal of the Experimental Analysis of Behavior*, *5*(4), 529–530. https://doi.org/10.1901/jeab.1962.5-529

## ライセンス

MIT。[LICENSE](LICENSE) を参照してください。
