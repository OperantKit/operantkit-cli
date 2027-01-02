# operantkit-cli

:gb: [English README](README.md)

**強化スケジュールを 1 行渡せば、セッションが走ります。** 最初の動物を実験箱に入れる前に、何分かかるかまで分かるコマンドです。

```bash
operantkit-py run --schedule "Alt(FR 20, FI 60-s)" --exit-reinforcers 40 --dry-run
#                                     median       min       max
# session length (s)                  817.30    766.75    870.00
# reinforcers                             40        40        40
# inter-reinforcer interval (s)        20.23     18.15     22.22
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

20 反応か 60 秒、早い方で強化し、強化子 40 回で終える。毎秒 1 回ほど反応する被験体なら、13 分から 14 分半。上の答えは、模擬の被験体で 20 回走らせて出したものです。

- **コードは要りません。** 書くのはスケジュールと、いつ終えるかだけです。
- **装置がなくても始められます。** 模擬の被験体が反応し、数分のセッションも 1 秒ほどで終わります。
- **本番も同じ 1 行です。** 実験箱につなぐときは、ポートの名前を足します。
- **起きたことは、すべて残ります。** 反応も強化子も 1 行ずつログに書くので、途中で落ちてもそこまでの記録が手元にあります。
- **箱が何台あっても、表 1 枚で。** どの箱にどの被験体を入れるかを書けば、まとめて走ります。

```bash
pip install operantkit-cli
```

Python 3.11 以上で使えます。

## 予想し、試し、本番で走らせる

スケジュールの書き方は、最後まで変わりません。後ろに足すものだけが変わります。

| 段階 | 足すもの |
|---|---|
| 何分かかるかを予想する | `--dry-run` |
| 模擬の被験体で走らせ、ログを作る | `--output session.txt` |
| 実験箱で走らせる | `--output session.txt --backend serial --port /dev/cu.usbmodem1` |

装置がマイコンなら、強化の判定をその装置に任せることもできます。[シリアルポートの機器 →](docs/ja/serial.md)

## 1 行に 1 つ、出来事が残る

```bash
operantkit-py run --schedule "FI 60-s" --output fi60.txt --exit-reinforcers 5
tail -n 5 fi60.txt
# 303.2835146090036	reinforcer_start	5	1.0	-
# 303.2835146090036	state_change	RUNNING	REINFORCING
# 303.7835146090036	reinforcer_end	5	-
# 303.7835146090036	state_change	REINFORCING	RUNNING
# 303.7835146090036	state_change	RUNNING	FINISHED
```

左から、時刻 (秒)、起きたこと、その詳細です。読むのに特別な道具は要りません。模擬の被験体は乱数の種が決まっているので、もう一度走らせても同じログになります。

図にするのも 1 行です。[session-analyzer →](https://github.com/OperantKit/session-analyzer)

## 実験箱が増えたら

箱と被験体の組み合わせを、1 つのファイルに書きます。

```toml
[defaults]
schedule = "VI 30-s"
exit_time = 1800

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

`operantkit-py run-boxes boxes.toml` で、全部の箱が始まります。1 つの箱が止まっても、ほかの箱は止まりません。[複数の箱を同時に動かす →](docs/ja/run-boxes.md)

## 書き方の例

| したいこと | 書き方 |
|---|---|
| 並立スケジュールを走らせる | `--schedule "Conc(VI 30-s, VI 60-s, COD=2-s)"` |
| 30 分で終える | `--exit-time 1800` |
| 見本合わせを 20 試行走らせる | `--schedule "MTS(comparisons=3, consequence=CRF, ITI=5-s)" --exit-trials 20` |
| 模擬の被験体の反応率を変える | `--virtual-rate-hz 2` |
| 強化の判定を装置に任せる | `--decision device` |

VI・VR・VT の値は、式の中で乱数の種を決めないかぎり、走らせるたびに変わります。使った種はログに残るので、同じ値を後から作り直せます。[オプションの一覧と種の決め方 →](docs/ja/options.md)

Go/NoGo と、レスポンデント条件づけの手続きも走ります。[試行型の手続きとレスポンデントの手続き →](docs/ja/trials.md)

## Rust のコマンドと同じログ

[operantkit](https://github.com/OperantKit/operantkit) は、模擬の被験体のセッションを Python なしで走らせます。式と種が同じなら、`operantkit-py` は、ソフトの版を書く行を除いて同じログを書きます。このことは試験で比べています。実際の装置・複数の箱・試行型の手続きがあるのは、こちらだけです。

## コマンドで足りなくなったら

`operantkit-py` は、次のパッケージをつないだものです。同じ部品を、自分のプログラムからも使えます。

| 工程 | パッケージ |
|---|---|
| 式を読む | [contingency-dsl-py →](https://github.com/OperantKit/contingency-dsl-py) |
| 強化を判定する | [contingency-py →](https://github.com/OperantKit/contingency-py) |
| セッションを進める | [session-runner →](https://github.com/OperantKit/session-runner) |
| 装置とやり取りする | [experiment-io →](https://github.com/OperantKit/experiment-io) |
| ログを書く | [session-recorder →](https://github.com/OperantKit/session-recorder) |

## 知っておくこと

- 模擬の被験体は平均して一定の率で反応し、学習しません。分かるのはスケジュールが何を出すかで、動物がどう振る舞うかではありません。
- シリアルポートでは、並立スケジュールのレバーやキーを 1 台の機器にまとめます。確かめたのは模擬の機器で、実際のボードでは試していません。
- 反応から強化子までの遅れは、使うパソコンで変わります。頼る前に測ってください。[測った遅れ →](docs/ja/run-boxes.md#制限)

## 落ちたとき

スケジュールの書き間違いは、セッションの前に止まり、場所を 1 行で示します。想定外のエラーで落ちたときは、詳細をファイルに残します。[読み方と報告のしかた →](docs/ja/diagnostics.md)

## さらに詳しく

- [セッションの予想](docs/ja/dry-run.md)
- [ログの形式](https://github.com/OperantKit/session-recorder/blob/main/docs/ja/format.md)
- [AI のコーディングエージェント向けの案内](AGENTS.md)

開発するときは、clone した中で `pip install -e ".[test]"` と `pytest` を実行します。

MIT ライセンスです。[LICENSE](LICENSE) を参照してください。
