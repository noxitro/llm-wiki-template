---
name: LLM Wiki の閲覧画面
description: wiki を町に見立て、どのページにも番地を付けて見せる、街の案内板の画面
colors:
  post: "light-dark(#0b5a3c, #0d3226)"
  act: "light-dark(#0b5a3c, #1c7355)"
  press: "light-dark(#084730, #248a67)"
  post-ink: "#ffffff"
  post-soft: "light-dark(#cde7da, #b9d6c9)"
  post-line: "light-dark(#3a7d62, #2f5c4b)"
  green: "light-dark(#0b6a45, #4fcf9c)"
  link: "light-dark(#0b57b0, #8dbdff)"
  here: "light-dark(#cf2b1e, #ff7a66)"
  warn: "#ffcf1f"
  warn-ink: "#1a1a10"
  hit: "light-dark(#a9e6c6, #1c6b4a)"
  hit-ink: "light-dark(#16231d, #ffffff)"
  ground: "light-dark(#f1f5f3, #151b1a)"
  face: "light-dark(#ffffff, #1d2524)"
  sunk: "light-dark(#e6edea, #111615)"
  ink: "light-dark(#16231d, #e6eeea)"
  soft: "light-dark(#4b5b54, #a3b3ac)"
  line: "light-dark(#ccd8d2, #34403c)"
  frame: "light-dark(#71837b, #7f908a)"
  zone-0: "#55645d"
  zone-1: "#498325"
  zone-2: "#0f7d9d"
  zone-3: "#875216"
  zone-4: "#5c407c"
  zone-5: "#ac497a"
  zone-6: "#7153dd"
  zone-7: "#950681"
  zone-8: "#94151f"
  dot-0: "light-dark(#55645d, #93a39c)"
  dot-1: "light-dark(#498325, #2f9a38)"
  dot-2: "light-dark(#0f7d9d, #17afcc)"
  dot-3: "light-dark(#875216, #c4943a)"
  dot-4: "light-dark(#5c407c, #b67cf6)"
  dot-5: "light-dark(#ac497a, #a8567d)"
  dot-6: "light-dark(#7153dd, #5a6ce0)"
  dot-7: "light-dark(#950681, #e05b9e)"
  dot-8: "light-dark(#94151f, #cd4805)"
  map-road: "light-dark(#fff, #36433f)"
  map-curb: "light-dark(#a3b5ac, #5a6b66)"
typography:
  headline:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.625rem"
    fontWeight: 700
    lineHeight: 1.45
  prose-title:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.3125rem"
    fontWeight: 700
    lineHeight: 1.4
  section-title:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.1875rem"
    fontWeight: 700
    lineHeight: 1.4
  row-title:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.0625rem"
    fontWeight: 700
    lineHeight: 1.5
  body:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.7
  prose:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.9
  support:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: '"Backslash", "BIZ UDPGothic", "Hiragino Sans", "Noto Sans JP", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.6
  code:
    fontFamily: 'ui-monospace, Menlo, Consolas, "BIZ UDGothic", "Noto Sans Mono CJK JP", monospace'
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.65
rounded:
  sm: "4px"
  md: "6px"
  lg: "8px"
  xl: "10px"
  pill: "1rem"
spacing:
  gap: "0.5rem"
  gutter-narrow: "1rem"
  section: "1.75rem"
  gutter: "2rem"
  bar: "3.25rem"
  side: "16.5rem"
  aside: "21.75rem"
  aside-map: "24rem"
  measure: "46rem"
components:
  button:
    backgroundColor: "{colors.face}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0.2rem 0.8rem"
    height: "2.125rem"
  button-hover:
    backgroundColor: "{colors.sunk}"
  button-active:
    backgroundColor: "{colors.line}"
  button-submit:
    backgroundColor: "{colors.act}"
    textColor: "{colors.post-ink}"
    rounded: "{rounded.md}"
    padding: "0.2rem 0.8rem"
    height: "2.125rem"
  button-submit-hover:
    backgroundColor: "{colors.press}"
  button-small:
    backgroundColor: "{colors.face}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0.1rem 0.65rem"
    height: "1.875rem"
  tool:
    textColor: "{colors.soft}"
    rounded: "{rounded.md}"
    size: "2.25rem"
  tool-hover:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.ink}"
  chip:
    backgroundColor: "{colors.face}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0.05rem 0.5rem 0.05rem 0.75rem"
    height: "1.75rem"
  search-field:
    backgroundColor: "{colors.face}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "0 0.9rem"
  address-plate:
    backgroundColor: "{colors.zone-1}"
    textColor: "{colors.post-ink}"
    rounded: "{rounded.sm}"
    padding: "0.02rem 0.55rem"
  trouble:
    backgroundColor: "{colors.warn}"
    textColor: "{colors.warn-ink}"
    rounded: "{rounded.sm}"
    padding: "0 0.5em"
  side-link:
    backgroundColor: "{colors.post}"
    textColor: "{colors.post-ink}"
    typography: "{typography.support}"
    padding: "0.34rem 0.6rem"
  side-link-current:
    backgroundColor: "{colors.post-ink}"
    textColor: "#0b5a3c"
  view-switch-current:
    backgroundColor: "{colors.act}"
    textColor: "{colors.post-ink}"
    padding: "0 0.8rem"
    height: "2.25rem"
  here-label:
    backgroundColor: "{colors.here}"
    textColor: "light-dark(#fff, #1d0f0c)"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0.15rem 0.6rem"
---

# Design System: LLM Wiki の閲覧画面

値の出どころは `plugin/browse/app.css` の先頭の変数。このファイルの `light-dark(明るい, 暗い)` は、そこに書かれた形のまま。`zone-N`・`dot-N` は、app.css では `.zN` の中の `--zone`・`--dot`。

## Overview

**Creative North Star: "街の案内板と住居表示板"**

wiki を町に見立てる。scope は地区、ページは番地を持つ区画、読んでいるページは現在地。緑の柱に白い文字、冷たい白の地、白い道、地区の色の札という、街の案内板の材料だけで組む。

この画面は、エディタや端末の横に置いて、探して読むために使う。だから文字は小さめで行は詰まり、区切りは罫線と面の色でする。飾りの絵は無い。目を引く色は、いま居る所・行き先・注意・地区のどれかを指しているときだけに出る。

見せ場は案内図の 1 つだけ。全ページが入った 1 枚の地図を、入口では縮小し、ページの横では切り抜いて、同じ絵のまま見せる。ほかの画面は、文字と罫線で静かに組む。

**Key Characteristics:**

- 左に緑の柱、上に細い帯、中央に中身。右の柱は、横幅があるときだけ並ぶ。
- 色には決まった意味がある。装飾のための色は無い。
- 状態・scope・つながりは、色のほかに、形か名前でも必ず分かる。
- 明るい・暗いは OS に従い、画面でも選べる。どちらも同じ決まりで組む。
- 端末にある書体と、コードで描く幾何の図形だけで成り立つ。

## Colors

緑がかった冷たい灰色の地に、琺瑯の緑の柱と、意味の決まった信号の色を置く。

### Primary

- **案内板の緑** (`post`): 左の柱と、素早い切り替えで選んでいる行の地。文字は白 (`post-ink`)、補助の文字と件数は `post-soft`、柱の中の枠線は `post-line`。
- **押す緑** (`act`、触れたとき `press`): 主なボタンと、押された状態(見せ方の切り替え・絞り込み・凡例)の地。暗いときは、柱より明るくして沈まないようにする。
- **確かめた緑** (`green`): 確定の印、選んでいるタブの下線、文字を選んだときの地。薄く混ぜて、要点の囲み(9%)と、表の触れた行(7%)の地にも使う。

### Secondary

- **行き先の青** (`link`): リンク、根拠の番号、案内図の「ここから」の線、焦点の輪。薄く混ぜて、静かな知らせの地(12%)にも使う。

### Tertiary

- **現在地の朱** (`here`): いま居る所。案内図の現在地の印と札、目次の現在の見出しの線、柱の木の現在のページの点。上に載せる文字は、明るいとき `#fff`、暗いとき `#1d0f0c`。
- **注意の黄** (`warn` に `warn-ink`): 期限切れ・未点検・廃止・審査なし・矛盾・本文を取り寄せられないとき。明るい・暗いで同じ色。
- **当たった語の緑** (`hit` に `hit-ink`): 検索で当たった語の地。
- **地区の 8 色** (`zone-1`〜`zone-8`、点は `dot-1`〜`dot-8`): scope の札、一覧の四角い点、案内図の地区と点。`zone-0`・`dot-0` は、色の付かない scope の灰色。

### Neutral

- **紙** (`ground`): 画面の地と、案内図の紙。
- **面** (`face`): 上の帯・欄・ボタン・表・小窓。
- **くぼみ** (`sunk`): コード・引用・触れた行・案内図の紙の外。
- **墨** (`ink`) と **薄墨** (`soft`): 本文と、補助の文字。薄墨も、紙の上で 6.5:1 以上ある。
- **罫線** (`line`) と **枠** (`frame`): `line` は区切るだけの線。`frame` は、欄・ボタン・図のように、操作できるものの輪郭(面に対して 3:1 以上)。
- **道と縁石** (`map-road`・`map-curb`): 案内図の、話題どうしを結ぶ道とその縁。

コードの色分けと、差分の赤・緑は、その場所だけのもの。app.css の該当する行に書いてある。

### Named Rules

**The Three Signals Rule.** 朱 (`--here`) は「いま居る所」、青 (`--link`) は行き先、黄 (`--warn`) は注意だけに使う。強調したいだけのときは、太さか大きさで見せる。緑の柱の上では青も朱も沈む(明るいときの比は 1.2:1 と 1.6:1)ので、焦点の輪だけは、柱の中に限って黄にする。まだ見ていない変更の点と新着の件数は、信号の色を使わず、墨(柱の中では白)で出す。

**The Eight Zones Rule.** scope の色は、`common` を先頭に、wiki の目次に足した順で 1 番から割り当てる。9 つ目からは色を付けず、灰色 (`zone-0`) にする。8 色は、番号の隣どうしが色覚の違いでも見分けられることを、明るい・暗いの両方で確かめたもの。1 色だけを差し替えたり、順番を入れ替えたりしない。変えるなら 8 色まとめて検査し直す。案内図を種類やタグで色分けするときも、同じ 8 色を多い順に使い、残りは灰色にする。隣どうしでない組までは保証していないので、色の横に必ず名前を置く。

**The Plates Keep Their Color Rule.** 札 (`zone-N`) は、暗いときも昼と同じ色のまま。白い文字が、9 色とも 4.5:1 以上で読める。点と地区の塗り (`dot-N`) だけは、暗い紙の上で見えるように、暗いとき用に別に選んだ色(多くは昼より明るい)を使う。札に `dot-N`、点に `zone-N` を使わない。例外は緑の柱の中の点で、札と同じ色に白い縁を付ける。

**The Shape Before Color Rule.** 状態は色だけで見せない。形の違う印と名前を必ず添える。幅が無くて名前を出せない所でも、印に読み上げ用の名前と説明を付ける。

## Typography

**Display Font:** BIZ UDPGothic(無ければ Hiragino Sans、Noto Sans JP、Meiryo の順)
**Body Font:** 同じ書体
**Label/Mono Font:** `ui-monospace`、Menlo、Consolas の順。日本語は BIZ UDGothic

**Character:** 案内板と同じ UD ゴシック 1 つを、太さ 2 つ(400 と 700)と大きさだけで使い分ける。書体は配らずに端末のものを使うので、OS によって字の形が変わる。字の幅に頼った組み方をしない。

### Hierarchy

- **Headline** (700, 1.625rem, 1.45): 画面とページの題名。1 画面に 1 つ。幅 47.5rem 以下では 1.4375rem。
- **Prose title** (700, 1.3125rem, 1.4): 本文の大見出し。その下は 1.125rem、1rem。上の余白 (2.2em) を、下 (0.6em) より広く取る。
- **Section title** (700, 1.1875rem, 1.4): 入口・見直し・根拠などの節の見出し。右の柱の見出しは 0.9375rem。
- **Row title** (700, 1.0625rem, 1.5): 一覧の行の題名。要点の文も同じ大きさ(太さは 400、行間 1.85)。
- **Prose** (400, 1rem, 1.9): ページの本文。1 行は 46rem まで。設定で「長い」を選ぶと 64rem。
- **Body** (400, 1rem, 1.7): 本文のほかの文。
- **Support** (400, 0.9375rem, 1.6): 柱・帯・表・小窓・説明の文。
- **Label** (400, 0.875rem, 1.6): 件数・日付・札・補助の事実。これより小さい字 (0.8125rem・0.75rem) は、注意の札・キーの名前・根拠の番号のような、数文字の印だけ。
- **Code** (400, 0.875rem, 1.65): コードの囲み。文の中では、まわりの 0.92 倍。

字の大きさは設定で 3 段(93.75%・100%・112.5%)に変わる。文字と余白は rem か em で書く。

### Named Rules

**The Readable Backslash Rule.** コードの書体は Consolas などを先にし、BIZ UDGothic を先頭にしない。先頭にすると、`\` が `¥` と同じ形になり、`0` と `O` も見分けにくい。本文の書体の `\` は、`@font-face` の `unicode-range: U+5C` で、この 1 字だけを端末の Consolas・Menlo・DejaVu Sans Mono から借りる。書体の並びの先頭にある `"Backslash"` がそれなので、消さない。

**The One Face In Titles Rule.** 題名・見出し・木の行・リンクだけの行の中に出るコードは、まわりと同じ書体・太さにし、地も付けない。題名の途中で書体が変わると、1 つの名前に読めなくなる。

**The Tabular Numbers Rule.** 数字は全部、幅のそろった形 (`tabular-nums`)。日付と件数が、縦にそろう。

## Layout

外枠は 2 列。左の柱 (16.5rem、縁を引いて幅を変えられる) と、残り全部。上の帯 (3.25rem) は留まり、いまの住所・探すボタン・表示の設定を置く。中身の余白は、上 1.75rem・左右 2rem。節の間は 1.75rem、行の中のすき間は 0.5rem 前後。

右の柱 (21.75rem、案内図では 24rem) は、中身の幅が 66rem 以上のときだけ横に並ぶ。表は幅が要るので 92rem から、案内図は 60rem から。足りなければ、目次と絞り込みは本文の前の折りたたみに、残りは本文の下に移る。この判断は CSS ではなく、main.js の `settle` がする。

- 中身の列の幅に合わせる切り替えは、画面の幅ではなく、中身の列の container query で書く(柱をたたむと列が広がるため)。入口は 60rem から 2 列。
- 画面の幅 47.5rem 以下では、左の柱は引き出しになり、左右の余白は 1rem。上の帯の探すボタンは、中身の列が 36rem より狭いとき、印だけになる。
- 案内図の枠は、高さを 22rem(列が 30rem より狭いときは 26rem)より縮めない。足りない分は、ページごと送る。選んだページの札の題名は 3 行までで、札の下に道具の列が入る。
- 画面の高さ 42rem 以上では、柱の行き先を留めて木だけを送る。31.25rem 以下では、上の帯も留めない。
- 幅に収まる表は、枠の中では動かさず、ページと一緒に送って、見出しだけを上の帯の下に留める。収まらない表だけ、枠の中で横に送り、題名の列を留める。
- 読む文の列は左にそろえる。広い画面でも中央に寄せない。

## Elevation & Depth

奥行きは、面の色の差で見せる。紙 (`ground`) の上に面 (`face`)、紙より低い所にくぼみ (`sunk`)。影は、どこにも使わない。

本文の上に一時的に重なるものは、`face` の面に `frame` の枠を付けて見せる。

- **小窓**(リンクの下見と、ボタンの下に開くメニュー): 枠だけ。
- **ダイアログ**(素早い切り替えと設定)と、狭い画面で引き出した柱: 後ろを `rgb(10 20 16 / .45)` で暗くする。

### Named Rules

**The Border, Not Shadow Rule.** 重なりは、影ではなく枠で見せる。影は暗い画面では見えず、枠と重ねると輪郭がぼける。

## Shapes

角は小さく丸める。文の中の札と印は 4px (`sm`)、ボタン・欄・囲み・図の枠は 6px (`md`)、大きな検索欄・要点・小窓・名札は 8px (`lg`)、ダイアログだけ 10px (`xl`)。両端が丸いのは、絞り込みの条件の札だけ (`pill`)。

線は 1px。大きな検索欄の枠と、表の見出しの下だけ 2px。区切りは `line`、操作できるものの輪郭は `frame`。

印は自作の SVG。操作の印は 20×20 の升目に太さ 1.6 の線、状態の印は 16×16 の丸。どちらも文字の色 (`currentColor`) で描き、角と端を丸める。新しい印も `dom.js` の一覧に、同じ升目と太さで足す。

## Components

### Buttons

- **Shape:** 小さく丸めた四角 (6px)、枠は 1px の `frame`。高さ 2.125rem、小さい形は 1.875rem。
- **Primary:** 検索の「探す」のような、欄を送るボタンと、見せた内容を確定するボタン(「このとおりに書く」)だけ。欄を送っても、見るだけのもの(「今の設定を見る」)は、ふつうのボタンにする。`act` の地に白、触れると `press`。
- **Hover / Focus:** 触れると地が `sunk`、枠が `ink`。押すと地が `line`。焦点は、外側に 2px 離した 2px の青い輪(柱の中では黄)。
- **印だけのボタン:** 2.25rem 四方。枠は無く、触れると地が `sunk`。名前は読み上げに使い、触れるかキーで選んで 0.4 秒後に、`ink` の地の札でも出す。
- **文の中のボタン:** 青に下線。リンクと同じ見た目にする。
- **使えないとき:** 濃さ 0.55。

### Chips

- **Style:** いま効いている条件を 1 つずつ見せる、両端の丸い札(高さ 1.75rem)。右に × の印があり、押すと外れる。
- **State:** 選ぶための札ではない。選ぶ操作は、絞り込みの行(押すと `act` の地に白)でする。

### Inputs / Fields

- **Style:** 1px の `frame`、地は `face`、角 6px。画面の主役の検索欄だけ、枠 2px・角 8px・字 1.0625rem(入口では 1.1875rem)。
- **Focus:** 主役の欄は、枠が青に変わる。ほかの欄は、共通の焦点の輪。
- **補助の文:** `soft` で、薄くしない。

### Navigation

- **左の柱:** 緑の地に白。触れると白を 13% 混ぜる。いまの画面とページは、白い地に緑の太字へ反転する(暗いときも同じ緑)。ページの行には、朱の点も付く。
- **上の帯の住所:** scope の札、話題、題名の順。題名のほかは押せる。長い題名は、終わりを省く。
- **見せ方の切り替え:** 検索・一覧・案内図の 3 つを、1 つの枠に並べる。選んでいるものは `act` の地に白。同じ条件のまま見せ方だけが変わる。
- **タブ:** 選んでいるものは、太字と 3px の緑の下線。

### 住所の札

地区の色の地に、白い太字で scope と番地(`C-4` の形)。間を 1.5px の白い線で分ける。scope は地区のページへ、番地は案内図のその場所へ行く。番地の計算が終わる前から幅を取っておき、後から行がずれないようにする。廃止のページは町に無いので、scope だけを出す。scope のページの題名では大きな札になり、内側に白い線が 1 周する。

### 状態の印

| 状態 | 印の形 | 色 |
| --- | --- | --- |
| 確定 | 塗った丸に、抜いたチェック | `green` |
| 下書き | 点線の丸 | まわりの文字の色 |
| 要再確認 | 左半分を塗った丸 | `ink` の太字 |
| 未点検 | 丸に疑問符 | `ink` の太字 |
| 取り寄せ待ち | 丸に点を 3 つ | まわりの文字の色 |
| 廃止 | 丸に斜線。題名に取り消し線 | まわりの文字の色 |

状態の内訳の棒も、同じ考えで塗り・縞・点線を変え、下に印と名前と数を並べる。案内図の点は、確定が塗った丸、ほかは中の抜けた丸。

### 注意の札と帯

黄に黒。一覧では三角の印と短い名前の札にし、困りごとのあるページだけに出す。ページの上では、信頼の行ごと黄の帯にするか、その下に帯を 1 本足す。帯にするのは、いちばん重い困りごと 1 つだけ。急がない知らせは、青を 12% 混ぜた静かな帯にする。

### 要点の囲み

本文の最初の結論。`green` を 9% 混ぜた面、角 8px、余白 1rem 1.25rem。枠も横線も付けない。1 ページに 1 つ。

### 一覧の行と表

一覧の行は、題名・説明・事実(住所の札、話題、状態、種類、注意、日付)を縦に積み、`line` の罫線で区切る。カードにはしない。表は `face` の面に 1px の枠。見出しの下だけ 2px。

### 案内図

この画面の見せ場。全ページを 1 枚の町に置き、地区を淡く塗り、強いつながりを白い道で引く。

- **1 つの描画コード:** 入口の縮小 (`overview.js`)、ページの横の切り抜き (`local.js`)、本体 (`map.js`) は、どれも `chart.js` が描く。小さい 2 つは `still` を渡し、動かさず、字と札を小さくするだけ。
- **色の受け取り方:** canvas は CSS の変数を読めないので、隠した要素 (app.css の `.inks`) の計算後の色を読む。色を変えるのは app.css だけ。足すときは、`.inks` と chart.js の `INKS` を一緒に直す。明るさを切り替えたら、読み直して描き直す。
- **番地:** 縁の A〜H と 1〜6 の升目は、町の大きさから決まる。拡大しても動かしても、ページの番地は変わらない。升目が出るのは、並べ方が「場所」のときだけ。
- **線:** 元が太く、先が細い楔。青が「ここから」、墨が「ここへ」。選ぶと、ほかを紙の色で薄める。
- **現在地:** 朱の丸に面の色の縁、外に直径 28px の朱の輪、朱の札。指しているだけの点は、墨の輪と墨の札。小さい図で、札が地区の札に重なるときは、印だけにする。
- **名前:** 点・札・ほかの名前と重ならない所にだけ書く。凡例の札の下にも書かない。書けなかった名前は、右の一覧に番地つきで出る。図の外にいる相手は、縁に名前を出し、そちらを指す三角を付ける。
- **動き:** 拡大と移動は 0.2 秒で、終わりに向けてゆるめる。動きを減らす設定では、1 回で移る。

### Named Rules

**The One Map Rule.** 町の絵は `chart.js` だけが描く。小さい図のために、別の簡単な絵を作らない。どこで見ても同じ町だと分からなければ、現在地の印に意味が無くなる。

**The Fixed Address Rule.** 升目は紙の地図と同じに、町に固定する。画面や拡大率に合わせて引き直さない。

**The Short Motion Rule.** 動きは、開いた・動いたことが分かるためだけに付ける。向きの変わる印は 0.15 秒、引き出しは 0.2 秒 (`cubic-bezier(.2, .8, .2, 1)`)。待ちの骨組みは 0.25 秒たってから出し、すぐ終わるときは見せない。動きを減らす設定では、全部 0 秒。

## Do's and Don'ts

### Do:

- **Do** 色は app.css の先頭の変数から選ぶ。新しい色は、`light-dark()` で明るい・暗いの両方を決め、文字なら 4.5:1、輪郭と印なら 3:1 を確かめる。
- **Do** 状態を出すときは、印と名前の組の部品 (`parts.js` の `state`) を使う。
- **Do** scope の色を出すときは、名前か、名前の入った説明を添える。
- **Do** 要素は `dom.js` の `h()` と `svg()` で組む。変わる値は、`h()` の `style` に組で渡す(中で `setProperty` を使うので、CSP を通る)。
- **Do** マウスを乗せたときだけに出る操作は、キーで選んだときにも出し、マウスの無い端末 (`hover: none`) では初めから出す。
- **Do** 書体の並びを変えたら、`0` と `O`、`\` と `¥` を並べて、見分けられるかを確かめる。

### Don't:

- **Don't** `innerHTML` や、HTML の文字列を使わない。画面は CSP と Trusted Types の下で動くので、止まる。
- **Don't** `style="…"` の文字列を、HTML や SVG の属性に書かない。CSP の `style-src 'self'` で捨てられ、見た目だけが静かに崩れる。
- **Don't** 外の書体・画像・CDN を足さない。書体は、同梱しても CSP で読み込めない。端末の書体を `local()` で名指しする形だけが使える。
- **Don't** 朱・青・黄に、新しい意味を足さない。
- **Don't** コードの書体の先頭に BIZ UDGothic を置かない。
- **Don't** 案内図の色を、chart.js の中に直に書かない。
- **Don't** 並んだ項目を、影や枠の付いたカードにしない。罫線と余白で区切る。
