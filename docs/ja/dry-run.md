# セッションの予想 (`--dry-run`)

:gb: [English](../en/dry-run.md)

`--dry-run` は、被験体を走らせる前に「このセッションは何秒かかり、強化子を何回出すか」を答えます。同じセッションを仮想被験体で `--dry-run-reps` 回 (既定 20 回) 走らせ、被験体の seed は `--seed`、`--seed + 1`、… を使い、表を出して終わります。ポートは開かず、ファイルも書きません。`--output` は要らず、渡しても使いません。`--backend serial` と `--dry-run` を組むと終了コード 2 で断ります。

```bash
operantkit-py run --schedule "FR 5" --exit-reinforcers 10 --dry-run
#                                     median       min       max
# session length (s)                   53.89     41.88     72.48
# reinforcers                             10        10        10
# inter-reinforcer interval (s)         4.98      3.76      6.86
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

## 表の読み方

| 行 | 意味 |
|---|---|
| `session length (s)` | 開始から終了条件までのセッション時間。強化子の提示時間 (1 回 `--reinforcer-duration`) を含む |
| `reinforcers` | 1 セッションで出た強化子の数 |
| `inter-reinforcer interval (s)` | 各セッションの強化間間隔 (続く 2 つの強化子の開始の間) の中央値。強化子が 2 回未満のセッションは除き、その数を 1 行で出す |

列は、各回の値の中央値・最小・最大です。並立スケジュールでは、各行は全オペランダムの合計です。`model:` の行の反応率はオペランダムごとの値です。

- **範囲は保証ではありません。** 20 回のとき、各回と同じやり方で引いた新しい 1 セッションが最小〜最大に入るのは、およそ 21 回に 19 回 (90.5 %) です。10 回に 1 回ほどは外れると見込んでください。範囲を広く取るなら `--dry-run-reps` を増やします。
- **スケジュールの値に seed を付ける。** `@algorithm("fleshler-hoffman", n=12, seed=N)` が無いと、VI・VR・VT の値は走らせるたびに引き直され、表の最後にその旨の `note:` の行が出ます。seed を付けたスケジュールなら、被験体の seed が S の回と、`operantkit-py run --backend virtual --seed S` とで、セッション長・強化子数・強化間間隔が一致します。
- **終わらなかった回。** ステップ数の上限に達した回は `did not finish: K of N runs` の行で数え、表からは除きます。`--exit-reinforcers` で `--max-steps` を指定しないときの上限は 1 回 100,000 ステップで、通常の実行の 10 分の 1 です。強化子を一度も出さないスケジュール (例: `EXT`) でも数秒で報告します。終わった回が 1 つも無いと終了コードは 2、それ以外は 0 です。
- **被験体は模型です。** 仮想被験体は一定の率のポアソン過程で反応し (`--virtual-rate-hz`。既定はオペランダムごとに毎秒 1 反応)、学習しません。強化・消去・スケジュールによって反応率は変わりません。動物の反応率はセッション中に変わり、スケジュールによっても違うので、表が示すのは「その反応率でスケジュールのプログラムが何を出すか」で、被験体がどう反応するかではありません。`--virtual-rate-hz` には見込みの反応率を渡します。比率スケジュールと `--exit-reinforcers` では、強化子の提示時間を引いたセッション長は反応率に反比例します。時隔スケジュールと `--exit-time` では、ほとんど変わりません。
