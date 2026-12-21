# saiku の再生

[PowerPoint との相互変換](pptx.md) では、PPTX の出力、アニメーション付きの TeX 原稿への取り込み、元の PPTX への書き戻しを扱う。

基本の指定は [saiku アニメーションマニュアル](animation.md) にまとめた。[タイムライン編集・動く教材・発表の記録](motion-guide.md) では、追加機能を8つの原稿で試せる。

PDF は LuaLaTeX だけで作れる。ブラウザで動きを再生する場合は、リポジトリのルートで次を実行する。

```sh
bash tools/build.sh examples/motion-demo.tex
node tools/animation-preview.mjs build/motion-demo.pdf
node tools/animation-gallery.mjs
bash tools/build.sh examples/advanced-demo.tex
node tools/animation-preview.mjs build/advanced-demo.pdf
```

- `build/motion-demo.html` はクリックステップ付きの見本。右矢印かクリックで次へ進む。動作中のクリックでその段階を完了する。左矢印で戻る。R で再生、F で全画面。OS の視差効果を減らす設定を引き継ぐ。
- `build/animation-gallery.html` は効果を選んで TeX の指定をコピーできる一覧。生成には Node.js だけを使う。
- `build/advanced-demo.html` は数式とグラフの実演。6 ページ目では、スライドの「ヒント」「答え」か下部の対応するボタンを押す。もう一度押すと閉じる。キー操作は T でタイムライン、P で一時停止・再開。タイムラインから見たい段階を選び、下のスライダーでその段階の途中まで戻せる。右下の倍率で速度を変える。
- `node tools/animation-gallery.mjs --studio` は線描画や特殊効果の一覧を `build/studio-gallery.html` に書き出す。全体の一覧から「新しい効果」を選んでもよい。`examples/studio-demo.tex` はカメラ・式変形・グラフ・表・コードも含む実演。
- 一覧の「紙・曲線など」で、紙吹雪、反転式表示板、手描きの印、曲線などに絞り込める。URL の末尾に `#rare` を付けてもよい。`node tools/animation-gallery.mjs --rare` で最初から絞り込んだ `build/rare-gallery.html` を作れる。「移動経路」で「軌跡を残す」を選べば、コピー用コードにも `trace` が入る。8 ページの見本は `examples/rare-demo.tex`。
- 経路の作図は一覧の「移動経路」→「経路を描く」。点をクリックで追加し、ドラッグで動かす。曲線・進行方向・往復を試してから TeX コードをコピーする。座標は始点からの相対値。
- 自分の PDF から作るには `node tools/animation-preview.mjs input.pdf output.html 1600`。末尾は最大 8192 の描画幅（px）。省略すると 1600。ページを画像化するので、長い資料でメモリ使用量が大きい場合は小さくする。PDF 内のページ移動リンクを引き継ぐ。`--include-pdf` を付けると、元の PDF を開いて拡大や文字選択もできる。
- 生成後の HTML はオフラインで開ける。PDF を外部に送らず、JavaScript や画像の配信サーバーも使わない。

HTML への変換には Node.js、Playwright と Chromium または Chrome、PDF.js が必要。手元では Node.js 24 と PDF.js 5.6.205 で検査した。TeX64 の開発用 checkout が隣の `TeX64-Pro/` にあるときは、そこの `node_modules` と `Resources/web/pdfjs/` を使える。別の場所なら `TEX64_DIR` を設定する。PDF.js のフォルダだけを指定するには `PDFJS_DIR`、Chrome の実行ファイルを指定するには `CHROME_PATH` を使う。

単独で用意する場合は、このフォルダの親で `npm install --no-save --package-lock=false playwright pdfjs-dist@5.6.205`。Chrome がない場合は `npx playwright install chromium` で用意する。CTAN の zip では、展開先で `lualatex examples/motion-demo.tex` の後に `node tools/animation-preview.mjs motion-demo.pdf` を実行する。

## MP4 に書き出す

HTML 変換用の環境に加えて、libx264 を使える FFmpeg が必要。次の例は 16:9 の PDF をフル HD・60 fps で書き出し、各段階の後で 1.15 秒止める。

```sh
node tools/animation-video.mjs build/advanced-demo.pdf build/advanced-demo.mp4 1920 60 1.15
```

出力先、幅（320〜8192 の偶数）、fps（1〜120）、停止秒数（0〜60）は順に末尾から省略できる。既定は入力と同名の MP4、1920、30、1.25。出力先に既存のファイルがあれば成功時に置き換える。高さは先頭ページから決める。ページ表示の後にクリック対象を登録順に全段階動かし、その後は通常のクリック順に進む。`--recording=show.json` で発表時の順序を使える。音声・動画の指定は [メディアと録音](motion-guide.md#メディアと録音) を参照。参照先が見つからないなどの警告があるときは書き出しを中止する。

## PDF.js を使うビューアへの組み込み

`pdf-layers.mjs` がページを分解し、`animation.mjs` が時間と描画を扱う。PDF.js のインスタンスはホストから渡す。TeX64 の開発版では、エンジンの `web/present-motion.js` がこの二つを発表画面につなぐ。

```js
import { extractPage } from "./pdf-layers.mjs";
import { preparePage, createPlayer } from "./animation.mjs";

// doc は PDFDocumentProxy、pdfjs は getDocument を含むモジュール
const pages = [];
for (let i = 1; i <= doc.numPages; ++i) {
  const page = await doc.getPage(i);
  const data = await extractPage(page, pdfjs, {width: 1600});
  pages.push(await preparePage(data));
}
const player = createPlayer(canvas, pages, {
  reducedMotion: matchMedia("(prefers-reduced-motion: reduce)").matches,
  onChange({index, group, groups, playing}) { /* 発表者画面に反映 */ },
});
// ホスト側のキーボード操作に割り当てる
// player.next() / player.back() は進めるページがない場合に false を返す
// player.show(index, true) は切り替え付き。index は 0 始まり
// player.seek(index, group, seconds) は指定時刻、秒を省略するとその段階の末尾
// player.scrub(seconds) は再生中の段階の先頭からの秒数。画面切り替えも含む
// player.pause() / player.resume() / player.setSpeed(1.5)
// player.inspect() で events、groups、warnings を取得
// player.hitTest(x, y) は canvas の描画ピクセル座標から ID か null を返す
// player.trigger(id) で対象の効果を再生。登場・退場を含む場合は再度押すと逆再生
// player.replay() / player.finish() / player.reduce(true) / player.destroy()
```

TeX64 のように画面内だけで使う場合は `extractPage` に `direct: true` を渡すと、各レイヤーの画像を PNG に変換せずに使える。HTML に保存する場合は既定のまま使う。`createPlayer` の `liveMotion: () => true` で再生中のブレ処理を有効にできる。録画側で露光を計算するときは `false` を返す。停止中や `scrub` で時刻を指定したときは元の絵を返す。

エディタのスクロール表示、サムネイル、印刷には通常の PDF 表示を使う。長い資料では前後のページだけを先読みするとよい。`extractPage` は `signal` で中断できる。PDF.js の `operationsFilter` が使えない場合や設定が不正な場合には静止ページを返す。再生画面を閉じるとき、文書を差し替えるときは `destroy()` で描画を止める。

## PDF に書く情報

- 通常の beamer の画面切り替えは `/Trans`。時間は `/D`（秒）。ページの自動送りは設定しない。
- 追加の情報はコンテンツストリームの marked content。例は `/SAIKU1:page:morph:0.8:right <<>> BDC EMC`。PDF.js では `getOperatorList` の `beginMarkedContentProps` で見える。PDF のスクリプトを実行する必要はない。
- `/SAIKU1:obj <<>> BDC` から対応する `EMC` までが一つの対象。その内側に短い空のタグで `id`（任意の名前、先頭ページ、通し番号、文字順）、`fx`（登場、強調、軌道、退場、方向）、`time`（開始、退場の開始、秒数、遅延、待ち、回数、往復、補間）、`arg`（移動量、倍率、角度、色、設計幅）、必要に応じて `pt`（経由点）を置く。未対応のタグは無視する。
- `\saikuobject{id}{内容}` で名前を付け、`\saikuplay{id}{設定}` で操作を追加する。本文の描画の後に `/SAIKU1:cue` タグで対象 ID と効果を記録する。`move` は移動先・原位置への復帰・進行方向への回転・曲線・軌跡（末尾の `trace` は省略時 `false`）、`on` はクリック対象の ID を表す。`trigger=hint` などの指定がある操作は通常のクリック列から独立している。
- 同じフレームでは ID、ID のない場合は出現順で同じ要素を判定する。途中で `\only` などにより出現順が変わる場合は ID を指定する。ページ間のモーフでは、対応する単純な線と塗りの輪郭を補間する。画像や複雑な図は外接矩形を移動・拡縮しながら重ねて切り替える。`\saikumath` と `saikuderive` では TeX の式片ごとに ID を発行する。同じ式片が複数あれば周囲の項と距離を考慮して対応を選ぶ。数式の同値性は判定しない。
- PDF 最適化や他のアプリによる再出力でタグが消えた場合も、印刷される本文は残る。複雑な透明グループや特殊な描画効果は PDF.js の描画結果に依存する。

手動再生での `repeat=until-click` は `state().looping` で 1 周後の待機を判定できる。`next()` で次の段階へ進み、`finish()` はループを止める。PDF.js の描画命令からページ上の直線と曲線を読み取り、描画の順番と長さに合わせて `draw` と `scan` を進める。カメラは描画全体とクリック判定に同じ座標変換を使う。

## 検査

追加機能は `bash tools/test-motion-extensions.sh` で検査する。

`node tools/test-studio.mjs` は見本の静止画比較、線描画の進捗、分裂・合体、カメラの復帰、コードと表の順序、矢印の位置、反復終了、追加効果一覧の組版を検査する。

リポジトリのルートで `bash tools/test-animation.sh` と `node tools/test-motion.mjs` を実行する。追加で mutool と pdftoppm を使う。後者は TeX の選択肢から試験用 PDF を組み、各指定の伝達、途中の画像、クリック順、モーフの座標・色、静止時の互換性、HTML の操作を検査する。

`node tools/test-advanced.mjs` では、数式の対応と配布用の全行、移動後の座標、開閉、速度・一時停止・巻き戻し、モバイル表示、エディタの経路を TeX と PDF に通した結果を検査する。追加で pdftotext を使う。
