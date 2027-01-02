# `operantkit-py run` のオプション

:gb: [English](../en/options.md)

`operantkit-py` のサブコマンドは 2 つです。`run` は 1 つのセッションを、`run-boxes` はオペラント箱ごとに 1 つのセッションを走らせます ([複数の箱を同時に動かす](run-boxes.md)を参照)。`run` の `--schedule` には、[contingency-py](https://github.com/OperantKit/contingency-py) が実行できる [contingency-dsl](https://github.com/OperantKit/contingency-dsl) の式を何でも渡せます (例: `"FR 3"`、`"VI 60-s"`、`"Conc(VI 30-s, VI 60-s, COD=2-s)"`。COD は切り替え遅延)。`--exit-reinforcers`、`--exit-time`、`--exit-trials` のどれか 1 つだけを指定します。`python -m operantkit_cli run ...` も同じコマンドです。`operantkit-py --version` は、コマンドとその各パッケージの版を出します。

| フラグ | 既定値 | 意味 |
|---|---|---|
| `--schedule DSL` | 必須 | contingency-dsl の式 |
| `--output PATH` | `--dry-run` のとき以外は必須 | 書き出す OKL ログのパス |
| `--dry-run` | 無効 | セッションを走らせず、予想を出す ([セッションの予想](dry-run.md)を参照) |
| `--dry-run-reps N` | `20` | `--dry-run` で走らせる仮想セッションの回数 |
| `--exit-reinforcers N` | この 3 つのどれかが必須 | 強化子 N 回で停止 |
| `--exit-time SECONDS` | | セッション時間 SECONDS 秒で停止 |
| `--exit-trials N` | | N 試行で停止 (見本合わせと Go/NoGo。ほかの引数は[試行型の手続きとレスポンデントの手続き](trials.md)を参照) |
| `--name NAME` | `session` | ヘッダに書くセッション名 |
| `--subject ID` | なし | 被験体。ヘッダの `subject_id` に書く |
| `--box NAME` | なし | オペラント箱の名前。ヘッダの `# meta:` の下の `box` に書く |
| `--backend NAME` | `virtual` | `virtual` (仮想被験体) か `serial` (シリアルポートの機器) |
| `--port DEVICE` | なし | シリアルポート (例: `/dev/cu.usbmodem1`、`COM3`) か pyserial の URL (`--backend serial` のときだけ) |
| `--baud N` | `115200` | シリアルポートのボーレート (`--backend serial` のときだけ) |
| `--share-port` | 無効 | 別のプログラムが `--port` を読んでいても走らせる (`--backend serial` のときだけ。[ポートを読むのは 1 つだけ](serial.md#ポートを読むのは-1-つだけ)を参照) |
| `--reinforcer-port DEVICE` | `--port` と同じ | 強化子の命令を送るポートか pyserial の URL (`--backend serial` のときだけ。[被験体 2 匹で給餌器 1 台](serial.md#被験体-2-匹で給餌器-1-台)を参照) |
| `--reinforcer-baud N` | `--baud` と同じ | `--reinforcer-port` のボーレート |
| `--virtual-rate-hz HZ` | `1.0` | 仮想被験体の反応率 (毎秒の反応数) |
| `--seed N` | `0` | 仮想被験体の反応の seed |
| `--reinforcer-duration SEC` | `0.5` | 強化子 1 回の提示時間 |
| `--poll-interval SEC` | `0.001` | 待機中の 1 ステップの待ち (時計を進める量。`--backend serial` では sleep) |
| `--max-steps N` | 自動 | ループのステップ数の上限 ([制限](#制限)を参照) |
| `--max-duration SEC` | なし | 壁時計時間の上限 (任意) |

## 並立スケジュール

`Conc(...)` の各成分には、それぞれ専用のオペランダム (被験体が反応するレバーやキー) が付きます。仮想被験体では、オペランダムごとに seed が `--seed`、`--seed + 1`、… の独立した反応源が付きます。`--backend serial` では、1 台の機器がすべてのオペランダムを受け持ちます ([下](serial.md#concurrent-on-a-serial-port)を参照)。

## 再現できる VI・VR・VT の値

変動値は Fleshler と Hoffman (1962) の数列に従います。`--seed` が固定するのは被験体の反応だけなので、スケジュールの値を固定するには式の中で seed を指定します:

```bash
operantkit-py run --schedule $'@algorithm("fleshler-hoffman", n=12, seed=42)\nConc(VI 30-s, VI 60-s)' \
    --output conc.okl --exit-time 1800 --seed 0
```

各成分には書いた順に seed 42、43、… が割り当てられます。

式に seed が無いときは、コマンドが 1 つ引いて使い、ヘッダに `schedule_seed` として書きます。同じ式の前に、その数を `@algorithm("fleshler-hoffman", seed=...)` と書けば、同じ値がもう一度出ます。被験体の seed は `seed`、使ったパッケージの版は `version.<パッケージ名>` としてヘッダに入ります。

## 終了コード

| 終了コード | 意味 |
|---|---|
| `0` | 終了条件か `--max-duration` でセッションが終わった。途中でポートが切れていた場合も含む |
| `1` | 処理されなかったエラー。診断バンドルの場所が stderr に出る ([落ちたとき](diagnostics.md)を参照)。セッションは終わったがログの一部を書けなかったときもこれで、バンドルは無い |
| `2` | セッションの前に断った (不正な指定やスケジュール、開けないポート、機器が判断できないスケジュール) |

## 制限

- **仮想被験体は学習しません。** 一定の Poisson 率で反応し、強化によって変化しません。そのため仮想のログが示すのはスケジュールのプログラムが何を提示するかであって、動物がどう振る舞うかではありません。
- **ステップ数の上限。** 反応 1 回と強化子の提示 1 回がそれぞれループの 1 ステップです。`--exit-time` のときの既定の上限はセッション時間と反応率から決まるので、セッションは時間の上限で終わります。`--exit-reinforcers` のときの既定の上限は 1,000,000 ステップで、強化子を提示しないスケジュール (例: `EXT`) が止まらなくなるのを防ぎます。上限に達したセッションは `RuntimeError: drive: did not finish within N steps` で止まり (終了コード `1`、診断バンドルあり)、途中までのログが残ります。必要なら `--max-steps N` で大きな値を指定してください。`--backend serial` では待機中の 1 回ごともステップに数えるので既定の上限は無く、終了条件と `--max-duration` でセッションが終わります (`EXT` のように強化子を提示しないスケジュールに `--exit-reinforcers` を使うときは `--max-duration` を付けてください)。
- **Fleshler–Hoffman のみ。** `@algorithm("arithmetic")` はエラーになります。
- **仮想の時刻は模擬時間です。** `--backend virtual` のとき、ログの時刻は模擬時計上のセッション時間で、壁時計の時刻ではありません。

## 参考文献

Fleshler, M., & Hoffman, H. S. (1962). A progression for generating variable-interval schedules. *Journal of the Experimental Analysis of Behavior*, *5*(4), 529–530. https://doi.org/10.1901/jeab.1962.5-529
