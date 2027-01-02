---
name: LLM Wiki の閲覧画面
description: 白と灰の地に、操作は青 1 色。色は話題の点とグラフにだけ使う、静かな文書アプリの画面
colors:
  ground: "light-dark(#ffffff, #1a1b1e)"
  face: "light-dark(#ffffff, #212226)"
  sunk: "light-dark(#f3f4f6, #292b30)"
  ink: "light-dark(#1d1f24, #e7e8eb)"
  soft: "light-dark(#5b5f69, #a5a9b3)"
  line: "light-dark(#e6e7eb, #33353b)"
  edge-line: "light-dark(#d3d6dc, #44474f)"
  frame: "light-dark(#8a8f9b, #747985)"
  link: "light-dark(#1f5fd6, #86b0ff)"
  here: "light-dark(#1f5fd6, #86b0ff)"
  tint: "light-dark(#e9f0fe, #263350)"
  green: "light-dark(#157a3a, #63cf8b)"
  act: "light-dark(#1f5fd6, #2f66dd)"
  press: "light-dark(#184db0, #4377e6)"
  side-face: "light-dark(#f7f7f9, #151619)"
  side-over: "light-dark(#ebecf0, #26282d)"
  warn: "light-dark(#fff3d1, #3a2f14)"
  warn-ink: "light-dark(#6a4600, #ffd98a)"
  hit: "light-dark(#ffe58f, #6b5410)"
  hit-ink: "light-dark(#1d1f24, #ffffff)"
  canvas: "light-dark(#fbfbfc, #17181b)"
  dot-0: "light-dark(#7b808b, #8d929d)"
  dot-1: "light-dark(#257de0, #338ced)"
  dot-2: "light-dark(#dd5f1c, #e76624)"
  dot-3: "light-dark(#009e80, #00a888)"
  dot-4: "light-dark(#b88000, #d28e05)"
  dot-5: "light-dark(#dc5c94, #e24d8b)"
  dot-6: "light-dark(#008a17, #0aac23)"
  dot-7: "light-dark(#6a4ce2, #9887ef)"
  dot-8: "light-dark(#d93a3b, #eb6263)"
  graph-tie: "light-dark(#a7abb6, #5d616b)"
  graph-link: "light-dark(#6f7480, #a5a9b3)"
  select: "light-dark(#cfe0ff, #2f4f8f)"
typography:
  headline:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.75rem"
    fontWeight: 600
    lineHeight: 1.4
  prose-title:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.3125rem"
    fontWeight: 600
    lineHeight: 1.4
  section-title:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.1875rem"
    fontWeight: 600
    lineHeight: 1.4
  sub-title:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.125rem"
    fontWeight: 600
    lineHeight: 1.4
  row-title:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1.0625rem"
    fontWeight: 600
    lineHeight: 1.5
  body:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.7
  prose:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.9
  support:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.6
  mark:
    fontFamily: '"Backslash", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "BIZ UDPGothic", Meiryo, "Noto Sans CJK JP", sans-serif'
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.6
  code:
    fontFamily: 'ui-monospace, Menlo, Consolas, "BIZ UDGothic", "Noto Sans Mono CJK JP", monospace'
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.65
rounded:
  xs: "4px"
  badge: "5px"
  sm: "7px"
  md: "8px"
  lg: "10px"
  xl: "12px"
  dialog: "14px"
spacing:
  gap: "0.5rem"
  gutter-narrow: "1rem"
  section: "1.75rem"
  gutter: "2rem"
  bar: "3.25rem"
  side: "16.5rem"
  aside: "22rem"
  aside-map: "23rem"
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
    textColor: "#ffffff"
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
  search-field:
    backgroundColor: "{colors.face}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "0 0.9rem"
  plate:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.badge}"
    padding: "0.02rem 0.55rem"
  trouble:
    backgroundColor: "{colors.warn}"
    textColor: "{colors.warn-ink}"
    typography: "{typography.mark}"
    rounded: "{rounded.badge}"
    padding: "0 0.5em"
  gist:
    backgroundColor: "{colors.tint}"
    textColor: "{colors.ink}"
    typography: "{typography.row-title}"
    rounded: "{rounded.lg}"
    padding: "1rem 1.25rem"
  side-link:
    backgroundColor: "{colors.side-face}"
    textColor: "{colors.ink}"
    typography: "{typography.support}"
  side-link-current:
    backgroundColor: "{colors.tint}"
    textColor: "{colors.link}"
  view-switch-current:
    backgroundColor: "light-dark(#fff, #3a3d44)"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 0.8rem"
    height: "2rem"
  graph-label:
    backgroundColor: "{colors.act}"
    textColor: "#ffffff"
    typography: "{typography.mark}"
    rounded: "6px"
    padding: "0.2rem 0.65rem"
---

# Design System: LLM Wiki の閲覧画面

値の出どころは `plugin/browse/app.css` の先頭の変数。このファイルの `light-dark(明るい, 暗い)` は、そこに書かれた形のまま。`dot-N` は、app.css では `.zN` の中の `--dot`。

## Overview

**Creative North Star: "読む文と、つながりだけが目に入る机"**

道具は目立たない。白(暗いときは墨に近い灰)の地に、わずかに沈めた灰の柱。文字は墨、線は細い灰、操作と選択は青 1 色。見慣れた文書アプリの組み方で、覚えることを増やさない。

この画面は、エディタや端末の横に置いて、探して読むために使う。だから文字は小さめで行は詰まり、区切りは罫線と余白でする。飾りの絵は無い。

見せ場はグラフの 1 つだけ。全ページを点に、つながりを線にした力学のグラフで、入口では縮小し、ページの横では、そのページのまわりだけを出す。手本は Obsidian のグラフビュー。

**Key Characteristics:**

- 左に灰の柱、上に細い帯、中央に中身。右の柱は、横幅があるときだけ並ぶ。
- 色には決まった意味がある。装飾のための色は無い。
- 状態・話題・つながりは、色のほかに、形か名前でも必ず分かる。
- 明るい・暗いは OS に従い、画面でも選べる。どちらも同じ決まりで組む。
- 端末にある書体と、コードで描く幾何の図形だけで成り立つ。

## Colors

地は無彩色に近い灰。その上に、意味の決まった色だけを置く。

### Primary

- **操作の青** (`link`、塗るときは `act`、触れたとき `press`): リンク、主なボタン、選んでいるもの、焦点の輪、いま居る所 (`here`)。
- **選んだ地** (`tint`): いまの画面とページの行、押された絞り込み、要点の囲み、静かな知らせの地。

### Secondary

- **確かめた緑** (`green`): 確定の印だけ。
- **注意の琥珀** (`warn` に `warn-ink`): 期限切れ・未点検・廃止・審査なし・矛盾・本文を取り寄せられないとき。
- **当たった語の黄** (`hit` に `hit-ink`): 検索で当たった語の地。

### Tertiary

- **話題の 8 色** (`dot-1`〜`dot-8`): 話題か scope の点と、グラフの点。`dot-0` は、色の付かないものの灰色。

### Neutral

- **地** (`ground`) と **面** (`face`): 画面の地と、重なる小窓・欄・ボタン。明るいときは、どちらも白。
- **くぼみ** (`sunk`): コード・触れた行・切り替えの溝。
- **柱** (`side-face`、触れると `side-over`): 左の柱だけの、わずかに沈めた灰。
- **グラフの地** (`canvas`): グラフの枠の中。
- **墨** (`ink`) と **薄墨** (`soft`): 本文と、補助の文字。どちらも、置く地の上で 4.5:1 以上。
- **罫線** (`line`)・**軽い輪郭** (`edge-line`)・**枠** (`frame`): `line` は区切るだけの線。`edge-line` はボタンと小窓の輪郭。`frame` は、打つ欄のように、輪郭が無いと分からないもの(3:1 以上)。
- **グラフの線** (`graph-link`・`graph-tie`): リンクは濃く、ほかのつながりは薄く。

コードの色分けと、差分の赤・緑は、その場所だけのもの。app.css の該当する行に書いてある。

### Named Rules

**The One Blue Rule.** 操作できるものと、選んでいるものは、青だけで示す。強調したいだけのときは、太さか大きさで見せる。緑は確定、琥珀は注意のほかに使わない。

**The Eight Dots Rule.** scope が 2 つ以上ある wiki では scope に、1 つだけの wiki では話題に、色を付ける。scope は目次の順、話題はページの多い順に 1 番から割り当て、9 つ目からは灰色 (`dot-0`) にする。8 色は、番号の隣どうしが色覚の違いでも見分けられることを、明るい・暗いの両方のグラフの地の上で確かめたもの。1 色だけを差し替えたり、順番を入れ替えたりしない。変えるなら 8 色まとめて検査し直す。隣どうしでない組までは保証していないので、色の横に必ず名前を置く。

**The Dots Only Rule.** 話題の色は、点にだけ使う。札の地・文字・線・見出しに使わない。

**The Shape Before Color Rule.** 状態は色だけで見せない。形の違う印と名前を必ず添える。幅が無くて名前を出せない所でも、印に読み上げ用の名前と説明を付ける。

## Typography

**Display Font:** Noto Sans JP(無ければ Hiragino Sans、BIZ UDPGothic、Meiryo の順)
**Body Font:** 同じ書体
**Label/Mono Font:** `ui-monospace`、Menlo、Consolas の順。日本語は BIZ UDGothic

**Character:** ゴシック 1 つを、太さ 2 つ(400 と 600)と大きさだけで使い分ける。書体は配らずに端末のものを使うので、OS によって字の形が変わる。字の幅に頼った組み方をしない。

### Hierarchy

- **Headline** (600, 1.75rem, 1.4): 画面とページの題名。1 画面に 1 つ。幅 47.5rem 以下では 1.4375rem。
- **Prose title** (600, 1.3125rem, 1.4): 本文の大見出し。その下は 1.125rem、1rem。
- **Section title** (600, 1.1875rem, 1.4): 入口・見直し・根拠などの節の見出し。
- **Row title** (600, 1.0625rem, 1.5): 一覧の行の題名。要点の文も同じ大きさ(太さは 400、行間 1.85)。
- **Prose** (400, 1rem, 1.9): ページの本文。1 行は 46rem まで。設定で「長い」を選ぶと 64rem。
- **Body** (400, 1rem, 1.7): 本文のほかの文。
- **Support** (400, 0.9375rem, 1.6): 柱・帯・表・小窓・説明の文。
- **Label** (400, 0.875rem, 1.6): 件数・日付・補助の事実。これより小さい字 (0.8125rem・0.75rem) は、注意の札・キーの名前・根拠の番号・グラフの名札のような、短い印だけ。
- **Code** (400, 0.875rem, 1.65): コードの囲み。文の中では、まわりの 0.92 倍。

字の大きさは設定で 3 段(93.75%・100%・112.5%)に変わる。文字と余白は rem か em で書く。

### Named Rules

**The Readable Backslash Rule.** コードの書体は Consolas などを先にし、BIZ UDGothic を先頭にしない。先頭にすると、`\` が `¥` と同じ形になり、`0` と `O` も見分けにくい。本文の書体の `\` は、`@font-face` の `unicode-range: U+5C` で、この 1 字だけを端末の Consolas・Menlo・DejaVu Sans Mono から借りる。書体の並びの先頭にある `"Backslash"` がそれなので、消さない。

**The One Face In Titles Rule.** 題名・見出し・木の行・リンクだけの行の中に出るコードは、まわりと同じ書体・太さにし、地も付けない。題名の途中で書体が変わると、1 つの名前に読めなくなる。

**The Tabular Numbers Rule.** 数字は全部、幅のそろった形 (`tabular-nums`)。日付と件数が、縦にそろう。

## Layout

外枠は 2 列。左の柱 (16.5rem、縁を引いて幅を変えられる) と、残り全部。上の帯 (3.25rem) は留まり、いまの場所・探すボタン・表示の設定を置く。中身の余白は、上 1.75rem・左右 2rem。行の中のすき間は 0.5rem 前後。

右の柱 (22rem、グラフでは 23rem) は、中身の幅が足りるときだけ横に並ぶ。足りなければ、目次と絞り込みは本文の前の折りたたみに、残りは本文の下に移る。この判断は CSS ではなく、main.js の `settle` がする。

- 中身の列の幅に合わせる切り替えは、画面の幅ではなく、中身の列の container query で書く(柱をたたむと列が広がるため)。入口は 60rem から 2 列。
- 画面の幅 47.5rem 以下では、左の柱は引き出しになり、左右の余白は 1rem。上の帯の探すボタンは、中身の列が 36rem より狭いとき、印だけになる。
- グラフの枠は、高さを 26rem より縮めない。枠が縦長(高さが幅の 1.25 倍より大きい)なら、縦と横を入れ替えて置く。
- 画面の高さ 42rem 以上では、柱の行き先を留めて木だけを送る。31.25rem 以下では、上の帯も留めない。
- 幅に収まる表は、枠の中では動かさず、ページと一緒に送って、見出しだけを上の帯の下に留める。収まらない表だけ、枠の中で横に送り、題名の列を留める。
- 読む文の列は左にそろえる。広い画面でも中央に寄せない。

## Elevation & Depth

ふだんの面には、影を付けない。区切りは罫線と余白。影 (`--shade`) は、本文やグラフの上に一時的に重なるものだけに、`edge-line` の軽い輪郭と一緒に付ける。

- **小窓**(リンクの下見と、ボタンの下に開くメニュー)、**グラフの設定の欄**、狭い画面の**選んだページの札**: 影と軽い輪郭。
- **ダイアログ**(素早い切り替えと設定): 同じ影と輪郭。狭い画面で引き出した柱は、後ろを `rgb(15 18 28 / .4)` で暗くする。

### Named Rules

**The Floating Only Rule.** 影は「上に浮いていて、閉じられるもの」の印。一覧の行・節・入口の部品には付けない。

## Shapes

角は、小さい部品ほど小さく丸める。文の中のコードは 4px、短い札は 5px、切り替えの中と道具は 7px、ボタン・欄は 8px (`--radius`)、囲みと小窓は 10px、大きな検索欄とグラフの設定は 12px、ダイアログは 14px。

線は 1px。区切りは `line`、輪郭は `edge-line`、打つ欄は `frame`。

印は自作の SVG。操作の印は 20×20 の升目に太さ 1.6 の線、状態の印は 16×16 の丸。どちらも文字の色 (`currentColor`) で描き、角と端を丸める。新しい印も `dom.js` の一覧に、同じ升目と太さで足す。

## Components

### Buttons

- **Shape:** 8px に丸めた四角、枠は 1px の `edge-line`。高さ 2.125rem、小さい形は 1.875rem。
- **Primary:** 検索の「探す」のような、画面の主な欄を送るボタンと、見せた内容を確定するボタン(「このとおりに書く」)だけ。欄を送っても、見るだけのもの(「今の設定を見る」)と、設定の画面の一部だけを送るもの(「確定の条件を変える」)は、ふつうのボタンにする。`act` の地に白、触れると `press`。
- **Hover / Focus:** 触れると地が `sunk`、枠が `frame`。押すと地が `line`。焦点は、外側に 2px 離した 2px の青い輪。
- **印だけのボタン:** 2.25rem 四方。枠は無く、触れると地が `sunk`。名前は読み上げに使い、触れるかキーで選んで 0.4 秒後に、`ink` の地の札でも出す。
- **文の中のボタン:** 青に下線。リンクと同じ見た目にする。
- **使えないとき:** 濃さ 0.55。

### Inputs / Fields

- **Style:** 1px の `frame`、地は `face`、角 8px。画面の主役の検索欄は、角 10px・字 1.0625rem(入口では角 12px・字 1.125rem)。
- **Focus:** 主役の欄は、枠が青の 2px 分になる。ほかの欄は、共通の焦点の輪。
- **つまみ:** `label` で包み、`aria-label` で名前を付ける。値を見せる要素に `output` を使わない(ラベルが、つまみではなくそちらに付く)。

### Navigation

- **左の柱:** 灰の地に墨。触れると `side-over`。いまの画面とページは、`tint` の地に青の太字。木は、scope が 1 つだけの wiki では、話題から始める。
- **上の帯の場所:** scope(2 つ以上あるときだけ)、話題、題名の順。題名のほかは押せる。長い題名は、終わりを省く。
- **見せ方の切り替え:** 検索・一覧・グラフの 3 つを、くぼんだ 1 つの溝に並べる。選んでいるものだけが面に上がる。同じ条件のまま見せ方だけが変わる。

### 話題の点

色の点と、名前。scope が 2 つ以上あるときは `scope / 話題`、1 つだけのときは話題だけを出す。どのページも同じ scope なら、その名前は何も伝えないので出さない。

### 状態の印

| 状態 | 印の形 | 色 |
| --- | --- | --- |
| 確定 | 塗った丸に、抜いたチェック | `green` |
| 下書き | 点線の丸 | まわりの文字の色 |
| 要再確認 | 左半分を塗った丸 | `ink` の太字 |
| 未点検 | 丸に疑問符 | `ink` の太字 |
| 取り寄せ待ち | 丸に点を 3 つ | まわりの文字の色 |
| 廃止 | 丸に斜線。題名に取り消し線 | まわりの文字の色 |

まとめた先の無い廃止は、同じ印のまま、名前だけを「使わない」にする。

状態の内訳の棒も、同じ考えで塗り・縞・点線を変え、下に印と名前と数を並べる。グラフを状態で色分けしたときは、確定が塗った丸、ほかは中の抜けた丸。

### 注意の札と帯

琥珀の地に濃い字。一覧では三角の印と短い名前の札にし、困りごとのあるページだけに出す。ページの上では、信頼の行ごと琥珀の帯にするか、その下に帯を 1 本足す。帯にするのは、いちばん重い困りごと 1 つだけ。急がない知らせは、`tint` の帯にする。

### 要点の囲み

本文の最初の結論。`tint` の面、角 10px、余白 1rem 1.25rem。枠も横線も付けない。1 ページに 1 つ。要点があるページでは、同じことを言う説明文を出さない。

### 一覧の行と表

一覧の行は、題名・説明・事実(話題の点、状態、種類、注意、日付)を縦に積み、`line` の罫線で区切る。カードにはしない。

種類の一覧も同じ行で組み、右に件数の棒と確定の割合を置く。幅が足りなければ、行の下に移す。並びは件数ではなく、決まりに書いてある順(説明が、上から順に読む前提で書いてある)。

ヘルプの項目の表も、同じ罫線で区切る。左に呼び名とファイルでの名前を縦に積み、右に意味を置く。左の幅は、どの節でも同じにする。幅が足りなければ、意味を下に移す。

### 種類の名前

種類には、ファイル・URL・検索に書く英語の名前(`Trap`)と、呼び名(はまりどころ)がある。見出し・一覧・絞り込み・凡例・木のような、種類を選ぶ所と説明する所では、`Trap(はまりどころ)` と並べる (`parts.js` の `typeBoth`)。ページの行や表のように何度も並ぶ所では、呼び名だけにして、触れたときに両方を出す (`type`)。種類ごとの画面の行には、種類を出さない。`:` でつなぐと、検索の書き方と見分けられないので使わない。

### 設定の画面

部品の選び方・保存のしかた・知らせの出し方は、GitHub Primer に合わせる。色・書体・角・線は、このファイルのまま。変えるときは、先に公式のページを読む。

| 決めること | Primer のページ |
| --- | --- |
| すぐに保存するか、ボタンで保存するか | [Saving](https://primer.style/product/ui-patterns/saving/) |
| 欄の並べ方・必須・足りないときの知らせ | [Forms](https://primer.style/product/ui-patterns/forms/) |
| 1 つを選ぶメニュー | [ActionMenu](https://primer.style/product/components/action-menu/) |
| スイッチ | [ToggleSwitch](https://primer.style/product/components/toggle-switch/) |
| ラジオと、標準の選ぶ欄 | [RadioGroup](https://primer.style/product/components/radio-group/guidelines)・[Select](https://primer.style/product/components/select/guidelines) |
| 結果の知らせ | [InlineMessage](https://primer.style/product/components/inline-message/) |
| タブ | [UnderlinePanels](https://primer.style/product/components/underline-panels/) |

- **すぐに保存する:** メニュー(`menu`)とスイッチ(`flip`)だけ。名前と説明を左、部品を右に置き(`row`)、行を罫線で区切る。画面の幅 34rem 以下では、部品を下に移す。書き終わるまでも、選んだ値を見せる。書けなかったら、元の値に戻す。
- **ボタンで保存する:** 打つ欄・ラジオ・標準の選ぶ欄(`field`・`radios`・`picker`)。名前・欄・説明を縦に積み(ラジオだけは、全体の説明を、選択肢より上に置く)、左下にボタンを置く。ボタンは、変えていないときも、隠さず、押せるままにする。すぐに保存する部品を、同じ組に混ぜない。
- **知らせ:** 操作した所のすぐそばに、印と文で出す(`note`)。うまくいったときは墨、できなかったときは琥珀。画面の隅の知らせ(`say`)は、待つ間にタブを移って、そばが見えないときだけに使う。

Primer から外している所:

- メニューも、スイッチと同じ横並びの行に置く(Primer に、設定の行の公開された型が無い。右の端がそろい、今の値を縦に見比べられる)。
- フォルダごとの設定は、スイッチだけをフォルダの名前の右に置き、保存先と書き方のメニューは、その下に名前を付けて横に並べる(1 つのフォルダに 3 つの部品があり、1 つずつ行に分けると、どのフォルダのものかが分かりにくい)。
- 「自分の設定」タブには、すぐに保存する行と、ボタンで送る欄の両方がある(Primer は、1 つのページでは避けるように勧める)。節を分け、すぐに保存する所には、そう書く。
- 保存先を外す確認は、ダイアログではなく、その行の中に出す(消える数を読みながら、3 つから選ぶため)。赤は使わない。
- うまくいった印に緑を使わない(緑は「確定」だけの色)。

### グラフ

この画面の見せ場。全ページを点に、つながりを線にして、力の釣り合いで並べる。

- **分担:** 力の計算は `force.js`(`force-worker.js` の中で動く)、点と線と選んだ設定は `net.js`、絵と操作は `graph.js`。入口の縮小 (`overview.js`)、ページの横のまわりのグラフ (`local.js`)、本体 (`map.js`) は、どれも `graph.js` が描く。
- **色の受け取り方:** canvas は CSS の変数を読めないので、隠した要素 (app.css の `.inks`) の計算後の色を読む。足すときは、`.inks` と graph.js の `INKS` を一緒に直す。明るさを切り替えたら、読み直して描き直す。
- **点:** 大きさはつながりの数、色は話題か scope。種類・状態・タグ・書いた人にも変えられる。
- **線:** リンクは濃く太く、「同じ語が多い」「同じ根拠」は薄く、初めから引く。「言及」「同じタグ」は選んだときだけ。線が多いほど薄くし、引いて見ているときに塗りつぶさない。
- **名前:** 引いて見ると話題の名前、寄るとページの題名。点・札・ほかの名前と重ならない所にだけ書く。
- **触れる・選ぶ:** 隣だけを残して、ほかを薄くする。選ぶと、右に理由つきのつながりと本文が出る。点をつまむと、隣が付いてくる。
- **キーと一覧:** 矢印で動かし、`+` `-` で拡大と縮小、`0` で全体、`Esc` で選ぶのをやめる。見えている所のページは、いつも右の一覧にも出す。
- **まわりのグラフ:** 読んでいるページを真ん中に固定し、つながりの強い 14 ページまで。
- **動き:** 並び直すところは動いて見せる。動きを減らす設定では、並んだ後の形だけを出す。
- **強制カラー:** 点の色には意味があるので、グラフと点だけは色を残す。

### Named Rules

**The One Graph Rule.** グラフの絵は `graph.js` だけが描く。小さい図のために、別の簡単な絵を作らない。

**The Same Shape Rule.** 初めの形は、名前とつながりと力の強さだけから決める。乱数も時刻も使わない。いつ・どの PC で開いても同じ形なので、前に見た所を探せる。つまんで動かした分は、覚えない。

**The Short Motion Rule.** 動きは、開いた・動いたことが分かるためだけに付ける。触れたときの地と、向きの変わる印は 0.15 秒、引き出しは 0.2 秒 (`cubic-bezier(.2, .8, .2, 1)`)。待ちの骨組みは 0.25 秒たってから出し、すぐ終わるときは見せない。動きを減らす設定では、全部 0 秒。

## Do's and Don'ts

### Do:

- **Do** 色は app.css の先頭の変数から選ぶ。新しい色は、`light-dark()` で明るい・暗いの両方を決め、文字なら 4.5:1、打つ欄の輪郭と印なら 3:1 を確かめる。
- **Do** 状態を出すときは、印と名前の組の部品 (`parts.js` の `state`) を使う。
- **Do** 話題の色を出すときは、名前か、名前の入った説明を添える。
- **Do** 要素は `dom.js` の `h()` と `svg()` で組む。変わる値は、`h()` の `style` に組で渡す(中で `setProperty` を使うので、CSP を通る)。
- **Do** マウスを乗せたときだけに出る操作は、キーで選んだときにも出し、マウスの無い端末 (`hover: none`) では初めから出す。
- **Do** 書体の並びを変えたら、`0` と `O`、`\` と `¥` を並べて、見分けられるかを確かめる。

### Don't:

- **Don't** `innerHTML` や、HTML の文字列を使わない。画面は CSP と Trusted Types の下で動くので、止まる。
- **Don't** `style="…"` の文字列を、HTML や SVG の属性に書かない。CSP の `style-src 'self'` で捨てられ、見た目だけが静かに崩れる。
- **Don't** 外の書体・画像・CDN を足さない。書体は、同梱しても CSP で読み込めない。端末の書体を `local()` で名指しする形だけが使える。
- **Don't** 青・緑・琥珀に、新しい意味を足さない。画面の地や柱に、色を付けない。
- **Don't** コードの書体の先頭に BIZ UDGothic を置かない。
- **Don't** グラフの色を、graph.js の中に直に書かない。
- **Don't** 並んだ項目を、影や枠の付いたカードにしない。罫線と余白で区切る。
