# PowerPoint 実機での動作確認用スライド

[7種類の動作](motion-ref.tex)を1枚に置き、3秒間同時に動かす。各長方形は別の色で、黒点から白点へ向かう方向が回転の基準になる。[検証結果と測定方法](../../../viewer/pptx-timing.md)を参照。

## PPTX と参照データを作る

リポジトリのルートで実行する。[通常の PPTX 書き出し環境](../../../viewer/pptx.md#準備)と LuaLaTeX、latexmk、uv を使う。PowerPoint の起動と画面収録は含まない。

```sh
sh tools/pptx-native/motion/build.sh
```

既定の出力先は `build/tests/native-pp/motion-generated/`。別の場所に出力する場合は第1引数で専用ディレクトリを指定する。同名の出力ファイルは再生成される。

- `motion-ref.pptx` は幅960、高さ540のスライド1枚。元画像は3840幅の PNG で書き出す。書き出し側のテンプレートに用紙種別 `screen4x3` が残る場合は、検証用 PPTX の種別だけを実寸に合わせて `screen16x9` に直す。変換直後の `work/raw.pptx` とのスライド XML の一致を検査する。
- `motion-ref.pdf` はプレイヤーの入力。`reference.mjs` は描画時の変換行列を0〜3秒の20ミリ秒ごとに採取し、`reference.json` に保存する。各動作151点、合計1,057点。
- `verify.py` は7色と方向指標、各区間の連続性、全動作が0ミリ秒に開始して3,000ミリ秒で終わること、測定点ごとの外接範囲を検査する。`work/verified.json` に各動作の範囲と時間を出力する。

## 収録を用意する

Mac 版 PowerPoint の場合は[検証用スクリプト](../../../viewer/pptx-native.md)で以下の収録を自動化できる。

1. スライドショーでグレーなど無彩色の予備スライドから白い検証スライドに進む。検証スライドが表示されると同時に7色が動く。3秒間の動作が終わった後も、同じ白いスライドを0.2秒以上表示する。
2. 予備スライドから静止部分までを、画像サイズを変えずに収録する。カーソルや通知がマーカーに重ならないようにする。最終フレームは白い検証スライドにする。比較プログラムはここから黒帯を除いた表示領域を求める。
3. 1回の収録を1つのディレクトリにまとめる。画像は `0000.jpg` からの連番、`times.json` は各画像の取得時刻を秒で表した昇順の数値配列。時刻の原点は任意。フレーム間隔が変動するので、実際の取得時刻を保存する。

## 収録済み画像を比較する

```sh
uv run tools/test-pptx-native-motion.py \
  build/tests/native-pp/lanes2 \
  build/tests/native-pp/motion-generated/reference.json \
  --out build/tests/native-pp/lanes2-analysis
```

第1引数を収録ディレクトリに置き換える。uv が検出に必要な NumPy と OpenCV を用意する。独自の時間補正を動作別に加えず、全色で1つの時間差だけを使う。色の境界での JPEG 圧縮の影響を見る場合は `--luma-edges` を追加し、別の出力先に保存する。

| データ | 意味 |
|---|---|
| `reference.json` の `markers.beam.samples[25]` | 赤の0.5秒時点。時刻 `t` は秒、中心 `x,y` は左上原点で右と下が正、`angle` は時計回りが正の度数、`scale` は初期値1の倍率 |
| `observed.json` の `frames` | 7色がすべて検出されたフレームごとの画像番号、取得時刻、ID別の測定値 `[x,y,angle,scale]`。角度の差は比較時に360度周期で処理する |
| `report.json` の `offset` | 収録先頭からの推定開始時刻（秒）。`origin` は同じ時刻をホスト時計で表した値 |
| `report.json` の `markers` | ID別の位置・角度・倍率の絶対誤差、しきい値による開始と終端 `window`、最初の検出誤差 `first_error`、静止時の誤差の中央値 `hold`。後者2つは符号付きで `[x,y,angle,scale]` の順 |
| `window.left_censored` | 最初の完全検出時点ですでに動いており、動き始めの時刻が得られない場合は true |

比較対象は `beam`（ベジェと回転）、`spring`（ばねと拡大）、`joint`（キーフレーム）、`smooth`（直線）、`arc`（弧）、`brake`（減速と逆回転）、`pivot`（左端支点の回転）。矩形の設計寸法は28 × 14。プレイヤーの中心には PDF 画像を切り出したときの端数を含む。録画はリポジトリに含めない。
