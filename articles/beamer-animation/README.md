# Beamer で作るアニメーションスライド

[記事](https://qiita.com/KKTeX/items/6e79c92c87621f42c21e)の作例。[作例一式をダウンロード](saiku-animation.zip) ／ [Ivory MV（32 秒）](ivory-mv.mp4) ／ [アニメーションマニュアル](../../viewer/animation.md)

## 再生

ZIP を展開して、次の HTML ファイルをブラウザで開きます。インターネットに接続していない環境でも使えます。

| ファイル | 内容 |
| --- | --- |
| `first-motion.html` | 表紙と平方完成。クリックまたは → で次の動きに進みます |
| `animation-reference.html` | 文字、数式、TikZ、グラフなどの作例集 |
| `animation-gallery.html` | 効果を選んで動きを確認し、TeX のコードをコピーできます |

## 組版

ZIP には Saiku のスタイルファイルと画像も収録しています。[Instrument Sans](https://fonts.google.com/specimen/Instrument+Sans) と [Noto Sans JP](https://fonts.google.com/noto/specimen/Noto+Sans+JP) をインストールし、`first-motion.tex`、`animation-reference.tex`、`ivory-mv.tex` のいずれかを LuaLaTeX で組版します。TeX64 のライブプレビューで「スライド」を押すと動きを確認できます。MV の音楽と冒頭の編集は動画にのみ含まれます。動画は改名前に作ったので、画面には前の名前の kkbeamer が出ます。

原稿はリポジトリの [examples](../../examples/) にもあります。
