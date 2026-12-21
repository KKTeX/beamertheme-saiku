# PowerPoint と saiku の相互変換

`tools/saiku-pptx.py` はローカルで動く。編集を繰り返す場合は、両方向とも `--editable` を使う。PowerPoint で保存し直したら、そのファイルを新しいフォルダに取り込み、そこを次の編集の起点にする。

```sh
uv run tools/saiku-pptx.py export examples/advanced-demo.tex build/draft.pptx --editable
# PowerPoint で修正した draft.pptx を保存する
uv run tools/saiku-pptx.py import build/draft.pptx build/round1 --editable --report build/round1.json
# round1/objects.tex の文章・式や round1/main.tex の位置・動きを編集する
uv run tools/saiku-pptx.py update build/round1 build/revised.pptx
uv run tools/saiku-pptx.py import build/revised.pptx build/round2 --editable
```

同じフォルダに対する `update` は、そのフォルダの原本と編集内容から毎回作り直す。別の人が PowerPoint で保存した最新版と自動でマージする機能はない。

| やりたいこと | コマンド | 作成するもの |
|---|---|---|
| TeX の資料を PowerPoint で発表する | `export` | SVG と PNG を収めた PPTX。動きは PowerPoint のアニメーションウィンドウで編集できる |
| PowerPoint の資料を saiku で発表する | `import` | TeX 原稿、図形ごとの透過 PDF、編集用の文字列、元の PPTX のコピー |
| 取り込んだ文字列の修正を TeX に反映する | `refresh` | 編集後の図形を描き直した `layers.pdf`。原稿の位置や動きの編集は残る |
| 取り込んだ資料の文字・数式・図形・データ・位置・動きを直して PowerPoint に戻す | `update` | 元の図形、マスター、表、グラフ、ノートなどを残した PPTX |

## 準備

- Python 3.10 以降。以下の例の `uv run` は初回に必要な Python パッケージを用意する。自分の仮想環境で `python -m pip install "python-pptx>=1.0.2" "pypdf>=5" "lxml>=5" "regex>=2023" "latex2mathml>=3.81" "mathml2omml==0.0.2" "pymupdf>=1.25"` を実行しておけば、`uv run` の代わりに `python` を使える。
- 書き出しには [HTML 変換と同じ Node.js、PDF.js、Playwright、Chromium または Chrome](README.md) が必要。SVG は MuPDF の `mutool` か Python の PyMuPDF で生成する。
- 取り込み時は LibreOffice Impress を使うと図や背景を正確に描画しやすい。`soffice` を検索できない場合は、環境変数 `SOFFICE` に実行ファイルの絶対パスを指定する。元の資料のフォントをインストールしておく。書体の置換によって字幅や改行位置が変わる場合がある。
- TeX の組版には saiku、LuaLaTeX、latexmk を使う。信頼できる原稿だけを組版する。

## saiku から PPTX へ

リポジトリのルートから次を実行する。

```sh
uv run tools/saiku-pptx.py export examples/advanced-demo.tex build/parabola.pptx \
  --report build/parabola.json
```

組版済みの PDF も指定できる。アニメーションを有効にした通常版 PDF を使う。handout や一般の PDF からは、含まれていない時間情報を復元できない。

```sh
uv run tools/saiku-pptx.py export build/advanced-demo.pdf build/from-pdf.pptx --strict
```

PDF の各ページを1枚のスライドにする。Beamer のオーバーレイもページごとに分ける。動きを付けた要素と、その前後の静止部分を描画順に重ねる。日本語や数式は字形をパスにした SVG を優先し、同じ位置に互換用の透過 PNG も収める。文字を変えるときは元の TeX を編集する。PowerPoint で個別に動かしたい部分は、原稿で `\saikuobject{名前}{内容}` に分ける。連続するスライドで同じ名前を使うと、PowerPoint の変形で対象を合わせられる。

- `--width 3840` で PNG の描画幅を指定する。既定は 2560 px、範囲は 320〜8192。縦横ともに最大 8192 px。`--png-only` で SVG 作成を省ける。
- `--embed-source` を TeX 入力時に付けると、入力した1ファイルをそのまま PPTX に含める。**コメントや非表示の内容も相手に渡る**。既定では含めない。外部の画像、別の TeX ファイル、フォントは原稿のコピーに含まれない。取り込み時は `source.tex.txt` として保存し、自動では実行しない。これは書き出した時点の原稿で、後から PowerPoint で加えた編集は入らない。

### PowerPoint で数式や文字を編集する

```sh
uv run tools/saiku-pptx.py export examples/advanced-demo.tex build/editable.pptx \
  --editable --report build/editable.json
```

`--editable` を付けると、組版後の文字の位置、字幅、フォントと描画順を使って、本文・数式・TikZ の線や面を分離する。次のように同じ行に式と日本語が混在していてもよい。

```latex
この式は $x^2+2x+1$ です。
\saikuanimate[id=formula,in=wipe]{$x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$}
\saikuobject{mixed}{数式 $a^2$ と $\frac{a}{b}$}
```

- 文字はテキストボックス、数式は Office 数式（OMML）、図は基本図形やフリーフォームになる。複数の部品をまとめて動かすときはグループにする。文字単位のアニメーションや書体の境界で、文字列が複数のボックスに分かれることがある。
- TeX 入力時には LuaLaTeX が数式を字形に展開する前の構造を一時 PDF に記録する。分数、根号、上下付きなどを扱える。数式の互換表示用には組版時の画像を収める。一般の PDF は文字とパスを分離できる場合があるが、元の数式の構造を正確に特定できない。
- 複雑な数式、回転した文字、クリップやグラデーションのある図などは SVG や PNG が残ることがある。PowerPoint のフォントや数式の再配置でも差が出る。見た目を優先する場合は `--editable` を外す。
- レポートの `text`、`equations`、`paths`、`models` は変換した各種オブジェクトの個数。`svg` は互換画像を含むので、これらの数値を足しても図形の総数にはならない。3D 回転は原則 PowerPoint の「ターンテーブル」として `events` に含める。頂点変形は透過 GIF で再生し、元の 3D モデルを非表示で残す。`--model-playback auto|native|rendered` で再生方法を選べる。

[図形と TikZ の編集](pptx-drawing.md)・[3D モデルの編集](pptx-model.md)・[動きの変換と検証](pptx-timing.md)・[PowerPoint 実機での比較](pptx-native.md)

## PPTX から TeX へ

```sh
uv run tools/saiku-pptx.py import build/parabola.pptx build/from-pptx
bash tools/build.sh build/from-pptx/main.tex
node tools/animation-preview.mjs build/main.pdf build/from-pptx/show.html
```

出力先には新しいフォルダか空のフォルダを指定する。作成した `show.html` を開くと動きを確認できる。通常の PDF ビューアでは全内容を静止状態で表示する。CTAN 版などで `build.sh` を使わない場合は、生成したフォルダで `latexmk -lualatex main.tex` を実行する。

| ファイル | 役割 |
|---|---|
| `main.tex` | 各フレームの配置、画面切り替え、対象ごとの `\saikuplay` を編集する |
| `objects.tex` | 文字・数式・パス・グラフの数値・発表者ノート。第2引数を編集する |
| `layout.tex` | 各オブジェクトの配置と書式を表す TikZ などの自動生成コード。直接書き換えた場合は `export` を使う |
| `assets/` | 取り込んだ画像。元の形式とファイル名で差し替えられる。同じ画像を共有するすべての箇所に反映される |
| `project.json` | 取り込みモード、近似したページ、生成したレイアウトの照合に使う情報 |
| `layers.pdf` | 背景と図形を元の大きさのページに分けたもの。原稿と一緒に置く |
| `text.json` | PowerPoint の文字列をスライド順、図形 ID、書式の区切りごとに並べたもの。書き戻し用 |
| `original.pptx` | 書き戻しの基になる元ファイルのコピー。ノートや非表示ページを含むので、配布する範囲に注意する |

`import --editable` の場合、`main.tex` は `objects.tex` と `layout.tex` を読み込む。`objects.native` が TeX で描く図形の数、`objects.reference` が図形ごとの PDF を参照する数。単色の背景も TeX に移せる。編集対象がすべて変換できた場合、TeX ファイルだけで再組版できることがある。変換時点の見た目を優先する通常の `import` では `layers.pdf` を使う。両モードとも書き戻し用ファイルは残しておく。

```latex
\saikuTextDef{p1s4t0}{解の公式}
\saikuMathDef{p1s5m0}{x=\frac{-b\pm\sqrt{b^{2}-4ac}}{2a}}
\saikuDataDef{c1s0valn1}{72}
\saikuNoteDef{p1n0}{グラフの傾きを確認する}
```

- 各行の第1引数は元の図形やデータとの対応を表す。行数とキーを維持し、第2引数だけを書き換える。本文では `\%`、`\&`、`\_` など TeX のエスケープを使い、数式の中には `$` を入れない。数式は元の Office 数式をもとに LaTeX で表したもので、入力時の独自マクロまでは復元できない。
- 表の各セルの文字も `\saikuTextDef` に入る。単純な表は tabular、集合縦棒や折れ線の一部は pgfplots で再構成する。結合セルや複雑なグラフなどは元の描画を参照する場合がある。`\saikuDataDef` で数値を変えるとグラフのキャッシュと、対応を特定できた埋め込み Excel の数値セルを更新する。外部ファイルの変更や計算式の上書きは行わない。
- 発表者ノートはスライド上に表示しない。段落、単語、文字を順に出すときは同じ本文を参照し、各段階で表示する範囲だけを切り替える。特殊な箇条書きや一部の記号を含み、PDF を参照する場合は `refresh` を実行してから再組版する。画像が SVG と PNG の組になっている場合は両方を差し替える。

たとえば次の例は、レイヤー PDF の10ページ目を右に24、上に12移動し、クリックの0.2秒後にフェードを始める。位置の単位は用紙幅の 1/960。時間は秒。

```latex
\saikuPlace{24}{-12}{10}{id=s3}
% ... tikzpicture の終わりの後で
\saikuplay{s3}{start=click,in=fade,duration=0.6,delay=0.2}
```

## 元の PowerPoint の図形を生かして書き戻す

```sh
uv run tools/saiku-pptx.py update build/from-pptx build/revised.pptx
```

- 無編集なら元の PPTX をバイト単位でコピーする。文字・位置だけを変えた場合は該当するスライド XML の対象部分を直す。変更のないスライドやノートなどの内容を維持する。
- `text.json` の文字列を書き換える場合は、図形 ID と配列の要素数を保つ。元の書式を引き継ぐ。編集は `update` で PPTX に反映される。TeX 側でも確認するには `uv run tools/saiku-pptx.py refresh build/from-pptx` を実行してから再組版する。`refresh` は元の位置で `layers.pdf` を作り直し、`text.json` で変更した文字を `objects.tex` にも反映する。両方で同じ文字を異なる内容に変えた場合は衝突を報告する。文字数や単語の境界が変わってアニメーションの対象範囲がずれた場合は、`update` で作成した PPTX を新しいフォルダに取り込む。
- `\saikuPlace` の最初の2引数で元の位置からの移動量を指定する。段落・文字・単語に分けた図形は背景と各部分を同じだけ動かす。
- `\saikuplay` を1行1命令で編集する。時間や遅延だけを直した場合は、元の効果の時刻を調整し、再読み込みで全動作が一致するか確認する。成功するとレポートに `"timing": "retimed"` と記録する。効果の追加や順番の変更などで時刻調整だけでは対応できない場合、該当スライドの動作を再生成する（`"timing": "rebuilt"`）。この場合は同じスライドの未対応効果が変わることがある。フレーム先頭の画面切り替えの指定も変更できる。
- `main.tex` ではフレーム単位の並べ替えと追加、削除もできる。既存フレームの `\hypertarget{saikuslide番号}` は維持する。新しいページは `\begin{frame}` と `\end{frame}` をそれぞれ行頭に書き、1フレーム1ページにする。`update` は新しいページを組版し、設定済みのスライドを残す。削除先へのリンクやセクション、目的別スライドショーなどがある場合は PowerPoint で構成を変更する。
- 既存ページに TikZ の図や文章を自由に加筆した場合、`update` に `--rebuild-slide 3` を付けると、元の3枚目だけを再組版した内容で差し替える。指定は繰り返せる。番号は並べ替える前の `\hypertarget{saikuslide3}` に対応する。元の発表者ノートと他のページのデータは残る。
- **指定ページ内の図形と動作は組版結果から再生成される。** そのページのネイティブグラフや特殊な効果、プレースホルダーなどが変わることがある。`--editable` で取り込んだ資料を使い、参照する PDF に変更がある場合は先に `refresh` を実行する。
- プリアンブルや `layout.tex` を直接編集した場合は `export build/from-pptx/main.tex build/rebuilt.pptx --editable` で資料全体を作り直す。元のノート、グラフの埋め込みデータ、PowerPoint 固有の設定などは引き継がない。ページの追加や効果の再構成で `update` が TeX を組版することもある。信頼できるプロジェクトを使う。

```sh
uv run tools/saiku-pptx.py update build/round1 build/revised.pptx \
  --rebuild-slide 3 --report build/edits.json
```

## 変換を続けるための近似

- PowerPoint の取り込みで Impress が失敗したら、ページ群を分割して処理し、読めないページの文字・画像・基本図形をローカルで近似する。Impress がない環境でも同じ処理を使う。個別の図形の描画が難しい場合はページ全体を使うことがあり、テーマ、素材、動画、SmartArt などが欠ける場合もある。未対応の元データは `original.pptx` に残る。
- 異なる縦横比の PDF は各ページを中央に配置する。ブラウザーで PDF を読み取れなければ MuPDF でページを静止状態にして取り出す。`--editable` では、そこから文字や図形の分離も試みる。このとき動きやリンクは引き継げない。
- パスワード付き・マクロ付き・破損した資料は対象外。PPTX は展開後の合計 512 MiB、20,000 ファイルまで。Strict Open XML は主要な名前空間を作業用に変換する。編集後の出力では元の Strict 準拠を保証しない。未知の形式、外部リンク、利用できないフォント、元の TeX の組版エラーなどにより、すべての文書の変換を保証することはできない。

## 再現範囲と検査

| 対象 | 変換方法と制約 |
|---|---|
| 開始時刻 | 自動開始、クリック、同時、直前の終了後、遅延をクリックごとの相対時刻で表す。PowerPoint では「直前の動作と同時」と遅延の組み合わせになることがある。時刻はミリ秒に丸める |
| 要素 | フェード、ワイプ、飛び込み、ズーム、回転、拡大縮小、繰り返し、往復、図形クリックなどに対応。グループ内の個別効果はグループ全体に適用する場合がある |
| 文字 | 段落ごとの表示に加え、1段落の図形で文字・単語の時間差、逆順、重ならない文字範囲を扱う。分割は1図形128個まで。単語の区切りには空白を使う。複雑なフィールドや複数の分割方式が混在する場合は一括表示になることがある |
| 移動 | 直線と折れ線は座標を移し、曲線を標本化する。ベジェやばね、支点付き回転、キーフレームは並進・回転・拡縮を同じ時間区間に分けて近似する。色や透明度の変化には差が出る |
| 画面切り替え | フェード、プッシュ、ワイプ、分割、変形など。変形は PowerPoint が対象を照合するため、saiku の数式の項や輪郭の対応とは異なる場合がある |
| 独自の表現 | 特殊効果は近い効果に変換する場合がある。カメラ、変数、ドラッグ、3D 操作、映像・音声の同期などには未対応の部分がある。目的の表示が必要なら [HTML や MP4](README.md) も併用する |

saiku から書き出した効果には、経路名などの復元情報を追加する。取り込み時に PowerPoint の対象・効果・時間設定との一致を調べ、変更があった効果は標準の XML から読み取る。ほかのソフトで保存し直すと復元情報が除かれることがある。

各コマンドで `--report 出力先.json` を付けると、ページ別のレイヤー数、効果数、警告を保存できる。`--strict` は検出した警告があると変換を中止する。すべての差を検出する保証はない。特に代替された書体、透明効果、途中のクリック状態は実際の発表環境で確認する。

リポジトリでは `uv run tools/test-pptx.py` で回帰検査を実行できる。放物線の作例では、変換前と再組版後の PDF をそれぞれ saiku プレイヤーで再生し、時刻と画面を比較する。PowerPoint 本体の再生画面との画素比較は含まない。表とグラフの同時編集、発表者ノート、文字と数式の同時編集、ページの追加・削除・並べ替え、代替の描画処理も検査する。

