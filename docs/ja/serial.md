# シリアルポートの機器で走らせる

:gb: [English](../en/serial.md)

`--backend serial --port DEVICE` を付けると、仮想被験体の代わりに機器 (例: レバーと給餌器をつないだマイコン) から反応を受け取り、パソコンの単調増加の時計で動きます。pyserial が要ります (`pip install pyserial`)。機器は [experiment-io](https://github.com/OperantKit/experiment-io) のシリアルの形式で、1 行に 1 つの JSON をやり取りします:

```text
device -> computer   {"op": 0, "ts": 12.345, "kind": "response"}
computer -> device   {"cmd": "reinforcer", "op": 0, "duration": 0.5}
```

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20
```

<a id="concurrent-on-a-serial-port"></a>
並立スケジュールでは、`op` がどのオペランダムかを表します。`Conc(...)` の 1 つ目の成分が 0、2 つ目が 1、… です。機器は反応の行にこの番号を入れ、その成分の強化子の命令も同じ番号で受け取ります。オペランダムはすべて `--port` につなぎ、命令はすべてそのポートか `--reinforcer-port` に送ります。どの成分にも当たらない `op` の反応は記録せず、その `op` ごとに 1 回だけ標準エラー出力で知らせます。

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "Conc(VI 30-s, VI 60-s, COD=2-s)" \
    --output conc.okl --exit-time 1800
```

セッションの開始前に届いていた行は捨てます。セッションの時刻はパソコンが受け取った時刻で、機器の `ts` は記録として `response` の `device_time` の列に書きます。ヘッダには `clock_type = "monotonic"` (`time.monotonic` の刻みが 1 ミリ秒より粗い環境では `"perf_counter"`。Windows の Python 3.11 が当たります)、`backend = "serial"`、`session_start` (開始時の時計の値。各イベントの時刻も同じ時計なので、開始からの時間はこれを引いて求めます) が入ります。機器ごとに要るセッション前後の命令 (開始・停止など) は送りません。

これは `--decision host` (既定) の動き方で、随伴性はこのプロセスが判断し、ヘッダには `decision = "host"` が入ります。`--decision device` にすると、`--port` の機器が随伴性を判断します。コマンドは `load` と `start` を送って機器の事象を記録し、`--exit-reinforcers` (必須) の回数の強化子で止めます。ヘッダには `decision = "device"`、`clock_type = "device"`、`device_firmware`、`session_start` (`started` の時点の機器の `ts`) が入り、各行は機器の `ts` を持ちます (機器が再起動した後は[下](#on-a-device-that-decides)を参照)。機器が判断できないスケジュール (複合スケジュールや、`@algorithm("fleshler-hoffman", seed=N)` の無い乱数のスケジュール) は、ログを作る前・`start` を送る前に終了コード 2 で断り、`--decision host` で走らせるよう案内します。`--backend virtual` と `--decision` を組んだときも終了コード 2 です。

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20 --decision device
```

## ポートを読むのは 1 つだけ

同じポートから 2 つのプログラムが反応を読むと、どちらにも一部しか届きません。そのため `operantkit-py run` は、別の `operantkit-py run` が読んでいる `--port` を終了コード 2 で断ります。それでも動かすときは `--share-port` を付けます。ヘッダに `shared_port = true` が入りますが、先に走っていたセッションのログには入りません。別のセッションが読んでいるポートへ強化子の命令を送ることは、これに当たりません。ポートに鍵を掛けないプログラム (シリアルモニタなど) には気づけません。Windows では、フラグに関係なく、シリアルポートを開けるプログラムは一度に 1 つです。

## 被験体 2 匹で給餌器 1 台

`--reinforcer-port DEVICE` を付けると、強化子の命令を、反応を受け取る機器とは別の機器に送ります。複数のセッションが同じ給餌器を指定できるので、2 匹が別々の機器で、それぞれのスケジュールで反応し、同じ 1 台から餌を受け取る実験ができます:

```bash
operantkit-py run --backend serial --port /dev/cu.lever1 --reinforcer-port /dev/cu.feeder \
    --schedule "VI 30-s" --output subject1.okl --exit-time 1800 &
operantkit-py run --backend serial --port /dev/cu.lever2 --reinforcer-port /dev/cu.feeder \
    --schedule "FR 10" --output subject2.okl --exit-time 1800 &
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
## 機器とのポートが切れたとき

セッションは続きます。セッションの時計、時間で決まるスケジュール、終了条件は影響を受けません。コマンドは同じポートを 0.5 秒ごとに、回数の上限なしで開き直します。開けたら、反応の記録と強化子の命令を元どおり再開します。起きたことは、そのつど 1 行ずつ、すぐにログへ書きます:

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

## ディスクが遅いとき・いっぱいのとき

`--backend serial` では、ログを別のスレッドが書くので、ディスクが混んでいても反応と強化子は遅れません。ログを書けなくなると、すぐ stderr に知らせてセッションは続け、行をメモリに残して、書けるようになりしだい書きます。終わりにはさらに 5 秒試し、それでも書けない行が残れば、その行数を出して終了コード `1` で終わります。プロセスが強制終了されたときや、パソコンが落ちたときは、まだ書いていない行が失われます。普段は最後の数ミリ秒分で、ディスクが混んでいるときやいっぱいのときはもっと多くなります。

## 制限

- **シリアルのオペランダムは全部で 1 本のポート。** 並立スケジュールでは、すべてのオペランダムの反応を `--port` から読みます。別々のポートにつないだオペランダムを 1 つのセッションにまとめることはできません。`--decision device` は並立スケジュールを受け付けません。確かめたのは模擬の機器で、オペランダムが 2 つある実際のボードでは試していません。experiment-io の HIL (hardware-in-the-loop、実機を回路ごとつないだ検証) のバックエンドは、このコマンドからは選べません。
