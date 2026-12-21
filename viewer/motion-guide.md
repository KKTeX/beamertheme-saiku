# タイムライン編集・動く教材・発表の記録

まず [編集用の原稿](../examples/editor-demo.tex) を組版してブラウザで開きます。[変換環境](README.md) を用意し、リポジトリのルートで次のコマンドを実行してください。

```sh
bash tools/build.sh examples/editor-demo.tex
node tools/animation-preview.mjs build/editor-demo.pdf build/editor-demo.html 1600
```

ほかの題材を試すときは、上の `editor-demo` を表のファイル名に合わせて変更します。メディアの作例には音声と動画も指定します。

| 原稿 | 試せること |
|---|---|
| [editor-demo.tex](../examples/editor-demo.tex) | 問題とヒントの順序を入れ替える。玉の経路を描き直す |
| [keyframes-demo.tex](../examples/keyframes-demo.tex) | 途中の位置や色を決める。移動する支点のまわりで棒を回す |
| [contour-demo.tex](../examples/contour-demo.tex) | 円を四角形に変える。曲線の向きをそろえる |
| [dynamic-demo.tex](../examples/dynamic-demo.tex) | 放物線上の接線、動く目標、複数系列のグラフ、階層別の表示 |
| [interaction-demo.tex](../examples/interaction-demo.tex) | ヒントを2回に分ける。補足から戻る。点をドラッグする |
| [media-demo.tex](../examples/media-demo.tex) | 拍に合わせて数字を出す。音声と動画を発表に組み込む |
| [text-morph-demo.tex](../examples/text-morph-demo.tex) | 日本語の文節、関数の引数、置換積分の式片を動かす |
| [model-demo.tex](../examples/model-demo.tex) | [八面体の形状](../examples/crystal.obj) を読み込み、回転させて頂点を動かす |

## 時間と順序の編集

1. HTML の「動きを編集」を開きます。図形かタイムラインの行を選ぶと、対応する図形と動作を強調します。行には開始のきっかけと時刻が出ます。
2. 行をドラッグすると順序が変わります。横棒を動かすと開始時刻、右端を動かすと長さが変わります。「開始段階」の 0 はページ表示時、1 以降はクリックの回数です。先行する効果を選ぶと、その終了からの遅延を指定できます。
3. Shift キーを押しながら複数の行を選ぶと、一括で変更できます。登場同士など、同じ種類の動作には効果をコピーできます。「選択だけ再生」と「段階を再生」で結果を比べます。
4. 2ページ目で玉の移動を選び「経路を編集」を押します。図の上をクリックして点を追加し、丸をドラッグして動かします。曲線、進行方向、軌跡も選べます。
5. 「再生に反映」は開いている HTML に適用します。手元の原稿に残すには「TeX と差分」で元の `.tex` を開き、該当行と変更内容を確認して「変更済み原稿を保存」を押します。もう一度組版すると編集結果が PDF に入ります。

TeX64 開発版では、原稿と組版結果が一致する場合に「動きを編集」から原稿へ直接反映できます。変更はプリアンブルの `\saikuEdit{物理ページ番号}{動作のキー}{設定}` にまとめます。ページを挿入したり対象を並べ替えたりしたときは、再組版後に対象 ID を確認してください。マクロで生成した図や別ファイルにある原稿では、該当行の推定にずれが出ることがあります。

## キーフレームと図形の変形

```latex
\saikuanimate[id=box,ease=linear,pivot={0,.5},
  keyframes={0/0/0/0/1/1/ED5337,1/240/-130/90/1.5/.85/007760,
             2.5/540/0/180/1/1/164772}]{\rule{12mm}{6mm}}
```

各点は `秒/x/y/角度/倍率/不透明度/色` の順です。角度以降は省略できます。時刻は小さい順に並べ、最後の時刻が片道の長さになります。位置は組版時の位置からの変位で、右と下が正です。長さにはスライドの設計単位を使います。色は RGB の16進6桁で、元の画像の不透明な部分に色を付けます。

| 設定 | 動作 |
|---|---|
| `pivot={0,.5}` | 左端の中央を回転と拡縮の中心にする。左上が `0,0`、右下が `1,1` |
| `bezier={.1,.8,.3,1}` | 三次ベジェ曲線の制御点を2つ指定して速度を変える |
| `\saikugroup[move={200,0}]{rig}{...}` | 中の要素を一緒に動かす。子にも個別の効果を指定できる |
| `parent=rig` | 離れた場所に組んだ要素にも親の移動・回転・拡縮を適用する |
| `repeat=until-end` | クリックで次の段階へ進んでも、そのページを離れるまで反復する |
| `finish=keep` / `reset` / `hide` / `next-hide` / `dim` | 終了時の状態を保持する、元に戻す、隠す、次の段階で隠す、薄くする |

`transition=morph` の前後で同じ ID を持つ単純な TikZ の線や塗りは、始点と向きをそろえて輪郭を補間します。複数のパス、穴、塗りと線を別に描く図、画像などは、位置と大きさを変えながら重ねて切り替えます。`contour=false` でこの切り替えを指定できます。

## 変数とグラフ

```latex
\saikuvar[duration=4,ease=linear]{t}{-2}{2}
\begin{tikzpicture}[x=\saikuunit,y=\saikuunit]
  \draw[domain=-2.3:2.3,samples=90] plot ({120*\x},{40*\x*\x});
  \draw[red,saiku fx={pen=3,color=C03D29,
    segment={120*t-75;-40*t^2+50*t;120*t+75;-40*t^2-50*t}}]
    (-75,0)--(75,0);
  \fill[red,saiku fx={bind-x=120*t,bind-y=-40*t^2}] (0,0) circle(8);
\end{tikzpicture}
```

`t` が4秒かけて −2 から 2 へ進みます。描画用の式では下が正なので、TikZ の上向きの座標には負号が付きます。`segment` は元の図の中心を基準に、両端の `x1;y1;x2;y2` を指定します。`pen` は線幅です。

- `bind-value=2*t,decimals=2` は傾きを小数第2位まで表示します。`bind-color={t;C03D29;144CC7}` は負のとき赤、0 以上で青にします。`bind-scale`、`bind-angle`、`bind-opacity` にも式を使えます。
- 式で使えるのは数、変数、`pi`、四則演算、`^`、括弧、`sin`、`cos`、`tan`、`asin`、`acos`、`atan`、`atan2`、`sqrt`、`exp`、`log`、`abs`、`min`、`max`、`floor`、`ceil`、`round`、`sign` です。角度はラジアンです。定義できない値が生じた時点では、その要素を隠します。
- `follow=b` は移動中の B の現在位置を目標にします。`to=b` は組版時の B の位置を使います。

```latex
\saikuserieschart[type=bar,by=series,start=click,min=-10,max=10]{春,夏,秋,冬}
 {東/007760/-4:6,8:5,6:3,-1:-3;西/CB5529/2:5,4:-3,-1:5,6:8}
```

各系列を `名前/RGB/値の列` で書き、系列間をセミコロンで区切ります。`-4:6` は −4 から 6 への変化、`6` は 0 から 6 への変化です。`type=line` で折れ線になります。`by=series` は系列ごと、`by=category` は項目ごと、`by=point` は1点ずつ更新します。軸は全系列の始点と終点から決めるか、0 を含む範囲を指定します。

`saikuhierarchy` 環境内で `\saikulevel{階層番号}{内容}` を使うと、組織図などで同じ階層をまとめて表示できます。

## ボタン・分岐・ドラッグ

```latex
\saikuobject{hint}{ヒント}
\saikuanimate[trigger=hint,start=click,in=fade]{式の両辺から}
\saikuanimate[trigger=hint,start=click,in=fade]{3 を引く}
\saikuanimate[id=proof,jump=2]{計算過程を見る}
```

同じボタンの `start=click` が次の段階を作ります。`start=with` は同時、`start=after` は先行動作の終了後です。最終段階の次でヒントを閉じます。選択肢には `id=a,exclusive=quiz` のように共通のグループ名を付け、対応する答えに `trigger=a` を指定します。

`jump=2` は PDF の2ページ目に移動します。移動先で `jump=return` を付けた図形か、HTML の「元のページへ」を押すと、段階、開いたヒント、ドラッグ位置、手書きを復元します。PDF 内のページ移動リンクも利用できます。外部 URL や PDF のスクリプトは自動で開きません。`id=A,draggable` を付けた点はドラッグで移動でき、`saiku connect=A/B` の線も追従します。

## メディアと録音

```latex
\saikutiming{bpm=120,wait=.5,wait-1=.25}
\saikumedia[volume=.3]{music}
\saikumedia[at=.25]{movie}
\saikumark{accent}{1.5}
\saikuanimate[video=movie]{\rule{60mm}{30mm}}
\saikuanimate[in=fade,beat=2]{3}
\saikuanimate[in=fade,bookmark=accent]{4}
```

`at` は段階の先頭からの秒数、`beat` は先頭を 0 とした拍数です。120 BPM の `beat=2` は1秒です。`\saikumark` で時刻に名前を付け、`bookmark` から参照できます。`wait` は自動送りの待ち秒数、`wait-1` は最初のクリック段階が終わった後の待ち秒数です。

`\saikumedia` の `step` は開始段階、`from` は素材の読み始め、`duration` は長さ、`volume` は 0〜1 の音量です。効果音には `\saikumedia[trigger=bell]{ding}` のようにボタンを指定できます。動画は `video=movie` を付けた箱の中に収めます。音声・動画は指定した段階を離れると停止します。

PDF には素材の ID を記録します。変換時に指定したファイルだけを読み込みます。[メディアの作例](../examples/media-demo.tex) には次のように素材を渡します。変換した HTML には指定したファイルが含まれるので、配布前に確認してください。

```sh
bash tools/build.sh examples/media-demo.tex
node tools/animation-preview.mjs build/media-demo.pdf build/media-demo.html 1600 \
  --asset=music=music.wav --asset=movie=movie.webm --asset=ding=ding.wav
```

変換ツールは WAV、MP3、OGG、M4A、WebM、MP4 を受け付けます。再生できる形式はブラウザのコーデックに依存します。自動再生に制限があるときは「音声を有効にして再生」を押します。

### TeX64 開発版で素材を使う

1. スライドモードで「発表」を押します。エディタ内では動画の位置に静止画が出ます。
2. 発表者画面の「素材を選択」で、素材 ID と拡張子を組み合わせたファイルを選びます。作例では `music.wav`、`movie.webm`、`ding.wav` の3点です。未指定の素材がある場合はボタンに件数が出ます。ボタンにポインターを合わせると ID が分かります。
3. 選択すると現在のページの再生が始まります。投影画面にも映像が出ます。二重に音が出ないよう、投影画面の音声は無効です。原稿の再組版や発表画面の再起動後は、素材を選び直します。
4. ペンや発表記録を使うには「記録と再生」を押します。この画面は全ページを読み込み、先頭から始まります。練習中の書き込みは投影画面に送りません。閉じる前に必要な記録を保存してください。

### 発表を記録する

1. 単体 HTML または TeX64 の「記録と再生」で、下部の「発表の記録と再生」を開きます。ナレーションを収録する場合だけ「マイク音声も記録」にチェックを入れます。録音にはブラウザの許可が必要です。
2. 「記録を開始」を押してから発表します。クリック、分岐、戻る操作、再生速度、一時停止、ペンの筆順を操作時刻と一緒に記録します。
3. 「記録を終了」で録音も停止します。「記録を再生」で確認し、「記録を保存」で `show.json` を保存します。録音を有効にした場合は音声もこのファイルに入ります。
4. 同じ原稿で「記録を開く」から読み込めます。外部素材は別に用意してください。`--recording=show.json` を HTML 変換時に付けると記録も同梱できます。

```sh
node tools/animation-video.mjs build/media-demo.pdf build/show.mp4 1920 30 1.25 \
  --recording=show.json --asset=music=music.wav --asset=movie=movie.webm --asset=ding=ding.wav
```

音声の書き出しには FFmpeg と ffprobe を使います。記録があると、発表で飛ばしたヒントや効果音も飛ばします。記録を省くと全ページを順に進み、各ボタンの段階を登録順に再生します。発表の途中から記録した場合、開始前の操作履歴には戻れないため、分岐に入る前に記録を始めてください。

## 文章・コード・数式

- 前後のフレームに `\saikutextmorph[by=word]{words}{red and blue}` と `\saikutextmorph[by=word]{words}{blue and red}` を書きます。後のフレームに `transition=morph` を指定します。`by=letter` は文字単位です。
- `by=phrase` は日本語の助詞や句読点を目安に区切ります。意図した位置で分けたいときは `点が|曲線上を|動く` と指定します。`\saikuanimatetext` にも使えます。
- `saikuparagraphs` 環境内の `\saikuparagraph{1}{親}` と `\saikuparagraph{2}{子}` で階層を指定します。`by=parent` で親子ごと、`by=level` で同じ深さごと、`by=paragraph` で1段落ずつ表示します。
- `codeblock` で `morph code=call,morph unit=token` を指定すると、行の中の識別子や記号が移動します。空白は語の照合から外します。構文解析や変数名の推定は行いません。
- `\saikumath` の中で `\saikuterm{inner}{x^2+1}` と `\saikuterm{inner}{u}` を前後の式に書くと対応が決まります。演算子を含む式片は `&` で明示的に分割します。同じ式内で名前が重複しないようにします。

## 立体と手書き

`\saikuobj[color=049381,turn={30,360,0},duration=6]{solid}{crystal.obj}{静止画}` は OBJ の頂点と面を読み込みます。`view` は初期姿勢、`turn` は各軸の回転角で単位は度です。ドラッグで別の方向から見られます。材質やテクスチャは読み込みません。面と頂点はそれぞれ 2048 までで、多角形は先頭の頂点から三角形に分けます。凹多角形は事前に三角形に分割してください。

`\saikumodel[設定]{ID}{頂点の列}{面の列}{静止画}` では直接形を指定できます。頂点は `x/y/z`、面は 1 から始まる頂点番号を `1/2/3` のように書き、各項目をカンマで区切ります。`target-vertices` に同じ順序の頂点を指定すると、形も変化します。静止画の大きさが表示領域になります。

単体 HTML または TeX64 の「記録と再生」で「ペン」を押すと、ページに書き込めます。色を選び、マウス、指、ペンで描きます。「一筆戻す」「全消去」も発表の記録に残ります。筆順を再生するには書き始める前に「記録を開始」を押します。

## 配布と事前確認

- 通常の PDF には組版した本文と静止画が残ります。答えを同じ PDF ページに載せたくない場合は Beamer のオーバーレイを併用してください。
- HTML の上部に警告が出たら、該当ページを開きます。分解に失敗したページでは最初から全内容が見えます。上限は1ページあたり 2048 レイヤー、追加操作 4096 件、切り出した画像の合計 96 × 1024² 画素です。
- HTML と MP4 は画像を使います。変換時に長辺を最大 8192 ピクセルまで指定できます。HTML 変換時に `--include-pdf` を付けると、元の PDF を同梱できます。拡大や文字選択には「元の PDF を開く」を使います。原稿を含む添付ファイルや非表示情報が PDF にある場合は配布先に注意してください。
- 動く PDF が必要なら `node tools/animation-pdf.mjs build/show.mp4 build/animated.pdf 8 960` で動画を別の PDF に変換します。`animate`、`standalone`、LuaLaTeX、FFmpeg を使います。生成物は全編を1ページに収めた無音の連続画像です。再生には PDF の JavaScript とアニメーションに対応するビューアが必要です。
- TeX64 で選んだ音声や動画は PDF には入りません。素材を含めて配布する場合は、上記の手順で単体 HTML に変換してください。

