# 試行型の手続きとレスポンデントの手続き

:gb: [English](../en/trials.md)

`operantkit-py run` は、見本合わせ、Go/NoGo、[contingency-dsl](https://github.com/OperantKit/contingency-dsl) のレスポンデント（CS–US）の手続きも走らせます。試行と刺激の提示は、1 つずつ時刻つきで記録に残ります。

## 見本合わせと Go/NoGo

比較刺激 3 つの見本合わせを 20 試行。被験体は 80 % の試行で正答します。

```bash
operantkit-py run --schedule "MTS(comparisons=3, consequence=CRF, ITI=5-s)" \
    --output mts.okl --exit-trials 20 --virtual-accuracy 0.8
grep trial_end mts.okl | head -n 3
```

時刻の後の列は、試行の番号、正答かどうか、contingency-py が付けた結果の名前、選んだ比較刺激です。`trial_start` には、正しい比較刺激、または `go`・`nogo` の別が入ります。

Go/NoGo は式を替えるだけです。

```bash
operantkit-py run --schedule "GoNoGo(responseWindow=5s, consequence=CRF, ITI=10s)" \
    --output gonogo.okl --exit-reinforcers 3
```

- **被験体**: experiment-io の `TrialSubject` です。各試行で、ほかの試行とは独立に、`--virtual-accuracy`（既定 1）の確率で正答します。見本合わせで誤るときは、残りの比較刺激から等しい確率で選びます。Go/NoGo で誤るときは、Go 試行で反応せず、NoGo 試行で反応します。学習はしません。反応潜時は率 `--virtual-rate-hz` の指数分布で、選択の終わりまでに収まるように切ってあります。
- **終わり方**: `--exit-trials N` は、N 番目の試行とその強化子が終わったところで終えます。`--exit-reinforcers` と `--exit-time` は、ほかのスケジュールと同じです。正答率 0 の被験体は強化子を得ないので、`--exit-trials` か `--exit-time` を使ってください。
- **試行間間隔（ITI）**: 試行の終わりから数え、強化子の提示を含みます。ITI より長い `--reinforcer-duration` は、提示中に次の試行が始まるので断ります。
- **同じ記録をもう一度作る**: 正しい比較刺激と、Go・NoGo の順は、スケジュールが乱数で決めます。式の前の行に `@algorithm("fleshler-hoffman", seed=N)` を書いて種を決め、被験体の種は `--seed` で決めます。
- **予行**: `--dry-run` の表に `trials` と `correct trials` の行が加わります。
- **走らせない物**: `delay` つきの `MTS` は、見本がいつ消えるかが式に無いので断ります。`Mult(...)` など別のスケジュールに入れた `MTS` も、選択が比較刺激に届かないので断ります。

## レスポンデントの手続き

延滞条件づけを、60 秒おきに 10 試行。

```bash
operantkit-py run --schedule "Pair.ForwardDelay(tone, food, isi=10-s, cs_duration=10-s)" \
    --output delay.okl --trials 10 --iti 60
grep -v '^#' delay.okl | head -n 7
# 0.0	state_change	IDLE	RUNNING
# 60.0	trial_start	1	-
# 60.0	stimulus_on	tone
# 70.0	stimulus_off	tone
# 70.0	stimulus_on	food
# 70.5	stimulus_off	food
# 70.5	trial_end	1	-	-	-
```

試行の中の時刻は、`contingency.respondent.expand` を通して式から決まります。式に無い値は引数で渡します。要る値が無ければ、記録を作る前に止まり、足りない引数の名前を出します。

| 引数 | 意味 |
|---|---|
| `--trials N` | 試行数。`Contingency`・`TrulyRandom`・`ExplicitlyUnpaired`・`Differential` は、2 種類の試行をそれぞれ N 回 |
| `--iti SECONDS` | 各試行の前の時間。最初の試行の前にも入り、前の試行の終わりから数える |
| `--cs-duration SECONDS` | `Extinction(tone)` のように式に無いときの、CS の長さ。`Contingency` と `TrulyRandom` では、CS の無い期間の長さでもある |
| `--us-onset SECONDS` | 試行の始まりから US までの時間。`Contingency`・`TrulyRandom`・`Differential` で使う |
| `--cs NAME`、`--us NAME` | 刺激の名前を持たない `Contingency(p, q)` での名前。`--us` は `Differential(positive, negative)` でも使う |
| `--reinforcer-duration SECONDS` | US の長さ（既定 0.5） |
| `--seed N` | `Contingency`・`TrulyRandom`・乱数の `ITI` の種（既定 0） |

式が既に決めている値を引数でも渡すと断ります。打った内容と記録が食い違わないようにするためです。どの刺激が CS でどれが US かは、ヘッダーに入ります。

```bash
operantkit-py run --schedule "Extinction(tone)" \
    --output extinction.okl --trials 20 --iti 60 --cs-duration 10
operantkit-py run --schedule "Contingency(0.8, 0.2)" --dry-run \
    --trials 20 --iti 0 --cs-duration 120 --us-onset 60 --cs tone --us shock
```

- **被験体はいない**: セッションは刺激の時間割です。条件反応も無条件反応も模擬せず、記録に `response` の行はありません。
- **終わり方**: 最後の試行で終わります。`--exit-*` は断ります。
- **対象**: Tier A の 14 の手続きです。`Renewal` のように複数の段階からなる手続きは対象外です。

## 装置につないだとき

このページの手続きは、どれも `--backend serial` では断ります。シリアルの書式に、刺激を提示する命令が無いためです。
