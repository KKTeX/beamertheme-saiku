# 記事の作例

Qiita の記事で使っている原稿と、その出来上がり。CTAN の配布物には入れない。

| 記事 | 作例 |
| --- | --- |
| [「AIと作るスライドはTeX」という新常識](https://qiita.com/KKTeX/items/3f4c017b9c7a23783d44) | [ai-slides-tex/](ai-slides-tex/) |
| [Beamer で作るアニメーションスライド](https://qiita.com/KKTeX/items/6e79c92c87621f42c21e) | [beamer-animation/](beamer-animation/) |

`bash articles/build.sh` で、PDF・HTML・ZIP を作り直す。HTML には Node.js と playwright が要る（[viewer/README.md](../viewer/README.md)）。
