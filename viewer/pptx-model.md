# PowerPoint と saiku の間で 3D モデルを編集する

[変換ツールの準備](pptx.md)を済ませたら、リポジトリのルートで次のコマンドを実行する。取り込み先には新しいフォルダを指定する。

```sh
uv run tools/saiku-pptx.py export examples/model-demo.tex build/model-demo.pptx --editable --report build/model-demo.json
uv run tools/saiku-pptx.py import build/model-demo.pptx build/model-project --editable
bash tools/build.sh build/model-project/main.tex
node tools/animation-preview.mjs build/main.pdf build/model-project/preview.html
```

1枚目は OBJ から読み込んだ八面体が6秒で X 軸方向に30度、Y 軸方向に360度回転する。2枚目は青い八面体が3秒で上下に縮みながら110度回転し、次の3秒で元に戻る。取り込み後の `preview.html` ではドラッグで視点を変えられる。通常の PDF ビューアでは静止画が見える。

## PowerPoint での操作

書き出し時に `--model-playback` で再生方法を選べる。デモは既定の `auto` で1枚目が編集可能な「ターンテーブル」、2枚目が透過 GIF になる。**再生の確認はスライドショーで行う。** [Mac 実機での測定と再現方法](pptx-native.md)も参照。

| 指定 | スライドで見えるもの | 編集するときの注意 |
|---|---|---|
| `auto`（既定） | 等速の回転には PowerPoint の 3D 効果を使う。頂点変形、非線形の速度曲線、初期の Z 軸の傾きに Y 軸の回転が重なる場合は GIF を使う | 回転はアニメーションウィンドウで時間を変更できる。頂点変形は TeX で編集して `update` する |
| `native` | 常に 3D モデルを表示する。回転のあるモデルにターンテーブルを付ける | 形状を直接選択して向きを変えられる。頂点変形の情報は GLB に残るが、実機では動かないことがある。近似した場合は警告する |
| `rendered` | 動くモデルを原稿のプレイヤーで描画した透過 GIF で表示する | 色や陰影を合わせたい場合に使う。画像の位置や大きさは変更できる。前面の画像を回しても 3D の視点は変わらない |

```sh
uv run tools/saiku-pptx.py export examples/model-demo.tex build/model-color.pptx --model-playback rendered
```

- どの方式でも GLB と初期姿勢の透過 PNG を収録する。GIF を使う場合、選択ウィンドウの `saiku.3d.source.番号` は非表示の元モデル。GIF と元モデルの組を保つと、取り込み時に1個の `\saikumodel` に戻る。元モデルを削除したり改名したりすると対応を認識できない場合がある。
- ターンテーブルでは、モデル自身の X 軸、視点から見た Y・Z 軸を使い分ける。GLB の自動再生を止め、同じ回転が重複しないようにする。照明は両側から当てる。原稿と PowerPoint では陰影の計算が異なり、同じ色を指定しても見た目に差が出る。
- GIF は原則毎秒30コマで、1周期を最大3,600区間に制限する。短い動き、色数、透過の縁、再生速度、ループの開始待ちに差が出る。Mac 版では非表示の間も GIF の再生が進む。クリック開始、図形トリガー、次のクリックまでの繰り返しでは、書き出し時にクリック制御を優先して 3D モデルを表示する。頂点変形は自動開始で使う。
- `--editable` は周囲の文字や図形も編集するときに使う。モデルはこのオプションを省いても出力する。`--png-only` でも GLB を残す。
- 書き出しレポートの `models` はモデル数、`turntables` は 3D 効果数、`renderedModels` は GIF による再生数。`events` はスライドの効果数で、ターンテーブルを含み、GIF や GLB 内のクリップは含まない。取り込み時にはモデルの回転は `\saikumodel` に戻すので、別の `\saikuplay` には数えない。

## TeX で形や動きを直す

取り込んだ `main.tex` には、OBJ 由来のモデルも頂点と面を直接編集できる `\saikumodel` として入る。原稿中の `flatten` の例では、頂点と変形先を同じ順序で並べる。面は **1 から始まる頂点番号** で指定する。

```latex
\saikumodel[view={-20,25,0},turn={0,110,0},color=2D75B9,duration=3,reverse,
  target-vertices={1/0/0,0/0/1,-1/0/0,0/0/-1,0/0.22/0,0/-0.22/0}]{flatten}
  {1/0/0,0/0/1,-1/0/0,0/0/-1,0/1.25/0,0/-1.25/0}
  {1/2/5,2/3/5,3/4/5,4/1/5,2/1/6,3/2/6,4/3/6,1/4/6}
  {\saikuArt{8}}
```

- 変形を弱めるには、`target-vertices` の最後の2点を `0/0.4/0,0/-0.4/0` にする。
- 始めの向きは `view`、そこからの回転角は `turn` で指定する。どちらも X、Y、Z の順で単位は度。`duration` は片道の秒数、`reverse` は往復の指定。`color` は6桁の RGB 値。
- 位置を変えるには、直前の `\node` の `xshift` と `yshift` の数値を変える。単位は用紙幅の 1/960。正の X は右、正の Y は上。
- 書き戻すときは `% saiku3d` の番号、モデル ID、`\saikuArt` のページ番号を維持する。ページ番号は取り込み条件によって異なる。モデルの追加、順序変更、任意のマクロを使った編集には `export` を使う。

```sh
uv run tools/saiku-pptx.py update build/model-project build/model-revised.pptx
```

`update` は変更したモデルの GLB を作り直し、初期姿勢に関わる変更があるときは Node.js と Chromium で PNG も更新する。ターンテーブルの回転角と時間、単独の回転のクリック開始も更新する。GIF を使うモデルは変更した分だけ再描画する。再生方式の切り替えには `export` を使う。無編集なら PPTX 全体が元のファイルとバイト単位で一致する。元のプロジェクト内の `layers.pdf` は取り込み時点の静止画を維持する。新しい静止画が必要なら、書き戻した PPTX を別フォルダに取り込む。

## 復元範囲と検証

- GLB に正規化した三角形メッシュ、回転の途中姿勢、必要に応じて変形先との差分と補間量を入れる。元の座標、三角形に分ける前の面、動作指定は GLB の `extras.saiku` にも保存する。再取り込み時に実データと照合し、古い情報で編集済みのメッシュを上書きしない。PowerPoint のモデル回転と再生時間・回数の変更を読み取る。
- 外部 GLB は単一ノード、単一の三角形メッシュを対象に、単色のモデルへ近似する。先頭のアニメーションの回転と1組の変形を読み取れる場合がある。素材、テクスチャ、投影、照明、複数軸の回転軌跡には差が出る。骨格、複数メッシュ、圧縮された形状、複雑な動きなどに対応できないときは、警告を出して互換画像を使う。外部リンク先のモデルは取得しない。
- 上限は頂点と面がそれぞれ 2,048 個、1面につき 3〜64 頂点。PDF 側のデータ量の上限に合わせて外部モデルの座標を丸める場合は警告する。
- PowerPoint のアニメーションウィンドウにある固有の 3D 効果、クリック同期、再生範囲の切り出しは完全には再現できない。軸ごとに時間が異なる回転は最長の時間にまとめる。複数効果の同時再生や繰り返しは発表に使う環境で確認する。
- `uv run tools/test-pptx-model.py` で、両方向の変換、GLB の中間姿勢と変形、PNG の配置、再組版後の回転とドラッグ、編集・無編集の書き戻し、不正な入力の処理を検査する。`uv run tools/test-pptx-model-playback.py` で GIF のフレームと元プレイヤーを照合する。どちらも PowerPoint 本体は起動しない。

ファイル構造は Microsoft の [CT_Model3D](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-odrawxml/fd676695-83fa-4e92-8b65-4503ecbff9cc)、[3D アニメーションのスキーマ](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-odrawxml/c939a613-ae17-423a-9d33-7fb2e07b7b7f)、[glTF 2.0 仕様](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)を参照。
