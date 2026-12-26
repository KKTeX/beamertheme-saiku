# 「AIと作るスライドはTeX」という新常識

[記事](https://qiita.com/KKTeX/items/3f4c017b9c7a23783d44)の「いちばん小さいスライド」（3 枚）。[minimal.tex](minimal.tex) ／ [minimal.pdf](minimal.pdf)

```sh
bash tools/build.sh articles/ai-slides-tex/minimal.tex   # リポジトリの根で。build/minimal.pdf ができる
```

`look=ivory` は anthropic.com・claude.com の見た目に寄せた**非公式**の作例で、Anthropic とは関係ない。使う書体のうち Instrument Sans と Noto Sans JP は TeX Live にない。入れ方は [README](../../README.md) にある。
