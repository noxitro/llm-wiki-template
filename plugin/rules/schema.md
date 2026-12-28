# ページの形と、下書きの渡し方

形の決まりは機械が点検する。`status`・日時・書いた人・期限・脚注の定義・リンクの相対パスは、スクリプトが書くので下書きには書かない。

## 下書き

`save` に、次の形で渡す。値は 1 行の生の文字で、引用符は要らない。

```text
===== k3f9a1c2 draft あ
===== k3f9a1c2 evidence link-error
title: foo.lib だけで静的リンクした出力
kind: command
---
> cl /DFOO_STATIC main.cpp /link foo.lib
error LNK2019: 未解決の外部シンボル bar_init
===== k3f9a1c2 evidence link-ok
title: bar.lib も足して静的リンクした出力
kind: command
---
> findstr FOO_VERSION include\foo.h
#define FOO_VERSION "3.2"
> cl /DFOO_STATIC main.cpp /link foo.lib bar.lib
Microsoft (R) C/C++ Optimizing Compiler Version 19.44.35207 for x64
/out:main.exe
===== k3f9a1c2 page common/build/foo-sdk-static-link-lnk2019
type: Trap
title: foo SDK の静的リンクが LNK2019 で止まる
description: foo SDK 3.2 を静的リンクするには、foo.lib に加えて bar.lib が要る。
tags: build, linker
keywords: LNK2019, unresolved external symbol, bar_init, 静的リンク
confidence: ◎
---
**要点**: foo SDK 3.2 の静的リンクには、foo.lib と bar.lib の両方が要る。[^link-error][^link-ok]

- 起きる条件: `FOO_STATIC` を定義し、foo.lib だけを渡したとき。[^link-error]
- 直し方: 渡すライブラリに `bar.lib` を足す。[^link-ok]
- 確かめた環境: foo SDK 3.2、MSVC 19.44。[^link-ok]
===== k3f9a1c2 end
```

- `k3f9a1c2` は合い言葉。`guide` と `save` が出すものを、下書きごとに使う。1 行目の `draft あ` と最後の `end` は必ず書く。
- 長くなるときは分ける。最後の行を `end` でなく `more` にして渡し、続きを `save --id` で渡す。1 回のコマンドは 8,000 文字までにする。
- 直すときは、直す区切りだけを `save --id` で渡す。`---` の無い `page` は、書いた項目だけの差し替えになり、前に渡した分は、書かなくても残る(読み直して `base` を新しい番号に替えるときだけは、全部を書き直す)。区切りを取り消すには `===== <合い言葉> remove page <パス>`。項目の直しをやめるときは、取り消しと、残す分だけを書いた `page` を一緒に渡す。

区切りの種類(`base` は `show` が出した番号を、`+` の後ろも含めて、そのまま写す):

| 区切り | 項目 | 使うとき |
| --- | --- | --- |
| `evidence <名前>` | `title` `kind`(`command`・`file`・`doc`)`from`(`file` では必須)`url`(`doc` では必須)+ 本文 | 根拠を足す。本文から `[^名前]` で引用する |
| `page <パス>` | 新しいページは上の例の項目。直すときは `base` と、変える項目だけ。+ 本文 | 書く・直す。本文は、直すときも全体を書く |
| `verify <パス>` | `base` `evidence` | 今の文章のとおりだと、自分で確かめた |
| `move <パス>` | `base` `to` | 場所だけを変える |
| `retire <パス>` | `base` `to` `to_base` | 重なったページをまとめ、残す方への案内だけにする(見直しの作業だけ)。残す方も同じ下書きで直すなら `to_base` は要らない |
| `seen <パス>` | `base` | 見直したが、変える所が無かった(見直しの作業だけ) |

## 項目

- **パス**: `<scope>/<話題>/<対象と症状>`。英小文字・数字・ハイフンだけ。フォルダは今あるものから選び、合うものが無ければ足す。
- **type**: 「今の wiki」に挙げた一覧から選ぶ。
- **title**: 何についての知見かが、題名だけで分かるように書く。
- **description**: 結論を 1 文で。検索の結果に、題名と一緒に出る。
- **tags**: 使われているタグから選ぶ。合うものが無いときだけ、英小文字・数字・ハイフンで新しく作る。
- **keywords**: 次に同じ状況になった人が打ちそうな語。エラーコード、エラー文の一部、英語と日本語の別名、略称。
- **confidence**: `◎` は、実行した結果・変えていないファイルの行・一次文書のどれかで、じかに確かめた。`○` は、間接的な裏付けがある。推定は書かない。
- **valid_days**: 変わりやすい題材で、期限を早めたいときだけ日数を書く。
- **from**: 根拠にしたファイルの場所と版。ほかの人が同じ行を開けるように書く(例: `foo SDK 3.2 の include/foo.h`、`acme/app の src/net/http.c、コミット 1a2b3c4`)。

## 本文

- 1 話題に 1 ページ。最初に `**要点**: ` で結論を書く。見出しの `# 題名` は書かない(スクリプトが付ける)。
- どの主張にも、根拠の `[^名前]` を付ける。根拠に無いことは書かない。
- コードと記号(`[[nodiscard]]`、`m[i][j]`、`△` など)は、題名でも本文でも、バッククォートで囲む。囲まないと、リンクや推定の印とみなされて、点検で止まる。
- 当てはまる条件(版・環境・設定)と、確かめた環境を書く。
- 根拠は、要る行だけを抜き出す。動かしたコマンドの行と、その出力をそのまま写し、言い換えない。版が効く話なら、版の分かる行も入れる。
- ほかのページへは、`[foo SDK の静的リンクが LNK2019 で止まる](/common/build/foo-sdk-static-link-lnk2019.md)` のように、相手の題名で書く。あるページにだけ張る。
- 新しい事実で古い記述が覆ったら、本文を書き換える。経過は書かない(履歴は git に残る)。前の版や別の環境では今も正しい記述なら、条件を付けて両方を残す。
